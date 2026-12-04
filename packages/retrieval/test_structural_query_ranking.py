"""Regression tests for entry-point, schema, and repository-overview ranking.

The fixture is synthetic. It mirrors a known invoice retrieval failure mode: entry files,
a domain model, a SQL migration, and a README are indexed, while
``/application/`` helpers and ``*Repository`` symbols share incidental tokens.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.memory.memory_store import MemoryStore
from packages.retrieval.index_retrieval import search_index_keyword
from services.ingestion.index_store import ProjectIndexStore

Q_ENTRY = "Where is the application's entry point?"
Q_STARTUP = "What does changing the application entry point affect?"
Q_SCHEMA = "Where is the primary commercial-document object/schema defined?"
Q_OVERVIEW = "What does this repository do?"

MAIN_RS = "src-tauri/src/main.rs"
MAIN_TSX = "src/main.tsx"
LIB_RS = "src-tauri/src/lib.rs"
MODEL_TS = "src/modules/documents/domain/model.ts"
MIGRATION_SQL = "src-tauri/migrations/0005_documents.sql"
README = "README.md"
APPLICATION_SERVICE = "src/modules/company/application/company-service.ts"
REPOSITORY_FILE = "src/modules/company/data/company-repository.ts"
POINTER_FILE = "src/geometry/pointer.ts"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _build_index():
    tmp = tempfile.mkdtemp()
    root = Path(tmp)
    _write(root, MAIN_RS, "fn main() {\n}\n")
    _write(root, MAIN_TSX, "import { createRoot } from 'react-dom/client';\n")
    _write(
        root,
        LIB_RS,
        "pub fn prepare_storage() {}\n"
        "pub fn create_main_window() {}\n"
        "pub fn run() {}\n",
    )
    _write(
        root,
        MODEL_TS,
        "\n".join(
            f"export interface {name} {{ id: string; }}"
            for name in (
                "CommercialDocument",
                "DocumentAdvance",
                "DocumentDraftInput",
                "DocumentLine",
                "DocumentListItem",
                "DocumentSearch",
                "DocumentStatus",
                "DocumentTotals",
            )
        )
        + "\n",
    )
    _write(
        root,
        MIGRATION_SQL,
        "CREATE TABLE documents (\n  id TEXT PRIMARY KEY\n);\n",
    )
    _write(
        root,
        README,
        "# Desk app\n\nQuotations and invoices for a workshop.\n",
    )
    _write(
        root,
        APPLICATION_SERVICE,
        "export interface CompanyClock { now(): number; }\n"
        "export interface CompanyService { load(): void; }\n"
        "export function audit() { return true; }\n",
    )
    _write(
        root,
        "src/modules/company/application/company-service.test.ts",
        "export function expect() { return true; }\n"
        "export function gstin() { return true; }\n"
        "export function setup() { return true; }\n",
    )
    _write(
        root,
        REPOSITORY_FILE,
        "export interface CompanyRepository { load(): void; }\n"
        "export function createCompanyRepository() { return {}; }\n",
    )
    _write(
        root,
        POINTER_FILE,
        "export function pointerPath(x: number) { return x; }\n",
    )
    db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    db.close()
    store = MemoryStore(db.name)
    store.add_project("desk", "Desk", "", str(root))
    index, _ = ProjectIndexStore(store).sync_project("desk", str(root))
    return index, db.name, tmp


def _hits(index, query, limit=50):
    return search_index_keyword("desk", query, index, limit=limit)


def _rank(hits, path=None, symbol=None):
    for index, hit in enumerate(hits):
        meta = hit.memory.get("metadata") or {}
        if path is not None and meta.get("file_path") != path:
            continue
        if symbol is not None and meta.get("symbol_name") != symbol:
            continue
        return index
    return None


def _paths(hits):
    found = []
    for hit in hits:
        path = (hit.memory.get("metadata") or {}).get("file_path") or ""
        if path and path not in found:
            found.append(path)
    return found


def _symbols(hits):
    names = []
    for hit in hits:
        name = (hit.memory.get("metadata") or {}).get("symbol_name") or ""
        if name:
            names.append(name)
    return names


def test_entry_point_outranks_application_directory():
    index, db, tmp = _build_index()
    try:
        hits = _hits(index, Q_ENTRY)
        main_rs = _rank(hits, path=MAIN_RS)
        main_tsx = _rank(hits, path=MAIN_TSX)
        application = _rank(hits, path=APPLICATION_SERVICE)
        assert main_rs is not None
        assert main_tsx is not None
        assert application is None or main_rs < application
        assert application is None or main_tsx < application
    finally:
        os.unlink(db)
        shutil.rmtree(tmp, ignore_errors=True)


def test_startup_query_surfaces_lib_and_create_main_window():
    index, db, tmp = _build_index()
    try:
        hits = _hits(index, Q_STARTUP, limit=8)
        assert _rank(hits, path=LIB_RS) is not None
        assert _rank(hits, symbol="create_main_window") is not None
    finally:
        os.unlink(db)
        shutil.rmtree(tmp, ignore_errors=True)


def test_schema_query_keeps_model_and_migration_in_top_eight():
    index, db, tmp = _build_index()
    try:
        hits = _hits(index, Q_SCHEMA, limit=8)
        paths = _paths(hits)
        assert MODEL_TS in paths
        assert MIGRATION_SQL in paths
        assert "CommercialDocument" in _symbols(hits)
    finally:
        os.unlink(db)
        shutil.rmtree(tmp, ignore_errors=True)


def test_repository_overview_prefers_readme():
    index, db, tmp = _build_index()
    try:
        hits = _hits(index, Q_OVERVIEW)
        readme = _rank(hits, path=README)
        repository = _rank(hits, path=REPOSITORY_FILE)
        assert readme is not None
        assert repository is None or readme < repository
    finally:
        os.unlink(db)
        shutil.rmtree(tmp, ignore_errors=True)


def test_point_substring_does_not_beat_entry_file():
    index, db, tmp = _build_index()
    try:
        hits = _hits(index, Q_ENTRY)
        entry = _rank(hits, path=MAIN_RS)
        pointer = _rank(hits, path=POINTER_FILE)
        assert entry is not None
        assert pointer is None or entry < pointer
    finally:
        os.unlink(db)
        shutil.rmtree(tmp, ignore_errors=True)
