"""Request-scoped lexical reuse keeps ranking."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.memory.memory_store import MemoryStore
from packages.retrieval.index_retrieval import (
    _index_tokens,
    lexical_request_scope,
    score_index_record,
    search_index_keyword,
)
from packages.retrieval.test_fixtures import make_labkot_retrieval_tree
from services.ingestion.index_store import ProjectIndexStore


def _index():
    root = Path(tempfile.mkdtemp())
    make_labkot_retrieval_tree(root)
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
