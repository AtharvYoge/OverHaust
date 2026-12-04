"""Request-scoped lexical reuse keeps ranking and falls back when embeddings fail."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.memory.memory_store import MemoryStore
from packages.retrieval.embeddings import EmbeddingUnavailable, FastEmbedProvider
from packages.retrieval.index_retrieval import (
    _index_tokens,
    lexical_request_scope,
    score_index_record,
    search_index_keyword,
    search_index_records,
)
from packages.retrieval.test_fixtures import make_sample_orders_retrieval_tree
from services.ingestion.index_store import ProjectIndexStore


def _index():
    root = Path(tempfile.mkdtemp())
    make_sample_orders_retrieval_tree(root)
    db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db.close()
    store = MemoryStore(db.name)
    store.add_project("reuse", "Reuse", "", str(root))
    index, _ = ProjectIndexStore(store).sync_project("reuse", str(root))
    return index


def _labels(hits):
    labels = []
    for hit in hits:
        meta = hit.memory.get("metadata") or {}
        labels.append((
            meta.get("file_path") or "",
            meta.get("symbol_name") or "",
            hit.score,
            list(hit.reasons),
        ))
    return labels


def test_request_reuses_identifier_tokens():
    with lexical_request_scope() as box:
        first = _index_tokens("NotifyKitchen")
        second = _index_tokens("harbor_engine")
        _index_tokens("NotifyKitchen")
    assert "notifykitchen" in first
    assert "notify" in first and "kitchen" in first
    assert "harborengine" in second
    assert "point" not in _index_tokens("pointer")
    assert set(box["tokens"]) == {"NotifyKitchen", "harbor_engine"}


def test_second_search_reuses_ranked_candidates():
    index = _index()
    query = "Where is the KOT generated?"
    alone = _labels(search_index_keyword("reuse", query, index, limit=8))
    calls = {"n": 0}
    original = score_index_record

    def counted(*args, **kwargs):
        calls["n"] += 1
        return original(*args, **kwargs)

    import packages.retrieval.index_retrieval as retrieval
    retrieval.score_index_record = counted
    try:
        with lexical_request_scope():
            first = search_index_keyword("reuse", query, index, limit=8)
            after_first = calls["n"]
            second = search_index_keyword("reuse", query, index, limit=8)
    finally:
        retrieval.score_index_record = original
    assert after_first > 0
    assert calls["n"] == after_first
    assert _labels(first) == _labels(second) == alone


def test_embedding_failure_keeps_lexical_results(monkeypatch):
    index = _index()
    import packages.retrieval.index_retrieval as retrieval

    monkeypatch.setattr(retrieval, "embeddings_enabled", lambda: True)

    def unavailable(*args, **kwargs):
        raise EmbeddingUnavailable("Could not load embedding model test-model")

    monkeypatch.setattr(retrieval, "search_index_hybrid", unavailable)
    lexical = search_index_keyword("reuse", "Where is the KOT generated?", index, limit=8)
    hybrid = search_index_records("reuse", "Where is the KOT generated?", index, limit=8)
    assert _labels(hybrid) == _labels(lexical)
    assert hybrid
    assert all("semantic" not in hit.retrieval_methods for hit in hybrid)


def test_failed_embedding_model_is_not_loaded_again(monkeypatch):
    import fastembed

    calls = {"n": 0}

    class MissingModel:
        def __init__(self, *args, **kwargs):
            calls["n"] += 1
            raise ValueError("Could not load model from any source")

    monkeypatch.setattr(fastembed, "TextEmbedding", MissingModel)
    provider = FastEmbedProvider("BAAI/bge-small-en-v1.5")
    assert provider.is_available is False
    assert provider.is_available is False
    assert calls["n"] == 1
    assert provider._unavailable == "Could not load embedding model BAAI/bge-small-en-v1.5"
