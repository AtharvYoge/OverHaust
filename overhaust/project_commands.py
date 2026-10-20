"""Register and refresh a project from the OverHaust CLI.

``init`` and ``index`` both delegate to
``services.ingestion.project_lifecycle.ensure_project_indexed``.
File walking, diffing, and persistence stay in the existing ingestion
path; this module only resolves the root and project id, then prints
the result.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Optional

# Letters, digits, dot, underscore, hyphen. Must start with a letter or digit
# so ids stay usable as stable keys.
_PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

INIT_NEXT_HINT = "overhaust connect cursor"


class ProjectCommandError(Exception):
    """A user-facing failure. ``exit_code`` is what the CLI returns."""

    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def is_valid_project_id(value: str) -> bool:
    return bool(_PROJECT_ID_RE.fullmatch(value))


def sanitize_project_id(raw: str) -> str:
    """Turn a folder name into a project id, or return ``""`` if nothing remains."""
    cleaned = raw.strip().lower()
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip(".-_")
    cleaned = cleaned[:128].strip(".-_")
    if is_valid_project_id(cleaned):
        return cleaned
    return ""


def default_project_id(root: Path) -> str:
    """Project id from the directory name. Already-valid names are kept as-is."""
    name = root.name
    if is_valid_project_id(name):
        return name
    sanitized = sanitize_project_id(name)
    if not sanitized:
        raise ProjectCommandError(
            f"could not derive a project id from folder name {name!r}; pass --project-id",
            exit_code=2,
        )
    return sanitized


def require_project_id(value: str) -> str:
    project_id = value.strip()
    if is_valid_project_id(project_id):
        return project_id
    raise ProjectCommandError(
        f"invalid project id {value!r}: use letters, numbers, '.', '_', or '-', "
        "starting with a letter or number",
        exit_code=2,
    )


def _is_git_root(path: Path) -> bool:
    """True when ``path`` is a git work tree (``.git`` directory or gitfile)."""
    return (path / ".git").exists()


def _require_directory(path: Path) -> None:
    if not path.exists():
        raise ProjectCommandError(f"path does not exist: {path}")
    if not path.is_dir():
        raise ProjectCommandError(f"not a directory: {path}")
    if not os.access(path, os.R_OK | os.X_OK):
        raise ProjectCommandError(f"cannot read directory: {path}")


def _resolve_existing_dir(path: Path) -> Path:
    try:
        resolved = path.expanduser().resolve()
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise ProjectCommandError(f"cannot resolve path {path}: {detail}") from exc
    _require_directory(resolved)
    return resolved


def detect_repository_root(start: Path) -> Path:
    """Walk parents for a ``.git`` entry. If none exists, return ``start``.

    ``start`` must already be an absolute directory.
    """
    for candidate in (start, *start.parents):
        if _is_git_root(candidate):
            return candidate
    return start


def resolve_root(root_override: Optional[str], *, cwd: Optional[Path] = None) -> Path:
    """Return the project root.

    ``--root`` is the project root itself. Without it, detection starts at
    the working directory and walks up to a git root.
    """
    if root_override is not None and root_override.strip():
        return _resolve_existing_dir(Path(root_override))
    start = cwd if cwd is not None else Path.cwd()
    return detect_repository_root(_resolve_existing_dir(start))


def check_db_writable() -> str:
    """Return the SQLite path after checking that its parent can be created."""
    from packages.shared.config import get_db_path

    db = Path(get_db_path()).expanduser()
    parent = db.parent
    if parent.exists() and not parent.is_dir():
        raise ProjectCommandError(f"database directory is not a directory: {parent}")
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except PermissionError as exc:
        raise ProjectCommandError(
            f"no write access to database directory {parent}"
        ) from exc
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise ProjectCommandError(
            f"cannot create database directory {parent}: {detail}"
        ) from exc
    if not os.access(parent, os.W_OK | os.X_OK):
        raise ProjectCommandError(f"no write access to database directory {parent}")
    if db.exists() and db.is_dir():
        raise ProjectCommandError(f"database path is a directory: {db}")
    if db.exists() and not os.access(db, os.W_OK):
        raise ProjectCommandError(f"no write access to database {db}")
    return str(db)


def lookup_registered_project_id(root: Path, memory_store=None) -> Optional[str]:
    """Return the project id already registered at exactly ``root``.

    Nested matches are ignored so a subdirectory is not silently retargeted
    onto a parent project.
    """
    from packages.memory.memory_store import get_memory_store
    from services.ingestion.index_store import ProjectIndexStore

    store = memory_store if memory_store is not None else get_memory_store()
    index_store = ProjectIndexStore(store)
    owner = index_store.resolve_project_id(str(root))
    if not owner:
        return None
    registered = index_store.get_project_root(owner)
    if not registered:
        return None
    try:
        same = Path(registered).expanduser().resolve() == root.resolve()
    except OSError:
        return None
    return owner if same else None


def choose_project_id(
    root: Path,
    explicit: Optional[str],
    memory_store=None,
) -> str:
    if explicit is not None and explicit.strip():
        return require_project_id(explicit)
    if explicit is not None:
        raise ProjectCommandError("project id must not be empty", exit_code=2)
    existing = lookup_registered_project_id(root, memory_store)
    if existing:
        return existing
    return default_project_id(root)


def project_id_for_root(root: Path, memory_store=None) -> str:
    """Id ``init`` would use for ``root`` when the caller does not pass one.

    Registered init metadata wins. Otherwise the directory name, with the
    same validation and sanitizing as ``init``.
    """
    return choose_project_id(Path(root), None, memory_store)


def run_project_index(
    project_id: str,
    root: Path,
    *,
    name: str = "",
    description: str = "",
    force_full: bool = False,
    memory_store=None,
) -> Dict[str, Any]:
    """Register (or refresh) ``root`` through the existing lifecycle helper."""
    from services.ingestion.project_indexer import PathSecurityError
    from services.ingestion.project_lifecycle import ensure_project_indexed

    try:
        return ensure_project_indexed(
            project_id,
            str(root),
            name=name or None,
            description=description,
            force_full=force_full,
            memory_store=memory_store,
        )
    except PathSecurityError as exc:
        raise ProjectCommandError(str(exc)) from exc
    except ValueError as exc:
        raise ProjectCommandError(str(exc), exit_code=2) from exc
    except PermissionError as exc:
        raise ProjectCommandError(f"no write access: {exc}") from exc
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise ProjectCommandError(detail) from exc
    except sqlite3.Error as exc:
        raise ProjectCommandError(f"database error: {exc}") from exc


def format_summary(
    result: Dict[str, Any],
    *,
    action: str,
    db_path: str,
    hint: Optional[str] = None,
) -> str:
    lines = [
        f"{action} {result.get('project_id')}",
        f"  project id: {result.get('project_id')}",
        f"  files indexed: {result.get('file_count', 0)}",
        f"  mode: {result.get('mode')}",
        f"  root: {result.get('root_path')}",
        f"  db: {db_path}",
    ]
    if hint:
        lines.extend(["", f"Next: {hint}"])
    return "\n".join(lines) + "\n"


def _action(kind: str, result: Dict[str, Any]) -> str:
    if kind == "init":
        return "Initialized" if result.get("newly_registered") else "Refreshed"
    return "Indexed"


def _hint(kind: str) -> Optional[str]:
    if kind == "init":
        return INIT_NEXT_HINT
    return None


def execute(args, *, kind: str) -> int:
    """Run ``init`` or ``index``. Common failures print one line and return."""
    try:
        root = resolve_root(getattr(args, "root", None))
        explicit = getattr(args, "project_id", None)
        if explicit is not None and explicit.strip():
            project_id: Optional[str] = require_project_id(explicit)
        elif explicit is not None:
            raise ProjectCommandError("project id must not be empty", exit_code=2)
        else:
            project_id = None
        db_path = check_db_writable()
        if project_id is None:
            project_id = choose_project_id(root, None)
        result = run_project_index(
            project_id,
            root,
            name=getattr(args, "name", "") or "",
            description=getattr(args, "description", "") or "",
            force_full=bool(getattr(args, "force_full", False)),
        )
    except ProjectCommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code

    if getattr(args, "json", False):
        payload = dict(result)
        payload["db_path"] = db_path
        hint = _hint(kind)
        if hint:
            payload["next"] = hint
        print(json.dumps(payload, indent=2, default=str))
        return 0

    print(
        format_summary(
            result,
            action=_action(kind, result),
            db_path=db_path,
            hint=_hint(kind),
        ),
        end="",
    )
    return 0
