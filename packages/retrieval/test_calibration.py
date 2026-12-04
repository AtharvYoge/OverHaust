"""Independent checks for confidence, intent, symbols, schema, and Dart ambiguity.

These fixtures are not the structural development catalog and not the frozen set.
"""

import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.retrieval.entry_roles import ROLE_EFFECT, ROLE_ROOT
from packages.retrieval.index_ranking import classify_structural_intent
from packages.retrieval.index_retrieval import search_index_keyword
from packages.retrieval.test_entry_roles import _confidence, _index, _rank, _roles


def _close(index, db, tmp):
    os.unlink(db)
    tmp.cleanup()


def test_core_file_outranks_similarly_named_test_file():
    index, db, tmp = _index({
        "src/command.go": "package main\nfunc Command() {}\n",
        "src/command_test.go": "package main\nfunc TestCommand() {}\n",
        "src/LineWrapper.java": "class LineWrapper {\n  void wrap() {}\n}\n",
        "src/LineWrapperTest.java": "class LineWrapperTest {\n  void wrap() {}\n}\n",
    })
    try:
        command = "How does the command parser handle flags?"
        hits = search_index_keyword("synth", command, index, limit=8)
        assert _rank(hits, "src/command.go") == 0

        wrapper = "How does LineWrapper wrap a line?"
        hits = search_index_keyword("synth", wrapper, index, limit=8)
        assert _rank(hits, "src/LineWrapper.java") == 0
        assert _rank(hits, "src/LineWrapperTest.java") not in (None, 0)
    finally:
        _close(index, db, tmp)


def test_natural_language_intents_stay_distinct():
    assert classify_structural_intent("Which file launches the program?") == "application_entry"
    assert classify_structural_intent("Where does execution begin?") == "application_entry"
    assert classify_structural_intent(
        "If the startup file changes, what else must change?"
    ) == "entry_effect"
    assert classify_structural_intent("Where is main defined?") == "symbol_definition"
    assert classify_structural_intent(
        "What happens after an order is submitted?"
    ) == "execution_flow"
    assert classify_structural_intent("Which component persists the order?") == "general_retrieval"
    assert classify_structural_intent(
        "What does changing the application entry point affect?"
    ) == "entry_effect"
    assert classify_structural_intent("Trace the execution flow from submit.") == "execution_flow"
    assert classify_structural_intent("Where is the secret key?") == "negative_or_unrecognized"


def test_general_question_accepts_one_named_symbol():
    index, db, tmp = _index({
        "desk/store.py": "def save(row):\n    return row\n",
        "lib/entry.dart": "class EntryScreen {}\n",
        "examples/demo/main.py": "def main():\n    return 0\n",
    })
    try:
        specific = "How does save persist a row?"
        hits = search_index_keyword("synth", specific, index, limit=8)
        assert _rank(hits, "desk/store.py") == 0
        label, insufficient, _note = _confidence(hits, specific)
        assert label == "high"
        assert insufficient is False

        weak = "Where is the data for this screen?"
        hits = search_index_keyword("synth", weak, index, limit=8)
        label, _insufficient, note = _confidence(hits, weak)
        assert label == "low"
        assert "single keyword" in note

        shown = "Show me the declaration of EntryScreen."
        hits = search_index_keyword("synth", shown, index, limit=8)
        assert _rank(hits, "lib/entry.dart") == 0
        label, _insufficient, _note = _confidence(hits, shown)
        assert label == "high"

        secret = "Where is the demo's secret key?"
        hits = search_index_keyword("synth", secret, index, limit=8)
        label, _insufficient, _note = _confidence(hits, secret)
        assert label != "high"
        assert hits
    finally:
        _close(index, db, tmp)


def test_qualified_symbol_selects_one_package():
    index, db, tmp = _index({
        "catalog/sales/order.py": "class OrderRecord:\n    pass\n",
        "catalog/inventory/order.py": "class OrderRecord:\n    pass\n",
        "tests/test_order.py": "class OrderRecord:\n    pass\n",
    })
    try:
        ambiguous = "Where is OrderRecord declared?"
        hits = search_index_keyword("synth", ambiguous, index, limit=8)
        assert _rank(hits, "catalog/sales/order.py") is not None
        assert _rank(hits, "catalog/inventory/order.py") is not None
        assert _rank(hits, "tests/test_order.py") is not None
        sales = _rank(hits, "catalog/sales/order.py")
        inventory = _rank(hits, "catalog/inventory/order.py")
        test = _rank(hits, "tests/test_order.py")
        assert sales < test
        assert inventory < test
        label, _insufficient, note = _confidence(hits, ambiguous)
        assert label == "low"
        assert "more than one" in note

        qualified = "Where is the sales OrderRecord definition?"
        hits = search_index_keyword("synth", qualified, index, limit=8)
        assert _rank(hits, "catalog/sales/order.py") == 0
        assert _rank(hits, "catalog/inventory/order.py") is not None
        label, _insufficient, _note = _confidence(hits, qualified)
        assert label == "high"
    finally:
        _close(index, db, tmp)


def test_schema_and_model_questions_rank_different_files_first():
    index, db, tmp = _index({
        "shop/models.py": "class OrderRecord:\n    pass\n",
        "migrations/0001_orders.sql": "CREATE TABLE orders (id INTEGER);\n",
    })
    try:
        schema = "Where is the orders database schema defined?"
        hits = search_index_keyword("synth", schema, index, limit=8)
        assert _rank(hits, "migrations/0001_orders.sql") == 0
        assert _rank(hits, "shop/models.py") is not None
        label, _insufficient, _note = _confidence(hits, schema)
        assert label == "high"

        model = "Where is the OrderRecord model defined?"
        hits = search_index_keyword("synth", model, index, limit=8)
        assert _rank(hits, "shop/models.py") == 0
        assert _rank(hits, "migrations/0001_orders.sql") is not None
        label, _insufficient, _note = _confidence(hits, model)
        assert label == "high"
    finally:
        _close(index, db, tmp)


def test_duplicate_dart_widgets_are_ambiguous_effects():
    index, db, tmp = _index({
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": (
            "import 'left.dart';\nimport 'right.dart';\n\n"
            "void main() {\n  runApp(WaiterApp());\n}\n"
        ),
        "lib/left.dart": "class WaiterApp {}\n",
        "lib/right.dart": "class WaiterApp {}\n",
    })
    try:
        roles = _roles(index)
        assert roles["lib/main.dart"] == (ROLE_ROOT, "")
        assert roles["lib/left.dart"] == (ROLE_EFFECT, "WaiterApp")
        assert roles["lib/right.dart"] == (ROLE_EFFECT, "WaiterApp")
        query = "What does the entry point import when two widgets share a name?"
        hits = search_index_keyword("synth", query, index, limit=8)
        assert _rank(hits, "lib/left.dart") is not None
        assert _rank(hits, "lib/right.dart") is not None
        label, _insufficient, note = _confidence(hits, query)
        assert label == "low"
        assert "same entry effect" in note
    finally:
        _close(index, db, tmp)
