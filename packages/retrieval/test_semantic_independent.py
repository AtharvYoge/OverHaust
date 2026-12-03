"""Independent semantic retrieval for a candidate with no lexical overlap.

The unit test uses a fake embedding provider so CI does not download a model.
The integration test runs only when the local model is already cached.
"""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.memory.memory_store import MemoryStore
from packages.retrieval.embedding_store import EmbeddingStore
from packages.retrieval.embeddings import EmbeddingUnavailable, FastEmbedProvider
from packages.retrieval.index_retrieval import (
    _operation_coverage,
    search_index_hybrid,
    search_index_keyword,
    search_index_semantic_independent,
)
from services.ingestion.index_store import ProjectIndexStore


QUERY = "where are invoices created and saved"


class _OrthogonalProvider:
    """The sale-ledger text is the only document near the query vector."""

    model_id = "mock-independent"
    calls = 0
    document_calls = 0

    @property
    def is_available(self) -> bool:
        return True

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        _OrthogonalProvider.calls += len(texts)
        for text in texts:
            if text != QUERY:
                _OrthogonalProvider.document_calls += 1
        out = []
        for text in texts:
            if "persist_row" in text or text == QUERY:
                out.append([1.0, 0.0])
            else:
                out.append([0.0, 1.0])
        return out

    def embed_query(self, query: str) -> List[float]:
        return self.embed_texts([query])[0]


class _ConnectedProvider:
    """Only the source caller is semantically near the request."""

    model_id = "mock-connected"

    @property
    def is_available(self) -> bool:
        return True

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        return [
            [1.0, 0.0] if "create_record" in text or text == "where does a ledger record go" else [0.0, 1.0]
            for text in texts
        ]

    def embed_query(self, query: str) -> List[float]:
        return self.embed_texts([query])[0]


def _ledger_index(db_path: str):
    root = Path(tempfile.mkdtemp())
    ledger = root / "app" / "ledger"
    ledger.mkdir(parents=True)
    (ledger / "ledger.py").write_text(
        "def commit_ledger(row):\n"
        "    \"\"\"Records a completed sale and writes the ledger row.\"\"\"\n"
        "    return persist_row(row)\n"
    )
    keys = root / "app" / "security"
    keys.mkdir(parents=True)
    (keys / "keys.py").write_text(
        "def saved_api_key(name):\n"
        "    \"\"\"Returns a saved API key.\"\"\"\n"
        "    return name\n"
    )
    store = MemoryStore(db_path)
    store.add_project("ledger", "Ledger", "", str(root))
    index, _ = ProjectIndexStore(store).sync_project("ledger", str(root))
    return store, index, root


def _symbols(hits):
    return [
        (hit.memory.get("metadata") or {}).get("symbol_name") or ""
        for hit in hits
    ]


def _connected_index(db_path: str):
    root = Path(tempfile.mkdtemp())
    app = root / "app"
    app.mkdir()
    (app / "handler.py").write_text(
        "from app.store import persist_row\n\n"
        "def create_record(row):\n"
        "    return persist_row(row)\n"
    )
    (app / "store.py").write_text(
        "def persist_row(row):\n"
        "    return row\n"
    )
    store = MemoryStore(db_path)
    store.add_project("connected", "Connected", "", str(root))
    index, _ = ProjectIndexStore(store).sync_project("connected", str(root))
    return store, index, root


def test_lexical_search_misses_the_unrelated_name():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        db = handle.name
    root = None
    try:
        _store, index, root = _ledger_index(db)
        hits = search_index_keyword("ledger", QUERY, index, limit=8)
        assert "commit_ledger" not in _symbols(hits)
        assert "saved_api_key" in _symbols(hits)
    finally:
        os.unlink(db)
        if root:
            import shutil
            shutil.rmtree(root, ignore_errors=True)


def test_independent_semantic_recovers_a_zero_lexical_candidate():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        db = handle.name
    root = None
    try:
        store, index, root = _ledger_index(db)
        provider = _OrthogonalProvider()
        hits = search_index_semantic_independent(
            "ledger", QUERY, index, limit=5, provider=provider, memory_store=store,
        )
        symbols = _symbols(hits)
        assert symbols[0] == "commit_ledger"
        assert "saved_api_key" not in symbols[:1]
        fused = search_index_hybrid(
            "ledger", QUERY, index, limit=5, provider=provider, memory_store=store,
        )
        assert "commit_ledger" in _symbols(fused)
        again = EmbeddingStore(store).list_for_project("ledger", provider.model_id)
        before = _OrthogonalProvider.document_calls
        search_index_semantic_independent(
            "ledger", QUERY, index, limit=5, provider=provider, memory_store=store,
        )
        assert _OrthogonalProvider.document_calls == before
        assert len(again) == len(
            EmbeddingStore(store).list_for_project("ledger", provider.model_id)
        )
    finally:
        os.unlink(db)
        if root:
            import shutil
            shutil.rmtree(root, ignore_errors=True)


def test_vectors_do_not_cross_projects():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        db = handle.name
    root = None
    try:
        store, index, root = _ledger_index(db)
        provider = _OrthogonalProvider()
        search_index_semantic_independent(
            "ledger", QUERY, index, limit=5, provider=provider, memory_store=store,
        )
        assert EmbeddingStore(store).list_for_project("other", provider.model_id) == []
    finally:
        os.unlink(db)
        if root:
            import shutil
            shutil.rmtree(root, ignore_errors=True)


def test_overloaded_symbols_keep_distinct_cached_embeddings(tmp_path):
    class CountingProvider:
        model_id = "counting-overloads"
        is_available = True
        document_calls = 0

        def embed_query(self, _query):
            return [1.0, 0.0]

        def embed_texts(self, texts):
            self.document_calls += len(texts)
            return [[1.0, 0.0] for _ in texts]

    symbols = [
        SimpleNamespace(name="parse", kind="function", line=1, excerpt="parse text"),
        SimpleNamespace(name="parse", kind="function", line=8, excerpt="parse bytes"),
    ]
    index = SimpleNamespace(
        files=[SimpleNamespace(path="src/parser.py", symbols=symbols)],
        indexed_at="stable",
    )
    store = MemoryStore(str(tmp_path / "overloads.db"))
    store.add_project("overloads", "Overloads", "", str(tmp_path))
    provider = CountingProvider()

    def search():
        return search_index_semantic_independent(
            "overloads", "where is parsing implemented", index,
            limit=5, provider=provider, memory_store=store,
        )

    assert len(search()) == 2
    assert provider.document_calls == 2
    assert len(EmbeddingStore(store).list_for_project("overloads", provider.model_id)) == 2
    search()
    assert provider.document_calls == 2

    symbols[1].excerpt = "parse binary bytes"
    search()
    assert provider.document_calls == 3
    assert len(EmbeddingStore(store).list_for_project("overloads", provider.model_id)) == 2


def test_connected_callee_stays_with_a_semantic_parent_inside_the_pool():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        db = handle.name
    root = None
    try:
        store, index, root = _connected_index(db)
        hits = search_index_hybrid(
            "connected", "where does a ledger record go", index, limit=2,
            provider=_ConnectedProvider(), memory_store=store,
        )
        assert _symbols(hits) == ["create_record", "persist_row"]
        assert hits[0].score >= 0.15  # fused scores use the downstream relevance scale
        callee = hits[1]
        assert any(
            reason == "verified call from app/handler.py:create_record"
            for reason in callee.reasons
        )
    finally:
        os.unlink(db)
        if root:
            import shutil
            shutil.rmtree(root, ignore_errors=True)


def test_operation_coverage_distinguishes_requested_work():
    assert _operation_coverage("where is a record created and saved", "insertRecord") == 1
    assert _operation_coverage("where is a record created and saved", "writeRecord") == 1
    assert _operation_coverage("where is input validated", "checkInput") == 1
    assert _operation_coverage("where are errors handled", "rejectInput") == 1
    assert _operation_coverage("where is a record created", "rejectInput") == 0


def _local_model_ready() -> bool:
    os.environ["OVERHAUST_EMBEDDING_DOWNLOAD"] = "0"
    try:
        return FastEmbedProvider("BAAI/bge-small-en-v1.5").is_available
    except EmbeddingUnavailable:
        return False


@pytest.mark.skipif(not _local_model_ready(), reason="local embedding model is not cached")
def test_cached_model_ranks_the_zero_lexical_symbol():
    os.environ["OVERHAUST_EMBEDDING_DOWNLOAD"] = "0"
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as handle:
        db = handle.name
    root = None
    try:
        store, index, root = _ledger_index(db)
        provider = FastEmbedProvider("BAAI/bge-small-en-v1.5")
        lexical = _symbols(search_index_keyword("ledger", QUERY, index, limit=8))
        assert "commit_ledger" not in lexical
        hits = search_index_semantic_independent(
            "ledger", QUERY, index, limit=5, provider=provider, memory_store=store,
        )
        assert "commit_ledger" in _symbols(hits)
    finally:
        os.unlink(db)
        if root:
            import shutil
            shutil.rmtree(root, ignore_errors=True)
