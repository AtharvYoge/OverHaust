"""
Opt-in shared answer-format instruction experiment, variant ``afi-v1``.

The default Cursor harness does not call this module. With the flag omitted,
hooks, hook stdout, result names, and the result schema stay as they are.

Channel
-------
Both conditions receive the instruction through the Cursor ``sessionStart``
hook field ``additional_context``. A workspace rules file is not used: loading
rules in headless ``cursor-agent`` is unverified, and this experiment does not
probe a live model.

Exact bytes
-----------
Instruction text, with no trailing newline:

    Answer using precise repository-relative file paths and symbol names when identifying relevant code.

Instruction block: that sentence plus one newline (``instruction + "\\n"``).
Separator: ``"---\\n"`` (three hyphens and one newline).
OverHaust ``additional_context`` is the instruction block, then the separator,
then the unchanged OverHaust payload (marker and context):

    instruction + "\\n---\\n" + payload

Baseline ``additional_context`` is the instruction sentence only.
``instruction_bytes`` is the UTF-8 length of the sentence, in both conditions.
It does not include the separator.

Cursor's own system prompt, and where it sits relative to
``additional_context``, is not visible to the harness. In this variant the
baseline runs a hook. With the flag omitted, baseline runs none.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

AFI_VARIANT = "afi-v1"
INSTRUCTION = (
    "Answer using precise repository-relative file paths and symbol names "
    "when identifying relevant code."
)
# Instruction block: the sentence plus one newline.
INSTRUCTION_BLOCK = INSTRUCTION + "\n"
# Separator between the instruction block and the unchanged OverHaust payload.
SEPARATOR = "---\n"
# OverHaust prefix. Payload bytes are appended unchanged.
WRAPPER_PREFIX = INSTRUCTION_BLOCK + SEPARATOR

AFI_BASELINE_SCRIPT = "cursor_afi_baseline_hook.py"
AFI_OVERHAUST_SCRIPT = "cursor_afi_overhaust_hook.py"
INTEGRATION_AFI_BASELINE = "cursor_afi_instruction_hook"
AFI_CONTEXT_ENV = "OVERHAUST_AFI_CONTEXT_FILE"
DEFAULT_RESULT_PREFIX = "layer4-cursor"
RESULT_PREFIX = "layer4-cursor-afi-v1"

AFI_BASELINE_HOOK_DESCRIPTION = (
    "Layer 4 afi-v1 baseline. sessionStart emits the shared answer-format "
    "instruction only. No OverHaust context and no MCP server."
)
AFI_OVERHAUST_HOOK_DESCRIPTION = (
    "Layer 4 afi-v1 OverHaust condition. sessionStart emits the shared "
    "answer-format instruction, then the unchanged OverHaust additional_context. "
    "No MCP server is configured here."
)

AFI_METHODOLOGY = (
    "Opt-in variant afi-v1. Both conditions receive the same answer-format "
    "instruction in sessionStart additional_context. Baseline runs "
    "cursor_afi_baseline_hook.py, which emits only that instruction. "
    "OverHaust runs cursor_afi_overhaust_hook.py, which emits the instruction "
    "block, then the separator, then the unchanged OverHaust payload from "
    "invoke_context_request. The instruction block is the instruction sentence "
    "plus one newline. The separator is three hyphens plus one newline. "
    "instruction_bytes counts the sentence only. OverHaust context bytes and "
    "estimated context tokens count only the payload after the separator, "
    "using the same hook measurement as a flag-off OverHaust session. "
    "This variant does not use a workspace rules file. Cursor's own system "
    "prompt, and its order relative to additional_context, are not visible "
    "to the harness. In this variant the baseline runs a hook. With the flag "
    "omitted, baseline has no hook and OverHaust uses the original "
    "sessionStart script."
)


def is_afi(variant: Optional[str]) -> bool:
    return variant == AFI_VARIANT


def require_variant(variant: Optional[str]) -> None:
    if variant is not None and variant != AFI_VARIANT:
        raise ValueError(
            f"unknown answer-format instruction {variant!r}; the only value is {AFI_VARIANT}"
        )


def cursor_afi_hook_command(repo_root: Path, python: str, *, condition: str) -> str:
    if condition == "baseline":
        name = AFI_BASELINE_SCRIPT
    elif condition == "overhaust":
        name = AFI_OVERHAUST_SCRIPT
    else:
        raise ValueError(f"invalid condition: {condition}")
    script = Path(repo_root) / "scripts" / "integrations" / name
    return f'{python} "{script}"'


def result_prefix(variant: Optional[str]) -> str:
    require_variant(variant)
    if variant is None:
        return DEFAULT_RESULT_PREFIX
    return RESULT_PREFIX


def instruction_byte_count() -> int:
    return len(INSTRUCTION.encode("utf-8"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def wrap_overhaust_payload(payload: str) -> str:
    """Instruction block, separator, then the payload bytes unchanged."""
    return WRAPPER_PREFIX + (payload or "")


def baseline_additional_context() -> str:
    return INSTRUCTION


def format_additional_context_json(text: str) -> str:
    """Same JSON object the sessionStart hook prints, without the trailing newline."""
    if not text:
        return "{}"
    return json.dumps({"additional_context": text}, separators=(",", ":"))


def write_additional_context_file(text: str) -> None:
    path = os.environ.get(AFI_CONTEXT_ENV, "").strip()
    if not path:
        return
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def append_hook_debug(payload: Mapping[str, Any]) -> None:
    """Append one JSON object to the harness debug file. Does not replace earlier lines."""
    line = json.dumps(dict(payload), separators=(",", ":"))
    debug_file = os.environ.get("OVERHAUST_INTEGRATION_DEBUG_FILE", "").strip()
    debug_on = os.environ.get("OVERHAUST_INTEGRATION_DEBUG", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    if debug_on:
        import sys

        print(line, file=sys.stderr, flush=True)
    if not debug_file:
        return
    parent = os.path.dirname(debug_file)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(debug_file, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def baseline_debug_record() -> Dict[str, Any]:
    text = baseline_additional_context()
    return {
        "fired": True,
        "instruction_hook_fired": True,
        "error": None,
        "variant": AFI_VARIANT,
        "instruction_bytes": instruction_byte_count(),
        "additional_context_total_bytes": len(text.encode("utf-8")),
        "additional_context_sha256": sha256_text(text),
        "overhaust_context_sha256": None,
    }


def overhaust_debug_record(original: Mapping[str, Any], full: str, payload: str) -> Dict[str, Any]:
    """Keep the original OverHaust measurement and add the instruction fields."""
    record = dict(original)
    record["instruction_hook_fired"] = True
    record["variant"] = AFI_VARIANT
    record["instruction_bytes"] = instruction_byte_count()
    record["additional_context_total_bytes"] = len(full.encode("utf-8"))
    record["additional_context_sha256"] = sha256_text(full)
    record["overhaust_context_sha256"] = sha256_text(payload)
    return record


def _instruction_fired(hook_reports: Sequence[Mapping[str, Any]]) -> bool:
    return any(report.get("instruction_hook_fired") is True for report in hook_reports)


def afi_invalid_reasons(
    *,
    condition: str,
    hook_reports: Sequence[Mapping[str, Any]],
    hook_last: Optional[Mapping[str, Any]],
    additional_context: Optional[str],
    store_parseable: bool,
    store_marker_present: Optional[bool],
) -> List[str]:
    """Fail closed. Empty when this variant's instruction channel checks pass."""
    reasons: List[str] = []
    if not _instruction_fired(hook_reports):
        reasons.append("instruction_hook_did_not_fire")
    reported_bytes = None if hook_last is None else hook_last.get("instruction_bytes")
    if reported_bytes is not None and int(reported_bytes) != instruction_byte_count():
        reasons.append("instruction_bytes_mismatch")
    if additional_context is None:
        reasons.append("instruction_context_missing")
    else:
        recorded_sha = None if hook_last is None else hook_last.get("additional_context_sha256")
        if recorded_sha and sha256_text(additional_context) != recorded_sha:
            reasons.append("additional_context_sha256_mismatch")
    if condition == "baseline":
        if additional_context is not None and additional_context != INSTRUCTION:
            reasons.append("baseline_additional_context_is_not_the_instruction")
        context_bytes = None if hook_last is None else hook_last.get("context_bytes")
        try:
            injected = context_bytes is not None and int(context_bytes) > 0
        except (TypeError, ValueError):
            injected = False
        marker_in_text = bool(additional_context) and "<!-- overhaust-context -->" in additional_context
        if injected or marker_in_text:
            reasons.append("baseline_overhaust_context_present")
        if store_parseable and store_marker_present:
            reasons.append("baseline_context_marker_in_store")
    elif condition == "overhaust":
        if additional_context is not None:
            if not additional_context.startswith(WRAPPER_PREFIX):
                reasons.append("overhaust_instruction_missing")
            else:
                payload = additional_context[len(WRAPPER_PREFIX):]
                if "<!-- overhaust-context -->" not in payload:
                    reasons.append("overhaust_context_part_missing")
                context_bytes = None if hook_last is None else hook_last.get("context_bytes")
                if context_bytes is not None:
                    try:
                        expected = int(context_bytes)
                    except (TypeError, ValueError):
                        expected = None
                    if expected is not None and len(payload.encode("utf-8")) != expected:
                        reasons.append("overhaust_context_bytes_mismatch")
                part_sha = None if hook_last is None else hook_last.get("overhaust_context_sha256")
                if part_sha and sha256_text(payload) != part_sha:
                    reasons.append("overhaust_context_sha256_mismatch")
    return reasons


def afi_session_fields(
    *,
    condition: str,
    hook_reports: Sequence[Mapping[str, Any]],
    hook_last: Optional[Mapping[str, Any]],
    additional_context: Optional[str],
    context_path: Optional[str],
) -> Dict[str, Any]:
    """Plain recording fields. OverHaust byte and token figures are the payload only."""
    payload: Optional[str] = None
    if condition == "overhaust" and additional_context is not None and additional_context.startswith(WRAPPER_PREFIX):
        payload = additional_context[len(WRAPPER_PREFIX):]
    tokens = None
    part_bytes = None
    part_sha = None
    if condition == "overhaust" and hook_last is not None:
        part_bytes = hook_last.get("context_bytes")
        tokens = hook_last.get("estimated_context_tokens")
        if payload is not None:
            part_sha = sha256_text(payload)
    total_bytes = None if additional_context is None else len(additional_context.encode("utf-8"))
    total_sha = None if additional_context is None else sha256_text(additional_context)
    return {
        "variant": AFI_VARIANT,
        "answer_format_instruction": INSTRUCTION,
        "instruction_hook_fired": _instruction_fired(hook_reports),
        "instruction_bytes": instruction_byte_count(),
        "overhaust_context_bytes": part_bytes,
        "estimated_context_tokens": tokens,
        "additional_context_total_bytes": total_bytes,
        "overhaust_context_sha256": part_sha,
        "additional_context_sha256": total_sha,
        "additional_context_path": context_path,
    }


def overhaust_payload_for_prompt(db_path: str, project_id: str, prompt: str) -> str:
    """Unwrapped sessionStart payload, using the production context seam."""
    from packages.context.agent_context import invoke_context_request
    from packages.integrations.cursor_session_start import _format_injectable
    from packages.memory.memory_store import MemoryStore

    store = MemoryStore(db_path)
    response = invoke_context_request(project_id, prompt, memory_store=store)
    return _format_injectable(response.context)


def estimate_payload_tokens(payload: str) -> int:
    from packages.tokenization.token_estimator import TokenEstimator

    return int(TokenEstimator().estimate_tokens(payload))


def preview_answer_format(plans: Sequence[Any], db_path: str) -> List[Dict[str, Any]]:
    """Dry-run sizes. Does not start cursor-agent. Baseline does not retrieve."""
    rows: List[Dict[str, Any]] = []
    for plan in plans:
        if plan.condition == "baseline":
            text = baseline_additional_context()
            part_bytes = None
            tokens = None
            part_sha = None
        elif plan.condition == "overhaust":
            payload = overhaust_payload_for_prompt(db_path, plan.project_id, plan.prompt)
            text = wrap_overhaust_payload(payload)
            part_bytes = len(payload.encode("utf-8"))
            tokens = estimate_payload_tokens(payload)
            part_sha = sha256_text(payload)
        else:
            raise ValueError(f"unknown condition {plan.condition!r}")
        rows.append({
            "session_id": plan.session_id,
            "task_id": plan.task_id,
            "condition": plan.condition,
            "rep": plan.rep,
            "instruction_bytes": instruction_byte_count(),
            "overhaust_context_bytes": part_bytes,
            "estimated_context_tokens": tokens,
            "additional_context_total_bytes": len(text.encode("utf-8")),
            "overhaust_context_sha256": part_sha,
            "additional_context_sha256": sha256_text(text),
            "additional_context": text,
        })
    return rows


def wrapper_record() -> Dict[str, str]:
    return {
        "instruction": INSTRUCTION,
        "instruction_block": INSTRUCTION_BLOCK,
        "separator": SEPARATOR,
        "overhaust_prefix": WRAPPER_PREFIX,
        "baseline_additional_context": INSTRUCTION,
    }
