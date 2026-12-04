"""Decide whether a retrieved execution flow is complete.

The beam search in ``code_flow`` still returns the best path it can expand.
It does not mark that path insufficient when an indexed import of the
subject file is absent from the path. This module reads those same import
records and records the gap on the retrieved hits. It does not search again.
"""

from __future__ import annotations

import posixpath
from typing import Set, Tuple

from packages.retrieval.entry_roles import _is_project_import, resolve_import
from packages.retrieval.index_ranking import (
    classify_structural_intent,
    mentions_any_subject,
    subject_identifiers,
)


def _by_path(files) -> dict:
    return {
        (getattr(record, "path", "") or "").replace("\\", "/"): record
        for record in files
        if getattr(record, "path", "")
    }


def flow_subject_paths(files, query: str) -> Tuple[Set[str], Set[str], Set[str]]:
    """Subject files, their resolved continuations, and files with a broken import."""
    by_path = _by_path(files)
    subjects = subject_identifiers(query)
    subject_paths = set()
    for path, record in by_path.items():
        names = [path, posixpath.basename(path), posixpath.splitext(posixpath.basename(path))[0]]
        names.extend(getattr(symbol, "name", "") for symbol in (getattr(record, "symbols", []) or []))
        if any(mentions_any_subject(name, subjects) for name in names):
            subject_paths.add(path)
    continuations = set()
    unresolved = set()
    for path in subject_paths:
        record = by_path[path]
        for imported in getattr(record, "imports", []) or []:
            text = str(imported)
            if not _is_project_import(text):
                continue
            targets = resolve_import(path, text, by_path)
            if len(targets) > 1:
                named = [target for target in targets if mentions_any_subject(target, subjects)]
                if named:
                    targets = named
            if targets:
                continuations.update(target for target in targets if target not in subject_paths)
            else:
                unresolved.add(path)
    return subject_paths, continuations, unresolved


def annotate_flow(query: str, hits, files) -> None:
    """Append one gap reason when the retrieved flow is not complete."""
    if classify_structural_intent(query) != "execution_flow" or not hits:
        return
    subjects, continuations, unresolved = flow_subject_paths(files, query)
    returned = []
    for hit in hits:
        meta = hit.memory.get("metadata") or {}
        path = meta.get("file_path") or meta.get("source_ref") or ""
        if path and path not in returned:
            returned.append(path)
    returned_set = set(returned)
    if not subjects or not (subjects & returned_set):
        reason = "flow: subject missing"
    elif unresolved & returned_set:
        reason = "flow: unresolved import"
    elif any(path not in returned_set for path in continuations):
        reason = "flow: missing hop"
    elif len(continuations) > 1:
        reason = "flow: several continuations"
    else:
        return
    for hit in hits:
        if reason not in hit.reasons:
            hit.reasons.append(reason)
