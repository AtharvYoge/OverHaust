"""Child process for one isolated index. Environment is set by the parent.

``OVERHAUST_DB_PATH`` must already name the validated database. This process
imports the memory module only after that check, then constructs ``MemoryStore``
with the same path. It does not call ``get_memory_store()``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> int:
    database = os.environ.get("OVERHAUST_DB_PATH", "").strip()
    selected = os.environ.get("OVERHAUST_BENCH_ENTITLEMENTS", "").strip()
    workspace = os.environ.get("OVERHAUST_BENCH_WORKSPACE", "").strip()
    query = os.environ.get("OVERHAUST_BENCH_QUERY", "").strip()
    if not database or not selected or not workspace or not query:
        _emit({"ok": False, "error": "missing_environment", "message": "Isolated worker env is incomplete"})
        return 2

    from benchmarks.open.isolate import authorization_for, bind_selected_entitlements, validate_database_path

    try:
        db_path = validate_database_path(database, Path(database).parent)
        entitlement_file = bind_selected_entitlements(selected)
    except Exception as exc:
        _emit({"ok": False, "error": "rejected", "message": str(exc)})
        return 2
    decision = authorization_for(entitlement_file, Path(workspace))
    if not decision["allowed"]:
        _emit({
            "ok": False,
            "error": decision["reason"],
            "message": decision["message"],
            "project_id": decision["project_id"],
            "database": str(db_path),
            "entitlements": str(entitlement_file),
        })
        return 2

    from packages.licensing.access import PaymentRequiredError
    from packages.memory.memory_store import MemoryStore
    import packages.memory.memory_store as memory_module
    from services.ingestion.project_lifecycle import ensure_project_indexed
    from packages.context.retrieval import search_project_knowledge_scored

    store = MemoryStore(str(db_path))
    project_id = decision["project_id"]
    try:
        indexed = ensure_project_indexed(
            project_id,
            workspace,
            name=project_id,
            memory_store=store,
        )
        scored = search_project_knowledge_scored(
            project_id, query, memory_store=store, limit=8,
        )
    except PaymentRequiredError as exc:
        _emit({
            "ok": False,
            "error": "payment_required",
            "message": exc.payload.get("message", "payment_required"),
            "project_id": project_id,
            "database": str(store.db_path),
            "entitlements": str(entitlement_file),
        })
        return 2
    paths = []
    for hit in scored:
        meta = hit.memory.get("metadata") or {}
        found = meta.get("file_path") or meta.get("source_ref") or ""
        if found and found not in paths:
            paths.append(found)
    project = store.get_project(project_id)
    _emit({
        "ok": True,
        "project_id": project_id,
        "database": str(Path(store.db_path).resolve()),
        "global_database": str(Path(memory_module.memory_store.db_path).resolve()),
        "indexed_files": indexed.get("file_count"),
        "retrieved_files": paths,
        "project_root": (project or {}).get("root_path"),
        "entitlements": str(entitlement_file),
    })
    return 0


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
