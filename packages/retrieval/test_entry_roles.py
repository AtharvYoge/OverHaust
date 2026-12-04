"""Synthetic entry-role fixtures. Not the frozen held-out evaluation set."""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.knowledge.abstention import assess_evidence
from packages.memory.memory_store import MemoryStore
from packages.retrieval.entry_roles import (
    ROLE_AMBIGUOUS,
    ROLE_EFFECT,
    ROLE_ROOT,
    ROLE_SECONDARY,
    _select_toml_parser,
    _toml_parser,
)
from packages.retrieval.index_ranking import is_entry_point_query
from packages.retrieval.index_retrieval import score_index_record, search_index_keyword
from services.ingestion.index_store import ProjectIndexStore
from services.ingestion.project_indexer import INDEX_EXTRACTOR_VERSION, ProjectIndexer

Q_ENTRY = "Where is the application's entry point?"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _index(files: dict):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    for rel, text in files.items():
        _write(root, rel, text)
    db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db.close()
    store = MemoryStore(db.name)
    store.add_project("synth", "Synth", "", str(root))
    index, _report = ProjectIndexStore(store).sync_project("synth", str(root))
    return index, db.name, tmp


def _roles(index):
    return {record.path: (record.entry_role, record.entry_name) for record in index.files}


def _rank(hits, path):
    for index, hit in enumerate(hits):
        meta = hit.memory.get("metadata") or {}
        if meta.get("file_path") == path:
            return index
    return None


def _confidence(hits, query):
    from packages.context.agent_context import _confidence_label

    trusted = []
    for hit in hits:
        hit.trust_score = 0.9
        trusted.append(hit)
    assessment = assess_evidence(trusted, query)
    return (
        _confidence_label(assessment["insufficient_evidence"], assessment["evidence_note"]),
        assessment["insufficient_evidence"],
        assessment["evidence_note"],
    )


def test_entry_question_phrases():
    from packages.retrieval.index_ranking import is_entry_effect_query

    assert is_entry_point_query("Where is the entry point?")
    assert is_entry_point_query("Where does the application start?")
    assert is_entry_point_query("Where does this application start?")
    assert is_entry_point_query("Which file launches the service?")
    assert is_entry_point_query("What is the main entry?")
    assert is_entry_effect_query("Where is the application initialized?")
    assert is_entry_effect_query("What code runs after the CLI starts?")
    assert is_entry_effect_query("Which method performs the initial setup?")
    assert not is_entry_point_query("Where is the application initialized?")
    assert not is_entry_point_query("Where is JSONFormatter defined?")
    assert not is_entry_point_query("What does this repository do?")


def test_python_single_script_and_dunder_main():
    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'desk'\n\n"
            "[project.scripts]\n"
            "desk = 'app.cli:main'\n"
        ),
        "app/cli.py": "def main():\n    return 0\n",
        "app/__init__.py": "",
        "__main__.py": "from app.cli import main\n\nif __name__ == '__main__':\n    main()\n",
        "pkg/nested/main.py": "def main():\n    return 'nested'\n",
        "tests/test_cli.py": "def main():\n    return 'test'\n",
    })
    try:
        roles = _roles(index)
        assert roles["__main__.py"] == (ROLE_AMBIGUOUS, "main")
        assert roles["app/cli.py"] == (ROLE_AMBIGUOUS, "desk")
        assert roles["pkg/nested/main.py"] == ("", "")
        assert roles["tests/test_cli.py"] == ("", "")
        loaded = ProjectIndexStore(MemoryStore(db)).load_index("synth")
        assert _roles(loaded)["__main__.py"] == (ROLE_AMBIGUOUS, "main")
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        assert _rank(hits, "__main__.py") is not None
        assert _rank(hits, "app/cli.py") is not None
        assert _rank(hits, "pkg/nested/main.py") is None or (
            _rank(hits, "__main__.py") < _rank(hits, "pkg/nested/main.py")
        )
        label, insufficient, note = _confidence(hits, Q_ENTRY)
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_python_multiple_scripts_are_ambiguous_until_named():
    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'tools'\n\n"
            "[project.scripts]\n"
            "billing = 'tools.billing:main'\n"
            "kitchen = 'tools.kitchen:main'\n"
        ),
        "tools/billing.py": "def main():\n    return 'bill'\n",
        "tools/kitchen.py": "def main():\n    return 'cook'\n",
        "tools/__init__.py": "",
    })
    try:
        roles = _roles(index)
        assert roles["tools/billing.py"] == (ROLE_AMBIGUOUS, "billing")
        assert roles["tools/kitchen.py"] == (ROLE_AMBIGUOUS, "kitchen")
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        label, insufficient, note = _confidence(hits, Q_ENTRY)
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
        named = search_index_keyword(
            "synth", "Where is the billing entry point?", index, limit=8,
        )
        assert _rank(named, "tools/billing.py") < _rank(named, "tools/kitchen.py")
        label, insufficient, _note = _confidence(named, "Where is the billing entry point?")
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_python_root_guard_without_manifest_ignores_nested_and_tests():
    index, db, tmp = _index({
        "run.py": "def launch():\n    return 1\n\nif __name__ == '__main__':\n    launch()\n",
        "pkg/main.py": "def main():\n    return 0\n\nif __name__ == '__main__':\n    main()\n",
        "tests/test_run.py": "def main():\n    return 0\n\nif __name__ == '__main__':\n    main()\n",
        "notes/entry.py": "ENTRY = 'notes'\n",
    })
    try:
        roles = _roles(index)
        assert roles["run.py"] == (ROLE_ROOT, "")
        assert roles["pkg/main.py"] == ("", "")
        assert roles["tests/test_run.py"] == ("", "")
        assert roles["notes/entry.py"] == ("", "")
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        assert _rank(hits, "run.py") == 0
        assert _rank(hits, "notes/entry.py") is None or _rank(hits, "run.py") < _rank(hits, "notes/entry.py")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_dart_primary_flavor_and_decoys():
    index, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": (
            "import 'app.dart';\n\n"
            "void main() {\n"
            "  runApp(const WaiterApp());\n"
            "}\n"
        ),
        "lib/app.dart": "class WaiterApp {}\n",
        "lib/main_billing.dart": (
            "import 'billing_app.dart';\n\n"
            "void main() {\n"
            "  runApp(const BillingApp());\n"
            "}\n"
        ),
        "lib/billing_app.dart": "class BillingApp {}\n",
        "lib/entry.dart": "class HistoryEntry {}\n",
        "lib/bootstrap.dart": "void main() {\n  prepare();\n}\nvoid prepare() {}\n",
    })
    try:
        roles = _roles(index)
        assert roles["lib/main.dart"] == (ROLE_ROOT, "")
        assert roles["lib/app.dart"] == (ROLE_EFFECT, "WaiterApp")
        assert roles["lib/main_billing.dart"] == (ROLE_SECONDARY, "billing")
        assert roles["lib/billing_app.dart"] == (ROLE_EFFECT, "BillingApp")
        assert roles["lib/entry.dart"] == ("", "")
        assert roles["lib/bootstrap.dart"] == ("", "")
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        assert _rank(hits, "lib/main.dart") is not None
        assert _rank(hits, "lib/entry.dart") is None or (
            _rank(hits, "lib/main.dart") < _rank(hits, "lib/entry.dart")
        )
        label, insufficient, _note = _confidence(hits, Q_ENTRY)
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_dart_without_run_app_stays_low_confidence():
    index, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": (
            "void main() {\n"
            "  prepareApplication();\n"
            "}\n"
            "void prepareApplication() {}\n"
        ),
        "lib/entry.dart": "class HistoryEntry {}\n",
    })
    try:
        assert _roles(index)["lib/main.dart"] == ("", "")
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        assert hits
        label, insufficient, note = _confidence(hits, Q_ENTRY)
        assert label == "low"
        assert insufficient is False
        assert "entry point" in note
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_go_executable_is_not_the_filename():
    index, db, tmp = _index({
        "go.mod": "module example.com/logger\n\ngo 1.22\n",
        "exported.go": "package main\n\nfunc main() {\n    start()\n}\n",
        "boot.go": "package main\n\nfunc start() {}\n",
        "entry.go": "package logger\n\nfunc Entry() {}\n",
    })
    try:
        roles = _roles(index)
        assert roles["exported.go"] == (ROLE_ROOT, "exported")
        assert roles["boot.go"] == (ROLE_EFFECT, "")
        assert roles["entry.go"] == ("", "")
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        assert _rank(hits, "exported.go") is not None
        assert _rank(hits, "entry.go") is None or (
            _rank(hits, "exported.go") < _rank(hits, "entry.go")
        )
        label, insufficient, _note = _confidence(hits, Q_ENTRY)
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_go_multiple_commands_and_library():
    commands, db, tmp = _index({
        "go.mod": "module example.com/tools\n\ngo 1.22\n",
        "cmd/billing/main.go": "package main\n\nfunc main() {}\n",
        "cmd/kitchen/main.go": "package main\n\nfunc main() {}\n",
        "entry.go": "package tools\n\nfunc Entry() {}\n",
    })
    try:
        roles = _roles(commands)
        assert roles["cmd/billing/main.go"] == (ROLE_AMBIGUOUS, "billing")
        assert roles["cmd/kitchen/main.go"] == (ROLE_AMBIGUOUS, "kitchen")
        hits = search_index_keyword("synth", Q_ENTRY, commands, limit=8)
        label, insufficient, _note = _confidence(hits, Q_ENTRY)
        assert label == "low"
        assert insufficient is False
        named = search_index_keyword(
            "synth", "Where is the billing entry point?", commands, limit=8,
        )
        assert _rank(named, "cmd/billing/main.go") < _rank(named, "cmd/kitchen/main.go")
        label, insufficient, _note = _confidence(named, "Where is the billing entry point?")
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()

    library, db, tmp = _index({
        "go.mod": "module example.com/logger\n\ngo 1.22\n",
        "entry.go": "package logger\n\nfunc Entry() {}\n",
        "logger.go": "package logger\n\nfunc New() {}\n",
    })
    try:
        assert all(role == ("", "") for role in _roles(library).values())
        hits = search_index_keyword("synth", Q_ENTRY, library, limit=8)
        if hits:
            label, insufficient, _note = _confidence(hits, Q_ENTRY)
            assert label == "low"
            assert insufficient is False
            assert _rank(hits, "entry.go") != 0 or label == "low"
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_malformed_and_nested_manifests_do_not_invent_roots():
    index, db, tmp = _index({
        "pyproject.toml": "this is not a table [\n",
        "pubspec.yaml": "::::\n",
        "go.mod": "not a module file\n",
        "run.py": "if __name__ == '__main__':\n    launch()\n",
        "lib/main.dart": "void main() {\n  runApp(const App());\n}\n",
        "lib/app.dart": "class App {}\n",
        "main.go": "package main\n\nfunc main() {}\n",
        "apps/nested/pyproject.toml": (
            "[project]\nname = 'nested'\n\n[project.scripts]\n"
            "nested = 'apps.nested.cli:main'\n"
        ),
        "apps/nested/cli.py": "def main():\n    return 0\n",
        "apps/nested/main.py": "def main():\n    return 1\n",
    })
    try:
        roles = _roles(index)
        assert roles["run.py"][0] == ROLE_ROOT
        assert roles["lib/main.dart"] == ("", "")
        assert roles["main.go"] == ("", "")
        assert roles["apps/nested/cli.py"] == ("", "")
        assert roles["apps/nested/main.py"] == ("", "")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_rust_and_typescript_basename_fallback_still_wins():
    index, db, tmp = _index({
        "src/main.rs": "fn main() {}\nfn run() {}\n",
        "src/main.tsx": "export function mount() { return true; }\n",
        "src-tauri/src/lib.rs": "pub fn create_main_window() {}\n",
        "entry.go": "package demo\n\nfunc Entry() {}\n",
        "go.mod": "module example.com/demo\n\ngo 1.22\n",
        "README.md": "# Demo\n\nA workspace that builds a desktop shell.\n",
    })
    try:
        assert _roles(index)["src/main.rs"] == ("", "")
        assert _roles(index)["entry.go"] == ("", "")
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        assert _rank(hits, "src/main.rs") is not None
        assert _rank(hits, "src/main.tsx") is not None
        assert _rank(hits, "entry.go") is None or (
            _rank(hits, "src/main.rs") < _rank(hits, "entry.go")
        )
        reasons = []
        for hit in hits:
            meta = hit.memory.get("metadata") or {}
            if meta.get("file_path") == "src/main.rs" and not meta.get("symbol_name"):
                reasons = hit.reasons
        assert "anchor: application entry file" in reasons
        label, insufficient, note = _confidence(hits, Q_ENTRY)
        assert label == "low"
        assert insufficient is False
        assert "declared application entry point" in note
        overview = search_index_keyword("synth", "What does this repository do?", index, limit=8)
        assert _rank(overview, "README.md") == 0
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_missing_manifests_assign_no_language_role():
    index, db, tmp = _index({
        "lib/main.dart": "void main() {\n  runApp(const App());\n}\n",
        "lib/app.dart": "class App {}\n",
        "main.go": "package main\n\nfunc main() {}\n",
        "entry.go": "package demo\n\nfunc Entry() {}\n",
    })
    try:
        roles = _roles(index)
        assert roles["lib/main.dart"] == ("", "")
        assert roles["main.go"] == ("", "")
        assert roles["entry.go"] == ("", "")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_python_root_outranks_typescript_basename():
    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'desk'\n\n"
            "[project.scripts]\n"
            "desk = 'app.cli:main'\n"
        ),
        "app/cli.py": "def main():\n    return 0\n",
        "src/main.tsx": "export function mount() { return true; }\n",
        "src/entry.tsx": "export const historyEntry = 1;\n",
    })
    try:
        hits = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        assert _rank(hits, "app/cli.py") is not None
        assert _rank(hits, "src/main.tsx") is not None
        assert _rank(hits, "app/cli.py") < _rank(hits, "src/main.tsx")
        assert _rank(hits, "src/entry.tsx") is None or (
            _rank(hits, "app/cli.py") < _rank(hits, "src/entry.tsx")
        )
        label, insufficient, _note = _confidence(hits, Q_ENTRY)
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_python_toml_variations_and_invalid_targets():
    index, db, tmp = _index({
        "pyproject.toml": (
            "# generated scripts\n"
            "[project]\n"
            "name = \"desk\"\n"
            "\n"
            "[project.scripts]\n"
            "listed = \"tools.listed:main\" # invoice command\n"
            "  desk   =   \"\"\"\n"
            "  app.cli:main\n"
            "  \"\"\"   # multiline target\n"
            "ghost = \"missing.mod:main\"\n"
            "broken = 12\n"
        ),
        "app/cli.py": "def main():\n    return 0\n",
        "tools/listed.py": "def main():\n    return 1\n",
        "tools/__init__.py": "",
        "app/__init__.py": "",
    })
    try:
        roles = _roles(index)
        assert roles["app/cli.py"] == (ROLE_AMBIGUOUS, "desk")
        assert roles["tools/listed.py"] == (ROLE_AMBIGUOUS, "listed")
        assert "missing/mod.py" not in roles
    finally:
        os.unlink(db)
        tmp.cleanup()

    broken, db, tmp = _index({
        "pyproject.toml": "[project.scripts\ndesk = \"app.cli:main\n",
        "app/cli.py": "def main():\n    return 0\n",
        "run.py": "if __name__ == '__main__':\n    launch()\n",
    })
    try:
        roles = _roles(broken)
        assert roles["app/cli.py"] == ("", "")
        assert roles["run.py"] == (ROLE_ROOT, "")
    finally:
        os.unlink(db)
        tmp.cleanup()

    inline, db, tmp = _index({
        "pyproject.toml": (
            "[project]\n"
            "name = \"desk\"\n"
            "scripts = { desk = \"app.cli:main\" }\n"
        ),
        "app/cli.py": "def main():\n    return 0\n",
        "app/__init__.py": "",
    })
    try:
        assert _roles(inline)["app/cli.py"] == (ROLE_ROOT, "desk")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_dart_package_imports_do_not_match_basenames():
    index, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": (
            "import 'package:waiter/src/shell.dart';\n"
            "import 'package:other/shell.dart';\n\n"
            "void main() {\n"
            "  runApp(const WaiterApp());\n"
            "}\n"
        ),
        "lib/src/shell.dart": "class WaiterApp {}\n",
        "lib/shell.dart": "class WaiterApp {}\n",
        "lib/ui/app.dart": "class OtherApp {}\n",
    })
    try:
        roles = _roles(index)
        assert roles["lib/main.dart"] == (ROLE_ROOT, "")
        assert roles["lib/src/shell.dart"] == (ROLE_EFFECT, "WaiterApp")
        assert roles["lib/shell.dart"] == ("", "")
    finally:
        os.unlink(db)
        tmp.cleanup()

    relative, db, tmp = _index({
        "pubspec.yaml": "name: \"waiter\"\n",
        "lib/main.dart": (
            "import 'ui/app.dart';\n\n"
            "void main() {\n"
            "  runApp(const WaiterApp());\n"
            "}\n"
        ),
        "lib/ui/app.dart": "class WaiterApp {}\n",
        "lib/app.dart": "class WaiterApp {}\n",
    })
    try:
        roles = _roles(relative)
        assert roles["lib/ui/app.dart"] == (ROLE_EFFECT, "WaiterApp")
        assert roles["lib/app.dart"] == ("", "")
    finally:
        os.unlink(db)
        tmp.cleanup()

    duplicates, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": (
            "import 'app.dart';\n"
            "import 'other.dart';\n\n"
            "void main() {\n"
            "  runApp(const WaiterApp());\n"
            "}\n"
        ),
        "lib/app.dart": "class WaiterApp {}\n",
        "lib/other.dart": "class WaiterApp {}\n",
    })
    try:
        roles = _roles(duplicates)
        assert roles["lib/main.dart"] == (ROLE_ROOT, "")
        assert roles["lib/app.dart"] == (ROLE_EFFECT, "WaiterApp")
        assert roles["lib/other.dart"] == (ROLE_EFFECT, "WaiterApp")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_go_repeated_main_is_not_a_second_command():
    index, db, tmp = _index({
        "go.mod": "module example.com/tools\n\ngo 1.22\n",
        "cmd/billing/main.go": "package main\n\nfunc main() {}\n",
        "cmd/billing/again.go": "package main\n\nfunc main() {}\n",
        "cmd/kitchen/main.go": "package main\n\nfunc main() {\n    start()\n}\n",
        "cmd/kitchen/boot.go": "package main\n\nfunc start() {}\n",
        "logger/logger.go": "package logger\n\nfunc New() {}\n",
        "logger/entry.go": "package logger\n\nfunc Entry() {}\n",
    })
    try:
        roles = _roles(index)
        assert roles["cmd/billing/main.go"] == (ROLE_AMBIGUOUS, "billing")
        assert roles["cmd/billing/again.go"] == (ROLE_AMBIGUOUS, "billing")
        assert roles["cmd/kitchen/main.go"] == (ROLE_AMBIGUOUS, "kitchen")
        assert roles["cmd/kitchen/boot.go"] == ("", "")
        assert roles["logger/logger.go"] == ("", "")
        assert roles["logger/entry.go"] == ("", "")
        unnamed = search_index_keyword("synth", Q_ENTRY, index, limit=8)
        label, insufficient, note = _confidence(unnamed, Q_ENTRY)
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
        billing = search_index_keyword(
            "synth", "Where is the billing entry point?", index, limit=8,
        )
        label, insufficient, _note = _confidence(billing, "Where is the billing entry point?")
        assert label == "low"
        assert insufficient is False
        kitchen = search_index_keyword(
            "synth", "Where is the kitchen entry point?", index, limit=8,
        )
        assert _rank(kitchen, "cmd/kitchen/main.go") < _rank(kitchen, "cmd/billing/main.go")
        label, insufficient, _note = _confidence(kitchen, "Where is the kitchen entry point?")
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_null_role_is_not_a_computed_absence():
    index, db, tmp = _index({
        "src/main.rs": "fn main() {}\n",
        "src/notes.ts": "export const historyEntry = 1;\n",
        "README.md": "# Demo\n",
    })
    try:
        assert _roles(index)["src/main.rs"] == ("", "")
        assert _roles(index)["src/notes.ts"] == ("", "")
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE project_index_files SET entry_role = NULL WHERE path = ?",
                ("src/main.rs",),
            )
        loaded = ProjectIndexStore(MemoryStore(db)).load_index("synth")
        roles = _roles(loaded)
        assert roles["src/main.rs"][0] is None
        assert roles["src/notes.ts"] == ("", "")
        legacy, _reasons = score_index_record(
            Q_ENTRY,
            "src/notes entry helper",
            "src/notes.ts",
            entry_role=None,
        )
        computed, _reasons = score_index_record(
            Q_ENTRY,
            "src/notes entry helper",
            "src/notes.ts",
            entry_role="",
        )
        assert legacy > 0
        assert computed == 0
    finally:
        os.unlink(db)
        tmp.cleanup()


def _flavor(widget: str, imported: str) -> str:
    return (
        f"import '{imported}';\n\n"
        "void main() {\n"
        f"  runApp(const {widget}());\n"
        "}\n"
    )


def test_dart_secondary_roles_stay_conservative():
    single, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main_billing.dart": _flavor("BillingApp", "billing_app.dart"),
        "lib/billing_app.dart": "class BillingApp {}\n",
        "lib/entry.dart": "class HistoryEntry {}\n",
    })
    try:
        roles = _roles(single)
        assert roles["lib/main_billing.dart"] == (ROLE_SECONDARY, "billing")
        assert roles["lib/billing_app.dart"] == (ROLE_EFFECT, "BillingApp")
        assert "lib/main.dart" not in roles
        hits = search_index_keyword("synth", Q_ENTRY, single, limit=8)
        label, insufficient, _note = _confidence(hits, Q_ENTRY)
        assert label == "high"
        assert insufficient is False
        assert _rank(hits, "lib/main_billing.dart") is not None
    finally:
        os.unlink(db)
        tmp.cleanup()

    several, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main_billing.dart": _flavor("BillingApp", "billing_app.dart"),
        "lib/billing_app.dart": "class BillingApp {}\n",
        "lib/main_kitchen.dart": _flavor("KitchenApp", "kitchen_app.dart"),
        "lib/kitchen_app.dart": "class KitchenApp {}\n",
    })
    try:
        roles = _roles(several)
        assert roles["lib/main_billing.dart"] == (ROLE_SECONDARY, "billing")
        assert roles["lib/main_kitchen.dart"] == (ROLE_SECONDARY, "kitchen")
        hits = search_index_keyword("synth", Q_ENTRY, several, limit=8)
        label, insufficient, note = _confidence(hits, Q_ENTRY)
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
        named = search_index_keyword(
            "synth", "Where is the billing entry point?", several, limit=8,
        )
        assert _rank(named, "lib/main_billing.dart") < _rank(named, "lib/main_kitchen.dart")
        label, insufficient, _note = _confidence(named, "Where is the billing entry point?")
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()

    rooted, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": _flavor("WaiterApp", "app.dart"),
        "lib/app.dart": "class WaiterApp {}\n",
        "lib/main_billing.dart": _flavor("BillingApp", "billing_app.dart"),
        "lib/billing_app.dart": "class BillingApp {}\n",
        "lib/main_kitchen.dart": _flavor("KitchenApp", "kitchen_app.dart"),
        "lib/kitchen_app.dart": "class KitchenApp {}\n",
    })
    try:
        roles = _roles(rooted)
        assert roles["lib/main.dart"] == (ROLE_ROOT, "")
        assert roles["lib/main_billing.dart"] == (ROLE_SECONDARY, "billing")
        assert roles["lib/main_kitchen.dart"] == (ROLE_SECONDARY, "kitchen")
        hits = search_index_keyword("synth", Q_ENTRY, rooted, limit=20)
        label, insufficient, _note = _confidence(hits, Q_ENTRY)
        assert label == "high"
        assert insufficient is False
        assert _rank(hits, "lib/main.dart") is not None
        assert _rank(hits, "lib/main_billing.dart") is not None
        assert _rank(hits, "lib/main.dart") < _rank(hits, "lib/main_billing.dart")
        named = search_index_keyword(
            "synth", "Where is the billing entry point?", rooted, limit=20,
        )
        assert _rank(named, "lib/main_billing.dart") < _rank(named, "lib/main_kitchen.dart")
        assert _rank(named, "lib/main_billing.dart") < _rank(named, "lib/main.dart")
        label, insufficient, _note = _confidence(named, "Where is the billing entry point?")
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_toml_parser_selection_and_missing_parser(monkeypatch):
    seen = []

    def load(name):
        seen.append(name)
        if name == "tomli":
            raise ModuleNotFoundError(name)
        return name

    assert _select_toml_parser((3, 11), load) == "tomllib"
    assert seen == ["tomllib"]
    seen.clear()
    assert _select_toml_parser((3, 10), load) is None
    assert seen == ["tomli"]

    def load_tomli(name):
        assert name == "tomli"
        return "tomli-module"

    assert _select_toml_parser((3, 10), load_tomli) == "tomli-module"
    if sys.version_info >= (3, 11):
        assert _toml_parser().__name__ == "tomllib"
    else:
        parser = _toml_parser()
        assert parser is None or parser.__name__ == "tomli"

    monkeypatch.setattr(
        "packages.retrieval.entry_roles._toml_parser",
        lambda: None,
    )
    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'desk'\n\n"
            "[project.scripts]\n"
            "desk = 'app.cli:main'\n"
        ),
        "app/cli.py": "def main():\n    return 0\n",
        "run.py": "if __name__ == '__main__':\n    launch()\n",
    })
    try:
        roles = _roles(index)
        assert roles["app/cli.py"] == ("", "")
        assert roles["run.py"] == ("", "")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_revision_3_index_rescans_and_recomputes_entry_roles():
    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'desk'\n\n"
            "[project.scripts]\n"
            "desk = 'app.cli:main'\n"
        ),
        "app/cli.py": "def main():\n    return 0\n",
    })
    try:
        assert INDEX_EXTRACTOR_VERSION.startswith("9:")
        assert _roles(index)["app/cli.py"] == (ROLE_ROOT, "desk")
        store = MemoryStore(db)
        idx_store = ProjectIndexStore(store)
        root = index.root_path
        _, current = idx_store.sync_project("synth", root)
        assert current["mode"] == "unchanged"
        assert _roles(idx_store.load_index("synth"))["app/cli.py"] == (ROLE_ROOT, "desk")

        with store._connect() as conn:
            conn.execute(
                "UPDATE project_index_meta SET extractor_version = ? WHERE project_id = ?",
                ("3:legacyfingerprint", "synth"),
            )
            conn.execute(
                "UPDATE project_index_files SET entry_role = '', entry_name = '' "
                "WHERE project_id = ?",
                ("synth",),
            )
            conn.commit()
        assert not idx_store.extractor_version_is_current("synth")
        rebuilt, report = idx_store.sync_project("synth", root)
        assert report["mode"] == "full"
        assert report["reason"] == "extractor_version_changed"
        assert report["extractor_version"] == INDEX_EXTRACTOR_VERSION
        assert _roles(rebuilt)["app/cli.py"] == (ROLE_ROOT, "desk")
        _, again = idx_store.sync_project("synth", root)
        assert again["mode"] == "unchanged"
        assert _roles(idx_store.load_index("synth"))["app/cli.py"] == (ROLE_ROOT, "desk")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_python_src_layout_separates_launcher_and_implementation():
    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'tideharbor'\n\n[project.scripts]\n"
            "tideharbor = 'tideharbor.launch:main'\n"
        ),
        "__main__.py": "from tideharbor.service import boot\n\nif __name__ == '__main__':\n    boot()\n",
        "src/__main__.py": "print('not a package')\n",
        "src/tideharbor/__init__.py": "",
        "src/tideharbor/__main__.py": "from tideharbor.service import boot\n\ndef main():\n    boot()\n",
        "src/tideharbor/launch.py": "from tideharbor.service import boot\n\ndef main():\n    return boot()\n",
        "src/tideharbor/service.py": "def boot():\n    return 'ready'\n",
        "src/tideharbor/main.py": "def main():\n    return 'not an executable'\n",
    })
    try:
        roles = _roles(index)
        assert roles["__main__.py"][0] == ROLE_AMBIGUOUS
        assert roles["src/tideharbor/__main__.py"] == (ROLE_AMBIGUOUS, "tideharbor")
        assert roles["src/tideharbor/launch.py"] == (ROLE_AMBIGUOUS, "tideharbor")
        assert roles["src/tideharbor/service.py"][0] == ROLE_EFFECT
        assert roles["src/__main__.py"] == ("", "")
        assert roles["src/tideharbor/main.py"] == ("", "")
        hits = search_index_keyword("synth", "Where does this application start?", index, limit=8)
        assert _rank(hits, "src/tideharbor/service.py") is None or (
            _rank(hits, "__main__.py") < _rank(hits, "src/tideharbor/service.py")
        )
        assert _rank(hits, "src/tideharbor/main.py") is None or (
            _rank(hits, "__main__.py") < _rank(hits, "src/tideharbor/main.py")
        )
        effect = search_index_keyword("synth", "Where is the application initialized?", index, limit=8)
        assert _rank(effect, "src/tideharbor/service.py") == 0
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_java_mains_are_entries_and_plain_run_methods_are_not():
    index, db, tmp = _index({
        "harbor/Launch.java": (
            "package harbor;\npublic class Launch {\n"
            "    public static void main(String[] args) { new HarborApplication().run(args); }\n}\n"
        ),
        "harbor/VarArgs.java": (
            "package harbor;\npublic class VarArgs {\n"
            "    public static void main(String... args) {}\n}\n"
        ),
        "harbor/ArrayStyle.java": (
            "package harbor;\npublic class ArrayStyle {\n"
            "    public static void main(String args[]) {}\n}\n"
        ),
        "harbor/HarborApplication.java": (
            "package harbor;\npublic class HarborApplication extends Application<HarborConfig> {\n"
            "    public void run(HarborConfig configuration, Environment environment) {}\n}\n"
        ),
        "harbor/Worker.java": "package harbor;\npublic class Worker {\n    public void run() {}\n    public void start() {}\n}\n",
        "src/test/harbor/LaunchTest.java": (
            "package harbor;\npublic class LaunchTest {\n"
            "    public static void main(String[] args) {}\n}\n"
        ),
    })
    try:
        roles = _roles(index)
        assert roles["harbor/Launch.java"][0] == ROLE_AMBIGUOUS
        assert roles["harbor/VarArgs.java"][0] == ROLE_AMBIGUOUS
        assert roles["harbor/ArrayStyle.java"][0] == ROLE_AMBIGUOUS
        assert roles["harbor/HarborApplication.java"][0] == ROLE_EFFECT
        assert roles["harbor/Worker.java"] == ("", "")
        assert roles["src/test/harbor/LaunchTest.java"] == ("", "")
        hits = search_index_keyword("synth", "Which file launches the service?", index, limit=8)
        assert _rank(hits, "harbor/Launch.java") < _rank(hits, "harbor/Worker.java") if _rank(hits, "harbor/Worker.java") is not None else _rank(hits, "harbor/Launch.java") == 0 or _rank(hits, "harbor/Launch.java") is not None
        effect = search_index_keyword("synth", "What code runs after the CLI starts?", index, limit=8)
        assert _rank(effect, "harbor/HarborApplication.java") == 0
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_csharp_uses_project_metadata_not_program_filename():
    index, db, tmp = _index({
        "src/TideHarbor.App/TideHarbor.App.csproj": (
            "<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>\n"
        ),
        "src/TideHarbor.App/Program.cs": "using TideHarbor;\nHarborBootstrap.Prepare();\n",
        "src/TideHarbor.App/HarborBootstrap.cs": (
            "namespace TideHarbor;\npublic static class HarborBootstrap {\n"
            "    public static void Prepare() {}\n}\n"
        ),
        "src/TideHarbor.Idle/TideHarbor.Idle.csproj": (
            "<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>\n"
        ),
        "src/TideHarbor.Idle/Program.cs": (
            "namespace TideHarbor.Idle;\npublic class Program {\n    public void Run() {}\n}\n"
        ),
        "src/TideHarbor.Worker/TideHarbor.Worker.csproj": (
            "<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>\n"
        ),
        "src/TideHarbor.Worker/Program.cs": (
            "namespace TideHarbor.Worker;\npublic class Program {\n"
            "    public static async Task Main(string[] args) { await new WorkerHost().Start(); }\n}\n"
        ),
        "src/TideHarbor.Worker/WorkerHost.cs": (
            "namespace TideHarbor.Worker;\npublic class WorkerHost {\n    public void Start() {}\n}\n"
        ),
        "src/TideHarbor.Lib/TideHarbor.Lib.csproj": (
            "<Project><PropertyGroup><OutputType>Library</OutputType></PropertyGroup></Project>\n"
        ),
        "src/TideHarbor.Lib/Program.cs": (
            "namespace TideHarbor.Lib;\npublic static void Main(string[] args) {}\n"
            "public class Program { public void Run() {} public void Start() {} }\n"
        ),
    })
    try:
        roles = _roles(index)
        assert roles["src/TideHarbor.App/Program.cs"][0] == ROLE_AMBIGUOUS
        assert roles["src/TideHarbor.App/HarborBootstrap.cs"][0] == ROLE_EFFECT
        assert roles["src/TideHarbor.Worker/Program.cs"][0] == ROLE_AMBIGUOUS
        assert roles["src/TideHarbor.Worker/WorkerHost.cs"][0] == ROLE_EFFECT
        assert roles["src/TideHarbor.Idle/Program.cs"] == ("", "")
        assert roles["src/TideHarbor.Lib/Program.cs"] == ("", "")
        hits = search_index_keyword("synth", "Where does this application start?", index, limit=8)
        assert _rank(hits, "src/TideHarbor.App/Program.cs") < _rank(hits, "src/TideHarbor.Lib/Program.cs") if (
            _rank(hits, "src/TideHarbor.Lib/Program.cs") is not None
        ) else _rank(hits, "src/TideHarbor.App/Program.cs") is not None
        from packages.context.retrieval import search_project_knowledge_scored
        merged = search_project_knowledge_scored(
            "synth",
            "Where does this application start?",
            memory_store=MemoryStore(db),
            limit=8,
        )
        assert _rank(merged, "src/TideHarbor.Worker/Program.cs") < _rank(
            merged, "src/TideHarbor.Worker/WorkerHost.cs"
        )
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_ruby_executable_evidence_not_directory_or_filename():
    index, db, tmp = _index({
        "bin/tideharbor": "#!/usr/bin/env ruby\nrequire_relative '../lib/tideharbor/boot'\nTideBoot.call\n",
        "exe/not_a_launch.rb": "class NotALaunch\nend\n",
        "lib/tideharbor/boot.rb": "class TideBoot\n  def self.call\n  end\nend\n",
        "lib/tideharbor/engine.rb": "class TideEngine\n  def run\n  end\nend\n",
        "scripts/guarded.rb": "class Guarded\nend\nif __FILE__ == $PROGRAM_NAME\n  TideBoot.call\nend\n",
        "notes/tideharbor.rb": "class Notes\n  def main\n  end\nend\n",
    })
    try:
        roles = _roles(index)
        assert roles["bin/tideharbor"][0] == ROLE_AMBIGUOUS
        assert roles["scripts/guarded.rb"][0] == ROLE_AMBIGUOUS
        assert roles["lib/tideharbor/boot.rb"][0] == ROLE_EFFECT
        assert roles["lib/tideharbor/engine.rb"] == ("", "")
        assert roles["exe/not_a_launch.rb"] == ("", "")
        assert roles["notes/tideharbor.rb"] == ("", "")
        hits = search_index_keyword("synth", "Where does this application start?", index, limit=8)
        assert _rank(hits, "bin/tideharbor") == 0 or _rank(hits, "scripts/guarded.rb") == 0
        effect = search_index_keyword("synth", "Where is the application initialized?", index, limit=8)
        assert _rank(effect, "lib/tideharbor/boot.rb") == 0
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_java_and_ruby_effects_ignore_comments_and_strings():
    index, db, tmp = _index({
        "harbor/Launch.java": (
            "package harbor;\npublic class Launch {\n"
            "    public static void main(String[] args) {\n"
            "        // new GhostEngine()\n"
            "        String note = \"new PhantomEngine()\";\n"
            "        HarborApplication mentioned;\n"
            "        new HarborApplication().run(args);\n"
            "    }\n}\n"
        ),
        "harbor/HarborApplication.java": "package harbor;\npublic class HarborApplication {\n    public void run(String[] args) {}\n}\n",
        "harbor/GhostEngine.java": "package harbor;\npublic class GhostEngine {}\n",
        "harbor/PhantomEngine.java": "package harbor;\npublic class PhantomEngine {}\n",
        "bin/tideharbor": "#!/usr/bin/env ruby\n# require_relative '../lib/tideharbor/ghost'\nnote = \"require_relative '../lib/tideharbor/phantom'\"\nrequire_relative '../lib/tideharbor/boot'\n",
        "lib/tideharbor/boot.rb": "class TideBoot\nend\n",
        "lib/tideharbor/ghost.rb": "class TideGhost\nend\n",
        "lib/tideharbor/phantom.rb": "class TidePhantom\nend\n",
        "notes/commented.rb": "# if __FILE__ == $PROGRAM_NAME\nclass Notes\nend\n",
    })
    try:
        roles = _roles(index)
        assert roles["harbor/HarborApplication.java"][0] == ROLE_EFFECT
        assert roles["harbor/GhostEngine.java"] == ("", "")
        assert roles["harbor/PhantomEngine.java"] == ("", "")
        assert roles["lib/tideharbor/boot.rb"][0] == ROLE_EFFECT
        assert roles["lib/tideharbor/ghost.rb"] == ("", "")
        assert roles["lib/tideharbor/phantom.rb"] == ("", "")
        assert roles["notes/commented.rb"] == ("", "")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_csharp_project_prefix_does_not_capture_a_sibling():
    index, db, tmp = _index({
        "services/Api/Api.csproj": "<Project><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>\n",
        "services/Api/Program.cs": "public class Program {\n    public static void Main(string[] args) {}\n}\n",
        "services/Api.Client/Api.Client.csproj": "<Project><PropertyGroup><OutputType>Library</OutputType></PropertyGroup></Project>\n",
        "services/Api.Client/Program.cs": "public class Program {\n    public static void Main(string[] args) { new ClientHost().Start(); }\n}\n",
        "services/Api.Client/ClientHost.cs": "public class ClientHost { public void Start() {} }\n",
    })
    try:
        roles = _roles(index)
        assert roles["services/Api/Program.cs"][0] == ROLE_ROOT
        assert roles["services/Api.Client/Program.cs"] == ("", "")
        assert roles["services/Api.Client/ClientHost.cs"] == ("", "")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_assign_is_idempotent():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write(root, "go.mod", "module example.com/app\n\ngo 1.22\n")
        _write(root, "main.go", "package main\n\nfunc main() {}\n")
        first = ProjectIndexer().index_project(str(root), "once")
        second = ProjectIndexer().index_project(str(root), "twice")
        assert _roles(first) == _roles(second)
        assert _roles(first)["main.go"][0] == ROLE_ROOT
