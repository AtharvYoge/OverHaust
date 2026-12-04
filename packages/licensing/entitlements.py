"""Local entitlements. The first project is free. Pro is an expiry, not a card."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


def entitlements_path() -> Path:
    override = os.environ.get("OVERHAUST_ENTITLEMENTS_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    # Pytest sets this before collection so a missing override cannot claim
    # the user's free-project slot.
    under_test = os.environ.get("OVERHAUST_PYTEST_ENTITLEMENTS_PATH", "").strip()
    if under_test and os.environ.get("PYTEST_CURRENT_TEST"):
        return Path(under_test)
    return Path.home() / ".overhaust" / "entitlements.json"


def _empty() -> Dict[str, Any]:
    return {"free_project_id": None, "pro_until": None, "projects": []}


def load(path: Optional[Path] = None) -> Dict[str, Any]:
    target = Path(path) if path is not None else entitlements_path()
    if not target.is_file():
        return _empty()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    projects = data.get("projects")
    if not isinstance(projects, list):
        projects = []
    clean: List[Dict[str, Any]] = []
    for item in projects:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        clean.append({
            "id": str(item["id"]),
            "first_seen": str(item.get("first_seen") or ""),
            "licensed": bool(item.get("licensed")),
        })
    free = data.get("free_project_id")
    until = data.get("pro_until")
    return {
        "free_project_id": str(free) if free else None,
        "pro_until": str(until) if until else None,
        "projects": clean,
    }


def save(data: Dict[str, Any], path: Optional[Path] = None) -> None:
    target = Path(path) if path is not None else entitlements_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "free_project_id": data.get("free_project_id"),
        "pro_until": data.get("pro_until"),
        "projects": list(data.get("projects") or []),
    }
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def pro_active(data: Optional[Dict[str, Any]] = None, *, now: Optional[datetime] = None) -> bool:
    record = data if data is not None else load()
    until = _parse_time(record.get("pro_until"))
    if until is None:
        return False
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return until > current


def is_project_allowed(project_id: str, path: Optional[Path] = None) -> bool:
    """True for the free project, an open free slot, or an active Pro expiry."""
    data = load(path)
    if pro_active(data):
        return True
    if not data.get("free_project_id"):
        return True
    return data.get("free_project_id") == project_id


def note_blocked_project(project_id: str, path: Optional[Path] = None) -> Dict[str, Any]:
    """Remember a denied project so `overhaust projects` can show it as blocked.

    Does not claim the free slot and does not clear a previous Pro license.
    """
    data = load(path)
    for item in data["projects"]:
        if item["id"] == project_id:
            return item
    seen = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    record = {"id": project_id, "first_seen": seen, "licensed": False}
    data["projects"].append(record)
    save(data, path)
    return record


def project_license_state(item: Dict[str, Any], record: Dict[str, Any]) -> str:
    """One of free, pro, blocked, expired."""
    if item.get("id") == record.get("free_project_id"):
        return "free"
    if pro_active(record):
        return "pro"
    if item.get("licensed"):
        return "expired"
    return "blocked"


def register_project(project_id: str, path: Optional[Path] = None) -> Dict[str, Any]:
    """Record a project. The first one becomes the free project."""
    data = load(path)
    for item in data["projects"]:
        if item["id"] == project_id:
            if is_project_allowed(project_id, path) and not item["licensed"]:
                item["licensed"] = True
                save(data, path)
            return item
    if not data.get("free_project_id"):
        data["free_project_id"] = project_id
        licensed = True
    elif pro_active(data):
        licensed = True
    else:
        licensed = False
    seen = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    record = {"id": project_id, "first_seen": seen, "licensed": licensed}
    data["projects"].append(record)
    save(data, path)
    return record


def activate_pro(until: datetime, path: Optional[Path] = None) -> None:
    """Store a Pro expiry. The token or card number is not written."""
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    data = load(path)
    data["pro_until"] = until.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    save(data, path)


def license_status(current_path: Optional[str] = None) -> Dict[str, Any]:
    """Fields shown by the CLI and the overhaust_status tool."""
    from packages.shared.project_id import get_project_id

    data = load()
    current_id = get_project_id(current_path) if current_path else ""
    return {
        "free_project_used": bool(data.get("free_project_id")),
        "pro_active": pro_active(data),
        "current_project_allowed": bool(current_id) and is_project_allowed(current_id),
        "free_project_id": data.get("free_project_id"),
        "pro_until": data.get("pro_until"),
        "current_project_id": current_id or None,
        "projects": data.get("projects") or [],
    }


def format_license(status: Dict[str, Any]) -> str:
    free = status.get("free_project_id") or "(none yet)"
    if status.get("pro_active"):
        pro = f"active until {status.get('pro_until')}"
    elif status.get("pro_until"):
        pro = f"expired {status.get('pro_until')}"
    else:
        pro = "inactive"
    if not status.get("current_project_id"):
        current = "unknown"
    elif status.get("current_project_allowed"):
        current = "allowed"
    else:
        current = "blocked"
    lines = [
        "",
        "License",
        f"  free project: {free}",
        f"  pro: {pro}",
        f"  this project: {current}",
        "",
    ]
    return "\n".join(lines)


def format_projects(data: Optional[Dict[str, Any]] = None) -> str:
    record = data if data is not None else load()
    lines = ["OverHaust projects", ""]
    projects = record.get("projects") or []
    if not projects:
        lines.append("  (none)")
        return "\n".join(lines) + "\n"
    for item in projects:
        state = project_license_state(item, record)
        lines.append(f"  [{state}] {item['id']}")
        if item.get("first_seen"):
            lines.append(f"      first seen {item['first_seen']}")
    return "\n".join(lines) + "\n"
