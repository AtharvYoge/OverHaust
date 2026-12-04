"""Versioned lossless deduplication of bounded source evidence for MCP."""
import copy
import json
import re

_HEADER = re.compile(r"^// lines (\d+)-(\d+) of (.+)\n")


def serialize_compact(payload):
    return json.dumps(payload, separators=(",", ":"), default=str)


def compact_context(payload, *, root_path=None, token_budget=None):
    out = copy.deepcopy(payload)
    source = {}
    def collect(item):
        snippet = item.get("snippet")
        if not isinstance(snippet, str):
            return
        match = _HEADER.match(snippet)
        if not match or match[3] != item.get("path") or "// ... truncated" in snippet:
            return  # Unstructured memories and unknown formats remain intact.
        start = int(match[1])
        lines = snippet[match.end():].splitlines()
        path = match[3]
        bucket = source.setdefault(path, {})
        for number, line in enumerate(lines, start):
            if number in bucket and bucket[number] != line:
                return  # Conflicting snapshots remain inline, never silently replaced.
        bucket.update(enumerate(lines, start))
        item.pop("snippet")
        item["source_range"] = [start, start + len(lines) - 1]
    for key in ("relevant_files", "evidence"):
        for item in out.get(key, []):
            collect(item)
    # Existing file snippets can be centered on another symbol in that file.
    # Add bounded implementation spans for every selected symbol before merging.
    if root_path and not out.get("insufficient_evidence"):
        from packages.retrieval.index_retrieval import read_indexed_snippet
        delivered = {f.get("path") for f in out.get("relevant_files", [])}
        for symbol in out.get("relevant_symbols", []):
            path, line = symbol.get("file"), symbol.get("line")
            if path not in delivered or not isinstance(line, int) or line < 1:
                continue
            snippet = read_indexed_snippet(root_path, path, symbol_line=line + 29,
                                           max_lines=60, max_chars=12000)
            if snippet:
                item = {"path": path, "snippet": snippet}
                collect(item)
                if "snippet" in item:
                    out.setdefault("supplemental_source", []).append(item)
    spans = []
    for path, lines in source.items():
        numbers = sorted(lines)
        groups = []
        for number in numbers:
            if not groups or number != groups[-1][-1] + 1:
                groups.append([])
            groups[-1].append(number)
        for group in groups:
            spans.append({"path": path, "start_line": group[0], "end_line": group[-1],
                          "text": "\n".join(lines[n] for n in group)})
    out.pop("context", None)  # Rendered duplicate; structured memories remain.
    out["format"] = "compact-v1"
    out["source_spans"] = spans
    out["source_scope"] = "Selected bounded excerpts only; source outside listed ranges is omitted. Function completeness is not guaranteed."
    out["expansion"] = {"tool": "get_relevant_context", "detail": "full",
                        "hint": "Use an exact symbol prompt for targeted retrieval; trace_code_flow supports max_steps. Read listed repository paths for additional source lines."}
    out.pop("metrics", None)  # Legacy response-size counters describe another format.
    budget = token_budget if token_budget is not None else 6000
    if isinstance(budget, bool) or not isinstance(budget, int) or budget < 1:
        raise ValueError("token_budget must be a positive integer")
    out["delivery"] = {"token_budget": budget, "budget_kind": "soft serialized response estimate",
                       "token_method": "ceil(UTF-8 bytes / 4), estimate only; not provider usage",
                       "truncated": False, "budget_exceeded": False}
    # Preserve evidence if the soft budget is exceeded, rather than hide a call.
    for _ in range(3):
        size = len(serialize_compact(out).encode("utf-8"))
        out["delivery"].update(serialized_bytes=size, estimated_tokens=(size+3)//4,
                               budget_exceeded=(size+3)//4 > budget)
    return out
