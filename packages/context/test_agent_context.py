"""Tests for compact agent context assembly."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from packages.context.agent_context import (
    MAX_PROMPT_LENGTH,
    MCP_MAX_PROMPT_LENGTH,
    _build_context_text,
    _delivered_identifier_note,
    assemble_agent_context,
    invoke_context_request,
    is_call_delegation_question,
    list_projects_for_agent,
    resolve_project_id,
    should_include_code_flow,
)
from packages.knowledge.abstention import RELEVANCE_SUFFICIENT
from packages.memory.memory_store import MemoryStore
from packages.retrieval.test_index_retrieval import make_kot_tree
from packages.shared.config import get_context_max_files, get_context_max_symbols


@pytest.fixture
def temp_store():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    store = MemoryStore(tmp.name)
    yield store
    if os.path.exists(tmp.name):
        os.unlink(tmp.name)


def test_should_include_code_flow_auto():
    assert should_include_code_flow(
        "How does a food order reach the kitchen?",
        "auto",
        RELEVANCE_SUFFICIENT + 0.1,
    )
    assert not should_include_code_flow(
        "Add support for multiple kitchen printers",
        "auto",
        RELEVANCE_SUFFICIENT + 0.1,
    )
    assert not should_include_code_flow(
        "How does a food order reach the kitchen?",
        False,
        1.0,
    )
    assert should_include_code_flow(
        "Add printer routing",
        True,
        RELEVANCE_SUFFICIENT + 0.1,
    )


def test_flow_question_accepts_process_phrasing_and_rejects_lookups():
    positives = [
        "How does a berth request become a cargo assignment?",
        "Where does the process start?",
        "What happens after a vessel arrives?",
        "How is a request processed?",
        "How does an operation lead to an outcome?",
        "Which functions are called during an operation?",
        "How does a food order reach the kitchen?",
    ]
    negatives = [
        "Where is HarborEngine defined?",
        "How is the harbor management system organized?",
        "Where is HarborEngine usage documented?",
        "What is the startup process?",
        "How do I start the service?",
        "Where is the cache configured?",
        "Show an example of using HarborEngine.",
    ]
    for prompt in positives:
        assert should_include_code_flow(prompt, "auto", RELEVANCE_SUFFICIENT + 0.1), prompt
    for prompt in negatives:
        assert not should_include_code_flow(prompt, "auto", RELEVANCE_SUFFICIENT + 0.1), prompt


def test_assemble_agent_context_abstains_on_unrelated(temp_store, monkeypatch, tmp_path):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    temp_store.add_project("abstain-p", "Abstain", "", "")
    result = assemble_agent_context(
        "abstain-p",
        "How does Stripe billing webhook integration work?",
        memory_store=temp_store,
        gold_files=["src/billing.py"],
    )
    from packages.meter.savings import meter_state

    state = meter_state()
    assert state["tokens_saved"] == 0
    assert state["gold_coverage"] is False
    assert result.insufficient_evidence is True
    assert result.confidence == "insufficient"
    assert result.relevant_files == []
    assert result.relevant_symbols == []
    assert "Stripe" in result.prompt


def test_gold_files_do_not_change_delivered_context(temp_store, monkeypatch, tmp_path):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        make_kot_tree(root)
        temp_store.add_project("gold-p", "Gold", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("gold-p", str(root))
        query = "Where is the KOT generated?"
        plain = assemble_agent_context(
            "gold-p", query, memory_store=temp_store, include_code_flow=False,
        )
        marked = assemble_agent_context(
            "gold-p",
            query,
            memory_store=temp_store,
            include_code_flow=False,
            gold_files=["src/kitchen/kot_generator.ts"],
        )
        assert [item["path"] for item in plain.relevant_files] == [
            item["path"] for item in marked.relevant_files
        ]
        assert plain.confidence == marked.confidence
        assert plain.insufficient_evidence == marked.insufficient_evidence
        assert plain.relevant_symbols == marked.relevant_symbols

        wide = assemble_agent_context(
            "gold-p", "kitchen order", memory_store=temp_store, include_code_flow=False, max_files=5,
        )
        wide_paths = [item["path"] for item in wide.relevant_files]
        narrow = assemble_agent_context(
            "gold-p", "kitchen order", memory_store=temp_store, include_code_flow=False, max_files=1,
        )
        narrow_paths = [item["path"] for item in narrow.relevant_files]
        withheld = [path for path in wide_paths if path not in narrow_paths]
        assert withheld
        from packages.meter.savings import meter_state

        covered = assemble_agent_context(
            "gold-p",
            "kitchen order",
            memory_store=temp_store,
            include_code_flow=False,
            max_files=1,
            gold_files=[withheld[0]],
        )
        assert withheld[0] not in [item["path"] for item in covered.relevant_files]
        assert meter_state()["gold_coverage"] is False
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_assemble_agent_context_returns_indexed_symbols(temp_store, monkeypatch):
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        make_kot_tree(root)
        temp_store.add_project("ctx-p", "Ctx", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("ctx-p", str(root))
        from packages.context.context_engine import ContextAssembler

        original_init = ContextAssembler.__init__

        def fail_on_second_search(self, *args, **kwargs):
            original_init(self, *args, **kwargs)
            self._search_scored = lambda *_args, **_kwargs: pytest.fail(
                "context repeated the scored search"
            )

        monkeypatch.setattr(ContextAssembler, "__init__", fail_on_second_search)

        result = assemble_agent_context(
            "ctx-p",
            "Where is the KOT generated?",
            memory_store=temp_store,
            include_code_flow=False,
        )
        assert not result.insufficient_evidence
        assert result.confidence == "high"
        assert result.metrics.code_flow_included is False
        assert result.relevant_symbols or result.relevant_files
        assert result.context
        assert result.metrics.files_count >= 0
        assert result.metrics.response_bytes > 0
        assert "kot" in result.summary.lower() or "KOT" in result.summary
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_high_confidence_needs_named_identifiers_in_delivered_source():
    query = "Where is res.cookie tested?"
    unrelated = [{"path": "test/cookie-sessions.js",
                  "snippet": "// res.cookie is mentioned here\ntest('sessions', () => {});"}]
    assert _delivered_identifier_note(query, unrelated).startswith("Low confidence")
    incidental = [{"path": "test/res.append.js", "snippet": "res.cookie('foo', 'bar');"}]
    assert _delivered_identifier_note(query, incidental).startswith("Low confidence")
    supported = [{"path": "test/res.cookie.js",
                  "snippet": "res.cookie('session', 'value');"}]
    assert _delivered_identifier_note(query, supported) == ""
    assert _delivered_identifier_note("Where is context assembled?", unrelated) == ""


def test_partial_evidence_note_stays_visible_with_files():
    note = "Low confidence — database schema or migration evidence was not found."
    text = _build_context_text(
        "Where is the documents database schema defined?",
        [{"path": "src/documents/model.ts", "symbol": "Document", "symbol_line": 4}],
        [{"file": "src/documents/model.ts", "line": 4, "name": "Document", "kind": "interface"}],
        [],
        None,
        [],
        [],
        False,
        note,
    )
    assert text.count(note) == 1
    assert "src/documents/model.ts" in text


def test_insufficient_context_includes_the_note_once():
    note = "Needs more information — no project knowledge matched this task."
    text = _build_context_text(
        "anything",
        [],
        [],
        [],
        None,
        [],
        [],
        True,
        note,
    )
    assert text.count(note) == 1
    assert "Relevant files" not in text


def test_assemble_agent_context_unknown_project(temp_store):
    with pytest.raises(ValueError, match="not found"):
        assemble_agent_context("missing", "anything", memory_store=temp_store)


def test_resolve_project_id(temp_store):
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        make_kot_tree(root)
        temp_store.add_project("resolve-p", "Resolve", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("resolve-p", str(root))
        assert resolve_project_id(str(root), memory_store=temp_store) == "resolve-p"
        assert resolve_project_id("/nonexistent/path", memory_store=temp_store) is None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_list_projects_for_agent(temp_store):
    temp_store.add_project("listed", "Listed", "desc", "/tmp/listed")
    projects = list_projects_for_agent(memory_store=temp_store)
    assert any(p["project_id"] == "listed" for p in projects)
    listed = next(p for p in projects if p["project_id"] == "listed")
    assert listed["name"] == "Listed"
    assert listed["indexed"] is False
    assert set(listed.keys()) == {
        "project_id", "name", "description", "root_path", "indexed",
    }


def test_invoke_context_request_validates_prompt(temp_store):
    temp_store.add_project("v-p", "V", "", "")
    with pytest.raises(ValueError, match="prompt is required"):
        invoke_context_request("v-p", "   ", memory_store=temp_store)
    with pytest.raises(ValueError, match="maximum length"):
        invoke_context_request("v-p", "x" * (MAX_PROMPT_LENGTH + 1), memory_store=temp_store)


def test_invoke_context_request_mcp_allows_long_prompt(temp_store):
    temp_store.add_project("v-p", "V", "", "")
    long_prompt = "Where is context assembled? " + ("detail " * 80)
    assert len(long_prompt) > MAX_PROMPT_LENGTH
    assert len(long_prompt) < MCP_MAX_PROMPT_LENGTH
    result = invoke_context_request(
        "v-p",
        long_prompt,
        memory_store=temp_store,
        max_prompt_length=MCP_MAX_PROMPT_LENGTH,
    )
    assert result.prompt == long_prompt.strip()
    with pytest.raises(ValueError, match="maximum length"):
        invoke_context_request(
            "v-p",
            "x" * (MCP_MAX_PROMPT_LENGTH + 1),
            memory_store=temp_store,
            max_prompt_length=MCP_MAX_PROMPT_LENGTH,
        )


def test_invoke_context_request_clamps_budgets(temp_store):
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        make_kot_tree(root)
        temp_store.add_project("clamp-p", "Clamp", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("clamp-p", str(root))

        result = invoke_context_request(
            "clamp-p",
            "Where is the KOT generated?",
            memory_store=temp_store,
            max_files=20,
            max_symbols=30,
        )
        assert len(result.relevant_files) <= get_context_max_files()
        assert len(result.relevant_symbols) <= get_context_max_symbols()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_context_budget_limits(temp_store):
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        make_kot_tree(root)
        temp_store.add_project("budget-p", "Budget", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("budget-p", str(root))

        result = assemble_agent_context(
            "budget-p",
            "Where is the KOT generated?",
            memory_store=temp_store,
            max_files=2,
            max_symbols=3,
            max_evidence=4,
            include_code_flow=False,
        )
        assert len(result.relevant_files) <= 2
        assert len(result.relevant_symbols) <= 3
        assert len(result.evidence) <= 4
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_selective_flow_on_indexed_project(temp_store):
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        make_kot_tree(root)
        temp_store.add_project("flow-p", "Flow", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("flow-p", str(root))

        impl = assemble_agent_context(
            "flow-p",
            "Add support for multiple kitchen printers",
            memory_store=temp_store,
            include_code_flow="auto",
        )
        assert impl.metrics.code_flow_included is False

        lookup = assemble_agent_context(
            "flow-p",
            "What does the order service do?",
            memory_store=temp_store,
            include_code_flow="auto",
        )
        assert lookup.metrics.code_flow_included is False

        flow = assemble_agent_context(
            "flow-p",
            "Where does a food order reach the kitchen?",
            memory_store=temp_store,
            include_code_flow="auto",
        )
        assert flow.metrics.code_flow_included is True
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _make_one_hop_tree(root: Path) -> None:
    """Primary method that delegates cross-module, plus noise distractors."""
    (root / "packages" / "agent").mkdir(parents=True)
    (root / "packages" / "context").mkdir(parents=True)
    (root / "packages" / "retrieval").mkdir(parents=True)

    (root / "packages" / "agent" / "autonomous_agent.py").write_text(
        "class OverhaustAgent:\n"
        "    def get_relevant_context(self, project_id, task, root_path=None):\n"
        "        \"\"\"Delegates to invoke_context_request.\"\"\"\n"
        "        from packages.context.agent_context import invoke_context_request\n"
        "\n"
        "        result = invoke_context_request(\n"
        "            project_id,\n"
        "            task,\n"
        "            root_path=root_path,\n"
        "            memory_store=None,\n"
        "        )\n"
        "        self._record_action('get_relevant_context', task, {}, {})\n"
        "        return result.to_dict()\n"
        "\n"
        "    def _record_action(self, action_type, description, parameters, result):\n"
        "        pass\n"
    )
    (root / "packages" / "context" / "agent_context.py").write_text(
        "def invoke_context_request(project_id, prompt, root_path=None, memory_store=None):\n"
        "    \"\"\"Validated entry that assembles agent context.\"\"\"\n"
        "    return assemble_agent_context(\n"
        "        project_id,\n"
        "        prompt,\n"
        "        memory_store=memory_store,\n"
        "    )\n"
        "\n"
        "def assemble_agent_context(project_id, prompt, memory_store=None):\n"
        "    return {'project_id': project_id, 'prompt': prompt}\n"
    )
    (root / "packages" / "retrieval" / "test_flow_seed_ranking.py").write_text(
        "def test_dart_flow_context_retrieval():\n"
        "    assert 'dart' in 'dart flow test'\n"
        "\n"
        "def test_get_relevant_context_api():\n"
        "    pass\n"
    )


def _setup_one_hop_project(temp_store, project_id: str = "onehop-p"):
    tmpdir = tempfile.mkdtemp()
    root = Path(tmpdir)
    _make_one_hop_tree(root)
    temp_store.add_project(project_id, "OneHop", "", str(root))
    from services.ingestion.index_store import ProjectIndexStore

    ProjectIndexStore(temp_store).sync_project(project_id, str(root))
    return tmpdir, project_id


def test_is_call_delegation_question_intent():
    assert is_call_delegation_question(
        "what does OverhaustAgent.get_relevant_context call?"
    )
    assert is_call_delegation_question(
        "Where is OverhaustAgent.get_relevant_context defined and what does it call?"
    )
    assert is_call_delegation_question(
        "what does get_relevant_context invoke?"
    )
    assert is_call_delegation_question("what calls get_relevant_context?")
    assert not is_call_delegation_question("Where is the KOT generated?")
    assert not is_call_delegation_question(
        "Add support for multiple kitchen printers"
    )


def test_one_hop_expands_invoke_context_request(temp_store):
    tmpdir, pid = _setup_one_hop_project(temp_store)
    try:
        result = assemble_agent_context(
            pid,
            "Where is OverhaustAgent.get_relevant_context defined and what does it call?",
            memory_store=temp_store,
            include_code_flow=False,
        )
        assert not result.insufficient_evidence
        paths = [f.get("path", "") for f in result.relevant_files]
        names = [s.get("name") for s in result.relevant_symbols]
        assert any(p.endswith("autonomous_agent.py") for p in paths)
        assert any(p.endswith("agent_context.py") for p in paths)
        assert "get_relevant_context" in names
        assert "invoke_context_request" in names

        callee_files = [
            f for f in result.relevant_files
            if (f.get("path") or "").endswith("agent_context.py")
        ]
        assert callee_files
        snippet = callee_files[0].get("snippet") or ""
        assert "assemble_agent_context" in snippet
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_one_hop_not_triggered_for_normal_kot_query(temp_store):
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        make_kot_tree(root)
        # Also plant agent_context so a false trigger would surface it.
        (root / "packages" / "context").mkdir(parents=True, exist_ok=True)
        (root / "packages" / "context" / "agent_context.py").write_text(
            "def invoke_context_request(project_id, prompt):\n"
            "    return assemble_agent_context(project_id, prompt)\n"
            "\n"
            "def assemble_agent_context(project_id, prompt):\n"
            "    return {}\n"
        )
        temp_store.add_project("kot-hop", "KotHop", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("kot-hop", str(root))
        result = assemble_agent_context(
            "kot-hop",
            "Where is the KOT generated?",
            memory_store=temp_store,
            include_code_flow=False,
        )
        names = [s.get("name") for s in result.relevant_symbols]
        paths = [f.get("path", "") for f in result.relevant_files]
        assert "invoke_context_request" not in names
        assert not any(p.endswith("agent_context.py") for p in paths)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_one_hop_respects_budgets(temp_store):
    tmpdir, pid = _setup_one_hop_project(temp_store, "budget-hop")
    try:
        result = assemble_agent_context(
            pid,
            "what does OverhaustAgent.get_relevant_context call?",
            memory_store=temp_store,
            include_code_flow=False,
            max_files=2,
            max_symbols=2,
            max_evidence=2,
        )
        assert len(result.relevant_files) <= 2
        assert len(result.relevant_symbols) <= 2
        assert len(result.evidence) <= 2
        # Primary + callee should win the tight budget.
        names = [s.get("name") for s in result.relevant_symbols]
        assert "get_relevant_context" in names
        assert "invoke_context_request" in names
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_one_hop_prefers_python_callee_over_dart_noise(temp_store):
    tmpdir, pid = _setup_one_hop_project(temp_store, "noise-hop")
    try:
        result = assemble_agent_context(
            pid,
            "what does OverhaustAgent.get_relevant_context call in the dart flow test?",
            memory_store=temp_store,
            include_code_flow=False,
            max_files=4,
            max_symbols=4,
        )
        assert result.relevant_symbols
        top_names = [s.get("name") for s in result.relevant_symbols[:3]]
        top_paths = [s.get("file", "") for s in result.relevant_symbols[:3]]
        assert "get_relevant_context" in top_names
        assert "invoke_context_request" in top_names
        assert any(p.endswith("autonomous_agent.py") for p in top_paths)
        assert any(p.endswith("agent_context.py") for p in top_paths)
        assert not any(p.endswith(".dart") for p in top_paths[:2])
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_one_hop_missing_callee_keeps_primary(temp_store):
    tmpdir = tempfile.mkdtemp()
    try:
        root = Path(tmpdir)
        (root / "packages" / "agent").mkdir(parents=True)
        (root / "packages" / "agent" / "autonomous_agent.py").write_text(
            "class OverhaustAgent:\n"
            "    def get_relevant_context(self, project_id, task):\n"
            "        from packages.context.agent_context import missing_callee_symbol\n"
            "        return missing_callee_symbol(project_id, task)\n"
        )
        temp_store.add_project("miss-hop", "Miss", "", str(root))
        from services.ingestion.index_store import ProjectIndexStore

        ProjectIndexStore(temp_store).sync_project("miss-hop", str(root))
        result = assemble_agent_context(
            "miss-hop",
            "what does OverhaustAgent.get_relevant_context call?",
            memory_store=temp_store,
            include_code_flow=False,
        )
        names = [s.get("name") for s in result.relevant_symbols]
        assert "get_relevant_context" in names
        # Unresolvable callee must not be packaged as a one-hop continuation.
        assert not any(
            e.get("reason") == "one-hop callee"
            and e.get("symbol") == "missing_callee_symbol"
            for e in result.evidence
        )
        assert not any(
            (f.get("path") or "").endswith("agent_context.py")
            for f in result.relevant_files
        )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_is_test_path_detects_test_prefix_modules():
    from packages.context.agent_context import (
        _is_benchmark_or_fixture_path,
        _is_secondary_context_path,
        _is_test_path,
    )

    assert _is_test_path("packages/context/test_agent_context.py")
    assert _is_test_path("packages/agent/test_autonomous_agent.py")
    assert _is_test_path("tests/evaluation/retrieval_benchmark.py")
    assert not _is_test_path("packages/context/agent_context.py")
    assert _is_benchmark_or_fixture_path(
        "benchmark-runs/phase15-20260902T110229Z/overhaust/lib/screens/tables/tables_screen.dart"
    )
    assert _is_secondary_context_path("packages/context/test_agent_context.py")
    assert not _is_secondary_context_path("packages/context/agent_context.py")


def test_prioritize_demotes_tests_and_benchmark_runs():
    from packages.context.agent_context import _prioritize_implementation_hits

    files = [
        {"path": "packages/context/test_agent_context.py", "relevance_score": 9.0},
        {
            "path": "benchmark-runs/phase15/naive/lib/services/hardware/quikot.dart",
            "relevance_score": 8.5,
        },
        {"path": "packages/context/agent_context.py", "relevance_score": 7.0},
        {"path": "packages/shared/config.py", "relevance_score": 6.5},
    ]
    symbols = [
        {"name": "test_context_budget_limits", "file": "packages/context/test_agent_context.py"},
        {"name": "_clamp_budget", "file": "packages/context/agent_context.py"},
        {"name": "get_context_max_files", "file": "packages/shared/config.py"},
    ]
    ordered_files, ordered_symbols = _prioritize_implementation_hits(
        files, symbols, "general", max_files=4, max_symbols=3,
    )
    assert ordered_files[0]["path"] == "packages/context/agent_context.py"
    assert ordered_files[1]["path"] == "packages/shared/config.py"
    assert ordered_symbols[0]["name"] == "_clamp_budget"
    assert {s["name"] for s in ordered_symbols[:2]} <= {
        "_clamp_budget", "get_context_max_files",
    }


def test_test_question_keeps_the_test_file_first():
    from packages.context.agent_context import _prioritize_implementation_hits

    files = [
        {"path": "tests/test_harbor_engine.py", "relevance_score": 6.5},
        {"path": "packages/harbor_core/harbor_engine.py", "relevance_score": 3.5},
    ]
    symbols = [
        {"name": "test_dispatch_cargo", "file": "tests/test_harbor_engine.py"},
        {"name": "HarborEngine", "file": "packages/harbor_core/harbor_engine.py"},
    ]
    ordered_files, ordered_symbols = _prioritize_implementation_hits(
        files,
        symbols,
        "general",
        max_files=2,
        max_symbols=2,
        prompt="Where is HarborEngine tested?",
    )
    assert ordered_files[0]["path"] == "tests/test_harbor_engine.py"
    assert ordered_symbols[0]["name"] == "test_dispatch_cargo"


def test_named_symbols_without_a_call_are_not_a_verified_flow():
    from packages.context.agent_context import _flow_lacks_requested_relationship

    flow = {
        "termination": "terminal",
        "steps": [
            {"symbol": "describe_berth_terms", "edge_type": "query_match", "file": "glossary.py"},
        ],
    }
    assert _flow_lacks_requested_relationship(
        "How does describe_berth_terms lead to open_lane?", flow,
    )
    flow["steps"].append(
        {"symbol": "open_lane", "edge_type": "direct_call", "file": "lane.py"},
    )
    assert not _flow_lacks_requested_relationship(
        "How does describe_berth_terms lead to open_lane?", flow,
    )


def test_unresolved_indirect_call_is_not_proof_of_absence():
    from packages.context.agent_context import _flow_lacks_requested_relationship

    unresolved = {
        "termination": "unresolved_continuation",
        "steps": [{"symbol": "begin_watch", "edge_type": "query_match", "file": "src/watch.py"}],
    }
    assert not _flow_lacks_requested_relationship(
        "How does begin_watch lead to record_notice?", unresolved,
    )
    connected = {
        "termination": "terminal",
        "steps": [
            {"symbol": "start_watch", "edge_type": "query_match", "file": "src/watch.py"},
            {"symbol": "check_berth", "edge_type": "direct_call", "file": "src/check.py"},
            {"symbol": "open_lane", "edge_type": "direct_call", "file": "src/lane.py"},
        ],
    }
    assert not _flow_lacks_requested_relationship(
        "How does start_watch lead to open_lane?", connected,
    )


def test_omitted_process_files_keep_confidence_low():
    from packages.context.agent_context import _note_for_omitted_process_files, _confidence_label

    note = _note_for_omitted_process_files("", ["src/lane.py"], False)
    assert "omitted" in note.lower()
    assert _confidence_label(False, note) == "low"
    assert _note_for_omitted_process_files("", [], False) == ""
    assert _note_for_omitted_process_files("already", ["src/lane.py"], True) == "already"


def test_unresolved_flow_note_stays_low_confidence():
    from packages.context.agent_context import _FLOW_LIMIT_NOTES, _confidence_label

    note = _FLOW_LIMIT_NOTES["unresolved_continuation"]
    assert _confidence_label(False, note) == "low"
    assert "could not be resolved" in note


def test_change_oriented_prompt_classified_as_development():
    from packages.context.agent_context import _analyze_task

    analysis = _analyze_task(
        "If I wanted to change how the context budget is enforced, "
        "which files and functions would I need to modify?"
    )
    assert analysis["task_type"] == "development"
