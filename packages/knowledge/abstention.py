"""
Evidence-aware abstention — no pretend certainty when evidence is weak.
"""

import re
from typing import Any, Dict, List, Optional

TRUST_SUFFICIENT = 0.55
RELEVANCE_SUFFICIENT = 0.15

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
_ABSENCE_QUERY = re.compile(
    r"\b(?:does|do|is|are)\b.{0,80}\b(?:include|includes|contain|contains|"
    r"ship|ships|implement|implements|provide|provides)\b"
    r"|\bbuilt-?in\b"
    r"|\bis there (?:a|an|any)\b",
    re.I,
)
_NO_SUBJECT_AGREEMENT = 0.55
_EXISTENCE_STOP = frozenset({
    "does", "this", "project", "include", "includes", "contain", "contains",
    "implement", "implements", "provide", "provides", "there", "with", "from",
    "that", "have", "what", "where", "when", "which", "ship", "ships",
    "built", "into", "about", "codebase", "repository", "repo", "the",
})
_VERIFIED_ENTRY_ROLES = frozenset({"root", "ambiguous"})
_EXISTENCE_GENERIC = frozenset({
    "component", "service", "system", "feature", "module",
    "implementation", "functionality", "support",
})
_TYPE_KINDS = frozenset({"interface", "type", "class", "struct", "enum"})


def _stem_term(word: str) -> str:
    for suffix in ("tion", "sion", "ing", "ment", "ies", "es", "ed", "s", "y"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _stemmed_tokens(name: str) -> set:
    from packages.retrieval.index_ranking import _definition_tokens

    return {
        _stem_term(token)
        for token in _definition_tokens(name)
        if len(_stem_term(token)) >= 4 and _stem_term(token) not in _EXISTENCE_GENERIC
    }


def _existence_terms(query: str) -> set:
    """Content words of a feature question, with camel and snake pieces split."""
    stems = set()
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", query or ""):
        low = word.lower()
        if low in _EXISTENCE_STOP or low in _EXISTENCE_GENERIC:
            continue
        if len(low) < 4 and "_" not in word:
            continue
        stems.update(_stemmed_tokens(word))
    return stems


def _existence_identifiers(query: str) -> List[set]:
    """CamelCase or snake_case names the question actually uses."""
    found = []
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", query or ""):
        if "_" not in word and not re.search(r"[a-z][A-Z]", word):
            continue
        tokens = _stemmed_tokens(word)
        if tokens:
            found.append(tokens)
    return found


def _hit_symbol_records(hit: Any) -> List[tuple]:
    """(name, kind, tokens) from one hit, including file summaries and imports."""
    meta = _metadata(hit)
    records = []
    symbol = str(meta.get("symbol_name") or "")
    if symbol:
        records.append((symbol, str(meta.get("symbol_kind") or "").lower(), _stemmed_tokens(symbol)))
    content = str((getattr(hit, "memory", None) or {}).get("content") or "")
    defined = re.search(r"\bdefines\s+([^;\n]+)", content)
    if defined:
        for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", defined.group(1)):
            records.append((name, "", _stemmed_tokens(name)))
    for name in meta.get("imported_symbols") or []:
        text = str(name)
        records.append((text, "imported", _stemmed_tokens(text)))
    return records


def _existence_supported(scored: List[Any], query: str) -> bool:
    """Deliver a feature question only for an exact name or a real implementation.

    One exact symbol still counts when the question adds words such as
    ``component``. A type plus a different operation, including an operation
    imported from another file, counts. A single function whose name merely
    contains the question's words does not.
    """
    stems = _existence_terms(query)
    if not stems:
        return False
    identifiers = _existence_identifiers(query)
    by_file: Dict[str, List[tuple]] = {}
    for hit in scored:
        meta = _metadata(hit)
        path = str(meta.get("file_path") or meta.get("source_ref") or "")
        if not path:
            continue
        by_file.setdefault(path, []).extend(_hit_symbol_records(hit))
    for records in by_file.values():
        for _name, kind, tokens in records:
            if kind == "imported" or not tokens:
                continue
            if tokens == stems or tokens in identifiers:
                return True
        typed = [tokens for _name, kind, tokens in records if kind in _TYPE_KINDS and tokens]
        others = [tokens for _name, kind, tokens in records if kind not in _TYPE_KINDS and tokens]
        for type_tokens in typed:
            covered = stems & type_tokens
            if not covered:
                continue
            for other in others:
                if stems & other - covered:
                    return True
    return False


def attach_imported_symbols(scored: List[Any], query: str, files: List[Any]) -> None:
    """Record symbols defined by modules a retrieved file imports.

    Existence checks can then see an operation that lives in a second file.
    The import itself is not treated as a call.
    """
    if not scored or not files or not _ABSENCE_QUERY.search(query or ""):
        return
    from packages.retrieval.code_flow import resolve_import

    by_path = {getattr(record, "path", ""): record for record in files}
    paths = {path for path in by_path if path}
    for hit in scored:
        meta = _metadata(hit)
        path = str(meta.get("file_path") or meta.get("source_ref") or "")
        record = by_path.get(path)
        if record is None:
            continue
        names: List[str] = []
        for imported in getattr(record, "imports", []) or []:
            target = resolve_import(path, str(imported), paths)
            if not target or target not in by_path:
                continue
            for symbol in getattr(by_path[target], "symbols", []) or []:
                name = str(getattr(symbol, "name", "") or "")
                if name and name not in names:
                    names.append(name)
        if names:
            meta["imported_symbols"] = names


def _verified_entry_evidence(scored: List[Any]) -> bool:
    """True when indexing already assigned a launcher role to a retrieved file."""
    for hit in scored:
        meta = _metadata(hit)
        if str(meta.get("entry_role") or "") in _VERIFIED_ENTRY_ROLES:
            return True
    return False


def _reasons(hit: Any) -> List[str]:
    return [str(reason) for reason in (getattr(hit, "reasons", None) or [])]


def _metadata(hit: Any) -> Dict[str, Any]:
    memory = getattr(hit, "memory", None) or {}
    if not isinstance(memory, dict):
        return {}
    meta = memory.get("metadata") or {}
    return meta if isinstance(meta, dict) else {}


def _has_overview_anchor(scored: List[Any]) -> bool:
    return any(_OVERVIEW_ANCHOR in _reasons(hit) for hit in scored)


def _has_migration_anchor(scored: List[Any]) -> bool:
    return any(_MIGRATION_ANCHOR in _reasons(hit) for hit in scored)


def _has_model_definition(scored: List[Any], query: str) -> bool:
    """A subject-matching model definition, not an unrelated class or a test.

    A path qualifier such as ``warehouse`` selects that package. It does not
    have to appear inside the class name. Two unqualified matches are not one
    resolved model.
    """
    from packages.retrieval.index_ranking import (
        is_test_reference_path,
        path_has_qualifiers,
        split_subject_qualifiers,
        subject_identifiers,
        symbol_matches_subject,
    )

    names, qualifiers = split_subject_qualifiers(subject_identifiers(query))
    if not names:
        return False
    matched = set()
    for hit in scored:
        meta = _metadata(hit)
        kind = str(meta.get("symbol_kind") or "").lower()
        if kind not in _DEFINITION_KINDS:
            continue
        path = str(meta.get("file_path") or meta.get("source_ref") or "")
        if is_test_reference_path(path):
            continue
        name = str(meta.get("symbol_name") or "")
        if not symbol_matches_subject(name, names):
            continue
        if not path_has_qualifiers(path, qualifiers):
            continue
        matched.add(path)
    return len(matched) == 1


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


def _query_names_entry(query: str, name: str) -> bool:
    if not name:
        return False
    return bool(re.search(rf"\b{re.escape(name)}\b", query or "", re.I))


# A filename anchor is a ranking signal. It does not prove an entry point.
_NO_DECLARED_ENTRY_NOTE = (
    "Low confidence — retrieved files do not include a declared application entry point."
)
# Missing role metadata means detection has not run. That is not evidence of absence.
_UNCOMPUTED_ENTRY_NOTE = (
    "Low confidence — entry point role was not established for the retrieved files."
)
_AMBIGUOUS_ENTRY_NOTE = (
    "Low confidence — more than one application entry point was found."
)


def _structural_entry_note(query: str, scored: List[Any]) -> Optional[str]:
    """Entry confidence from computed roles. Ranking anchors are not consulted.

    ``None`` means no hit carries role metadata, so detection has not run.
    An empty string means one unambiguous root, one named executable, or one
    secondary flavor. Several secondaries stay low unless the query names one.
    """
    saw_computed = False
    roots = set()
    ambiguous = []
    secondaries = []
    for hit in scored:
        meta = _metadata(hit)
        if "entry_role" not in meta:
            continue
        saw_computed = True
        role = meta.get("entry_role") or ""
        path = str(meta.get("file_path") or meta.get("source_ref") or "")
        name = str(meta.get("entry_name") or "")
        if role == "root" and path:
            roots.add(path)
        elif role == "ambiguous" and path:
            ambiguous.append((path, name))
        elif role == "secondary" and path:
            secondaries.append((path, name))
    if not saw_computed:
        return None
    if len(roots) == 1 and not ambiguous:
        return ""
    if ambiguous and not roots:
        selected = {
            path for path, name in ambiguous
            if _query_names_entry(query, name)
        }
        if len(selected) == 1:
            return ""
    if roots or ambiguous:
        return _AMBIGUOUS_ENTRY_NOTE
    secondary_paths = {path for path, _name in secondaries}
    if len(secondary_paths) == 1:
        return ""
    if len(secondary_paths) > 1:
        selected = {
            path for path, name in secondaries
            if _query_names_entry(query, name)
        }
        if len(selected) == 1:
            return ""
        return _AMBIGUOUS_ENTRY_NOTE
    return _NO_DECLARED_ENTRY_NOTE


def _entry_effect_note(scored: List[Any]) -> str:
    """High only for one direct effect. Several files with the same name stay low."""
    effects: Dict[str, set] = {}
    for hit in scored:
        meta = _metadata(hit)
        role = meta.get("entry_role") or ""
        direct = role == "effect" or "anchor: direct entry effect" in _reasons(hit)
        if not direct:
            continue
        path = str(meta.get("file_path") or meta.get("source_ref") or "")
        name = str(meta.get("entry_name") or "")
        effects.setdefault(name, set()).add(path)
    if not effects:
        return (
            "Low confidence — retrieved files do not include a direct effect "
            "of the application entry."
        )
    if any(len(paths) > 1 for paths in effects.values()):
        return "Low confidence — more than one file declares the same entry effect."
    return ""


def _symbol_definition_note(query: str, scored: List[Any]) -> str:
    """High only when one non-test definition matches the name and its qualifier."""
    from packages.retrieval.index_ranking import (
        _SYMBOL_DEFINITION_KINDS,
        definition_subjects,
        is_test_reference_path,
        path_has_qualifiers,
        split_subject_qualifiers,
        symbol_matches_subject,
    )

    names, qualifiers = split_subject_qualifiers(definition_subjects(query))
    matched = set()
    for hit in scored:
        meta = _metadata(hit)
        name = str(meta.get("symbol_name") or "")
        kind = str(meta.get("symbol_kind") or "").lower()
        path = str(meta.get("file_path") or meta.get("source_ref") or "")
        if not names or not symbol_matches_subject(name, names, exact=True):
            continue
        if is_test_reference_path(path) or kind not in _SYMBOL_DEFINITION_KINDS:
            continue
        if not path_has_qualifiers(path, qualifiers):
            continue
        matched.add(path)
    if len(matched) == 1:
        return ""
    if len(matched) > 1:
        return "Low confidence — more than one definition matches the requested symbol."
    return "Low confidence — retrieved files do not include a matching definition."


def _execution_flow_note(scored: List[Any]) -> str:
    """High only when the retrieved path includes the requested step and its hop."""
    reasons = [reason for hit in scored for reason in _reasons(hit)]
    if "flow: subject missing" in reasons:
        return "Low confidence — the requested step was not found in the indexed files."
    if "flow: unresolved import" in reasons:
        return "Low confidence — a project import does not resolve to an indexed file."
    if "flow: missing hop" in reasons:
        return (
            "Low confidence — a direct continuation is indexed but not in "
            "the retrieved flow."
        )
    if "flow: several continuations" in reasons:
        return "Low confidence — more than one direct continuation was found."
    return ""


def _action_stems(word: str) -> set:
    """Stems of a verb such as generated, created, or dispatched.

    ``generated`` yields ``generate``. A shorter piece such as ``cat`` inside
    ``category`` is not produced here.
    """
    low = (word or "").lower()
    stems = set()
    if low.endswith("ed") and len(low) > 4:
        stems.add(low[:-1])
        stems.add(low[:-2])
    if low.endswith("ing") and len(low) > 5:
        stems.add(low[:-3])
        stems.add(low[:-3] + "e")
    return {stem for stem in stems if len(stem) >= 4}


def _general_retrieval_note(query: str, scored: List[Any]) -> str:
    """A named symbol or module can answer a general question.

    A partial token, such as ``screen`` inside ``EntryScreen``, does not.
    Two production definitions of the same name are not resolved by rank 1.
    Hits with no token breakdown are left alone: absence of a reason is not
    evidence of a weak match.
    """
    from packages.retrieval.index_ranking import (
        _definition_tokens,
        _name_tokens,
        _word_forms,
        is_test_reference_path,
        subject_identifiers,
    )

    identifiers = subject_identifiers(query)
    behavior = bool(re.search(r"\bhow (?:does|is|do)\b|\bwhat does\b", query or "", re.I))
    exact_symbol = False
    exact_path = False
    saw_breakdown = False
    same_name: Dict[str, set] = {}
    operation_paths: set = set()
    pattern = re.compile(r"(?:keyword|symbol name|qualified symbol) '([^']+)'")
    for hit in scored:
        meta = _metadata(hit)
        name = str(meta.get("symbol_name") or "")
        path = str(meta.get("file_path") or meta.get("source_ref") or "")
        terms = set()
        for reason in _reasons(hit):
            match = pattern.search(reason)
            if match:
                terms.add(match.group(1).lower())
        if terms:
            saw_breakdown = True
        tokens = _name_tokens(name) if name else set()
        if name and not is_test_reference_path(path):
            if any(_word_forms(ident) & tokens for ident in identifiers):
                same_name.setdefault(name.lower(), set()).add(path)
        if name and any(name.lower() in _word_forms(ident) for ident in identifiers):
            exact_symbol = True
        segments = {
            part.rsplit(".", 1)[0].lower()
            for part in path.replace("\\", "/").split("/")
            if part
        }
        if any(ident.lower() in segments for ident in identifiers):
            exact_path = True
        if tokens and any(
            ident.lower() in tokens and name.lower() != ident.lower() for ident in identifiers
        ):
            saw_breakdown = True
        pieces = _definition_tokens(name) if name else set()
        subject_parts = set()
        action_parts = set()
        for ident in identifiers:
            ident_parts = _definition_tokens(ident)
            if ident_parts and ident_parts <= pieces and ident.lower() != name.lower():
                subject_parts.update(ident_parts)
            action_parts.update(_action_stems(ident) & pieces)
        # The subject and the verb must be different whole tokens of one symbol.
        if subject_parts - action_parts and action_parts - subject_parts and not is_test_reference_path(path):
            operation_paths.add(path)
    if len(operation_paths) > 1:
        return (
            "Low confidence — more than one definition matches the requested symbol."
        )
    if len(operation_paths) == 1:
        exact_symbol = True
    if any(len(paths) > 1 for paths in same_name.values()):
        return (
            "Low confidence — more than one definition matches the requested symbol."
        )
    if exact_symbol or (exact_path and behavior):
        return ""
    if not saw_breakdown:
        return ""
    return (
        "Low confidence — a single keyword match does not establish "
        "that this answers the question."
    )


def _coverage_note(query: str, scored: List[Any]) -> str:
    """Low-confidence note when a recognized question is only partly answered."""
    from packages.retrieval.index_ranking import (
        classify_structural_intent,
        is_repository_overview_query,
    )

    intent = classify_structural_intent(query)
    if intent == "application_entry":
        structural = _structural_entry_note(query, scored)
        if structural is not None:
            return structural
        return _UNCOMPUTED_ENTRY_NOTE
    if intent == "entry_effect":
        return _entry_effect_note(scored)
    if intent == "symbol_definition":
        return _symbol_definition_note(query, scored)
    if intent == "execution_flow":
        return _execution_flow_note(scored)
    if intent == "general_retrieval":
        note = _general_retrieval_note(query, scored)
        if note:
            return note
    if intent == "negative_or_unrecognized":
        return "Low confidence — the question does not identify a structure in this repository."

    if is_repository_overview_query(query) and not _has_overview_anchor(scored):
        return "Low confidence — no repository overview document was found."

    role = _definition_role(query)
    if role is None:
        return ""

    has_model = _has_model_definition(scored, query)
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


def _hit_path_symbol(hit: Any) -> tuple:
    meta: Dict[str, Any] = {}
    memory = getattr(hit, "memory", None)
    if isinstance(memory, dict):
        meta = memory.get("metadata") or {}
    path = meta.get("file_path") or meta.get("source_ref") or getattr(hit, "path", "") or ""
    symbol = meta.get("symbol_name") or getattr(hit, "symbol", "") or ""
    return str(path), str(symbol)


def _hit_evidence_quality(hit: Any, query: str, evidence_quality) -> float:
    """Quality of the top hit, including hits that are not index records."""
    path, symbol = _hit_path_symbol(hit)
    return evidence_quality(
        query,
        path=path,
        symbol=symbol,
        reasons=_reasons(hit),
        score=float(getattr(hit, "score", 0) or 0),
    )


def _relative_gap(scored: List[Any]) -> float:
    """1 when there is no second hit. Otherwise (top − next) / top."""
    if len(scored) < 2:
        return 1.0
    top = float(getattr(scored[0], "score", 0) or 0)
    nxt = float(getattr(scored[1], "score", 0) or 0)
    if top <= 0:
        return 0.0
    return (top - nxt) / top


def _unmatched_note() -> Dict[str, Any]:
    return {
        "insufficient_evidence": True,
        "evidence_note": (
            "Needs more information — the question does not match a structure "
            "in this repository."
        ),
    }


def _partial(note: str) -> Dict[str, Any]:
    return {
        "insufficient_evidence": False,
        "evidence_note": note,
    }


def _clear_symbol_match(
    query: str,
    path: str,
    symbol: str,
    agreement: float,
    structural: str,
) -> bool:
    """True when an indexed file names the symbol the question asks for."""
    if structural != "symbol_definition":
        return False
    from packages.retrieval.index_ranking import (
        definition_subjects,
        is_test_reference_path,
    )

    if is_test_reference_path(path):
        return False
    if symbol and agreement >= 0.99:
        return True
    stem = (path or "").replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    if not stem:
        return False
    for subject in definition_subjects(query):
        name = subject.lower()
        if len(name) < 2:
            continue
        if stem == name or stem.endswith("_" + name):
            return True
    return False


def _downgrade_documentation(
    query: str,
    path: str,
    structural: str,
    result: Dict[str, Any],
) -> Dict[str, Any]:
    """A README or changelog cannot be high confidence unless the question asks for docs."""
    if result.get("insufficient_evidence"):
        return result
    from packages.retrieval.index_ranking import (
        _query_targets_docs,
        is_documentation_path,
    )

    if not is_documentation_path(path) or _query_targets_docs(query, structural):
        return result
    note = str(result.get("evidence_note") or "")
    if "low confidence" in note.lower():
        return result
    return _partial("Low confidence — the best match is a documentation file.")


def _connected_operation_evidence(scored: List[Any], query: str) -> bool:
    """Find complementary operations linked by an indexed direct call.

    A semantic match identifies a possible caller, while the source-backed
    call and two requested operations corroborate it. Neither a cosine score
    nor a fused ranking score is treated as a confidence probability.
    """
    from packages.retrieval.index_retrieval import _operation_coverage

    parents = {}
    for hit in scored[:5]:
        meta = _metadata(hit)
        if meta.get("record_type") != "indexed_symbol":
            continue
        if not any(reason.startswith("index semantic similarity:") for reason in _reasons(hit)):
            continue
        path = str(meta.get("file_path") or "")
        symbol = str(meta.get("symbol_name") or "")
        if path and symbol:
            parents[(path, symbol)] = hit
    if not parents:
        return False

    for hit in scored:
        meta = _metadata(hit)
        if meta.get("record_type") != "indexed_symbol":
            continue
        callee_path = str(meta.get("file_path") or "")
        callee_symbol = str(meta.get("symbol_name") or "")
        if not callee_path or not callee_symbol:
            continue
        for (parent_path, parent_symbol) in parents:
            if callee_path == parent_path:
                continue
            if f"verified call from {parent_path}:{parent_symbol}" not in _reasons(hit):
                continue
            if _operation_coverage(query, f"{parent_symbol} {callee_symbol}") >= 2:
                return True
    return False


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

    from packages.retrieval.index_ranking import (
        classify_structural_intent,
        evidence_quality,
        subject_agreement,
    )
    from packages.shared.config import (
        get_abstention_gap,
        get_abstention_strong_quality,
        get_abstention_threshold,
    )

    threshold = get_abstention_threshold()
    strong = get_abstention_strong_quality()
    path, symbol = _hit_path_symbol(top)
    quality = _hit_evidence_quality(top, query, evidence_quality)
    agreement = subject_agreement(query, path=path, symbol=symbol)
    structural = classify_structural_intent(query)
    absence = bool(_ABSENCE_QUERY.search(query or ""))
    # 0.55 is the path-only agreement bucket. `<` let that exact score through.
    unmatched = agreement <= _NO_SUBJECT_AGREEMENT and quality < strong
    if structural == "negative_or_unrecognized" and quality < strong:
        return _unmatched_note()
    if structural == "general_retrieval" and absence and not _existence_supported(
        scored_trusted, query
    ):
        return _unmatched_note()
    if (
        structural == "general_retrieval"
        and not absence
        and _connected_operation_evidence(scored_trusted, query)
    ):
        return _downgrade_documentation(
            query, path, structural,
            _partial("Low confidence — semantic evidence is supported by a verified call across requested operations."),
        )
    if (
        structural == "general_retrieval"
        and not absence
        and agreement <= _NO_SUBJECT_AGREEMENT
        and quality < threshold
        and len(scored_trusted) >= 2
        and _relative_gap(scored_trusted) <= get_abstention_gap()
    ):
        return _unmatched_note()
    # A defined symbol that is actually in the index is not a borderline miss.
    # Trust of 0.40 or 0.55 used to abstain even when the class name matched.
    verified_entry = (
        structural == "application_entry" and _verified_entry_evidence(scored_trusted)
    )
    if trust <= threshold or abs(float(trust) - TRUST_SUFFICIENT) <= 1e-9:
        if not _clear_symbol_match(query, path, symbol, agreement, structural) and not verified_entry:
            return {
                "insufficient_evidence": True,
                "evidence_note": (
                    "Needs more information — the best match is below the evidence threshold."
                ),
            }

    note = _coverage_note(query, scored_trusted)
    if note:
        return _downgrade_documentation(query, path, structural, _partial(note))

    unique_entry = (
        structural == "application_entry"
        and _structural_entry_note(query, scored_trusted) == ""
    )
    if low_trust_only and not unique_entry:
        note = "Low confidence — only available source"
        if any("Low confidence" in r for r in getattr(top, "trust_reasons", [])):
            note = "Low confidence — only available source"
        return _downgrade_documentation(query, path, structural, _partial(note))

    return _downgrade_documentation(query, path, structural, {
        "insufficient_evidence": False,
        "evidence_note": "",
    })
