"""Synthetic checks for the remediation phases. Gold is independent of scores."""

import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.retrieval.code_flow import trace_code_flow
from packages.retrieval.index_ranking import classify_structural_intent
from packages.retrieval.index_retrieval import search_index_keyword
from packages.retrieval.test_entry_roles import (
    ROLE_AMBIGUOUS,
    ROLE_EFFECT,
    ROLE_ROOT,
    _confidence,
    _index,
    _rank,
    _roles,
)


def _close(index, db, tmp):
    os.unlink(db)
    tmp.cleanup()


def test_multiple_package_launchers_outrank_effects():
    index, db, tmp = _index({
        "billing/__init__.py": "",
        "billing/__main__.py": "from billing.job import run\n",
        "billing/job.py": "def run():\n    return 1\n",
        "kitchen/__init__.py": "",
        "kitchen/__main__.py": "from kitchen.job import run\n",
        "kitchen/job.py": "def run():\n    return 2\n",
    })
    try:
        roles = _roles(index)
        assert roles["billing/__main__.py"][0] == ROLE_AMBIGUOUS
        assert roles["kitchen/__main__.py"][0] == ROLE_AMBIGUOUS
        assert roles["billing/job.py"][0] == ROLE_EFFECT
        query = "Where does the app start if more than one package can be launched?"
        hits = search_index_keyword("synth", query, index, limit=8)
        assert _rank(hits, "billing/__main__.py") < _rank(hits, "billing/job.py")
        assert _rank(hits, "kitchen/__main__.py") < _rank(hits, "kitchen/job.py")
        label, insufficient, note = _confidence(hits, query)
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
        effect = "What is imported by the entry of each package?"
        effect_hits = search_index_keyword("synth", effect, index, limit=8)
        assert _rank(effect_hits, "billing/job.py") < _rank(effect_hits, "billing/__main__.py")
        assert _rank(effect_hits, "kitchen/job.py") < _rank(effect_hits, "kitchen/__main__.py")
    finally:
        _close(index, db, tmp)


def test_indirect_dependency_ranks_below_the_direct_effect():
    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'shop'\n\n[project.scripts]\nshop = 'shop.cli:main'\n"
        ),
        "shop/__init__.py": "",
        "shop/cli.py": "from shop.service import place_order\n\ndef main():\n    return place_order()\n",
        "shop/service.py": "from shop.store import save\n\ndef place_order():\n    return save()\n",
        "shop/store.py": "def save():\n    return True\n",
    })
    try:
        query = "What does the entry point invoke before anything is stored?"
        hits = search_index_keyword("synth", query, index, limit=8)
        assert _rank(hits, "shop/service.py") < _rank(hits, "shop/cli.py")
        assert _rank(hits, "shop/service.py") < _rank(hits, "shop/store.py")
        assert _rank(hits, "shop/cli.py") < _rank(hits, "shop/store.py")
    finally:
        _close(index, db, tmp)


def test_python_flow_keeps_the_storage_hop_and_stays_low_when_it_is_missing():
    complete, db, tmp = _index({
        "shop/__init__.py": "",
        "shop/service.py": "from shop.store import save\n\ndef place_order():\n    return save()\n",
        "shop/store.py": "def save():\n    return True\n",
    })
    try:
        query = "How does place_order flow into storage?"
        hits = search_index_keyword("synth", query, complete, limit=8)
        assert _rank(hits, "shop/service.py") is not None
        assert _rank(hits, "shop/store.py") is not None
        assert _rank(hits, "shop/service.py") < _rank(hits, "shop/store.py")
        label, insufficient, _note = _confidence(hits, query)
        assert label == "high"
        assert insufficient is False
        # The beam still returns a path without treating a missing hop as insufficient.
        traced = trace_code_flow("synth", query, complete)
        assert traced.steps
        assert traced.insufficient_evidence is False
    finally:
        _close(complete, db, tmp)

    missing, db, tmp = _index({
        "shop/__init__.py": "",
        "shop/service.py": "from shop.missing import save\n\ndef place_order():\n    return save()\n",
    })
    try:
        query = "How does place_order flow into storage?"
        hits = search_index_keyword("synth", query, missing, limit=8)
        assert _rank(hits, "shop/service.py") is not None
        label, insufficient, note = _confidence(hits, query)
        assert label == "low"
        assert insufficient is False
        assert "does not resolve" in note
    finally:
        _close(missing, db, tmp)


def test_several_storage_destinations_stay_low_and_a_negative_flow_is_not_high():
    index, db, tmp = _index({
        "shop/__init__.py": "",
        "shop/service.py": (
            "from shop.store import save\nfrom shop.archive import keep\n\n"
            "def place_order():\n    return save()\n"
        ),
        "shop/store.py": "def save():\n    return 1\n",
        "shop/archive.py": "def keep():\n    return 2\n",
    })
    try:
        query = "How does place_order flow into storage?"
        hits = search_index_keyword("synth", query, index, limit=8)
        assert _rank(hits, "shop/store.py") is not None
        assert _rank(hits, "shop/archive.py") is not None
        label, insufficient, note = _confidence(hits, query)
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
        negative = "Trace the execution flow of the weather report."
        negative_hits = search_index_keyword("synth", negative, index, limit=8)
        label, _insufficient, _note = _confidence(negative_hits, negative)
        assert label != "high"
    finally:
        _close(index, db, tmp)


def test_go_and_dart_flows_follow_indexed_imports():
    go_index, db, tmp = _index({
        "go.mod": "module example.com/shop\n\ngo 1.22\n",
        "main.go": (
            "package main\n\nimport \"example.com/shop/internal/store\"\n\n"
            "func main() {\n\tstore.Save()\n}\n"
        ),
        "internal/store/save.go": "package store\n\nfunc Save() {\n}\n",
        "internal/store/audit.go": "package store\n\nfunc Audit() {\n}\n",
    })
    try:
        query = "Trace the execution flow from main to Save."
        hits = search_index_keyword("synth", query, go_index, limit=8)
        assert _rank(hits, "main.go") is not None
        assert _rank(hits, "internal/store/save.go") is not None
        audit_rank = _rank(hits, "internal/store/audit.go")
        assert audit_rank is None or _rank(hits, "internal/store/save.go") < audit_rank
        label, insufficient, _note = _confidence(hits, query)
        assert label == "high"
        assert insufficient is False
    finally:
        _close(go_index, db, tmp)

    dart_index, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/service.dart": "import 'database.dart';\n\nclass OrderService {\n  void placeOrder() {\n    Database().insert();\n  }\n}\n",
        "lib/database.dart": "class Database {\n  void insert() {}\n}\n",
    })
    try:
        query = "Trace the execution flow from OrderService to the database."
        hits = search_index_keyword("synth", query, dart_index, limit=8)
        assert _rank(hits, "lib/service.dart") is not None
        assert _rank(hits, "lib/database.dart") is not None
        label, insufficient, _note = _confidence(hits, query)
        assert label == "high"
        assert insufficient is False
    finally:
        _close(dart_index, db, tmp)


def test_secret_and_single_token_questions_are_not_high():
    index, db, tmp = _index({
        "examples/demo/main.py": "def main():\n    return 0\n",
        "lib/entry.dart": "class EntryScreen {}\n",
        "README.md": "# Notes\n\nA workshop desk.\n",
        "catalog/pricing.py": "def quote_total():\n    return quote_line()\n\ndef quote_line():\n    return 3\n",
    })
    try:
        secret = "Where is the demo's secret key?"
        assert classify_structural_intent(secret) == "negative_or_unrecognized"
        hits = search_index_keyword("synth", secret, index, limit=8)
        label, _insufficient, _note = _confidence(hits, secret)
        assert label != "high"
        assert hits
        missing = "Where is the data for this screen?"
        hits = search_index_keyword("synth", missing, index, limit=8)
        label, _insufficient, note = _confidence(hits, missing)
        assert label == "low"
        assert "single keyword" in note
        absent = "Where is the application's entry point in this library?"
        hits = search_index_keyword("synth", absent, index, limit=8)
        label, _insufficient, _note = _confidence(hits, absent)
        assert label != "high"
        general = "How does quote_total price a line?"
        hits = search_index_keyword("synth", general, index, limit=8)
        assert _rank(hits, "catalog/pricing.py") == 0
        label, insufficient, _note = _confidence(hits, general)
        assert label == "high"
        assert insufficient is False
        unknown = "How is the flux capacitor calibrated?"
        hits = search_index_keyword("synth", unknown, index, limit=8)
        label, _insufficient, _note = _confidence(hits, unknown)
        assert label != "high"
    finally:
        _close(index, db, tmp)


def test_typescript_manifest_and_html_entries():
    binary, db, tmp = _index({
        "package.json": '{"name":"desk","bin":{"desk":"./src/cli.ts"}}\n',
        "src/cli.ts": "export function main() { return 0; }\n",
        "src/screens/main.tsx": "export function Screen() { return null; }\n",
    })
    try:
        assert _roles(binary)["src/cli.ts"] == (ROLE_ROOT, "desk")
        assert _roles(binary)["src/screens/main.tsx"] == ("", "")
        hits = search_index_keyword("synth", "Where is the application's entry point?", binary, limit=8)
        assert _rank(hits, "src/cli.ts") == 0
        label, insufficient, _note = _confidence(hits, "Where is the application's entry point?")
        assert label == "high"
        assert insufficient is False
    finally:
        _close(binary, db, tmp)

    page, db, tmp = _index({
        "index.html": "<script type=\"module\" src=\"src/boot.tsx\"></script>\n",
        "src/boot.tsx": "export function boot() { return true; }\n",
        "src/screens/main.tsx": "export function Screen() { return null; }\n",
    })
    try:
        assert _roles(page)["src/boot.tsx"] == (ROLE_ROOT, "boot")
        hits = search_index_keyword("synth", "Where is the entry point loaded by the HTML page?", page, limit=8)
        screen_rank = _rank(hits, "src/screens/main.tsx")
        assert _rank(hits, "src/boot.tsx") == 0
        assert screen_rank is None or screen_rank > 0
    finally:
        _close(page, db, tmp)

    several, db, tmp = _index({
        "package.json": (
            '{"name":"desk","bin":{"desk":"./src/cli.ts","admin":"./src/admin.ts"}}\n'
        ),
        "src/cli.ts": "export function main() { return 0; }\n",
        "src/admin.ts": "export function main() { return 1; }\n",
    })
    try:
        assert _roles(several)["src/cli.ts"] == (ROLE_AMBIGUOUS, "desk")
        assert _roles(several)["src/admin.ts"] == (ROLE_AMBIGUOUS, "admin")
        hits = search_index_keyword("synth", "Where is the entry point?", several, limit=8)
        label, insufficient, note = _confidence(hits, "Where is the entry point?")
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
    finally:
        _close(several, db, tmp)

    broken, db, tmp = _index({
        "package.json": "{ this is not json\n",
        "src/cli.ts": "export function main() { return 0; }\n",
        "src/missing_target.ts": "export function main() { return 0; }\n",
    })
    try:
        assert _roles(broken)["src/cli.ts"] == ("", "")
    finally:
        _close(broken, db, tmp)

    missing_target, db, tmp = _index({
        "package.json": '{"name":"desk","bin":{"desk":"./src/absent.ts"}}\n',
        "src/cli.ts": "export function main() { return 0; }\n",
    })
    try:
        assert _roles(missing_target)["src/cli.ts"] == ("", "")
    finally:
        _close(missing_target, db, tmp)


def test_rust_binary_roles_leave_the_library_unranked_as_launcher():
    single, db, tmp = _index({
        "Cargo.toml": "[package]\nname = 'desk'\nversion = '0.1.0'\n",
        "src/main.rs": "fn main() {\n    desk::run();\n}\n",
        "src/lib.rs": "pub fn run() {}\n",
    })
    try:
        assert _roles(single)["src/main.rs"] == (ROLE_ROOT, "desk")
        assert _roles(single)["src/lib.rs"] == ("", "")
        hits = search_index_keyword("synth", "Where does the application start?", single, limit=8)
        assert _rank(hits, "src/main.rs") == 0
        library_rank = _rank(hits, "src/lib.rs")
        assert library_rank is None or library_rank > 0
        label, insufficient, _note = _confidence(hits, "Where does the application start?")
        assert label == "high"
        assert insufficient is False
    finally:
        _close(single, db, tmp)

    many, db, tmp = _index({
        "Cargo.toml": "[package]\nname = 'counter'\nversion = '0.1.0'\n",
        "src/main.rs": "fn main() {}\n",
        "src/bin/billing.rs": "fn main() {}\n",
        "src/bin/kitchen.rs": "fn main() {}\n",
    })
    try:
        assert _roles(many)["src/main.rs"][0] == ROLE_AMBIGUOUS
        assert _roles(many)["src/bin/billing.rs"] == (ROLE_AMBIGUOUS, "billing")
        assert _roles(many)["src/bin/kitchen.rs"] == (ROLE_AMBIGUOUS, "kitchen")
        generic = "Where is the entry point when the crate has extra binaries?"
        hits = search_index_keyword("synth", generic, many, limit=8)
        assert _rank(hits, "src/main.rs") is not None
        assert _rank(hits, "src/bin/billing.rs") is not None
        assert _rank(hits, "src/bin/kitchen.rs") is not None
        label, insufficient, _note = _confidence(hits, generic)
        assert label == "low"
        assert insufficient is False
        named = "Where is the billing binary's entry point?"
        named_hits = search_index_keyword("synth", named, many, limit=8)
        assert _rank(named_hits, "src/bin/billing.rs") == 0
        label, insufficient, _note = _confidence(named_hits, named)
        assert label == "high"
        assert insufficient is False
    finally:
        _close(many, db, tmp)

    library, db, tmp = _index({
        "Cargo.toml": "[package]\nname = 'ledger'\nversion = '0.1.0'\n",
        "src/lib.rs": "pub fn post() {}\n",
    })
    try:
        assert _roles(library)["src/lib.rs"] == ("", "")
        hits = search_index_keyword("synth", "Where does the application start?", library, limit=8)
        label, _insufficient, _note = _confidence(hits, "Where does the application start?")
        assert label != "high"
    finally:
        _close(library, db, tmp)

    workspace, db, tmp = _index({
        "Cargo.toml": "[workspace]\nmembers = ['crates/desk', 'crates/printer']\n",
        "crates/desk/Cargo.toml": "[package]\nname = 'desk'\nversion = '0.1.0'\n",
        "crates/desk/src/main.rs": "fn main() {}\n",
        "crates/printer/Cargo.toml": "[package]\nname = 'printer'\nversion = '0.1.0'\n",
        "crates/printer/src/lib.rs": "pub fn print_ticket() {}\n",
    })
    try:
        assert _roles(workspace)["crates/desk/src/main.rs"] == (ROLE_ROOT, "desk")
        assert _roles(workspace)["crates/printer/src/lib.rs"] == ("", "")
        hits = search_index_keyword("synth", "Where does the app start inside the workspace?", workspace, limit=8)
        assert _rank(hits, "crates/desk/src/main.rs") == 0
    finally:
        _close(workspace, db, tmp)

    broken, db, tmp = _index({
        "Cargo.toml": "[[[not toml\n",
        "src/main.rs": "fn main() {}\n",
    })
    try:
        assert _roles(broken)["src/main.rs"] == ("", "")
    finally:
        _close(broken, db, tmp)
