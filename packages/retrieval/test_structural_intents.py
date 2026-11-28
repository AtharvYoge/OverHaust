"""Synthetic development benchmark for structural intents.

These repositories are not the frozen held-out set. Passing here does not
show that the same behaviour holds on repositories outside this file.
"""
import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.retrieval.index_ranking import (
    classify_structural_intent,
    is_entry_point_query,
)
from packages.retrieval.test_entry_roles import (
    ROLE_AMBIGUOUS,
    ROLE_EFFECT,
    ROLE_ROOT,
    _confidence,
    _index,
    _rank,
    _roles,
)

Q_EFFECT = "What does changing the application entry point affect?"


def test_structural_intents_are_distinct():
    assert classify_structural_intent("Where is the application's entry point?") == "application_entry"
    assert classify_structural_intent(Q_EFFECT) == "entry_effect"
    assert is_entry_point_query(Q_EFFECT) is False
    assert classify_structural_intent("Trace the execution flow from checkout.") == "execution_flow"
    assert classify_structural_intent("What does this repository do?") == "overview"
    assert classify_structural_intent(
        "Does this project include a message delivery service?"
    ) == "general_retrieval"
    assert classify_structural_intent("Where is the orders database schema defined?") == "schema"
    assert classify_structural_intent("Where is OrderRecord defined?") == "symbol_definition"
    assert classify_structural_intent("How is billing calculated?") == "general_retrieval"
    assert classify_structural_intent("Where is the data?") == "negative_or_unrecognized"


def test_package_main_is_a_launcher_and_unrelated_main_is_not():
    index, db, tmp = _index({
        "pyproject.toml": "this is not toml [\n",
        "desk/__init__.py": "",
        "desk/__main__.py": "from desk.worker import run\n",
        "desk/worker.py": "def run():\n    return 1\n",
        "notes/scratch/__main__.py": "def run():\n    return 0\n",
    })
    try:
        roles = _roles(index)
        assert roles["desk/__main__.py"] == (ROLE_ROOT, "desk")
        assert roles["desk/worker.py"] == (ROLE_EFFECT, "desk")
        assert roles["notes/scratch/__main__.py"] == ("", "")
        from packages.retrieval.index_retrieval import search_index_keyword
        entry = search_index_keyword("synth", "Where is the application's entry point?", index, limit=8)
        effect = search_index_keyword("synth", Q_EFFECT, index, limit=8)
        assert _rank(entry, "desk/__main__.py") < _rank(entry, "desk/worker.py")
        assert _rank(effect, "desk/worker.py") < _rank(effect, "desk/__main__.py")
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_multiple_package_launchers_stay_ambiguous_until_named():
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
        assert roles["billing/__main__.py"] == (ROLE_AMBIGUOUS, "billing")
        assert roles["kitchen/__main__.py"] == (ROLE_AMBIGUOUS, "kitchen")
        from packages.retrieval.index_retrieval import search_index_keyword
        hits = search_index_keyword("synth", "Where is the application's entry point?", index, limit=8)
        label, insufficient, note = _confidence(hits, "Where is the application's entry point?")
        assert label == "low"
        assert insufficient is False
        assert "more than one" in note
        named = search_index_keyword("synth", "Where is the billing entry point?", index, limit=8)
        assert _rank(named, "billing/__main__.py") < _rank(named, "kitchen/__main__.py")
        label, insufficient, _note = _confidence(named, "Where is the billing entry point?")
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_entry_effect_prefers_the_direct_import():
    from packages.retrieval.index_retrieval import search_index_keyword
    index, db, tmp = _index({
        "desk/__init__.py": "",
        "desk/__main__.py": "from desk.worker import run\n",
        "desk/worker.py": "def run():\n    return 1\n",
        "desk/other.py": "def unused():\n    return 0\n",
    })
    try:
        hits = search_index_keyword("synth", Q_EFFECT, index, limit=8)
        assert _rank(hits, "desk/worker.py") is not None
        assert _rank(hits, "desk/__main__.py") is not None
        assert _rank(hits, "desk/worker.py") < _rank(hits, "desk/__main__.py")
        assert _rank(hits, "desk/other.py") is None or (
            _rank(hits, "desk/worker.py") < _rank(hits, "desk/other.py")
        )
        label, insufficient, _note = _confidence(hits, Q_EFFECT)
        assert label == "high"
        assert insufficient is False
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_definition_queries_prefer_definitions_over_tests():
    from packages.retrieval.index_retrieval import search_index_keyword
    index, db, tmp = _index({
        "catalog/__init__.py": "",
        "catalog/models/__init__.py": "",
        "catalog/models/order.py": "class OrderRecord:\n    pass\n",
        "catalog/models/line.py": "class OrderLine:\n    pass\n",
        "catalog/billing/invoice.py": "class InvoiceRecord:\n    pass\n",
        "catalog/billing/__init__.py": "",
        "catalog/schema_notes.py": "class SparePart:\n    pass\n",
        "catalog/usage.py": "from catalog.models.order import OrderRecord\n",
        "tests/test_order.py": "class OrderRecord:\n    pass\n",
        "tests/test_widget.py": "class Widget:\n    pass\n",
        "migrations/0001_orders.sql": "CREATE TABLE orders (\n  id INTEGER\n);\n",
        "README.md": "# Catalog\n\nTracks workshop orders.\n",
    })
    try:
        from packages.retrieval.index_retrieval import search_index_keyword as search
        symbol = search("synth", "Where is OrderRecord defined?", index, limit=8)
        assert _rank(symbol, "catalog/models/order.py") == 0 or (
            _rank(symbol, "catalog/models/order.py") < _rank(symbol, "tests/test_order.py")
        )
        assert _rank(symbol, "catalog/models/order.py") < _rank(symbol, "tests/test_order.py")
        label, insufficient, _note = _confidence(symbol, "Where is OrderRecord defined?")
        assert label == "high"
        assert insufficient is False

        only_test = search("synth", "Where is Widget defined?", index, limit=8)
        assert _rank(only_test, "tests/test_widget.py") is not None
        label, insufficient, note = _confidence(only_test, "Where is Widget defined?")
        assert label == "low"
        assert insufficient is False
        assert "matching definition" in note

        model = search("synth", "Where is the OrderRecord model defined?", index, limit=8)
        assert _rank(model, "catalog/models/order.py") < _rank(model, "tests/test_order.py")
        label, insufficient, _note = _confidence(model, "Where is the OrderRecord model defined?")
        assert label == "high"
        assert insufficient is False

        unrelated = search("synth", "Where is the primary data model or schema defined?", index, limit=8)
        if _rank(unrelated, "catalog/schema_notes.py") is not None:
            label, insufficient, note = _confidence(
                unrelated, "Where is the primary data model or schema defined?",
            )
            assert label == "low"
            assert insufficient is False
            assert "model definition" in note

        schema = search("synth", "Where is the orders database schema defined?", index, limit=8)
        assert _rank(schema, "migrations/0001_orders.sql") is not None
        label, insufficient, _note = _confidence(schema, "Where is the orders database schema defined?")
        assert label == "high"
        assert insufficient is False

        nested = search("synth", "Where is InvoiceRecord defined?", index, limit=8)
        assert _rank(nested, "catalog/billing/invoice.py") == 0
        overview = search("synth", "What does this repository do?", index, limit=8)
        assert _rank(overview, "README.md") == 0
    finally:
        os.unlink(db)
        tmp.cleanup()


def test_synthetic_development_benchmark_metrics():
    """Category metrics for this file's fixtures. Not a held-out score."""
    from packages.retrieval.index_retrieval import search_index_keyword

    index, db, tmp = _index({
        "pyproject.toml": (
            "[project]\nname = 'desk'\n\n[project.scripts]\n"
            "desk = 'desk.worker:run'\n"
        ),
        "desk/__init__.py": "",
        "desk/__main__.py": "from desk.worker import run\n",
        "desk/worker.py": "def run():\n    return 1\n",
        "catalog/__init__.py": "",
        "catalog/models.py": "class OrderRecord:\n    pass\n",
        "tests/test_order.py": "class OrderRecord:\n    pass\n",
        "README.md": "# Desk\n\nA workshop catalog.\n",
    })
    cases = [
        ("application_entry", "Where is the application's entry point?", None, "low"),
        ("entry_effect", Q_EFFECT, "desk/worker.py", "high"),
        ("symbol_definition", "Where is OrderRecord defined?", "catalog/models.py", "high"),
        ("overview", "What does this repository do?", "README.md", "high"),
        ("general_retrieval", "How is billing calculated?", None, None),
    ]
    try:
        positives = []
        high_miss = 0
        wrong_top = 0
        for kind, query, expected, expected_conf in cases:
            if expected is None and expected_conf is None:
                continue
            hits = search_index_keyword("synth", query, index, limit=5)
            found = _rank(hits, expected) if expected else None
            rank = None if found is None else found + 1
            label, _insufficient, _note = _confidence(hits, query)
            if expected is not None:
                positives.append((kind, rank))
                if rank != 1:
                    wrong_top += 1
                if label == "high" and (rank is None or rank > 5):
                    high_miss += 1
            if expected_conf is not None:
                assert label == expected_conf, (kind, label, _note)
        recall = {}
        for cutoff in (1, 3, 5):
            hits_at = [1 for _kind, rank in positives if rank is not None and rank <= cutoff]
            recall[cutoff] = len(hits_at) / len(positives)
        reciprocal = [1 / rank if rank else 0 for _kind, rank in positives]
        assert recall[1] == 1.0
        assert recall[5] == 1.0
        assert sum(reciprocal) / len(reciprocal) == 1.0
        assert high_miss == 0
        assert wrong_top == 0
        # The ambiguous entry question is measured separately: both launchers
        # are retrieved and confidence stays low.
        entry_hits = search_index_keyword(
            "synth", "Where is the application's entry point?", index, limit=5,
        )
        assert _rank(entry_hits, "desk/__main__.py") is not None
        assert _rank(entry_hits, "desk/worker.py") is not None
    finally:
        os.unlink(db)
        tmp.cleanup()
