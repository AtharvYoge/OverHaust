"""Informational coverage for an opt-in task that names a definition file.

This module does not call the rubric scorer. ``evidence_score`` and
``correctness`` stay whatever ``evaluate_answer`` already produced. A task
whose rubric has no ``definition_file`` gets no fields.

``caller_coverage`` is the share of expected rubric items, in first-seen
order of required facts, files, then symbols, after the defining file path
itself is removed. ``definition_coverage`` is whether that path occurs in
the answer. Matching is a case-insensitive substring, the same comparison
the scorer uses for a path, without the scorer's MISSING-line exceptions.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from benchmarks.schemas import BenchmarkTask


def _contains(haystack: str, needle: str) -> bool:
    return needle.lower() in (haystack or "").lower()


def _unique(items: Sequence[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in items:
        if not item or item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


def taskb_coverage(task: BenchmarkTask, answer_text: Optional[str]) -> Optional[Dict[str, Any]]:
    rubric = task.rubric or {}
    definition = rubric.get("definition_file")
    if not isinstance(definition, str) or not definition.strip():
        return None
    definition = definition.strip()
    scored = task.get_rubric()
    expected = _unique(
        list(scored.required_facts)
        + list(scored.required_files)
        + list(scored.required_symbols)
    )
    caller_items = [item for item in expected if item != definition]
    text = answer_text or ""
    found = [item for item in caller_items if _contains(text, item)]
    missing = [item for item in caller_items if item not in found]
    caller_coverage = round(len(found) / len(caller_items), 4) if caller_items else None
    return {
        "caller_coverage": caller_coverage,
        "definition_coverage": _contains(text, definition),
        "taskb_coverage": {
            "informational": True,
            "definition_file": definition,
            "caller_items": caller_items,
            "caller_found": found,
            "caller_missing": missing,
            "note": (
                "Informational only. These fields are not inputs to "
                "evidence_score or correctness."
            ),
        },
    }
