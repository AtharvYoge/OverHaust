"""Child process for one benchmark question.

``OVERHAUST_DB_PATH`` and ``OVERHAUST_BENCH_ENTITLEMENTS`` are set by the
parent. This process imports the memory store only after binding that
database and that entitlements file. The retrieval query is the question
text. Gold files are not read here.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    database = os.environ.get("OVERHAUST_DB_PATH", "").strip()
    selected = os.environ.get("OVERHAUST_BENCH_ENTITLEMENTS", "").strip()
    workspace = os.environ.get("OVERHAUST_BENCH_WORKSPACE", "").strip()
    query = os.environ.get("OVERHAUST_BENCH_QUERY", "").strip()
    question_id = os.environ.get("OVERHAUST_BENCH_QUESTION_ID", "").strip()
    if not database or not selected or not workspace or not query or not question_id:
        _emit(_failure("missing_environment", "Isolated worker env is incomplete", question_id, query))
        return 2

    from benchmarks.open.isolate import authorization_for, bind_selected_entitlements, validate_database_path

    try:
        db_path = validate_database_path(database, Path(database).parent)
        entitlement_file = bind_selected_entitlements(selected)
    except Exception as exc:
        _emit(_failure("rejected", str(exc), question_id, query))
        return 2
    decision = authorization_for(entitlement_file, Path(workspace))
    if not decision["allowed"]:
        payload = _failure(decision["reason"], decision.get("message") or "", question_id, query)
        payload["database"] = str(db_path)
        payload["entitlements"] = str(entitlement_file)
        payload["project_id"] = decision.get("project_id")
        _emit(payload)
        return 2

    from packages.licensing.access import PaymentRequiredError
    from packages.memory.memory_store import MemoryStore
    import packages.memory.memory_store as memory_module
    from packages.context.agent_context import assemble_agent_context
    from packages.context.retrieval import search_project_knowledge_scored
    from packages.shared.config import get_context_search_limit
    from services.ingestion.index_store import ProjectIndexStore
    from services.ingestion.project_lifecycle import ensure_project_indexed

    store = MemoryStore(str(db_path))
    project_id = decision["project_id"]
    started = time.perf_counter()
    try:
        indexed = ensure_project_indexed(project_id, workspace, name=project_id, memory_store=store)
        loaded = ProjectIndexStore(store).load_index(project_id)
        indexing = _indexing_report(indexed, loaded) if loaded is not None else {
            "entry": "services.ingestion.project_lifecycle.ensure_project_indexed",
            "complete": False,
            "limitation": "Persisted index could not be reloaded",
            "files_dropped": None,
            "file_count": indexed.get("file_count"),
        }
    except PaymentRequiredError as exc:
        payload = _failure("payment_required", exc.payload.get("message", "payment_required"), question_id, query)
        payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
        _emit(payload)
        return 2
    except Exception as exc:
        payload = _failure("index_failed", str(exc), question_id, query)
        payload["indexing"] = {"complete": False, "limitation": str(exc), "files_dropped": None}
        payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
        _emit(payload)
        return 2

    try:
        scored = search_project_knowledge_scored(
            project_id, query, memory_store=store, limit=get_context_search_limit(),
        )
        ranked = _paths(scored)
    except Exception as exc:
        payload = _failure("retrieval_failed", str(exc), question_id, query)
        payload["indexing"] = indexing
        payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
        _emit(payload)
        return 2

    try:
        response = assemble_agent_context(project_id, query, memory_store=store)
    except Exception as exc:
        payload = _failure("assembly_failed", str(exc), question_id, query)
        payload["ranked_files"] = ranked
        payload["indexing"] = indexing
        payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
        _emit(payload)
        return 2

    delivered = []
    for item in response.relevant_files:
        path = item.get("path") or ""
        if path and path not in delivered:
            delivered.append(path)
    _emit({
        "ok": True,
        "error": None,
        "question_id": question_id,
        "query": query,
        "project_id": project_id,
        "ranked_files": ranked,
        "context_files": delivered,
        "confidence": response.confidence,
        "insufficient_evidence": bool(response.insufficient_evidence),
        "evidence_note": response.evidence_note or "",
        "context_text": response.context or "",
        "indexing": indexing,
        **_identity(store, memory_module, db_path, entitlement_file, project_id, started),
    })
    return 0


def _indexing_report(indexed: dict, loaded) -> dict:
    stats = getattr(loaded, "stats", None) or {}
    dropped = stats.get("files_dropped")
    limit = stats.get("file_limit")
    health = indexed.get("health") or {}
    issues = list(health.get("issues") or [])
    dropped_count = int(dropped or 0)
    complete = dropped_count == 0 and not issues and dropped is not None
    limitation = None
    if dropped is None:
        complete = False
        limitation = "Index did not report how many files were dropped"
    elif dropped_count:
        limitation = (
            f"Index truncated at {limit} files; {dropped_count} eligible files were not indexed."
        )
    elif issues:
        limitation = "Index health: " + ", ".join(issues)
    return {
        "entry": "services.ingestion.project_lifecycle.ensure_project_indexed",
        "mode": (indexed.get("sync") or {}).get("mode"),
        "file_count": indexed.get("file_count"),
        "files_dropped": None if dropped is None else dropped_count,
        "file_limit": limit,
        "complete": complete,
        "limitation": limitation,
        "health_ok": health.get("ok"),
    }


def _paths(scored) -> list:
    found = []
    for hit in scored:
        meta = hit.memory.get("metadata") or {}
        path = meta.get("file_path") or meta.get("source_ref") or ""
        if path and path not in found:
            found.append(path)
    return found


def _identity(store, memory_module, db_path, entitlement_file, project_id, started) -> dict:
    return {
        "database": str(Path(store.db_path).resolve()),
        "global_database": str(Path(memory_module.memory_store.db_path).resolve()),
        "entitlements": str(entitlement_file),
        "project_id": project_id,
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }


def _failure(error: str, message: str, question_id: str, query: str) -> dict:
    return {
        "ok": False,
        "error": error,
        "message": message,
        "evidence_note": message,
        "question_id": question_id,
        "query": query,
        "ranked_files": [],
        "context_files": [],
        "indexing": {"complete": False, "limitation": message or error},
    }


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
