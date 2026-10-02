"""Opt-in copy of the sessionStart additional_context text.

Active only when the Cursor run passes ``--save-additional-context`` and
``--answer-format-instruction`` is off. The hook writes the text only when
``OVERHAUST_ADDITIONAL_CONTEXT_FILE`` is set. With ``afi-v1`` the flag is a
no-op: that variant already saves the text it emits.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Mapping, Optional, Sequence

CONTEXT_FILE_ENV = "OVERHAUST_ADDITIONAL_CONTEXT_FILE"
CONTEXT_MARKER = "<!-- overhaust-context -->"

SAVE_CONTEXT_METHODOLOGY = (
    "Opt-in --save-additional-context. The OverHaust sessionStart hook writes "
    "the exact additional_context text it emits when "
    "OVERHAUST_ADDITIONAL_CONTEXT_FILE is set. Hook stdout is unchanged. "
    "Baseline still has no hook. Its session records additional_context_bytes "
    "0 and additional_context_injected false. With --answer-format-instruction "
    "afi-v1 this flag does not write a second copy, because afi-v1 already "
    "saves the text that hook emits."
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def baseline_saved_fields() -> Dict[str, Any]:
    return {
        "additional_context_bytes": 0,
        "additional_context_injected": False,
    }


def overhaust_saved_fields(text: Optional[str], path: Optional[str]) -> Dict[str, Any]:
    if text is None:
        return {
            "additional_context_bytes": None,
            "additional_context_sha256": None,
            "additional_context_injected": False,
            "additional_context_path": path,
        }
    return {
        "additional_context_bytes": len(text.encode("utf-8")),
        "additional_context_sha256": sha256_text(text),
        "additional_context_injected": bool(text),
        "additional_context_path": path,
    }


def saved_context_problems(
    *,
    text: Optional[str],
    hook_last: Optional[Mapping[str, Any]],
    store_parseable: bool,
    store_marker_present: Optional[bool],
) -> List[str]:
    """Fail closed against the hook log and, when the store was read, its marker."""
    if text is None:
        return ["additional_context_file_missing"]
    reasons: List[str] = []
    nbytes = len(text.encode("utf-8"))
    digest = sha256_text(text)
    recorded_bytes = None if hook_last is None else hook_last.get("context_bytes")
    try:
        recorded_bytes_int = None if recorded_bytes is None else int(recorded_bytes)
    except (TypeError, ValueError):
        recorded_bytes_int = None
    if recorded_bytes_int != nbytes:
        reasons.append("additional_context_bytes_mismatch")
    recorded_sha = None if hook_last is None else hook_last.get("additional_context_sha256")
    if not recorded_sha or recorded_sha != digest:
        reasons.append("additional_context_sha256_mismatch")
    if store_parseable:
        file_has_marker = CONTEXT_MARKER in text
        store_has_marker = store_marker_present is True
        if file_has_marker != store_has_marker:
            reasons.append("additional_context_store_mismatch")
    return reasons


def preview_saved_context(plans: Sequence[Any], db_path: str) -> List[Dict[str, Any]]:
    """Dry-run sizes. Does not start cursor-agent. Baseline does not retrieve."""
    from benchmarks.layer4.cursor_afi import overhaust_payload_for_prompt

    rows: List[Dict[str, Any]] = []
    for plan in plans:
        if plan.condition == "baseline":
            rows.append({
                "session_id": plan.session_id,
                "task_id": plan.task_id,
                "condition": plan.condition,
                "rep": plan.rep,
                "additional_context_bytes": 0,
                "additional_context_sha256": None,
                "additional_context_injected": False,
                "additional_context": None,
            })
            continue
        if plan.condition != "overhaust":
            raise ValueError(f"unknown condition {plan.condition!r}")
        payload = overhaust_payload_for_prompt(db_path, plan.project_id, plan.prompt)
        rows.append({
            "session_id": plan.session_id,
            "task_id": plan.task_id,
            "condition": plan.condition,
            "rep": plan.rep,
            "additional_context_bytes": len(payload.encode("utf-8")),
            "additional_context_sha256": sha256_text(payload),
            "additional_context_injected": True,
            "additional_context": payload,
        })
    return rows
