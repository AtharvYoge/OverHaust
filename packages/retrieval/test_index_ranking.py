"""Tests for intent-aware index ranking and retrieval quality."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.memory.memory_store import MemoryStore
from services.ingestion.index_store import ProjectIndexStore
from packages.retrieval.index_retrieval import (
    score_index_record,
    search_index_keyword,
    search_index_records,
)
from packages.context.relevance import ScoredMemory
from packages.retrieval.index_ranking import (
    adjust_index_score,
    detect_query_intent,
    flow_seed_score,
    is_generic_symbol,
    hybrid_weights_for_query,
)
from packages.retrieval.test_fixtures import make_sample_orders_retrieval_tree


def _top_symbol_or_path(hits):
    if not hits:
        return "", ""
    meta = hits[0].memory.get("metadata") or {}
    return meta.get("symbol_name") or "", meta.get("file_path") or ""


def _setup_retrieval_index(db_path: str):
    tmp = tempfile.mkdtemp()
    root = Path(tmp)
    make_sample_orders_retrieval_tree(root)
    store = MemoryStore(db_path)
    store.add_project("sample_orders-rank", "SampleOrders Rank", "", str(root))
    idx_store = ProjectIndexStore(store)
    index, _ = idx_store.sync_project("sample_orders-rank", str(root))
    return store, index, str(root), tmp


def _hit_labels(hits):
    labels = []
    for h in hits:
        meta = h.memory.get("metadata") or {}
        sym = meta.get("symbol_name") or ""
        path = meta.get("file_path") or ""
        labels.append(sym or path)
    return labels


def test_generic_symbol_penalty_unit():
    assert is_generic_symbol("copyWith", "lib/theme/app_theme.dart")
    assert is_generic_symbol("registerWith", "lib/generated/plugin_registrant.dart")
    assert is_generic_symbol("AppThemeMode", "lib/theme/app_theme.dart")
    assert is_generic_symbol("GeneratedPluginRegistrant", "lib/generated/plugin_registrant.dart")
    assert not is_generic_symbol("generateKOT", "src/kitchen/kot_generator.ts")


def test_detect_flow_intent():
    intent = detect_query_intent("How does a food order reach the kitchen?")
    assert intent.flow is True
    assert "order" in intent.domain_terms or "food" in intent.domain_terms


def test_kot_query_prefers_generator():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as t:
        db = t.name
    tmp = None
    try:
        _, index, _, tmp = _setup_retrieval_index(db)
        hits = search_index_keyword("sample_orders-rank", "Where is the KOT generated?", index, limit=8)
        labels = _hit_labels(hits)
        assert labels
        assert not any("copyWith" in l or "registerWith" in l for l in labels[:3])
        top_sym, top_path = _top_symbol_or_path(hits)
        assert "generateKOT" in top_sym or "kot_generator" in top_path
    finally:
        os.unlink(db)
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


def test_order_flow_to_kitchen():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as t:
        db = t.name
    tmp = None
    try:
        _, index, _, tmp = _setup_retrieval_index(db)
        hits = search_index_keyword(
            "sample_orders-rank",
            "How does a food order reach the kitchen?",
            index,
            limit=8,
        )
        labels = _hit_labels(hits)
        assert not any("marketing" in l or "app_theme" in l for l in labels[:3])
        assert any(
            "createOrder" in l or "notifyKitchen" in l or "kitchen" in l
            for l in labels[:4]
        )
    finally:
        os.unlink(db)
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


def test_after_order_placed():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as t:
        db = t.name
    tmp = None
    try:
        _, index, _, tmp = _setup_retrieval_index(db)
        hits = search_index_keyword(
            "sample_orders-rank",
            "What happens after an order is placed?",
            index,
            limit=8,
        )
        labels = _hit_labels(hits)
        assert not any("copyWith" in l or "registerWith" in l for l in labels[:3])
        assert any(
            "handleOrderPlaced" in l or "createOrder" in l or "order_service" in l
            for l in labels[:4]
        )
    finally:
        os.unlink(db)
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


def test_quikot_hardware():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as t:
        db = t.name
    tmp = None
    try:
        _, index, _, tmp = _setup_retrieval_index(db)
        hits = search_index_keyword(
            "sample_orders-rank",
            "How does the app communicate with QuiKOT hardware?",
            index,
            limit=8,
        )
        labels = _hit_labels(hits)
        assert not any(
            "AppThemeMode" in l or "registerWith" in l or "copyWith" in l
            for l in labels[:3]
        )
        assert any(
            "connectQuikotHardware" in l or "quikot" in l.lower()
            for l in labels[:4]
        )
    finally:
        os.unlink(db)
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


def test_weak_keyword_uses_semantic_weights():
    intent = detect_query_intent("How does ticket printing work in the kitchen area?")
    assert intent.flow
    w = hybrid_weights_for_query("How does ticket printing work?", [])
    assert w["semantic"] > w["keyword"]


@pytest.mark.embeddings
def test_weak_keyword_semantic_boost():
    os.environ["OVERHAUST_EMBEDDINGS"] = "1"
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as t:
        db = t.name
    tmp = None
    try:
        store, index, _, tmp = _setup_retrieval_index(db)
        from packages.retrieval.embeddings import reset_embedding_provider
        reset_embedding_provider()
        hits = search_index_records(
            "sample_orders-rank",
            "ticket printing workflow for kitchen orders",
            index,
            limit=5,
            memory_store=store,
        )
        labels = _hit_labels(hits)
        assert labels
        assert not any("registerWith" in l or "copyWith" in l for l in labels[:2])
    finally:
        os.environ.pop("OVERHAUST_EMBEDDINGS", None)
        from packages.retrieval.embeddings import reset_embedding_provider
        reset_embedding_provider()
        os.unlink(db)
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


def test_entry_query_ranks_core_file_above_test_file():
    query = "where does the application start"
    intent = detect_query_intent(query)
    core, _core_reasons = adjust_index_score(
        query,
        intent,
        "src/main.ts",
        "main",
        5.0,
        ["keyword 'start'"],
        path_only_match=False,
    )
    test_score, test_reasons = adjust_index_score(
        query,
        intent,
        "src/test/main_test.ts",
        "main",
        5.0,
        ["keyword 'start'"],
        path_only_match=False,
    )
    assert core > test_score
    assert any("non-core" in reason for reason in test_reasons)


def test_flow_seed_prefers_service_over_test():
    query = "what is the execution flow after startup"
    core = ScoredMemory(
        memory={
            "metadata": {
                "file_path": "src/services/app.ts",
                "symbol_name": "start",
                "symbol_kind": "function",
                "record_type": "indexed_symbol",
            }
        },
        score=5.0,
        reasons=[],
    )
    test_hit = ScoredMemory(
        memory={
            "metadata": {
                "file_path": "src/test/app_test.ts",
                "symbol_name": "start",
                "symbol_kind": "function",
                "record_type": "indexed_symbol",
            }
        },
        score=5.0,
        reasons=[],
    )
    assert flow_seed_score(query, core) > flow_seed_score(query, test_hit)


def _indexed_text(path: str, rest: str = "") -> str:
    leading = path.replace("/", " ").replace("_", " ")
    return f"{leading} {rest}".strip()


def test_declared_symbol_outranks_an_importing_example():
    query = "Which file declares HarborEngine?"
    definition, definition_reasons = score_index_record(
        query,
        _indexed_text("packages/harbor_core/harbor_engine.py", "HarborEngine dispatch_cargo"),
        "packages/harbor_core/harbor_engine.py",
        symbol_name="HarborEngine",
        symbol_kind="class",
    )
    example, _example_reasons = score_index_record(
        query,
        _indexed_text("examples/sample_dispatch.py", "sample harbor_core.harbor_engine"),
        "examples/sample_dispatch.py",
    )
    assert definition > example
    assert any("exact definition" in reason for reason in definition_reasons)


def test_test_query_ranks_the_test_above_the_definition():
    query = "Where is HarborEngine tested?"
    definition, _ = score_index_record(
        query,
        _indexed_text("packages/harbor_core/harbor_engine.py", "HarborEngine dispatch_cargo"),
        "packages/harbor_core/harbor_engine.py",
        symbol_name="HarborEngine",
        symbol_kind="class",
    )
    test_score, test_reasons = score_index_record(
        query,
        _indexed_text(
            "tests/test_harbor_engine.py",
            "test_dispatch_cargo harbor_core.harbor_engine",
        ),
        "tests/test_harbor_engine.py",
    )
    assert test_score > definition
    assert any("requested test" in reason for reason in test_reasons)
    assert not any("non-core" in reason for reason in test_reasons)


def test_example_query_prefers_the_example_file():
    query = "Show an example of using HarborEngine."
    definition, _ = score_index_record(
        query,
        _indexed_text("packages/harbor_core/harbor_engine.py", "HarborEngine"),
        "packages/harbor_core/harbor_engine.py",
        symbol_name="HarborEngine",
        symbol_kind="class",
    )
    example, example_reasons = score_index_record(
        query,
        _indexed_text("examples/sample_dispatch.py", "sample harbor_core.harbor_engine"),
        "examples/sample_dispatch.py",
    )
    assert example > definition
    assert any("requested example" in reason for reason in example_reasons)


def test_documented_query_prefers_the_usage_doc():
    query = "Where is HarborEngine usage documented?"
    definition, _ = score_index_record(
        query,
        _indexed_text("packages/harbor_core/harbor_engine.py", "HarborEngine"),
        "packages/harbor_core/harbor_engine.py",
        symbol_name="HarborEngine",
        symbol_kind="class",
    )
    doc, doc_reasons = score_index_record(
        query,
        _indexed_text("docs/usage.md"),
        "docs/usage.md",
    )
    assert doc > definition
    assert any("requested documentation" in reason for reason in doc_reasons)


def test_organization_query_prefers_the_matching_document():
    query = "How is the harbor management system organized?"
    doc, doc_reasons = score_index_record(
        query,
        _indexed_text("docs/harbor_management.md"),
        "docs/harbor_management.md",
    )
    source, _ = score_index_record(
        query,
        _indexed_text("packages/harbor_core/harbor_engine.py", "HarborEngine"),
        "packages/harbor_core/harbor_engine.py",
        symbol_name="HarborEngine",
        symbol_kind="class",
    )
    assert doc > source
    assert any("repository organization" in reason for reason in doc_reasons)


def test_plugin_query_prefers_the_plugin_file():
    query = "Where does the weather plugin integrate with HarborEngine?"
    plugin, plugin_reasons = score_index_record(
        query,
        _indexed_text("plugins/weather/bridge.py", "WeatherBridge harbor_core.harbor_engine"),
        "plugins/weather/bridge.py",
        symbol_name="WeatherBridge",
        symbol_kind="class",
    )
    definition, _ = score_index_record(
        query,
        _indexed_text("packages/harbor_core/harbor_engine.py", "HarborEngine"),
        "packages/harbor_core/harbor_engine.py",
        symbol_name="HarborEngine",
        symbol_kind="class",
    )
    assert plugin > definition
    assert any("requested plugin" in reason for reason in plugin_reasons)


def test_a_subject_named_test_is_not_a_test_request():
    from packages.retrieval.index_ranking import query_source_preference

    query = "what does OverhaustAgent.get_relevant_context call in the dart flow test?"
    assert query_source_preference(query) == ""
    assert query_source_preference("Where is HarborEngine tested?") == "test"
    assert query_source_preference("Which test verifies DispatchCargo?") == "test"


def test_unrelated_name_does_not_score_a_core_symbol():
    score, reasons = score_index_record(
        "Does this project include a VulkanTideRenderer?",
        _indexed_text("packages/harbor_core/harbor_engine.py", "HarborEngine"),
        "packages/harbor_core/harbor_engine.py",
        symbol_name="HarborEngine",
        symbol_kind="class",
    )
    assert score == 0.0
    assert reasons == []


def test_definition_match_requires_the_whole_name():
    from packages.retrieval.index_ranking import symbol_matches_subject

    assert symbol_matches_subject("HarborLedger", ["Harbor"], exact=True) is False
    assert symbol_matches_subject("CommercialDocument", ["document"]) is True
    assert symbol_matches_subject("HarborLedger", ["HarborLedger"]) is True
    assert symbol_matches_subject("order_record", ["OrderRecord"], exact=True) is True
