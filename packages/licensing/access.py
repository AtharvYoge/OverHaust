"""Decide whether a workspace may run retrieval."""

from __future__ import annotations

from typing import Optional
from urllib.parse import quote

from packages.licensing.entitlements import is_project_allowed, register_project
from packages.shared.project_id import get_project_id

CHECKOUT_BASE = "https://overhaust.dev/checkout"


class PaymentRequiredError(Exception):
    """Retrieval was not run because this workspace is not licensed."""

    def __init__(self, payload: dict):
        self.payload = payload
        super().__init__(payload.get("message", "payment_required"))


def checkout_url(project_id: str) -> str:
    return f"{CHECKOUT_BASE}?project={quote(project_id, safe='')}"


def payment_required_payload(project_id: str) -> dict:
    url = checkout_url(project_id)
    return {
        "error": "payment_required",
        "message": (
            "OverHaust free plan covers 1 project. This is a new project.\n\n"
            "Upgrade to Pro ($5/month):\n"
            f"{url}"
        ),
        "checkout_url": url,
    }


def access_decision(path: str) -> Optional[dict]:
    """Register an allowed workspace. Return the paywall payload when it is blocked.

    A blocked project is not registered and retrieval must not run.
    """
    project_id = get_project_id(path)
    if not is_project_allowed(project_id):
        return payment_required_payload(project_id)
    register_project(project_id)
    return None


def workspace_decision(
    project_id: str = "",
    root_path: str = "",
    memory_store=None,
) -> Optional[dict]:
    """Paywall payload for a retrieval call, or None when it may continue.

    Missing workspace paths are left alone so callers that only have a memory
    id without a checkout folder are not blocked.
    """
    workspace = (root_path or "").strip()
    if not workspace and project_id and memory_store is not None:
        try:
            from services.ingestion.index_store import ProjectIndexStore
            workspace = ProjectIndexStore(memory_store).get_project_root(project_id) or ""
        except Exception:
            workspace = ""
    if not workspace:
        return None
    return access_decision(workspace)


def authorize_workspace(path: str) -> None:
    """Raise PaymentRequiredError before retrieval when the workspace is blocked."""
    denied = access_decision(path)
    if denied is not None:
        raise PaymentRequiredError(denied)
