"""Bounded operation corroboration from delivered source, independent of rank.

This is a conservative syntax check, not a claim of runtime execution or
repository-wide absence. Unknown operation families retain existing policy.
"""
import re

_TOKENS = re.compile(r"/\*.*?\*/|//[^\n]*|\#[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'", re.S)
_CALL = re.compile(r"\b([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*(?:<[^;{}\n]+>)?\s*\(")


def executable_calls(source):
    # Remove strings as well as comments: examples and prose are not calls.
    clean = _TOKENS.sub(lambda m: "\n" * m.group().count("\n") + " ", source or "")
    calls = []
    for match in _CALL.finditer(clean):
        prefix = clean[max(0, match.start()-50):match.start()]
        if re.search(r"\b(?:def|fn|function|class|interface)\s+$", prefix):
            continue
        tail = clean[match.end():]
        # C/Java-style method declarations are not executed call sites.
        if re.match(r"[^()]*\)\s*(?:throws\s+[^{}]+)?\s*\{", tail):
            continue
        name = re.sub(r"\s+", "", match.group(1))
        words = re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()
        calls.append(set(re.findall(r"[a-z]+", words)))
    return calls


def assess_operations(query, files):
    """Return unscoped, partial, or insufficient with an honest evidence note.

    Operation calls corroborate partial usefulness only; they do not by
    themselves prove the requested subject, destination, or complete flow.
    """
    q = query.lower()
    families = []
    if re.search(r"\b(?:persist\w*|sav\w*|stor\w*|writ\w*)\b", q) and re.search(r"\b(?:database|disk|durable|storage)\b", q):
        if re.search(r"\b(?:rehydrat\w*|load\w*|read\w*|restor\w*)\b", q):
            families.append({"read", "get", "load", "restore", "rehydrate", "hydrate"})
        else:
            families.append({"insert", "update", "write", "save", "persist", "execute", "commit", "put", "append"})
    if re.search(r"\b(?:send\w*|sent|transmit\w*|report\w*|upload\w*)\b", q) and re.search(r"\b(?:remote|network|http|endpoint|server)\b", q):
        families.append({"post", "send", "request", "fetch", "upload", "publish", "transmit", "capture", "report"})
    if re.search(r"\bgenerat\w*\b", q) and re.search(r"\b(?:code|classes|source|annotations?)\b", q):
        families.append({"emit", "generate", "write", "compile", "render"})
    if not families:
        return "unscoped", ""
    calls = [call for item in files
             if not str(item.get("path") or "").lower().endswith((".md", ".rst", ".txt"))
             for call in executable_calls(str(item.get("snippet") or ""))]
    supported = [any(call & family for call in calls) for family in families]
    if not any(supported):
        return "insufficient", "Insufficient evidence — the indexed context does not establish the requested operation. This does not establish repository-wide absence."
    return "partial", "Low confidence — delivered source contains a related operation, but its complete requested behavior is not verified."
