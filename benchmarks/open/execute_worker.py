"""Child process for one benchmark question.

``OVERHAUST_DB_PATH`` and ``OVERHAUST_BENCH_ENTITLEMENTS`` are set by the
parent. This process imports the memory store only after binding that
database and that entitlements file. The retrieval query is the question
text. Gold files are not read here.
"""

from __future__ import annotations

import json
import os
import subprocess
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
    phases = _phases()
    pinned = os.environ.get("OVERHAUST_BENCH_PINNED_COMMIT", "").strip()
    allow_reindex = os.environ.get("OVERHAUST_BENCH_REINDEX", "").strip() == "1"
    phase_started = time.perf_counter()
    try:
        assessment = assess_persisted_index(store, project_id, Path(workspace), pinned)
        if assessment["reusable"]:
            indexing = assessment["indexing"]
        elif assessment["present"] and not allow_reindex:
            phases["index"] = _elapsed_ms(phase_started)
            payload = _failure("index_rejected", assessment["message"], question_id, query)
            payload["indexing"] = assessment["indexing"]
            payload["phases_ms"] = phases
            payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
            _emit(payload)
            return 2
        else:
            indexed = ensure_project_indexed(project_id, workspace, name=project_id, memory_store=store)
            loaded = ProjectIndexStore(store).load_index(project_id)
            indexing = _indexing_report(indexed, loaded) if loaded is not None else {
                "entry": "services.ingestion.project_lifecycle.ensure_project_indexed",
                "complete": False,
                "limitation": "Persisted index could not be reloaded",
                "files_dropped": None,
                "file_count": indexed.get("file_count"),
            }
        phases["index"] = _elapsed_ms(phase_started)
    except PaymentRequiredError as exc:
        phases["index"] = _elapsed_ms(phase_started)
        payload = _failure("payment_required", exc.payload.get("message", "payment_required"), question_id, query)
        payload["phases_ms"] = phases
        payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
        _emit(payload)
        return 2
    except Exception as exc:
        phases["index"] = _elapsed_ms(phase_started)
        payload = _failure("index_failed", str(exc), question_id, query)
        payload["indexing"] = {"complete": False, "limitation": str(exc), "files_dropped": None}
        payload["phases_ms"] = phases
        payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
        _emit(payload)
        return 2

    phase_started = time.perf_counter()
    try:
        scored = search_project_knowledge_scored(
            project_id, query, memory_store=store, limit=get_context_search_limit(),
        )
        ranked = _paths(scored)
        phases["retrieval"] = _elapsed_ms(phase_started)
    except Exception as exc:
        phases["retrieval"] = _elapsed_ms(phase_started)
        payload = _failure("retrieval_failed", str(exc), question_id, query)
        payload["indexing"] = indexing
        payload["phases_ms"] = phases
        payload.update(_identity(store, memory_module, db_path, entitlement_file, project_id, started))
        _emit(payload)
        return 2

    phase_started = time.perf_counter()
    try:
        response = assemble_agent_context(project_id, query, memory_store=store)
        phases["context_assembly"] = _elapsed_ms(phase_started)
    except Exception as exc:
        phases["context_assembly"] = _elapsed_ms(phase_started)
        payload = _failure("assembly_failed", str(exc), question_id, query)
        payload["ranked_files"] = ranked
        payload["indexing"] = indexing
        payload["phases_ms"] = phases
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
        "phases_ms": phases,
        "code_flow_included": bool(response.metrics.code_flow_included),
        **_identity(store, memory_module, db_path, entitlement_file, project_id, started),
    })
    return 0


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _phases() -> dict:
    return {
        "index": None,
        "retrieval": None,
        "context_assembly": None,
        "code_flow": None,
    }


def assess_persisted_index(store, project_id: str, workspace: Path, pinned_commit: str) -> dict:
    """Decide whether a persisted index can answer another question.

    A missing index is an initial build. A complete index is reused only when
    the project, checkout commit, extractor, file cap, and file bytes all
    match. This function never writes an index.
    """
    from packages.shared.config import embeddings_enabled, get_max_index_files
    from services.ingestion.index_store import ProjectIndexStore
    from services.ingestion.project_indexer import INDEX_EXTRACTOR_VERSION

    root = str(workspace.expanduser().resolve())
    index_store = ProjectIndexStore(store)
    loaded = index_store.load_index(project_id)
    if loaded is None:
        return {"present": False, "reusable": False, "message": "", "indexing": {}}

    reasons = []
    others = [item.get("id") for item in store.list_projects() if item.get("id") != project_id]
    if others:
        reasons.append("unexpected_project")
    if loaded.root_path != root:
        reasons.append("root_mismatch")
    if index_store.stored_extractor_version(project_id) != INDEX_EXTRACTOR_VERSION:
        reasons.append("extractor_mismatch")
    stats = loaded.stats or {}
    dropped = stats.get("files_dropped")
    if dropped is None or int(dropped) != 0:
        reasons.append("incomplete")
    stored_limit = stats.get("file_limit")
    if stored_limit != get_max_index_files():
        reasons.append("file_limit_mismatch")
    if embeddings_enabled():
        reasons.append("embeddings_enabled")
    head = _git_output(workspace, "rev-parse", "HEAD")
    if not pinned_commit or head != pinned_commit:
        reasons.append("commit_mismatch")
    if _git_output(workspace, "status", "--porcelain") != "":
        reasons.append("dirty_checkout")
    if "incomplete" not in reasons and loaded.root_path == root:
        diff = index_store.indexer.diff_project(loaded, root)
        if any(diff.get(name) for name in ("added", "modified", "deleted", "renamed")):
            reasons.append("source_drift")

    reusable = not reasons
    message = "Persisted index cannot be reused: " + ", ".join(reasons) if reasons else ""
    indexing = {
        "entry": "benchmarks.open.execute_worker.reuse_persisted_index",
        "mode": "reused" if reusable else "rejected",
        "reused": reusable,
        "file_count": len(loaded.files),
        "files_dropped": None if dropped is None else int(dropped),
        "file_limit": stored_limit,
        "complete": reusable,
        "limitation": message or None,
        "health_ok": reusable,
        "pinned_commit": head,
        "extractor_version": index_store.stored_extractor_version(project_id),
    }
    return {"present": True, "reusable": reusable, "message": message, "indexing": indexing}


def _git_output(workspace: Path, *args: str) -> str:
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    completed = subprocess.run(
        ["git", "-C", str(workspace), *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if completed.returncode != 0:
        return ""
    return (completed.stdout or "").strip()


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
