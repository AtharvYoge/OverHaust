"""Termination and context-budget behavior on fictional flow graphs."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.context.agent_context import _merge_verified_flow_files, assemble_agent_context
from packages.memory.memory_store import MemoryStore
from packages.retrieval.code_flow import trace_code_flow
from services.ingestion.index_store import ProjectIndexStore


def _trace(root: Path, project_id: str, query: str, **kwargs):
    db = tempfile.mktemp(suffix=".db")
    store = MemoryStore(db)
    store.add_project(project_id, project_id, "", str(root))
    index, _ = ProjectIndexStore(store).sync_project(project_id, str(root))
    result = trace_code_flow(
        project_id, query, index, store, root_path=str(root), **kwargs
    )
    return store, result, db


def _chain(root: Path, names, cycle=False):
    src = root / "src"
    src.mkdir(parents=True)
    for index, name in enumerate(names):
        if index + 1 < len(names):
            nxt = names[index + 1]
        elif cycle:
            nxt = names[0]
        else:
            nxt = ""
        body = f"  return {nxt}(id);\n" if nxt else "  return id;\n"
        imported = f'import {{ {nxt} }} from "./{nxt}";\n' if nxt else ""
        (src / f"{name}.ts").write_text(
            imported + f"export function {name}(id: string): string {{\n{body}}}\n"
        )


def test_terminal_chain_is_complete(tmp_path):
    root = tmp_path / "terminal"
    _chain(root, ["beginWatch", "checkBerth", "recordWatch"])
    _store, result, db = _trace(root, "terminal", "What happens after beginWatch?")
    try:
        assert [step.symbol for step in result.steps] == [
            "beginWatch", "checkBerth", "recordWatch",
        ]
        assert result.termination == "terminal"
        assert result.trace_complete is True
        assert result.truncated is False
        assert "import" not in result.evidence_note
    finally:
        os.unlink(db)


def test_cycle_stops_without_repeating(tmp_path):
    root = tmp_path / "cycle"
    _chain(root, ["alpha", "bravo", "charlie"], cycle=True)
    _store, result, db = _trace(root, "cycle", "What happens after alpha?")
    try:
        assert [step.symbol for step in result.steps] == ["alpha", "bravo", "charlie"]
        assert result.termination == "cycle_detected"
        assert result.trace_complete is False
        assert "cycle" in result.evidence_note
    finally:
        os.unlink(db)


def test_external_call_is_unresolved(tmp_path):
    root = tmp_path / "external"
    (root / "src").mkdir(parents=True)
    (root / "src" / "beginWatch.ts").write_text(
        "export function beginWatch(id: string): string {\n"
        "  return outsideHarbor(id);\n"
        "}\n"
    )
    _store, result, db = _trace(root, "external", "What happens after beginWatch?")
    try:
        assert [step.symbol for step in result.steps] == ["beginWatch"]
        assert result.termination == "unresolved_continuation"
        assert result.trace_complete is False
        assert all(step.edge_type != "direct_call" for step in result.steps)
        assert "import" not in result.evidence_note
        assert "could not be resolved" in result.evidence_note
    finally:
        os.unlink(db)


def test_step_limit_is_partial(tmp_path):
    root = tmp_path / "steps"
    _chain(root, [f"stage{i}" for i in range(8)])
    _store, result, db = _trace(root, "steps", "What happens after stage0?")
    try:
        assert len(result.steps) == 6
        assert result.steps[-1].symbol == "stage5"
        assert result.termination == "step_limit"
        assert result.truncated is True
        assert result.truncation_reason == "step_limit"
        assert result.trace_complete is False
        assert "step limit" in result.evidence_note
    finally:
        os.unlink(db)


def test_expansion_budget_names_the_stop(tmp_path):
    root = tmp_path / "fan"
    src = root / "src"
    src.mkdir(parents=True)
    calls = []
    for index in range(6):
        name = f"branch{index}"
        (src / f"{name}.ts").write_text(
            f"export function {name}(id: string): string {{ return id; }}\n"
        )
        calls.append(name)
    (src / "fanout.ts").write_text(
        "".join(f'import {{ {name} }} from "./{name}";\n' for name in calls)
        + "export function fanout(id: string): string {\n"
        + "".join(f"  {name}(id);\n" for name in calls)
        + "  return id;\n}\n"
    )
    _store, result, db = _trace(
        root, "fan", "What happens after fanout?", max_expansions=4
    )
    try:
        assert result.termination == "expansion_limit"
        assert result.truncation_reason == "max_expansions"
        assert result.trace_complete is False
        assert "import relationship" not in result.evidence_note
        assert "truncated" in result.evidence_note
    finally:
        os.unlink(db)


def test_injected_clock_stops_on_the_time_budget(tmp_path):
    root = tmp_path / "clock"
    _chain(root, ["beginWatch", "checkBerth", "recordWatch"])
    ticks = {"n": 0}

    def clock():
        ticks["n"] += 1
        return 0.0 if ticks["n"] < 4 else 50.0

    _store, result, db = _trace(
        root, "clock", "What happens after beginWatch?", max_seconds=1, clock=clock
    )
    try:
        assert result.termination == "time_budget"
        assert result.truncation_reason == "max_wall_time"
        assert result.trace_complete is False
        assert "truncated" in result.evidence_note
    finally:
        os.unlink(db)


def test_context_budget_keeps_the_start_and_reports_omission(tmp_path):
    root = tmp_path / "budget"
    _chain(root, ["acceptBerth", "validateRequest", "planBerth", "storeAssignment"])
    (root / "src" / "notes.ts").write_text(
        "export function berthVocabulary(): string { return 'notes'; }\n"
    )
    store, _result, db = _trace(root, "budget", "How is acceptBerth processed?")
    try:
        wide = assemble_agent_context(
            "budget", "How is acceptBerth processed?", memory_store=store, max_files=5
        )
        wide_paths = [item["path"] for item in wide.relevant_files]
        for path in (
            "src/acceptBerth.ts",
            "src/validateRequest.ts",
            "src/planBerth.ts",
            "src/storeAssignment.ts",
        ):
            assert path in wide_paths
        assert wide.code_flow["context_delivery_complete"] is True
        assert wide.code_flow["trace_complete"] is True

        narrow = assemble_agent_context(
            "budget", "How is acceptBerth processed?", memory_store=store, max_files=2
        )
        narrow_paths = [item["path"] for item in narrow.relevant_files]
        assert narrow_paths[0] == "src/acceptBerth.ts"
        assert len(narrow_paths) == 2
        assert narrow.code_flow["trace_complete"] is True
        assert narrow.code_flow["context_delivery_complete"] is False
        assert "src/storeAssignment.ts" in narrow.code_flow["context_omitted"]
    finally:
        os.unlink(db)


def test_neighbor_cache_does_not_reuse_another_functions_receiver(tmp_path):
    root = tmp_path / "cache"
    lib = root / "lib"
    lib.mkdir(parents=True)
    (lib / "north_dock.dart").write_text(
        "class NorthDock {\n  String assign(String ticket) { return ticket; }\n}\n"
    )
    (lib / "south_dock.dart").write_text(
        "class SouthDock {\n  String assign(String ticket) { return ticket; }\n}\n"
    )
    (lib / "dispatch.dart").write_text(
        "import 'north_dock.dart';\n"
        "import 'south_dock.dart';\n\n"
        "String useNorth(String ticket) {\n"
        "  final dock = NorthDock();\n"
        "  return dock.assign(ticket);\n"
        "}\n\n"
        "String useSouth(String ticket) {\n"
        "  final dock = SouthDock();\n"
        "  return dock.assign(ticket);\n"
        "}\n"
    )
    db = tempfile.mktemp(suffix=".db")
    store = MemoryStore(db)
    store.add_project("cache", "cache", "", str(root))
    index, _ = ProjectIndexStore(store).sync_project("cache", str(root))
    try:
        from packages.retrieval.code_flow import (
            FlowStep,
            build_index_lookups,
            discover_neighbors,
        )
        from packages.retrieval.flow_graph import classify_flow_traversal_intent

        lookups = build_index_lookups(index)
        intent = classify_flow_traversal_intent("What happens after useNorth?")

        def targets(symbol: str):
            step = FlowStep(
                "lib/dispatch.dart", symbol, "function", 1,
                "query match", 0.8, 0.8, "query_match",
            )
            return {
                (item.file, item.symbol)
                for item in discover_neighbors(
                    step, "What happens after useNorth?", "cache",
                    index, lookups, str(root), intent,
                )
                if item.edge_type == "direct_call"
            }

        assert targets("useNorth") == {("lib/north_dock.dart", "assign")}
        assert targets("useSouth") == {("lib/south_dock.dart", "assign")}
        assert targets("useNorth") == {("lib/north_dock.dart", "assign")}
        assert lookups["duplicate_scans"] == 1
    finally:
        os.unlink(db)


def test_verified_files_replace_distractors_inside_the_budget():
    files = [
        {"path": "src/notes.ts", "relevance_score": 9},
        {"path": "src/extra.ts", "relevance_score": 8},
    ]
    flow = {"steps": [
        {"file": "src/acceptBerth.ts", "symbol": "acceptBerth", "edge_type": "query_match"},
        {"file": "src/validateRequest.ts", "symbol": "validateRequest", "edge_type": "direct_call"},
        {"file": "src/planBerth.ts", "symbol": "planBerth", "edge_type": "direct_call"},
    ]}
    merged, _symbols = _merge_verified_flow_files(files, [], flow, 2, 8)
    assert [item["path"] for item in merged] == [
        "src/acceptBerth.ts",
        "src/validateRequest.ts",
    ]
