"""Execution-flow resolution on fictional repositories.

These trees are not part of the frozen benchmark. Each one records a defect
the tracer demonstrated: a dropped Python call, an unbound same-name method,
and a destination symbol chosen ahead of the named process start.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.context.agent_context import assemble_agent_context
from packages.memory.memory_store import MemoryStore
from packages.retrieval.code_flow import trace_code_flow
from services.ingestion.index_store import ProjectIndexStore


def _trace(root: Path, project_id: str, query: str):
    db = tempfile.mktemp(suffix=".db")
    store = MemoryStore(db)
    store.add_project(project_id, project_id, "", str(root))
    index, _ = ProjectIndexStore(store).sync_project(project_id, str(root))
    result = trace_code_flow(
        project_id, query, index, store, root_path=str(root)
    )
    return store, result, db


def _pairs(result):
    return [(step.file, step.symbol, step.edge_type) for step in result.steps]


def test_python_call_follows_the_import_not_the_same_name_file(tmp_path):
    root = tmp_path / "lane-watch"
    (root / "watch").mkdir(parents=True)
    (root / "harbor").mkdir()
    (root / "watch" / "start.py").write_text(
        "from harbor.lane import open_lane\n\n"
        "def start_watch(ticket):\n"
        "    return open_lane(ticket)\n"
    )
    (root / "harbor" / "__init__.py").write_text("")
    (root / "harbor" / "lane.py").write_text(
        "def open_lane(ticket):\n"
        "    return {'lane': ticket}\n"
    )
    (root / "harbor" / "decoy.py").write_text(
        "def open_lane(ticket):\n"
        "    return {'decoy': ticket}\n"
    )
    _store, result, db = _trace(root, "lane-watch", "What happens after start_watch?")
    try:
        assert _pairs(result) == [
            ("watch/start.py", "start_watch", "query_match"),
            ("harbor/lane.py", "open_lane", "direct_call"),
        ]
        assert all(step.file != "harbor/decoy.py" for step in result.steps)
    finally:
        os.unlink(db)


def test_typescript_process_keeps_call_order(tmp_path):
    root = tmp_path / "berth-process"
    (root / "src").mkdir(parents=True)
    (root / "src" / "handler.ts").write_text(
        'import { validateRequest } from "./validate";\n'
        "export function acceptBerth(request: string): string {\n"
        "  return validateRequest(request);\n"
        "}\n"
    )
    (root / "src" / "validate.ts").write_text(
        'import { planBerth } from "./planner";\n'
        "export function validateRequest(request: string): string {\n"
        "  return planBerth(request);\n"
        "}\n"
    )
    (root / "src" / "planner.ts").write_text(
        'import { storeAssignment } from "./store";\n'
        "export function planBerth(request: string): string {\n"
        "  return storeAssignment(request);\n"
        "}\n"
    )
    (root / "src" / "store.ts").write_text(
        "export function storeAssignment(request: string): string {\n"
        "  return request;\n"
        "}\n"
    )
    store, result, db = _trace(root, "berth-process", "How is acceptBerth processed?")
    try:
        assert [(step.file, step.symbol) for step in result.steps] == [
            ("src/handler.ts", "acceptBerth"),
            ("src/validate.ts", "validateRequest"),
            ("src/planner.ts", "planBerth"),
            ("src/store.ts", "storeAssignment"),
        ]
        assert [step.edge_type for step in result.steps[1:]] == [
            "direct_call", "direct_call", "direct_call",
        ]
        context = assemble_agent_context(
            "berth-process",
            "How is acceptBerth processed?",
            memory_store=store,
        )
        delivered = [item["path"] for item in context.relevant_files]
        for path in (
            "src/handler.ts",
            "src/validate.ts",
            "src/planner.ts",
            "src/store.ts",
        ):
            assert path in delivered
    finally:
        os.unlink(db)


def _dock_tree(root: Path):
    lib = root / "lib"
    lib.mkdir(parents=True)
    (lib / "north_dock.dart").write_text(
        "class NorthDock {\n"
        "  String assign(String ticket) {\n"
        "    return ticket;\n"
        "  }\n"
        "}\n"
    )
    (lib / "south_dock.dart").write_text(
        "class SouthDock {\n"
        "  String assign(String ticket) {\n"
        "    return ticket;\n"
        "  }\n"
        "}\n"
    )
    (lib / "dispatch.dart").write_text(
        "import 'north_dock.dart';\n\n"
        "String dispatchTicket(String ticket) {\n"
        "  final dock = NorthDock();\n"
        "  return dock.assign(ticket);\n"
        "}\n"
    )
    (lib / "relay.dart").write_text(
        "import 'north_dock.dart';\n"
        "import 'south_dock.dart';\n\n"
        "String relayTicket(Object dock, String ticket) {\n"
        "  return dock.assign(ticket);\n"
        "}\n"
    )


def test_receiver_binding_selects_one_same_name_method(tmp_path):
    root = tmp_path / "dock-dispatch"
    _dock_tree(root)
    _store, result, db = _trace(
        root, "dock-dispatch", "Which functions are called during dispatchTicket?"
    )
    try:
        assert _pairs(result) == [
            ("lib/dispatch.dart", "dispatchTicket", "query_match"),
            ("lib/north_dock.dart", "assign", "direct_call"),
        ]
    finally:
        os.unlink(db)


def test_unbound_receiver_does_not_invent_a_verified_edge(tmp_path):
    root = tmp_path / "dock-relay"
    _dock_tree(root)
    _store, result, db = _trace(
        root, "dock-relay", "Which functions are called during relayTicket?"
    )
    try:
        assert result.steps[0].symbol == "relayTicket"
        assert all(step.edge_type != "direct_call" for step in result.steps)
        assert all(step.file != "lib/north_dock.dart" for step in result.steps)
        assert all(step.file != "lib/south_dock.dart" for step in result.steps)
    finally:
        os.unlink(db)


def test_imported_module_does_not_call_an_unrelated_same_name(tmp_path):
    root = tmp_path / "kit-watch"
    (root / "watch").mkdir(parents=True)
    (root / "harbor").mkdir()
    (root / "watch" / "start.py").write_text(
        "from harbor.kit import open_lane\n\n"
        "def start_watch(ticket):\n"
        "    return open_lane(ticket)\n"
    )
    (root / "harbor" / "__init__.py").write_text("")
    (root / "harbor" / "kit.py").write_text(
        "def open_lane(ticket):\n"
        "    return ticket\n\n"
        "def close_lane(ticket):\n"
        "    return ticket\n"
    )
    (root / "harbor" / "other.py").write_text(
        "def open_lane(ticket):\n"
        "    return {'other': ticket}\n"
    )
    _store, result, db = _trace(root, "kit-watch", "What happens after start_watch?")
    try:
        assert _pairs(result) == [
            ("watch/start.py", "start_watch", "query_match"),
            ("harbor/kit.py", "open_lane", "direct_call"),
        ]
    finally:
        os.unlink(db)


def test_contradictory_receiver_blocks_a_unique_method(tmp_path):
    root = tmp_path / "misdirect"
    lib = root / "lib"
    lib.mkdir(parents=True)
    (lib / "north_dock.dart").write_text(
        "class NorthDock {\n"
        "  String assign(String ticket) {\n"
        "    return ticket;\n"
        "  }\n"
        "}\n"
    )
    (lib / "south_dock.dart").write_text(
        "class SouthDock {\n"
        "  String label(String ticket) {\n"
        "    return ticket;\n"
        "  }\n"
        "}\n"
    )
    (lib / "misdirect.dart").write_text(
        "import 'north_dock.dart';\n"
        "import 'south_dock.dart';\n\n"
        "String misdirect(String ticket) {\n"
        "  final dock = SouthDock();\n"
        "  return dock.assign(ticket);\n"
        "}\n"
    )
    _store, result, db = _trace(
        root, "misdirect", "Which functions are called during misdirect?"
    )
    try:
        assert result.steps[0].symbol == "misdirect"
        assert all(step.edge_type != "direct_call" for step in result.steps)
        assert all(step.symbol != "assign" for step in result.steps)
    finally:
        os.unlink(db)


def test_duplicate_process_file_uses_one_context_slot():
    from packages.context.agent_context import _merge_verified_flow_files

    files = [{"path": "src/handler.ts", "relevance_score": 1.0}]
    flow = {
        "steps": [
            {"file": "src/handler.ts", "symbol": "acceptBerth", "edge_type": "query_match"},
            {"file": "src/validate.ts", "symbol": "validateRequest", "edge_type": "direct_call"},
            {"file": "src/validate.ts", "symbol": "validateRequest", "edge_type": "direct_call"},
            {"file": "src/store.ts", "symbol": "storeAssignment", "edge_type": "direct_call"},
        ]
    }
    merged, _symbols = _merge_verified_flow_files(files, [], flow, max_files=3, max_symbols=8)
    assert [item["path"] for item in merged] == [
        "src/handler.ts",
        "src/validate.ts",
        "src/store.ts",
    ]


def test_shared_vocabulary_does_not_create_a_call(tmp_path):
    root = tmp_path / "vocabulary"
    root.mkdir()
    (root / "glossary.py").write_text(
        "def describe_berth_terms():\n"
        "    return 'lane assignment vocabulary for open lanes'\n"
    )
    (root / "lane_words.py").write_text(
        "def open_lane(ticket):\n"
        "    return ticket\n"
    )
    _store, result, db = _trace(
        root, "vocabulary", "How does describe_berth_terms lead to open_lane?"
    )
    try:
        assert result.steps[0].file == "glossary.py"
        assert result.steps[0].symbol == "describe_berth_terms"
        assert all(step.edge_type != "direct_call" for step in result.steps)
        assert all(step.file != "lane_words.py" for step in result.steps)
    finally:
        os.unlink(db)
