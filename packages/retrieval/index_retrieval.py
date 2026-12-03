"""
Retrieval over persisted project index metadata (files + symbols).

Does not store or search full file contents in SQLite — only indexed metadata.
Source snippets are read from disk at context-build time via read_indexed_snippet().
"""

import contextvars
import hashlib
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from packages.context.relevance import ScoredMemory, _keywords
from packages.retrieval.semantic import cosine_similarity
from packages.shared.config import (
    embeddings_enabled,
    get_index_search_limit,
    get_index_semantic_batch_size,
    get_index_snippet_max_chars,
    get_index_snippet_max_lines,
)

logger = logging.getLogger(__name__)


def build_index_search_text(file_record, symbol=None) -> str:
    """Build searchable text from the path, the symbol, and its bounded excerpt."""
    path = getattr(file_record, "path", "") or ""
    parts = [path.replace("/", " ").replace("_", " ")]
    symbols = getattr(file_record, "symbols", []) or []
    if symbol is not None:
        parts.append(getattr(symbol, "name", ""))
        parts.append(getattr(symbol, "kind", ""))
        parts.append(getattr(symbol, "excerpt", "") or "")
    else:
        parts.extend(getattr(s, "name", "") for s in symbols[:20])
        parts.extend(getattr(file_record, "exports", []) or [])
        # Imports describe the file. A method does not match a module it never uses.
        parts.extend(getattr(file_record, "imports", []) or [])
    return " ".join(p for p in parts if p)


def build_index_content(file_record, symbol=None) -> str:
    """Human-readable content line for API/context (metadata-derived)."""
    path = getattr(file_record, "path", "")
    if symbol is not None:
        name = getattr(symbol, "name", "")
        kind = getattr(symbol, "kind", "symbol")
        line = getattr(symbol, "line", 0)
        return f"Symbol {name} ({kind}) in {path} at line {line}"
    syms = [getattr(s, "name", "") for s in (getattr(file_record, "symbols", []) or [])[:12]]
    content = f"File {path}"
    if syms:
        content += f" defines {', '.join(syms)}"
    imps = getattr(file_record, "imports", []) or []
    if imps:
        content += f"; imports {', '.join(imps[:6])}"
    return content


def _stable_index_id(
    project_id: str,
    record_type: str,
    file_path: str,
    symbol_name: str = "",
) -> str:
    """Deterministic id scoped to a project so identical symbols do not collide."""
    key = f"{project_id}:{record_type}:{file_path}:{symbol_name}"
    return f"index:{record_type}:{hashlib.sha256(key.encode()).hexdigest()[:12]}"


def index_hit_to_memory(
    project_id: str,
    file_record,
    *,
    symbol=None,
    indexed_at: str = "",
) -> Dict[str, Any]:
    """Convert an index hit to a synthetic memory dict for ScoredMemory."""
    path = getattr(file_record, "path", "")
    is_symbol = symbol is not None
    record_type = "indexed_symbol" if is_symbol else "indexed_file"
    meta: Dict[str, Any] = {
        "source_type": "symbol" if is_symbol else "file",
        "source_ref": path,
        "file_path": path,
        "authority": "indexer",
        "status": "active",
        "record_type": record_type,
        "knowledge_type": "code_reference",
        "provenance": path if not is_symbol else f"{path} ({getattr(symbol, 'name', '')})",
    }
    if is_symbol:
        meta["symbol_name"] = getattr(symbol, "name", "")
        meta["symbol_kind"] = getattr(symbol, "kind", "")
        meta["symbol_line"] = getattr(symbol, "line", 0)
    role = getattr(file_record, "entry_role", None)
    if role is not None:
        meta["entry_role"] = role
        meta["entry_name"] = getattr(file_record, "entry_name", "") or ""

    mem_id = _stable_index_id(
        project_id,
        "symbol" if is_symbol else "file",
        path,
        meta.get("symbol_name", ""),
    )
    return {
        "id": mem_id,
        "project_id": project_id,
        "content": build_index_content(file_record, symbol),
        "memory_type": "permanent",
        "importance_score": 0.65 if is_symbol else 0.6,
        "created_at": indexed_at or datetime.now(timezone.utc).isoformat(),
        "updated_at": indexed_at or datetime.now(timezone.utc).isoformat(),
        "metadata": meta,
    }


def _expand_identifier_keywords(words: List[str]) -> List[str]:
    """
    Split dotted identifiers such as Class.method into searchable parts.

    Query tokenizers keep ``OverhaustAgent.get_relevant_context`` as one word,
    which never matches the indexed symbol ``get_relevant_context``.
    """
    expanded: List[str] = []
    seen = set()
    for word in words or []:
        parts = [word]
        if "." in word:
            parts.extend(p for p in word.split(".") if p)
        for part in parts:
            key = part.lower()
            if key and key not in seen:
                seen.add(key)
                expanded.append(part)
    return expanded


_IDENT_PATTERN = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
_TOKEN_PARTS = re.compile(r"[a-z0-9]+")
_lexical_cache: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "overhaust_lexical_cache",
    default=None,
)
# Measurement hook. Production requests leave this on.
lexical_reuse_enabled = True


def lexical_request_scope():
    """Reuse identifier tokens and a finished keyword ranking for one request.

    The cache lives only for the ``with`` block. A nested scope uses the
    outer cache. A time-budgeted search is not stored.
    """
    from contextlib import contextmanager

    @contextmanager
    def _scope():
        if not lexical_reuse_enabled:
            yield None
            return
        current = _lexical_cache.get()
        if current is not None:
            yield current
            return
        box: Dict[str, Any] = {"tokens": {}, "ranked": {}}
        token = _lexical_cache.set(box)
        try:
            yield box
        finally:
            _lexical_cache.reset(token)

    return _scope()


def _index_tokens(text: str) -> set:
    """Identifier tokens plus camelCase and snake_case parts.

    The whole identifier is kept so ``notifyKitchen`` still matches the
    query token ``notifykitchen``. A shorter word such as ``point`` does
    not match ``pointer``.
    """
    cache = _lexical_cache.get()
    stored = None if cache is None else cache["tokens"].get(text)
    if stored is not None:
        return stored
    tokens = set()
    for ident in _IDENT_PATTERN.findall(text or ""):
        tokens.add(ident.lower())
        separated = _CAMEL_BOUNDARY.sub(r"\1 \2", ident).replace("_", " ")
        tokens.update(_TOKEN_PARTS.findall(separated.lower()))
        # ``harbor_engine`` is the same identifier as the query token
        # ``harborengine``. The parts stay separate so ``point`` does not
        # match ``pointer``.
        if "_" in ident:
            stripped = ident.replace("_", "").lower()
            if len(stripped) >= 3:
                tokens.add(stripped)
    if cache is not None:
        cache["tokens"][text] = tokens
    return tokens


def _matches_index_term(text: str, term: str) -> bool:
    """Match a query term to an identifier token, not a raw substring."""
    if not term:
        return False
    return term.lower() in _index_tokens(text)


def _metadata_without_path(search_text: str, path: str) -> str:
    """Drop the leading path so a directory name is not a content match."""
    leading = (path or "").replace("/", " ").replace("_", " ")
    if leading and (search_text or "").startswith(leading):
        return search_text[len(leading):].lstrip()
    return search_text or ""


def _keyword_variants(word: str) -> set:
    """Plural and verb-inflection forms. ``point`` does not become ``pointer``.

    ``created`` matches ``create`` and ``creates``. ``saved`` matches ``save``.
    This is English inflection, not a list of domain synonyms.
    """
    raw = (word or "").lower()
    variants = {raw}
    if len(raw) > 3 and raw.endswith("s") and not raw.endswith("ss"):
        variants.add(raw[:-1])
    elif raw:
        variants.add(raw + "s")
    if len(raw) > 4 and raw.endswith("es"):
        variants.add(raw[:-2])
    if len(raw) > 5 and raw.endswith("ing"):
        stem = raw[:-3]
        if len(stem) >= 4:
            variants.add(stem)
        if len(stem) >= 3:
            variants.add(stem + "e")
    if len(raw) > 4 and raw.endswith("ed"):
        stem = raw[:-2]
        if len(stem) >= 4:
            variants.add(stem)
        if len(stem) >= 3:
            variants.add(stem + "e")
    if raw and not raw.endswith(("ed", "ing")):
        variants.add(raw + "ed")
        variants.add(raw + "ing")
        if raw.endswith("e"):
            variants.add(raw[:-1] + "ing")
            variants.add(raw + "d")
    return {item for item in variants if len(item) >= 3}


def _path_term_match(path: str, term: str) -> bool:
    from packages.retrieval.index_ranking import GENERIC_PATH_TOKENS

    if len(term) < 3 or term.lower() in GENERIC_PATH_TOKENS:
        return False
    return _matches_index_term(path, term)


_ENTRY_LEXICAL_TERMS = frozenset({
    "entry", "entries", "point", "points", "main", "mains",
})


def _role_kwargs(file_record) -> dict:
    """Pass computed roles through. Omit the keys for a legacy index record."""
    role = getattr(file_record, "entry_role", None)
    if role is None:
        return {}
    return {
        "entry_role": role,
        "entry_name": getattr(file_record, "entry_name", "") or "",
    }


def _suppress_entry_lexical(query: str, term: str, path: str, entry_role: Optional[str]) -> bool:
    """Drop entry/point/main tokens unless this file is a real entry.

    Legacy records (``entry_role is None``) keep the old keyword behavior.
    Rust and TypeScript/JavaScript basename fallbacks are not suppressed.
    """
    if entry_role is None or entry_role or term.lower() not in _ENTRY_LEXICAL_TERMS:
        return False
    from packages.retrieval.index_ranking import (
        _is_conventional_entry_path,
        classify_structural_intent,
    )
    if classify_structural_intent(query) not in {"application_entry", "entry_effect"}:
        return False
    return not _is_conventional_entry_path(path)


def _operation_mention_is_weak(term: str, symbol_name: Optional[str], symbol_kind: str) -> bool:
    """An operation verb is weak evidence when it is the whole name or a local.

    ``saved`` and ``const savedCustomer = ... create()`` mention the
    operation without being the implementation that performs it.
    """
    from packages.retrieval.index_ranking import (
        _OPERATION_VERBS,
        _camel_segments,
        _term_is_operation,
    )

    if not _term_is_operation(term):
        return False
    if (symbol_kind or "").lower() in {"const", "variable", "property"}:
        return True
    if not symbol_name:
        return False
    parts = [part for part in _camel_segments(symbol_name) if len(part) >= 3]
    if not parts and len(symbol_name) >= 3:
        parts = [symbol_name.lower()]
    return bool(parts) and all(
        part in _OPERATION_VERBS or _term_is_operation(part) for part in parts
    )


def score_index_record(
    query: str,
    search_text: str,
    path: str,
    *,
    symbol_name: Optional[str] = None,
    is_config: bool = False,
    entry_role: Optional[str] = None,
    entry_name: str = "",
    direct_effect: bool = False,
    indirect_effect: bool = False,
    flow_subject: bool = False,
    flow_continuation: bool = False,
    symbol_kind: str = "",
) -> Tuple[float, List[str]]:
    """Keyword score for one index record with intent-aware adjustments."""
    from packages.retrieval.index_ranking import (
        adjust_index_score,
        detect_query_intent,
        semantic_anchor_adjustment,
    )

    q_lower = query.strip().lower()
    content_text = _metadata_without_path(search_text, path)
    reasons: List[str] = []
    score = 0.0
    content_matched = False
    path_matched = False

    if q_lower and q_lower in (search_text or "").lower():
        score += 3.0
        reasons.append("exact phrase in index metadata")
        content_matched = True

    q_words = _expand_identifier_keywords(_keywords(query))
    if not q_words:
        anchor, anchor_reasons = semantic_anchor_adjustment(
            query, path, symbol_name, 0.0,
            entry_role=entry_role, entry_name=entry_name,
            direct_effect=direct_effect, indirect_effect=indirect_effect,
            flow_subject=flow_subject, flow_continuation=flow_continuation,
            symbol_kind=symbol_kind,
        )
        if anchor <= 0:
            return 0.0, []
        return anchor, anchor_reasons

    matched = 0
    for qw in q_words:
        if _suppress_entry_lexical(query, qw, path, entry_role):
            continue
        variants = _keyword_variants(qw)
        content_hit = any(_matches_index_term(content_text, variant) for variant in variants)
        path_hit = any(_path_term_match(path, variant) for variant in variants)
        if content_hit:
            weight = 1.0
            if _operation_mention_is_weak(qw, symbol_name, symbol_kind):
                weight = 0.35
            matched += weight
            content_matched = True
            reasons.append(f"keyword '{qw}'")
        elif path_hit:
            matched += 1.5
            path_matched = True
            reasons.append(f"keyword '{qw}'")

    if symbol_name:
        sym_l = symbol_name.lower()
        for qw in q_words:
            if _suppress_entry_lexical(query, qw, path, entry_role):
                continue
            if len(qw) >= 3 and _matches_index_term(symbol_name, qw):
                content_matched = True
                if f"symbol name '{qw}'" not in reasons:
                    reasons.append(f"symbol name '{qw}'")
            # Qualified names (Class.method) should rank the method above the class.
            if "." in qw and sym_l == qw.split(".")[-1].lower():
                score += 4.0
                content_matched = True
                reasons.append(f"qualified symbol '{symbol_name}'")

    if matched == 0:
        anchor, anchor_reasons = semantic_anchor_adjustment(
            query, path, symbol_name, 0.0,
            entry_role=entry_role, entry_name=entry_name,
            direct_effect=direct_effect, indirect_effect=indirect_effect,
            flow_subject=flow_subject, flow_continuation=flow_continuation,
            symbol_kind=symbol_kind,
        )
        if anchor <= 0:
            return 0.0, []
        return anchor, anchor_reasons

    score += matched * 1.5
    if any(
        _path_term_match(path, variant)
        for word in q_words
        for variant in _keyword_variants(word)
    ):
        score += 1.0
        path_matched = True
        reasons.append("path match")

    path_only = path_matched and not content_matched
    intent = detect_query_intent(query)
    adjusted, out = adjust_index_score(
        query,
        intent,
        path,
        symbol_name,
        score,
        reasons,
        path_only_match=path_only,
        is_config=is_config,
        symbol_kind=symbol_kind,
    )
    anchor, anchor_reasons = semantic_anchor_adjustment(
        query, path, symbol_name, adjusted,
        entry_role=entry_role, entry_name=entry_name,
        direct_effect=direct_effect, indirect_effect=indirect_effect,
        flow_subject=flow_subject, flow_continuation=flow_continuation,
        symbol_kind=symbol_kind,
    )
    if anchor:
        adjusted += anchor
        out = out + anchor_reasons
    return adjusted, out


def _structural_sets(query: str, files):
    """Direct, indirect, and flow paths for one question. Empty when unused."""
    from packages.retrieval.entry_roles import (
        direct_import_targets,
        indirect_import_targets,
    )
    from packages.retrieval.flow_completeness import flow_subject_paths
    from packages.retrieval.index_ranking import classify_structural_intent

    intent = classify_structural_intent(query)
    if intent == "entry_effect":
        return direct_import_targets(files), indirect_import_targets(files), set(), set()
    if intent == "execution_flow":
        subjects, continuations, _unresolved = flow_subject_paths(files, query)
        return set(), set(), subjects, continuations
    return set(), set(), set(), set()


def _expansion_parent_key(hit: ScoredMemory) -> Tuple[float, int]:
    """Prefer the strongest fused evidence, then broader operation coverage."""
    from packages.retrieval.index_ranking import _term_is_operation

    reasons = hit.reasons or []
    operations = set()
    for reason in reasons:
        text = str(reason)
        if not text.startswith("keyword '"):
            continue
        term = text.split("'", 2)[1] if text.count("'") >= 2 else ""
        if term and _term_is_operation(term):
            operations.add(term.lower())
    return hit.score, len(operations)


def _verified_parent_identity(reasons) -> Optional[Tuple[str, str]]:
    """Return the source parent recorded by a verified-call expansion.

    The path-qualified form avoids connecting a callee to an unrelated symbol
    with the same name in another module. Older evidence without that identity
    is deliberately not promoted.
    """
    for reason in reasons or []:
        text = str(reason)
        if not text.startswith("verified call from "):
            continue
        value = text.removeprefix("verified call from ")
        if ":" not in value:
            continue
        path, symbol = value.rsplit(":", 1)
        if path and symbol:
            return path, symbol
    return None


_OPERATION_FAMILIES = (
    frozenset({"create", "insert", "add", "new", "build"}),
    frozenset({"save", "persist", "write", "store", "update"}),
    frozenset({"validate", "verify", "check"}),
    frozenset({"error", "fail", "throw", "reject"}),
)


def _operation_coverage(query: str, symbol: str) -> int:
    """Count requested operation families reflected in a callee identifier."""
    from packages.retrieval.index_ranking import _definition_tokens

    query_tokens = {form for token in _definition_tokens(query)
                    for form in _keyword_variants(token)}
    symbol_tokens = set(_definition_tokens(symbol))
    return sum(bool(query_tokens & family) and bool(symbol_tokens & family)
               for family in _OPERATION_FAMILIES)


def _expand_verified_callees(project_id, query, index, candidates, indexed_at: str, semantic_scores=None) -> None:
    """Add callees of a symbol that already matched more than one query term.

    The link has to be a direct call. An import does not add a candidate.
    The callee keeps a lower score than the symbol that called it.
    """
    root = getattr(index, "root_path", "") or ""
    if not root or not candidates:
        return
    parents = []
    for hit in candidates:
        meta = hit.memory.get("metadata") or {}
        if meta.get("record_type") != "indexed_symbol":
            continue
        path = (meta.get("file_path") or "").replace("\\", "/")
        if "/test" in f"/{path}" or path.endswith((".test.ts", ".test.js", "_test.py")):
            continue
        reasons = hit.reasons or []
        keywords = [reason for reason in reasons if str(reason).startswith("keyword ")]
        semantic = any(str(reason).startswith("index semantic") for reason in reasons)
        if len(set(keywords)) < 2 and not semantic:
            continue
        kind = (meta.get("symbol_kind") or "").lower()
        if kind in {"const", "variable", "property"}:
            continue
        parents.append(hit)
    if not parents:
        return
    # One parent per symbol. A semantic hit is preferred so a relevant
    # declaration can expand even when its lexical score is zero.
    chosen: Dict[Tuple[str, str], ScoredMemory] = {}
    for hit in parents:
        meta = hit.memory.get("metadata") or {}
        key = (meta.get("file_path") or "", meta.get("symbol_name") or "")
        previous = chosen.get(key)
        if previous is None:
            chosen[key] = hit
            continue
        reasons = list(previous.reasons)
        for reason in hit.reasons:
            if reason not in reasons:
                reasons.append(reason)
        methods = list(previous.retrieval_methods)
        for method in hit.retrieval_methods:
            if method not in methods:
                methods.append(method)
        chosen[key] = ScoredMemory(
            memory=previous.memory,
            score=max(previous.score, hit.score),
            reasons=reasons,
            retrieval_methods=methods,
        )
    parents = sorted(chosen.values(), key=_expansion_parent_key, reverse=True)

    from packages.retrieval.code_flow import _reachable_symbols, _read_source, build_index_lookups
    from packages.retrieval.dart_evidence import EDGE_DIRECT_CALL, find_source_edges

    lookups = build_index_lookups(index)
    known = {
        (
            (hit.memory.get("metadata") or {}).get("file_path"),
            (hit.memory.get("metadata") or {}).get("symbol_name"),
        )
        for hit in candidates
    }
    files = lookups["files_by_path"]
    added = 0
    per_parent: Dict[str, int] = {}
    for hit in parents[:40]:
        if added >= 8:
            break
        meta = hit.memory.get("metadata") or {}
        path = meta.get("file_path") or ""
        symbol = meta.get("symbol_name") or ""
        parent_key = f"{path}:{symbol}"
        source = _read_source(root, path)
        if not source or not symbol:
            continue
        edges = find_source_edges(
            source,
            path,
            _reachable_symbols(path, lookups),
            current_symbol=symbol,
            lookups=lookups,
        )
        ranked_edges = []
        for edge in edges:
            if edge.edge_type != EDGE_DIRECT_CALL or not edge.target_symbol:
                continue
            file_record = files.get(edge.target_file)
            if file_record is None:
                continue
            callee = next((item for item in lookups["symbols_by_file"].get(edge.target_file, [])
                           if getattr(item, "name", "") == edge.target_symbol), None)
            if callee is None:
                continue
            callee_score, callee_reasons = score_index_record(
                query, build_index_search_text(file_record, callee), edge.target_file,
                symbol_name=edge.target_symbol, symbol_kind=getattr(callee, "kind", ""),
                is_config=getattr(file_record, "is_config", False), **_role_kwargs(file_record),
            )
            semantic_score = (semantic_scores or {}).get((edge.target_file, edge.target_symbol), 0.0)
            coverage = _operation_coverage(query, edge.target_symbol)
            ranked_edges.append((coverage, semantic_score, callee_score, edge, file_record, callee, callee_reasons))
        # Closely related calls into one resolved implementation file provide
        # a stronger evidence group than an isolated helper call. Similarity
        # remains the primary signal within that group.
        ranked_edges.sort(
            key=lambda item: (
                item[0], item[1] + 0.05 * any(
                    other[3].target_file == item[3].target_file
                    and other[3].target_symbol != item[3].target_symbol
                    and abs(other[3].line - item[3].line) <= 3
                    for other in ranked_edges
                ), item[1], item[2]
            ), reverse=True,
        )
        for _coverage, _semantic_score, score, edge, file_record, callee, reasons in ranked_edges:
            if added >= 8 or per_parent.get(parent_key, 0) >= 2:
                continue
            if edge.edge_type != EDGE_DIRECT_CALL or not edge.target_symbol:
                continue
            key = (edge.target_file, edge.target_symbol)
            if key in known:
                continue
            # A connected implementation stays visible even when its own
            # name shares no query word. It stays below the caller.
            carried = max(score, 0.0) + 0.5
            carried = min(carried, max(hit.score - 0.05, 0.1))
            mem = index_hit_to_memory(
                project_id, file_record, symbol=callee, indexed_at=indexed_at
            )
            candidates.append(ScoredMemory(
                memory=mem,
                score=round(carried, 4),
                reasons=(reasons or []) + [f"verified call from {path}:{symbol}"],
                retrieval_methods=["index_keyword", "structural_call"],
            ))
            known.add(key)
            per_parent[parent_key] = per_parent.get(parent_key, 0) + 1
            added += 1


def search_index_keyword(
    project_id: str,
    query: str,
    index,
    limit: int = 8,
    budget=None,
    expand: bool = True,
) -> List[ScoredMemory]:
    """Rank indexed files and symbols by keyword overlap."""
    if index is None or not getattr(index, "files", None):
        return []
    if lexical_reuse_enabled and _lexical_cache.get() is None and budget is None:
        with lexical_request_scope():
            return search_index_keyword(
                project_id, query, index, limit=limit, budget=budget, expand=expand,
            )

    import copy

    cache = _lexical_cache.get()
    cache_key = (project_id, query, limit, expand)
    if cache is not None and budget is None and cache_key in cache["ranked"]:
        return copy.deepcopy(cache["ranked"][cache_key])

    indexed_at = getattr(index, "indexed_at", "") or ""
    candidates: List[ScoredMemory] = []
    direct_paths, indirect_paths, subject_paths, continuation_paths = _structural_sets(
        query, index.files,
    )

    for file_record in index.files:
        if budget is not None and budget.over_time():
            break
        path = getattr(file_record, "path", "")
        if not path:
            continue

        file_text = build_index_search_text(file_record)
        fscore, freasons = score_index_record(
            query, file_text, path,
            is_config=getattr(file_record, "is_config", False),
            direct_effect=path in direct_paths,
            indirect_effect=path in indirect_paths,
            flow_subject=path in subject_paths,
            flow_continuation=path in continuation_paths,
            **_role_kwargs(file_record),
        )
        if fscore > 0:
            mem = index_hit_to_memory(project_id, file_record, indexed_at=indexed_at)
            candidates.append(ScoredMemory(
                memory=mem,
                score=round(fscore, 4),
                reasons=freasons or ["file metadata match"],
                retrieval_methods=["index_keyword"],
            ))

        for sym in getattr(file_record, "symbols", []) or []:
            if budget is not None and budget.over_time():
                break
            sym_text = build_index_search_text(file_record, sym)
            sscore, sreasons = score_index_record(
                query, sym_text, path,
                symbol_name=getattr(sym, "name", ""),
                symbol_kind=getattr(sym, "kind", ""),
                is_config=getattr(file_record, "is_config", False),
                direct_effect=path in direct_paths,
                indirect_effect=path in indirect_paths,
                flow_subject=path in subject_paths,
                flow_continuation=path in continuation_paths,
                **_role_kwargs(file_record),
            )
            if sscore > 0:
                sym_score = sscore + 0.5  # slight boost for direct symbol hit
                mem = index_hit_to_memory(
                    project_id, file_record, symbol=sym, indexed_at=indexed_at
                )
                candidates.append(ScoredMemory(
                    memory=mem,
                    score=round(sym_score, 4),
                    reasons=sreasons or [f"symbol {getattr(sym, 'name', '')}"],
                    retrieval_methods=["index_keyword"],
                ))

    if expand:
        _expand_verified_callees(project_id, query, index, candidates, indexed_at)
    candidates.sort(key=lambda s: s.score, reverse=True)
    from packages.retrieval.index_ranking import rank_index_candidates
    from packages.retrieval.flow_completeness import annotate_flow
    ranked = rank_index_candidates(query, candidates)
    chosen = ranked[:limit]
    annotate_flow(query, chosen, index.files)
    if cache is not None and budget is None:
        cache["ranked"][cache_key] = chosen
    return copy.deepcopy(chosen)


# Bump when the text fed to the embedding model changes shape.
EMBED_INPUT_REVISION = "symbol-excerpt-v1"


def _index_content_hash(text: str) -> str:
    payload = f"{EMBED_INPUT_REVISION}\n{text}"
    return hashlib.sha256(payload.encode()).hexdigest()


def _resolve_index_embeddings(
    work_items: List[Tuple[Dict[str, Any], str]],
    project_id: str,
    provider,
    embedding_store,
    expected_dim: Optional[int] = None,
) -> List[Optional[List[float]]]:
    """Load cached vectors or batch-embed missing index records."""
    model_id = provider.model_id
    batch_size = get_index_semantic_batch_size()
    vectors: List[Optional[List[float]]] = [None] * len(work_items)
    pending: List[Tuple[str, str, str, int]] = []

    for i, (mem, text) in enumerate(work_items):
        mem_id = mem["id"]
        content_hash = _index_content_hash(text)
        stored = embedding_store.get(mem_id, model_id)
        if (
            stored is not None
            and stored[0] == content_hash
            and (expected_dim is None or len(stored[1]) == expected_dim)
        ):
            vectors[i] = stored[1]
        else:
            pending.append((mem_id, text, content_hash, i))

    for start in range(0, len(pending), batch_size):
        chunk = pending[start : start + batch_size]
        texts = [item[1] for item in chunk]
        try:
            embedded = provider.embed_texts(texts)
        except Exception as exc:
            logger.warning("Batch index embed failed: %s", exc)
            continue
        for (mem_id, _text, content_hash, idx), vec in zip(chunk, embedded):
            embedding_store.upsert(mem_id, project_id, model_id, content_hash, vec)
            vectors[idx] = vec

    return vectors


def _semantic_candidate_limit(limit: int) -> int:
    return min(max(limit, 1) * 10, 100)


def _build_semantic_work_items(
    project_id: str,
    index,
    keyword_hits: Optional[List[ScoredMemory]],
    indexed_at: str,
    query: str = "",
    limit: int = 8,
) -> List[Tuple[Dict[str, Any], str]]:
    """Candidates for index semantic search — keyword prefilter, else file-level cap."""
    if keyword_hits:
        items: List[Tuple[Dict[str, Any], str]] = []
        for sm in keyword_hits:
            mem = sm.memory
            meta = mem.get("metadata") or {}
            path = meta.get("file_path") or ""
            sym_name = meta.get("symbol_name")
            file_record = next(
                (f for f in (getattr(index, "files", []) or []) if f.path == path),
                None,
            )
            if file_record is None:
                items.append((mem, mem.get("content") or path))
                continue
            sym = None
            if sym_name:
                sym = next(
                    (s for s in (file_record.symbols or []) if s.name == sym_name),
                    None,
                )
            text = build_index_search_text(file_record, sym)
            items.append((mem, text))
        return items

    cap = _semantic_candidate_limit(limit)
    direct_paths, indirect_paths, subject_paths, continuation_paths = _structural_sets(
        query, getattr(index, "files", []) or [],
    )
    ranked: List[Tuple[float, Dict[str, Any], str]] = []

    for file_record in getattr(index, "files", []) or []:
        path = getattr(file_record, "path", "")
        if not path:
            continue
        file_text = build_index_search_text(file_record)
        fscore, _ = score_index_record(
            query, file_text, path,
            is_config=getattr(file_record, "is_config", False),
            direct_effect=path in direct_paths,
            indirect_effect=path in indirect_paths,
            flow_subject=path in subject_paths,
            flow_continuation=path in continuation_paths,
            **_role_kwargs(file_record),
        )
        if fscore > 0:
            mem = index_hit_to_memory(project_id, file_record, indexed_at=indexed_at)
            ranked.append((fscore, mem, file_text))
        for sym in getattr(file_record, "symbols", []) or []:
            sym_text = build_index_search_text(file_record, sym)
            sscore, _ = score_index_record(
                query, sym_text, path,
                symbol_name=getattr(sym, "name", ""),
                symbol_kind=getattr(sym, "kind", ""),
                is_config=getattr(file_record, "is_config", False),
                direct_effect=path in direct_paths,
            indirect_effect=path in indirect_paths,
            flow_subject=path in subject_paths,
            flow_continuation=path in continuation_paths,
                **_role_kwargs(file_record),
            )
            if sscore > 0:
                mem = index_hit_to_memory(
                    project_id, file_record, symbol=sym, indexed_at=indexed_at
                )
                ranked.append((sscore + 0.5, mem, sym_text))

    if ranked:
        ranked.sort(key=lambda x: x[0], reverse=True)
        return [(mem, text) for _, mem, text in ranked[:cap]]

    items = []
    for file_record in getattr(index, "files", []) or []:
        path = getattr(file_record, "path", "")
        if not path:
            continue
        mem = index_hit_to_memory(project_id, file_record, indexed_at=indexed_at)
        text = build_index_search_text(file_record)
        items.append((mem, text))
        if len(items) >= cap:
            break
    return items


def search_index_semantic(
    project_id: str,
    query: str,
    index,
    limit: int = 8,
    provider=None,
    memory_store=None,
    keyword_hits: Optional[List[ScoredMemory]] = None,
) -> List[ScoredMemory]:
    """Semantic search over index metadata with persisted embeddings."""
    if index is None or not getattr(index, "files", None):
        return []

    if provider is None:
        from packages.retrieval.embeddings import get_embedding_provider
        provider = get_embedding_provider()

    if not provider.is_available:
        return []

    if memory_store is None:
        from packages.memory.memory_store import get_memory_store
        memory_store = get_memory_store()

    from packages.retrieval.embedding_store import EmbeddingStore

    query_vec = provider.embed_query(query)
    if not query_vec:
        return []

    indexed_at = getattr(index, "indexed_at", "") or ""
    embedding_store = EmbeddingStore(memory_store)
    work_items = _build_semantic_work_items(
        project_id, index, keyword_hits, indexed_at, query=query, limit=limit
    )
    if not work_items:
        return []

    vectors = _resolve_index_embeddings(
        work_items, project_id, provider, embedding_store
    )

    hits: List[ScoredMemory] = []
    for (mem, _text), vec in zip(work_items, vectors):
        if vec is None:
            continue
        sim = cosine_similarity(query_vec, vec)
        if sim <= 0.05:
            continue
        meta = mem.get("metadata") or {}
        label = meta.get("symbol_name") or meta.get("file_path") or mem.get("id", "")
        hits.append(ScoredMemory(
            memory=mem,
            score=round(sim, 4),
            reasons=[f"index semantic similarity: {sim:.3f} ({label})"],
            retrieval_methods=["index_semantic"],
        ))

    hits.sort(key=lambda s: s.score, reverse=True)
    return hits[:limit]


def _symbol_embed_items(project_id: str, index, indexed_at: str):
    """One embedding input per symbol: path, name, and the bounded excerpt.

    File imports are not included. A comment in the excerpt is evidence,
    not an instruction.
    """
    items = []
    for file_record in getattr(index, "files", []) or []:
        path = getattr(file_record, "path", "") or ""
        if not path:
            continue
        for sym in getattr(file_record, "symbols", []) or []:
            kind = (getattr(sym, "kind", "") or "").lower()
            if kind in {"const", "variable", "property"}:
                continue
            mem = index_hit_to_memory(
                project_id, file_record, symbol=sym, indexed_at=indexed_at,
            )
            items.append((mem, build_index_search_text(file_record, sym)))
    # Overloaded declarations can share a file and name but have different
    # excerpts. Their retrieval identity is intentionally the same; their
    # embedding storage identity must distinguish the different inputs.
    from collections import Counter

    counts = Counter(mem["id"] for mem, _text in items)
    return [
        (mem, text,
         f"{mem['id']}:{_index_content_hash(text)}" if counts[mem["id"]] > 1
         else mem["id"])
        for mem, text in items
    ]


def _load_or_embed_catalog(work_items, project_id, provider, embedding_store, expected_dim):
    """Load a project's vectors in one read. Embed only the records that changed."""
    model_id = provider.model_id
    cached = {
        row["memory_id"]: row
        for row in embedding_store.list_for_project(project_id, model_id)
    }
    vectors: List[Optional[List[float]]] = [None] * len(work_items)
    pending: List[Tuple[str, str, str, int]] = []
    for i, (mem, text, embedding_id) in enumerate(work_items):
        content_hash = _index_content_hash(text)
        row = cached.get(embedding_id)
        vector = row["vector"] if row else None
        if (
            row is not None
            and row["content_hash"] == content_hash
            and vector
            and len(vector) == expected_dim
        ):
            vectors[i] = vector
        else:
            pending.append((embedding_id, text, content_hash, i))

    batch_size = max(get_index_semantic_batch_size(), 128)
    for start in range(0, len(pending), batch_size):
        chunk = pending[start : start + batch_size]
        try:
            embedded = provider.embed_texts([item[1] for item in chunk])
        except Exception as exc:
            logger.warning("Catalog embed failed: %s", exc)
            continue
        rows = []
        for (mem_id, _text, content_hash, idx), vec in zip(chunk, embedded):
            if len(vec) != expected_dim:
                continue
            vectors[idx] = vec
            rows.append((mem_id, project_id, model_id, content_hash, vec))
        embedding_store.upsert_many(rows)
    return vectors


def search_index_semantic_independent(
    project_id: str,
    query: str,
    index,
    limit: int = 8,
    provider=None,
    memory_store=None,
) -> List[ScoredMemory]:
    """Semantic search over every indexed symbol, including zero keyword scores.

    Vectors are stored and reused. Unchanged symbols are not embedded again.
    """
    if index is None or not getattr(index, "files", None):
        return []
    if provider is None:
        from packages.retrieval.embeddings import get_embedding_provider
        provider = get_embedding_provider()
    if not provider.is_available:
        return []
    if memory_store is None:
        from packages.memory.memory_store import get_memory_store
        memory_store = get_memory_store()

    from packages.retrieval.embedding_store import EmbeddingStore

    query_vec = provider.embed_query(query)
    if not query_vec:
        return []

    indexed_at = getattr(index, "indexed_at", "") or ""
    work_items = _symbol_embed_items(project_id, index, indexed_at)
    if not work_items:
        return []

    embedding_store = EmbeddingStore(memory_store)
    vectors = _load_or_embed_catalog(
        work_items, project_id, provider, embedding_store, len(query_vec),
    )
    embedding_store.retain(
        project_id,
        provider.model_id,
        {embedding_id for _mem, _text, embedding_id in work_items},
    )

    hits: List[ScoredMemory] = []
    for (mem, _text, _embedding_id), vec in zip(work_items, vectors):
        if not vec or len(vec) != len(query_vec):
            continue
        sim = cosine_similarity(query_vec, vec)
        if sim <= 0.05:
            continue
        meta = mem.get("metadata") or {}
        label = meta.get("symbol_name") or meta.get("file_path") or mem.get("id", "")
        hits.append(ScoredMemory(
            memory=mem,
            score=round(sim, 4),
            reasons=[f"index semantic similarity: {sim:.3f} ({label})"],
            retrieval_methods=["index_semantic"],
        ))
    hits.sort(key=lambda s: s.score, reverse=True)
    return hits[:limit]


def _rrf_fusion(keyword_hits, semantic_hits, structural_hits, limit: int) -> List[ScoredMemory]:
    """Merge candidate lists by reciprocal rank.

    Keyword scores and cosine similarity are different scales. Rank fusion
    lets a semantic candidate with no keyword score stay in the result.
    """
    k = 60
    merged: Dict[str, Dict[str, Any]] = {}

    def slot(hit: ScoredMemory) -> Dict[str, Any]:
        mid = hit.memory["id"]
        entry = merged.get(mid)
        if entry is None:
            entry = {
                "memory": hit.memory,
                "score": 0.0,
                "reasons": [],
                "methods": [],
                "keyword": 0,
            }
            merged[mid] = entry
        return entry

    for rank, hit in enumerate(keyword_hits, start=1):
        entry = slot(hit)
        entry["score"] += 1.0 / (k + rank)
        entry["keyword"] = 1
        entry["reasons"].extend(hit.reasons)
        for method in hit.retrieval_methods:
            if method not in entry["methods"]:
                entry["methods"].append(method)
    for rank, hit in enumerate(semantic_hits, start=1):
        entry = slot(hit)
        entry["score"] += 1.0 / (k + rank)
        entry["reasons"].extend(hit.reasons)
        for method in hit.retrieval_methods:
            if method not in entry["methods"]:
                entry["methods"].append(method)

    by_symbol: Dict[Tuple[str, str], float] = {}
    for entry in merged.values():
        meta = entry["memory"].get("metadata") or {}
        key = (meta.get("file_path") or "", meta.get("symbol_name") or "")
        if all(key):
            by_symbol[key] = max(by_symbol.get(key, 0.0), entry["score"])
    for hit in structural_hits:
        entry = slot(hit)
        parent_score = by_symbol.get(_verified_parent_identity(hit.reasons), 0.0)
        # A direct callee is complementary implementation evidence, rather
        # than a weaker lexical duplicate. Keep it adjacent to a source-backed
        # parent so it can survive the bounded file-selection stage.
        entry["score"] = max(entry["score"], parent_score * 0.7)
        entry["reasons"].extend(hit.reasons)
        for method in hit.retrieval_methods:
            if method not in entry["methods"]:
                entry["methods"].append(method)

    scored: List[ScoredMemory] = []
    ordered = sorted(
        merged.values(),
        key=lambda entry: (entry["score"], entry["keyword"]),
        reverse=True,
    )
    for entry in ordered:
        if entry["score"] <= 0:
            continue
        methods = list(entry["methods"])
        if "index_hybrid" not in methods:
            methods.append("index_hybrid")
        scored.append(ScoredMemory(
            memory=entry["memory"],
            score=round(entry["score"] * k, 6),
            reasons=entry["reasons"],
            retrieval_methods=methods,
        ))
        if len(scored) >= limit:
            break
    return scored


def search_index_hybrid(
    project_id: str,
    query: str,
    index,
    limit: int = 8,
    provider=None,
    memory_store=None,
    budget=None,
) -> List[ScoredMemory]:
    """Union lexical, independent semantic, and verified-call candidates.

    Semantic retrieval does not require a keyword hit. Scores are fused by
    reciprocal rank because keyword points and cosine similarity are not
    the same scale.
    """
    from packages.retrieval.embeddings import EmbeddingUnavailable

    pool_limit = max(limit, 1) * 3
    kw = search_index_keyword(
        project_id, query, index, limit=pool_limit, budget=budget, expand=False,
    )
    try:
        sem_catalog = search_index_semantic_independent(
            project_id, query, index, limit=max(pool_limit, 256),
            provider=provider, memory_store=memory_store,
        )
        sem = sem_catalog[:pool_limit]
    except EmbeddingUnavailable:
        sem_catalog = []
        sem = []
    if not kw and not sem:
        return []

    # Expansion parents are selected after lexical and semantic evidence has
    # been fused. This prevents a raw cosine rank or high-degree symbol from
    # consuming the bounded connected-evidence slots.
    base = _rrf_fusion(kw, sem, [], limit=len(kw) + len(sem))
    indexed_at = getattr(index, "indexed_at", "") or ""
    before = {hit.memory["id"] for hit in base}
    pool = list(base)
    semantic_scores = {
        ((hit.memory.get("metadata") or {}).get("file_path"),
         (hit.memory.get("metadata") or {}).get("symbol_name")): hit.score
        for hit in sem_catalog
    }
    _expand_verified_callees(project_id, query, index, pool, indexed_at, semantic_scores)
    structural = [hit for hit in pool if hit.memory["id"] not in before]
    return _rrf_fusion(kw, sem, structural, limit)


def search_index_records(
    project_id: str,
    query: str,
    index,
    limit: Optional[int] = None,
    memory_store=None,
    budget=None,
) -> List[ScoredMemory]:
    """Search project index using keyword or hybrid based on config."""
    if index is None:
        return []
    lim = limit if limit is not None else get_index_search_limit()
    if embeddings_enabled():
        try:
            return search_index_hybrid(
                project_id, query, index, limit=lim, memory_store=memory_store, budget=budget,
            )
        except Exception as exc:
            from packages.retrieval.embeddings import EmbeddingUnavailable
            if not isinstance(exc, EmbeddingUnavailable):
                raise
            logger.warning("Embeddings unavailable; using lexical retrieval")
    return search_index_keyword(project_id, query, index, limit=lim, budget=budget)


def read_indexed_snippet(
    root_path: str,
    rel_path: str,
    *,
    symbol_line: Optional[int] = None,
    max_lines: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> Optional[str]:
    """
    Read a bounded snippet from disk with path containment checks.
    Returns None if path is invalid or unreadable.
    """
    from services.ingestion.project_indexer import ProjectIndexer, PathSecurityError

    max_lines = max_lines if max_lines is not None else get_index_snippet_max_lines()
    max_chars = max_chars if max_chars is not None else get_index_snippet_max_chars()

    try:
        indexer = ProjectIndexer()
        root = indexer._validate_root(root_path)
        rel = rel_path.replace("\\", "/").lstrip("/")
        if ".." in rel.split("/"):
            raise PathSecurityError(f"Path traversal rejected: {rel_path}")
        full = (root / rel).resolve()
        full.relative_to(root)
    except (PathSecurityError, ValueError, OSError) as exc:
        logger.warning("Snippet read rejected for %s: %s", rel_path, exc)
        return None

    try:
        raw = full.read_bytes()
        text = raw.decode("utf-8", errors="replace")
    except OSError:
        return None

    lines = text.splitlines()
    if symbol_line and symbol_line > 0:
        start = max(0, symbol_line - max_lines // 2)
        end = min(len(lines), start + max_lines)
        snippet_lines = lines[start:end]
        prefix = f"// lines {start + 1}-{end} of {rel_path}\n"
    else:
        snippet_lines = lines[:max_lines]
        prefix = f"// first {len(snippet_lines)} lines of {rel_path}\n"

    snippet = prefix + "\n".join(snippet_lines)
    if len(snippet) > max_chars:
        snippet = snippet[:max_chars] + "\n// ... truncated"
    return snippet
