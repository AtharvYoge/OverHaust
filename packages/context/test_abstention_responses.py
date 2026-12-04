"""Context and search responses omit files when evidence is insufficient."""
import json
import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.knowledge.test_abstention import FakeScored


def _hits():
    return [
        FakeScored(
            score=4.2,
            trust_score=0.8,
            reasons=["keyword 'include'"],
            memory={"metadata": {"file_path": "src/theme.ts", "symbol_name": "Theme"}},
        ),
        FakeScored(
            score=4.0,
            trust_score=0.8,
            reasons=["keyword 'operator'"],
            memory={"metadata": {"file_path": "docs/deploy.md", "symbol_name": "notes"}},
        ),
    ]


_QUERY = "Does Nextra include a Kubernetes operator?"


def test_assemble_context_returns_no_files_when_abstaining(tmp_path):
    from packages.context.context_engine import ContextAssembler
    from packages.memory.memory_store import MemoryStore

    store = MemoryStore(str(tmp_path / "memory.db"))
    store.add_project("p", "P", "", str(tmp_path))
    assembler = ContextAssembler(memory_store=store)
    assembler._search_scored = lambda *args, **kwargs: _hits()

    def _files(*args, **kwargs):
        raise AssertionError("file list was built while abstaining")

    assembler._get_relevant_files = _files
    package = assembler.assemble_context("p", _QUERY)
    assert package.insufficient_evidence is True
    assert package.relevant_files == []
    assert package.relevant_knowledge == []
    assert package.evidence_note


def test_mcp_build_context_returns_no_files_when_abstaining(tmp_path):
    from packages.memory.memory_store import MemoryStore
    from services.mcp_server.server import OverhaustMCPServer

    store = MemoryStore(str(tmp_path / "memory.db"))
    store.add_project("p", "P", "", str(tmp_path))
    server = OverhaustMCPServer(memory_store=store)
    assembler = server.agent.context_assembler
    assembler._search_scored = lambda *args, **kwargs: _hits()

    def _files(*args, **kwargs):
        raise AssertionError("file list was built while abstaining")

    assembler._get_relevant_files = _files
    raw = server._tool_build_context({"project_id": "p", "task": _QUERY}).content[0].text
    body = json.loads(raw)
    assert body["insufficient_evidence"] is True
    assert body["relevant_files"] == []
    assert body["knowledge"] == []
    assert body["evidence_note"]


def test_search_report_distinguishes_refusal_from_empty_index(monkeypatch):
    from packages.context import retrieval

    monkeypatch.setattr(retrieval, "apply_trust", lambda scored, query: scored)
    monkeypatch.setattr(retrieval, "_search_with_index", lambda *args, **kwargs: _hits())
    refused = retrieval.search_project_knowledge_report("p", _QUERY)
    assert refused["results"] == []
    assert refused["insufficient_evidence"] is True
    assert refused["abstained"] is True

    monkeypatch.setattr(retrieval, "_search_with_index", lambda *args, **kwargs: [])
    empty = retrieval.search_project_knowledge_report("p", _QUERY)
    assert empty["results"] == []
    assert empty["insufficient_evidence"] is True
    assert empty["abstained"] is False


def test_api_context_and_search_abstain(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from packages.agent.autonomous_agent import OverhaustAgent
    from packages.context import retrieval
    from packages.memory.memory_store import MemoryStore
    from services.api.main import app, get_agent, get_memory_store_dep

    store = MemoryStore(str(tmp_path / "memory.db"))
    store.add_project("p", "P", "", str(tmp_path))
    agent = OverhaustAgent("abstain-test", memory_store=store)
    assembler = agent.context_assembler
    assembler._search_scored = lambda *args, **kwargs: _hits()

    def _files(*args, **kwargs):
        raise AssertionError("file list was built while abstaining")

    assembler._get_relevant_files = _files
    monkeypatch.setattr(retrieval, "apply_trust", lambda scored, query: scored)
    monkeypatch.setattr(retrieval, "_search_with_index", lambda *args, **kwargs: _hits())
    app.dependency_overrides[get_memory_store_dep] = lambda: store
    app.dependency_overrides[get_agent] = lambda: agent
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {os.environ['OVERHAUST_API_TOKEN']}"}
            context = client.post(
                "/api/v1/get-context",
                json={"project_id": "p", "task": _QUERY},
                headers=headers,
            )
            search = client.post(
                "/api/v1/search-knowledge",
                json={"project_id": "p", "query": _QUERY},
                headers=headers,
            )
    finally:
        app.dependency_overrides.clear()

    assert context.status_code == 200
    context_body = context.json()
    assert context_body["insufficient_evidence"] is True
    assert context_body["relevant_files"] == []
    assert context_body["relevant_knowledge"] == []

    assert search.status_code == 200
    search_body = search.json()
    assert search_body["results"] == []
    assert search_body["insufficient_evidence"] is True
    assert search_body["abstained"] is True
