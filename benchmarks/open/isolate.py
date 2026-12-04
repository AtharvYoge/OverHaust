"""Fail-closed database and entitlement selection for a benchmark run.

This module does not import the memory store. Indexing happens in a child
process whose ``OVERHAUST_DB_PATH`` is set to the validated file before
OverHaust is imported. The child passes that path to ``MemoryStore`` and
never calls ``get_memory_store()``.

The child does not create an entitlements file, grant Pro, or claim an empty
free-project slot. An explicit entitlements path must already exist and parse.
When Pro is already active, the product's normal authorization may record the
workspace in that selected file. A workspace that is not already the free
project, and is not covered by Pro, stops with ``payment_required``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from benchmarks.open.prepare import _overlaps_protected, production_db_paths

_REPO_ROOT = Path(__file__).resolve().parents[2]


class IsolationError(Exception):
    """The benchmark refused to open a database or an entitlements file."""


def validate_database_path(db_path: Optional[os.PathLike], db_dir: os.PathLike) -> Path:
    """Return the resolved SQLite path, or refuse.

    Symlinks are resolved before any containment check. A missing argument,
    a relative path, a directory, a production database, and any path that
    resolves outside the benchmark directory or into a protected directory
    are refused before SQLite is opened.
    """
    if db_path is None or str(db_path).strip() == "":
        raise IsolationError("Database path is required")
    raw = Path(db_path)
    if not raw.is_absolute():
        raise IsolationError("Database path must be absolute")
    directory = Path(db_dir)
    if not directory.is_absolute():
        raise IsolationError("Database directory must be absolute")
    dataset = _REPO_ROOT / "benchmarks" / "open"
    resolved_dir = directory.resolve()
    resolved = raw.resolve()
    if resolved in {item.resolve() for item in production_db_paths()}:
        raise IsolationError("Database path is a production database")
    if _overlaps_protected(resolved_dir, dataset) or _overlaps_protected(resolved.parent, dataset):
        raise IsolationError("Database path overlaps a protected path")
    if not resolved_dir.exists() or not resolved_dir.is_dir():
        raise IsolationError("Database directory does not exist")
    if not os.access(resolved_dir, os.W_OK | os.X_OK):
        raise IsolationError("Database directory is not writable")
    if resolved.is_dir():
        raise IsolationError("Database path must be a file path, not a directory")
    try:
        resolved.relative_to(resolved_dir)
    except ValueError as exc:
        raise IsolationError("Database path is outside the benchmark database directory") from exc
    return resolved


def validate_entitlements_file(path: Optional[os.PathLike] = None) -> Path:
    """Use an existing entitlements file. Never create one."""
    from packages.licensing.entitlements import entitlements_path

    target = Path(path).expanduser() if path is not None and str(path).strip() else entitlements_path()
    if not target.is_absolute():
        target = target.resolve()
    if not target.is_file():
        raise IsolationError("Entitlements file does not exist; refusing to create one")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise IsolationError("Entitlements file is malformed") from exc
    if not isinstance(data, dict) or "free_project_id" not in data or not isinstance(data.get("projects"), list):
        raise IsolationError("Entitlements file is malformed")
    return target.resolve()


def bind_selected_entitlements(path: os.PathLike) -> Path:
    """Point this process at the selected file and drop inherited overrides.

    ``OVERHAUST_ENTITLEMENTS_PATH`` and the pytest fallback are replaced after
    the file is validated. An inherited path cannot remain in effect.
    """
    chosen = validate_entitlements_file(path)
    os.environ["OVERHAUST_ENTITLEMENTS_PATH"] = str(chosen)
    os.environ.pop("OVERHAUST_PYTEST_ENTITLEMENTS_PATH", None)
    return chosen


def authorization_for(entitlements: Path, workspace: Path) -> Dict[str, Any]:
    """Read-only decision. Does not register a project or grant Pro."""
    from packages.licensing.access import PRO_PRICE, payment_required_payload
    from packages.licensing.entitlements import load, pro_active
    from packages.shared.project_id import get_project_id

    data = load(entitlements)
    project_id = get_project_id(str(workspace))
    if pro_active(data):
        return {"allowed": True, "reason": "pro", "project_id": project_id}
    if data.get("free_project_id") == project_id:
        return {"allowed": True, "reason": "free_project", "project_id": project_id}
    if not data.get("free_project_id"):
        return {
            "allowed": False,
            "reason": "open_free_slot",
            "project_id": project_id,
            "message": (
                "This benchmark will not claim the free project. "
                "Authorize the workspace in the selected entitlements file first, "
                f"or use an active Pro entitlement ({PRO_PRICE})."
            ),
        }
    payload = payment_required_payload(project_id)
    return {
        "allowed": False,
        "reason": "payment_required",
        "project_id": project_id,
        "message": payload["message"],
    }


def projects_blocked_without_pro(entitlements: Path, project_ids: Sequence[str]) -> list:
    """Project ids that the selected file does not already authorize."""
    from packages.licensing.entitlements import load, pro_active

    data = load(entitlements)
    if pro_active(data):
        return []
    free = data.get("free_project_id")
    return [item for item in project_ids if item != free]


def require_authorized_projects(entitlements: Path, project_ids: Sequence[str]) -> None:
    """Stop a multi-repository run that is not already covered by Pro.

    One free project does not cover the other repositories. This check is
    read-only: it does not claim the free slot and does not grant Pro.
    """
    from packages.licensing.access import PRO_PRICE

    blocked = projects_blocked_without_pro(entitlements, project_ids)
    if not blocked:
        return
    raise IsolationError(
        "Benchmark stopped before indexing. "
        f"{len(blocked)} of {len(project_ids)} projects are not covered by the "
        f"selected entitlement. Additional projects require Pro ({PRO_PRICE})."
    )


def run_isolated_index(
    *,
    db_path: os.PathLike,
    db_dir: os.PathLike,
    workspace: os.PathLike,
    entitlements: os.PathLike,
    query: str,
) -> Dict[str, Any]:
    """Index and search one workspace in a fresh process."""
    database = validate_database_path(db_path, db_dir)
    entitlement_file = validate_entitlements_file(entitlements)
    workspace_path = Path(workspace).resolve()
    if not workspace_path.is_dir():
        raise IsolationError("Workspace does not exist")
    decision = authorization_for(entitlement_file, workspace_path)
    if not decision["allowed"]:
        return {
            "ok": False,
            "error": decision["reason"],
            "message": decision["message"],
            "project_id": decision["project_id"],
            "database": str(database),
            "entitlements": str(entitlement_file),
        }
    env = os.environ.copy()
    env["OVERHAUST_DB_PATH"] = str(database)
    env["OVERHAUST_BENCH_ENTITLEMENTS"] = str(entitlement_file)
    env["OVERHAUST_ENTITLEMENTS_PATH"] = str(entitlement_file)
    env["OVERHAUST_EMBEDDINGS"] = "0"
    env["OVERHAUST_METER_PATH"] = str(Path(db_dir).resolve() / "meter.json")
    env.pop("OVERHAUST_PYTEST_ENTITLEMENTS_PATH", None)
    env["OVERHAUST_BENCH_WORKSPACE"] = str(workspace_path)
    env["OVERHAUST_BENCH_QUERY"] = query
    env["PYTHONPATH"] = str(_REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, "-m", "benchmarks.open.isolate_worker"],
        cwd=str(_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    payload = _parse_worker_output(completed.stdout)
    if completed.returncode != 0 and payload.get("ok") is not False:
        payload = {
            "ok": False,
            "error": "worker_failed",
            "message": (completed.stderr or completed.stdout or "worker failed").strip(),
            "database": str(database),
        }
    payload.setdefault("database", str(database))
    return payload


def _parse_worker_output(text: str) -> Dict[str, Any]:
    for line in reversed(text.splitlines()):
        candidate = line.strip()
        if candidate.startswith("{") and candidate.endswith("}"):
            loaded = json.loads(candidate)
            if isinstance(loaded, dict):
                return loaded
    raise IsolationError(text.strip() or "worker returned no result")
