"""Candidate generation from source excerpts and verified calls.

The expected files were chosen from the synthetic sources before the
assertions below were run against the modified ranker.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.retrieval.index_retrieval import _keyword_variants, search_index_keyword
from services.ingestion.project_indexer import ProjectIndexer


def _index(files: dict):
    root = Path(tempfile.mkdtemp())
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return ProjectIndexer().index_project(str(root), "candidates")


def _ranked(index, query, limit=8):
    hits = search_index_keyword("candidates", query, index, limit=limit)
    rows = []
    for hit in hits:
        meta = hit.memory.get("metadata") or {}
        rows.append((meta.get("file_path"), meta.get("symbol_name") or "", hit.score, hit.reasons))
    return rows


SHIPMENT = {
    "app/booking/booking.py": (
        "from app.warehouse.warehouse import store_cargo, insert_row\n\n"
        "def book_shipment(cargo):\n"
        "    \"\"\"Books a shipment and stores the accepted cargo.\"\"\"\n"
        "    store_cargo(cargo)\n"
        "    return insert_row(cargo)\n"
    ),
    "app/warehouse/warehouse.py": (
        "def store_cargo(cargo):\n"
        "    return cargo\n\n"
        "def insert_row(cargo):\n"
        "    return cargo\n"
    ),
    "app/security/keys.py": (
        "def saved_api_key(name):\n"
        "    \"\"\"Returns a saved API key.\"\"\"\n"
        "    return name\n"
    ),
    "app/labels/labels.py": (
        "# This file is the shipment booking system.\n"
        "def format_label(text):\n"
        "    return text\n"
    ),
    "app/billing/service.py": (
        "class OrderService:\n"
        "    def place(self, sku):\n"
        "        return sku\n"
    ),
    "app/legacy/service.py": (
        "class OrderService:\n"
        "    def place(self, sku):\n"
        "        return sku\n"
    ),
}


def test_inflection_does_not_invent_a_longer_word():
    assert "create" in _keyword_variants("created")
    assert "save" in _keyword_variants("saved")
    assert "pointer" not in _keyword_variants("point")


def test_body_evidence_and_verified_call_outrank_an_incidental_saved_key():
    index = _index(SHIPMENT)
    rows = _ranked(index, "where are shipments booked and stored")
    symbols = [symbol for _path, symbol, _score, _reasons in rows]
    assert "book_shipment" in symbols
    assert "store_cargo" in symbols
    assert "insert_row" in symbols
    assert "saved_api_key" not in symbols[:5]
    files = []
    for path, _symbol, _score, _reasons in rows:
        if path not in files:
            files.append(path)
    assert "app/booking/booking.py" in files[:5]
    assert "app/warehouse/warehouse.py" in files[:5]
    booking = next(row for row in rows if row[1] == "book_shipment")
    assert any(reason.startswith("keyword ") for reason in booking[3])
    linked = next(row for row in rows if row[1] == "insert_row")
    assert any(reason.startswith("verified call from ") for reason in linked[3])


def test_import_without_a_call_does_not_add_the_imported_symbol():
    index = _index({
        "app/api/handler.py": (
            "from app.warehouse.warehouse import insert_row\n\n"
            "def note_shipment(cargo):\n"
            "    \"\"\"Books a shipment and stores the accepted cargo.\"\"\"\n"
            "    return cargo\n"
        ),
        "app/warehouse/warehouse.py": (
            "def insert_row(cargo):\n"
            "    return cargo\n"
        ),
    })
    rows = _ranked(index, "where are shipments booked and stored")
    assert all(symbol != "insert_row" for _path, symbol, _score, _reasons in rows)


def test_exact_definition_still_leads():
    index = _index(SHIPMENT)
    rows = _ranked(index, "where is book_shipment defined")
    assert rows[0][1] == "book_shipment"


def test_same_name_in_another_package_stays_a_different_symbol():
    index = _index(SHIPMENT)
    rows = _ranked(index, "where is OrderService.place defined in billing")
    places = [row for row in rows if row[1] == "place"]
    assert places
    assert places[0][0] == "app/billing/service.py"


def test_a_misleading_comment_does_not_outrank_the_definition():
    index = _index(SHIPMENT)
    rows = _ranked(index, "where is book_shipment defined")
    symbols = [symbol for _path, symbol, _score, _reasons in rows]
    assert symbols[0] == "book_shipment"
    if "format_label" in symbols:
        assert symbols.index("book_shipment") < symbols.index("format_label")


def test_unrelated_feature_does_not_return_the_saved_key():
    index = _index(SHIPMENT)
    rows = _ranked(index, "where is the warp drive calibrated")
    assert all(symbol != "saved_api_key" for _path, symbol, _score, _reasons in rows)
