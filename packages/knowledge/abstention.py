"""
Evidence-aware abstention — no pretend certainty when evidence is weak.
"""

import re
from typing import Any, Dict, List, Optional

TRUST_SUFFICIENT = 0.55
RELEVANCE_SUFFICIENT = 0.15

_ENTRY_ANCHORS = (
    "anchor: entry symbol",
    "anchor: application entry file",
    "anchor: symbol on entry file",
)
_OVERVIEW_ANCHOR = "anchor: repository overview"
_MIGRATION_ANCHOR = "anchor: schema migration"
_DEFINITION_KINDS = frozenset({"interface", "type", "class", "struct", "enum"})

_MODEL_TERMS = re.compile(
    r"\b(?:models?|objects?|types?|interfaces?|class(?:es)?|structs?)\b",
    re.I,
)
_MIGRATION_TERMS = re.compile(
    r"\bmigrations?\b|\bdatabase schema\b|\bsql schema\b|\btable schema\b",
    re.I,
)
_SCHEMA_TERM = re.compile(r"\bschemas?\b", re.I)
_ASKS_WHERE_DEFINED = re.compile(
    r"\b(?:defined|definition|definitions)\b|\bwhere\s+(?:is|are)\b",
    re.I,
)


def _reasons(hit: Any) -> List[str]:
    return [str(reason) for reason in (getattr(hit, "reasons", None) or [])]


def _metadata(hit: Any) -> Dict[str, Any]:
    memory = getattr(hit, "memory", None) or {}
    if not isinstance(memory, dict):
        return {}
    meta = memory.get("metadata") or {}
    return meta if isinstance(meta, dict) else {}


def _has_entry_anchor(scored: List[Any]) -> bool:
    return any(reason in _ENTRY_ANCHORS for hit in scored for reason in _reasons(hit))


def _has_overview_anchor(scored: List[Any]) -> bool:
    return any(_OVERVIEW_ANCHOR in _reasons(hit) for hit in scored)


def _has_migration_anchor(scored: List[Any]) -> bool:
    return any(_MIGRATION_ANCHOR in _reasons(hit) for hit in scored)


def _has_model_definition(scored: List[Any]) -> bool:
    """A named interface, type, class, struct, or enum, not a keyword on any symbol."""
    for hit in scored:
        kind = str(_metadata(hit).get("symbol_kind") or "").lower()
        if kind not in _DEFINITION_KINDS:
            continue
        if any(reason.startswith("symbol name ") for reason in _reasons(hit)):
            return True
    return False


def _definition_role(query: str) -> Optional[str]:
    """
    Which definition a recognized schema question needs.

    A model or object question can be answered by a definition symbol.
    A migration or database-schema question needs migration evidence.
    A question that asks for both stays partial until both are present.
    The word schema alone accepts either kind of evidence.
    """
    from packages.retrieval.index_ranking import (
        is_entry_point_query,
        is_repository_overview_query,
    )

    if is_entry_point_query(query) or is_repository_overview_query(query):
        return None

    text = query or ""
    wants_model = bool(_MODEL_TERMS.search(text))
    wants_migration = bool(_MIGRATION_TERMS.search(text))
    mentions_schema = bool(_SCHEMA_TERM.search(text))
    asks_definition = bool(_ASKS_WHERE_DEFINED.search(text))
    if not (asks_definition or mentions_schema or wants_migration):
        return None
    if not (wants_model or wants_migration or mentions_schema):
        return None
    if wants_model and wants_migration:
        return "both"
    if wants_migration:
        return "migration"
    if wants_model:
        return "model"
    return "either"


def _coverage_note(query: str, scored: List[Any]) -> str:
    """Low-confidence note when a recognized question is only partly answered."""
    from packages.retrieval.index_ranking import (
        is_entry_point_query,
        is_repository_overview_query,
    )

    if is_entry_point_query(query) and not _has_entry_anchor(scored):
        return "Low confidence — retrieved files do not include an application entry point."

    if is_repository_overview_query(query) and not _has_overview_anchor(scored):
        return "Low confidence — no repository overview document was found."

    role = _definition_role(query)
    if role is None:
        return ""

    has_model = _has_model_definition(scored)
    has_migration = _has_migration_anchor(scored)
    if role == "model" and not has_model:
        return "Low confidence — a model definition was not found."
    if role == "migration" and not has_migration:
        return "Low confidence — database schema or migration evidence was not found."
    if role == "both":
        if has_model and has_migration:
            return ""
        if has_model:
            return "Low confidence — the model definition is present, but database schema or migration evidence was not found."
        if has_migration:
            return "Low confidence — migration evidence is present, but a model definition was not found."
        return "Low confidence — neither a model definition nor database-schema evidence was found."
    if role == "either" and not (has_model or has_migration):
        return "Low confidence — neither a model definition nor database-schema evidence was found."
    return ""


def _partial(note: str) -> Dict[str, Any]:
    return {
        "insufficient_evidence": False,
        "evidence_note": note,
    }


def assess_evidence(scored_trusted: List[Any], query: str = "") -> Dict[str, Any]:
    """
    Decide if retrieved evidence is sufficient for context assembly.

    Returns:
      insufficient_evidence: bool
      evidence_note: str (user-friendly)
    """
    if not scored_trusted:
        return {
            "insufficient_evidence": True,
            "evidence_note": "Needs more information — no project knowledge matched this task.",
        }

    top = scored_trusted[0]
    trust = getattr(top, "trust_score", None) or 0.0
    relevance = getattr(top, "score", 0.0)

    low_trust_only = (
        trust < TRUST_SUFFICIENT
        and all(
            (getattr(s, "trust_score", 0) or 0) < TRUST_SUFFICIENT
            for s in scored_trusted
        )
    )

    if relevance < RELEVANCE_SUFFICIENT:
        return {
            "insufficient_evidence": True,
            "evidence_note": "Needs more information — nothing relevant was found in project memory.",
        }

    note = _coverage_note(query, scored_trusted)
    if note:
        return _partial(note)

    if low_trust_only:
        note = "Low confidence — only available source"
        if any("Low confidence" in r for r in getattr(top, "trust_reasons", [])):
            note = "Low confidence — only available source"
        return _partial(note)

    return {
        "insufficient_evidence": False,
        "evidence_note": "",
    }
