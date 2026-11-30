"""
Static evidence extraction for Dart/TS-style source files.

Detects typed code-flow edges from source text without AST or LLM inference.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

# Evidence edge types (aligned with code_flow.FlowStep.edge_type)
EDGE_IMPORT = "import"
EDGE_EXPORT = "export"
EDGE_DIRECT_CALL = "direct_call"
EDGE_CONSTRUCTOR = "constructor"
EDGE_INHERITANCE = "inheritance"
EDGE_PLATFORM_CHANNEL = "platform_channel"
EDGE_TEXTUAL = "textual_symbol_match"
EDGE_QUERY_MATCH = "query_match"
EDGE_CALLER = "caller"
EDGE_SAME_FILE_CALLER = "same_file_caller"
EDGE_ADAPTER_BOUNDARY = "adapter_boundary"

STRONG_EDGE_TYPES = frozenset({
    EDGE_DIRECT_CALL,
    EDGE_CONSTRUCTOR,
    EDGE_PLATFORM_CHANNEL,
    EDGE_INHERITANCE,
    EDGE_ADAPTER_BOUNDARY,
})

MEDIUM_EDGE_TYPES = frozenset({
    EDGE_CALLER,
    EDGE_SAME_FILE_CALLER,
    EDGE_EXPORT,
})

WEAK_EDGE_TYPES = frozenset({
    EDGE_IMPORT,
})

EDGE_PRIORITY = {
    EDGE_DIRECT_CALL: 100,
    EDGE_ADAPTER_BOUNDARY: 95,
    EDGE_CONSTRUCTOR: 90,
    EDGE_PLATFORM_CHANNEL: 85,
    EDGE_INHERITANCE: 80,
    EDGE_CALLER: 65,
    EDGE_SAME_FILE_CALLER: 60,
    EDGE_EXPORT: 35,
    EDGE_IMPORT: 40,
    EDGE_TEXTUAL: 0,
    EDGE_QUERY_MATCH: 50,
}

_DEFINITION_LINE = re.compile(
    r"^\s*(?:@\w+(?:\.\w+)?\s+)*"
    r"(?:async\s+)?(?:[\w<>,\[\]?]+\s+)+([A-Za-z_]\w*)\s*\(",
)

# An optional generic argument list, as in executeSql<Order>(...).
_TYPE_ARGS = r"(?:\s*<[^()]{0,80}>)?"
_RECEIVER_CALL = re.compile(r"\.([A-Za-z_]\w*)" + _TYPE_ARGS + r"\s*\(")
_RECEIVER_IDENT = re.compile(r"([A-Za-z_][\w]*)$")
_RECEIVER_CONSTRUCT = re.compile(r"([A-Z][A-Za-z0-9_]*)\(\)\s*$")
_BARE_CALL = re.compile(r"(?<![.\w])([A-Za-z_]\w*)" + _TYPE_ARGS + r"\s*\(")
_STATIC_CALL = re.compile(r"([A-Z][A-Za-z0-9_]*)\.([A-Za-z_]\w*)" + _TYPE_ARGS + r"\s*\(")
_CONSTRUCTOR = re.compile(r"(?<![.\w])([A-Z][A-Za-z0-9_]*)" + _TYPE_ARGS + r"\s*\(")
_INHERITANCE = re.compile(
    r"^\s*(?:abstract\s+)?class\s+\w+\s+"
    r"(?:extends|implements|with)\s+([A-Z][A-Za-z0-9_]*)",
    re.M,
)

_PLATFORM_CHANNEL = re.compile(
    r"(?:MethodChannel|EventChannel|BasicMessageChannel)\(\s*['\"]([^'\"]+)['\"]"
)
_INVOKE_METHOD = re.compile(
    r"_channel\.invokeMethod(?:<[^>]+>)?\(\s*['\"]([^'\"]+)['\"]"
)


@dataclass
class EdgeEvidence:
    edge_type: str
    target_file: str
    target_symbol: str
    target_kind: str
    line: int
    evidence: str
    import_str: str = ""
    direction: str = "forward"
    source_symbol: str = ""
    source_file: str = ""


def strip_comments(source: str) -> str:
    """Remove // and /* */ comments for safer pattern matching."""
    out: List[str] = []
    i = 0
    n = len(source)
    in_block = False
    while i < n:
        if in_block:
            end = source.find("*/", i)
            if end == -1:
                break
            i = end + 2
            in_block = False
            continue
        if source.startswith("//", i):
            end = source.find("\n", i)
            if end == -1:
                break
            i = end
            continue
        if source.startswith("/*", i):
            in_block = True
            i += 2
            continue
        out.append(source[i])
        i += 1
    return "".join(out)


def _line_of(source: str, pos: int) -> int:
    return source.count("\n", 0, pos) + 1


def _snippet(source: str, line_no: int, width: int = 100) -> str:
    lines = source.splitlines()
    if line_no < 1 or line_no > len(lines):
        return ""
    text = lines[line_no - 1].strip()
    if len(text) > width:
        return text[: width - 3] + "..."
    return text


def is_definition_line(line: str, name: str) -> bool:
    """True when line declares a method/function rather than calling it."""
    stripped = line.strip()
    if stripped.startswith(("return ", "await ", "throw ", "yield ")):
        return False
    if re.search(rf"=\s*{re.escape(name)}\s*\(", stripped):
        return False
    m = _DEFINITION_LINE.match(stripped)
    if m and m.group(1) == name:
        return True
    if re.match(
        rf"^\s*(?:@\w+(?:\.\w+)?\s+)*(?:async\s+)?"
        rf"(?:void|Future|String|int|bool|Widget|dynamic|[\w<>,\[\]?]+)\s+"
        rf"{re.escape(name)}\s*\(",
        stripped,
    ):
        return True
    return False


def _symbol_lookup(
    reachable: List[Tuple[str, Any, str]],
) -> Dict[str, List[Tuple[str, Any, str]]]:
    by_name: Dict[str, List[Tuple[str, Any, str]]] = {}
    for item in reachable:
        sym = item[1]
        name = getattr(sym, "name", "")
        if not name:
            continue
        current = by_name.setdefault(name, [])
        same_file = [prev for prev in current if prev[0] == item[0]]
        if same_file:
            # One file can record the same function twice. Keep a callable kind.
            if getattr(sym, "kind", "") in ("function", "method") and getattr(same_file[0][1], "kind", "") not in ("function", "method"):
                current.remove(same_file[0])
                current.append(item)
            continue
        current.append(item)
    return by_name


def _class_names(reachable: List[Tuple[str, Any, str]]) -> Set[str]:
    names: Set[str] = set()
    for _f, sym, _via in reachable:
        if getattr(sym, "kind", "") in ("class", "enum", "interface", "struct"):
            names.add(getattr(sym, "name", ""))
    return {n for n in names if n}


_NOT_A_CALLEE = frozenset({
    "if", "for", "while", "switch", "catch", "return", "await", "throw",
    "new", "function", "import", "export", "typeof", "instanceof", "void",
    "case", "else", "try", "super", "this", "yield", "assert", "print",
    "len", "str", "int", "float", "list", "dict", "set", "tuple", "type",
    "bool", "map", "filter", "range", "enumerate", "zip", "sum", "min", "max",
    "String", "Number", "Boolean", "Object", "Array", "Promise", "Error",
    "Math", "JSON", "console", "require",
    "Ok", "Err", "Some", "None", "println", "eprintln", "format", "vec",
    "panic", "todo", "unimplemented", "unreachable", "dbg", "writeln",
})


def find_source_edges(
    source: str,
    file_path: str,
    reachable: List[Tuple[str, Any, str]],
    *,
    current_symbol: str = "",
    include_same_file_callers: bool = True,
    lookups: Optional[Dict[str, Any]] = None,
    reports: Optional[List[str]] = None,
    budget: Any = None,
) -> List[EdgeEvidence]:
    """
    Find evidence-backed edges from source in the current file.

    When current_symbol is set, only scan that symbol's body for outbound edges.
    """
    if not source:
        return []

    start_line, end_line = _symbol_body_span(source, file_path, current_symbol, lookups)
    scoped_source = _slice_source_lines(source, start_line, end_line) if current_symbol else source
    line_offset = start_line - 1 if current_symbol else 0

    cleaned = strip_comments(scoped_source)
    lines = scoped_source.splitlines()
    by_name = _symbol_lookup(reachable)
    class_names = _class_names(reachable)
    edges: List[EdgeEvidence] = []
    seen: Set[Tuple[str, str, str, int]] = set()

    def receiver_targets(receiver: str, method: str) -> List[Tuple[str, Any, str]]:
        """One verified callee, or none when the receiver contradicts that callee.

        A unique method name is enough only when the receiver is unbound.
        A receiver bound to a different class is not a verified call.
        """
        def known_type(type_name: str) -> bool:
            if type_name in class_names:
                return True
            entries = (lookups or {}).get("classes_by_name", {}).get(type_name) or []
            return len({path for path, _sym in entries}) == 1

        candidates = list(by_name.get(method, []))
        if not candidates or not receiver:
            return candidates if len(candidates) == 1 else []
        bound: List[str] = []
        if known_type(receiver):
            bound.append(receiver)
        for match in re.finditer(
            rf"\b{re.escape(receiver)}\s*=\s*(?:new\s+)?([A-Z][A-Za-z0-9_]*)\s*\(",
            scoped_source,
        ):
            if known_type(match.group(1)):
                bound.append(match.group(1))
        for match in re.finditer(
            rf"\b([A-Z][A-Za-z0-9_]*)\s+{re.escape(receiver)}\b",
            scoped_source,
        ):
            if known_type(match.group(1)):
                bound.append(match.group(1))
        bound = list(dict.fromkeys(bound))
        if not bound:
            return candidates if len(candidates) == 1 else []
        if len(bound) != 1:
            return []
        class_files = {path for path, _sym, _via in by_name.get(bound[0], [])}
        if not class_files:
            entries = (lookups or {}).get("classes_by_name", {}).get(bound[0]) or []
            class_files = {path for path, _sym in entries}
        chosen = [item for item in candidates if item[0] in class_files]
        if len(chosen) == 1:
            return chosen
        return []

    def add(
        edge_type: str,
        sym_file: str,
        sym,
        line_no: int,
        evidence: str,
    ) -> None:
        name = getattr(sym, "name", "") if sym else ""
        kind = getattr(sym, "kind", "file") if sym else "file"
        abs_line = line_no + line_offset
        key = (edge_type, sym_file, name, abs_line)
        if key in seen:
            return
        seen.add(key)
        edges.append(
            EdgeEvidence(
                edge_type=edge_type,
                target_file=sym_file,
                target_symbol=name,
                target_kind=kind,
                line=abs_line,
                evidence=evidence,
            )
        )

    for line_no, raw_line in enumerate(lines, start=1):
        if budget is not None and line_no % 40 == 0 and budget.over_time():
            break
        line = strip_comments(raw_line)

        for m in _RECEIVER_CALL.finditer(line):
            name = m.group(1)
            if name not in by_name or is_definition_line(raw_line, name):
                continue
            if current_symbol and name == current_symbol and f".{name}(" in raw_line:
                continue
            prefix = line[:m.start()]
            receiver = ""
            typed_new = re.search(r"([A-Z][A-Za-z0-9_]*)\.new\s*$", prefix)
            constructed = _RECEIVER_CONSTRUCT.search(prefix)
            if typed_new:
                receiver = typed_new.group(1)
            elif constructed:
                receiver = constructed.group(1)
            else:
                identified = _RECEIVER_IDENT.search(prefix.rstrip())
                if identified:
                    receiver = identified.group(1)
            targets = receiver_targets(receiver, name)
            if not targets and name in by_name and reports is not None:
                kind = "ambiguous" if len(by_name[name]) > 1 else "unresolved"
                reports.append(kind)
            for sym_file, sym, _via in targets:
                add(
                    EDGE_DIRECT_CALL,
                    sym_file,
                    sym,
                    line_no,
                    f"{file_path} calls {name} via receiver at line {line_no + line_offset}",
                )

        for m in _STATIC_CALL.finditer(line):
            cls_name, method = m.group(1), m.group(2)
            if method not in by_name or is_definition_line(raw_line, method):
                continue
            for sym_file, sym, _via in receiver_targets(cls_name, method):
                add(
                    EDGE_DIRECT_CALL,
                    sym_file,
                    sym,
                    line_no,
                    f"{file_path} calls {cls_name}.{method} at line {line_no + line_offset}",
                )

        for m in _CONSTRUCTOR.finditer(line):
            name = m.group(1)
            if name not in class_names or name not in by_name:
                continue
            if is_definition_line(raw_line, name):
                continue
            if re.search(rf"=\s*{re.escape(name)}\s*\(", raw_line):
                continue
            for sym_file, sym, _via in by_name[name]:
                if getattr(sym, "kind", "") not in ("class", "enum"):
                    continue
                add(
                    EDGE_CONSTRUCTOR,
                    sym_file,
                    sym,
                    line_no,
                    f"{file_path} constructs {name} at line {line_no + line_offset}",
                )

        for m in _BARE_CALL.finditer(line):
            name = m.group(1)
            if name in class_names:
                continue
            if name not in by_name:
                if (
                    reports is not None
                    and name not in _NOT_A_CALLEE
                    and not is_definition_line(raw_line, name)
                    and not any(
                        prev in raw_line
                        for prev in (f".{name}(", f"{name}.", "class ", "extends ", "implements ")
                    )
                ):
                    reports.append("unresolved")
                continue
            if is_definition_line(raw_line, name):
                continue
            if any(
                prev in raw_line
                for prev in (f".{name}(", f"{name}.", "class ", "extends ", "implements ")
            ):
                continue
            for sym_file, sym, _via in by_name[name]:
                add(
                    EDGE_DIRECT_CALL,
                    sym_file,
                    sym,
                    line_no,
                    f"{file_path} calls {name} at line {line_no + line_offset}",
                )

    for m in _INHERITANCE.finditer(cleaned):
        name = m.group(1)
        if name not in by_name:
            continue
        line_no = _line_of(source, m.start())
        for sym_file, sym, _via in by_name[name]:
            add(
                EDGE_INHERITANCE,
                sym_file,
                sym,
                line_no,
                f"{file_path} extends/implements {name}",
            )

    return edges


def _same_file_symbols(
    reachable: List[Tuple[str, Any, str]],
    file_path: str,
) -> List[Any]:
    return [sym for f, sym, _via in reachable if f == file_path]


def _skip_string(text: str, i: int) -> int:
    """Return index after a quote-delimited string starting at i, or i+1."""
    n = len(text)
    quote = text[i]
    triple = text[i : i + 3] == quote * 3
    i += 3 if triple else 1
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if triple:
            if text[i : i + 3] == quote * 3:
                return i + 3
            i += 1
            continue
        if ch == quote:
            return i + 1
        i += 1
    return n


def _match_braces_end(text: str, open_pos: int, start_line: int, fallback: int) -> int:
    """1-based line of the `}` matching `{` at open_pos."""
    depth = 1
    k = open_pos + 1
    n = len(text)
    while k < n:
        c = text[k]
        if c in ("'", '"'):
            k = _skip_string(text, k)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return start_line + text[:k].count("\n")
        k += 1
    return fallback


def _function_body_end_line(lines: List[str], start_line: int) -> int:
    """Find 1-based end line of a function body via brace matching.

    Parameter-list parens are closed first so Dart named-parameter `{`
    (e.g. `foo(Bar bar, {int? x}) {`) is not treated as the function body.
    Brace matching then starts at the body `{`, not at a far-away next symbol.
    """
    start_idx = max(start_line - 1, 0)
    stripped = [strip_comments(line) for line in lines[start_idx:]]
    text = "\n".join(stripped)
    n = len(text)
    i = 0
    paren = 0
    seen_paren = False
    fallback = min(start_line + 80, len(lines))

    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            i = _skip_string(text, i)
            continue
        if not seen_paren:
            if ch == "(":
                seen_paren = True
                paren = 1
            i += 1
            continue
        if paren > 0:
            if ch == "(":
                paren += 1
            elif ch == ")":
                paren -= 1
            i += 1
            continue
        if ch.isspace():
            i += 1
            continue
        async_m = re.match(r"(?:async|sync)\s*\*?\s*", text[i:])
        if async_m:
            i += async_m.end()
            continue
        if ch == "=" and i + 1 < n and text[i + 1] == ">":
            j = i + 2
            while j < n:
                if text[j] in ("'", '"'):
                    j = _skip_string(text, j)
                    continue
                if text[j] == ";":
                    return start_line + text[: j].count("\n")
                j += 1
            return min(start_line + 2, len(lines)) or 1
        if ch == "{":
            return _match_braces_end(text, i, start_line, fallback)
        i += 1
    return fallback


def _symbol_body_span(
    source: str,
    file_path: str,
    current_symbol: str,
    lookups: Optional[Dict[str, Any]] = None,
) -> Tuple[int, int]:
    """Return 1-based inclusive line range for current_symbol in source."""
    if not current_symbol or not source:
        return 1, len(source.splitlines())

    symbols = []
    if lookups:
        symbols = sorted(
            lookups.get("symbols_by_file", {}).get(file_path, []),
            key=lambda s: getattr(s, "line", 0),
        )
    lines = source.splitlines()
    start = 1
    end = len(lines)
    sym_kind = ""
    for i, sym in enumerate(symbols):
        if getattr(sym, "name", "") != current_symbol:
            continue
        start = max(getattr(sym, "line", 1), 1)
        sym_kind = getattr(sym, "kind", "")
        if sym_kind == "function":
            end = _function_body_end_line(lines, start)
        elif i + 1 < len(symbols):
            end = max(getattr(symbols[i + 1], "line", len(lines) + 1) - 1, start)
        else:
            end = len(lines)
        break
    else:
        # Fallback when symbol is missing from index metadata.
        for i, line in enumerate(lines, start=1):
            if current_symbol in line and "(" in line:
                start = i
                end = _function_body_end_line(lines, start)
                break
    return start, end


def _slice_source_lines(source: str, start_line: int, end_line: int) -> str:
    lines = source.splitlines()
    if not lines:
        return source
    s = max(start_line - 1, 0)
    e = min(end_line, len(lines))
    return "\n".join(lines[s:e])


def find_same_file_callers(
    source: str,
    file_path: str,
    callee_name: str,
    reachable: List[Tuple[str, Any, str]],
) -> List[EdgeEvidence]:
    """Emit direct_call edges to same-file symbols whose body invokes callee_name."""
    if not source or not callee_name:
        return []

    same_file = [
        sym
        for f, sym, _via in reachable
        if f == file_path and getattr(sym, "name", "") != callee_name
    ]
    if not same_file:
        return []

    same_file.sort(key=lambda s: getattr(s, "line", 0))
    lines = source.splitlines()
    call_pat = re.compile(rf"(?<![.\w]){re.escape(callee_name)}\s*\(")
    edges: List[EdgeEvidence] = []
    seen: Set[str] = set()

    for i, sym in enumerate(same_file):
        caller = getattr(sym, "name", "")
        kind = getattr(sym, "kind", "")
        if not caller or caller in seen:
            continue
        if kind in ("class", "enum", "interface", "struct", "platform_channel"):
            continue
        start = max(getattr(sym, "line", 1) - 1, 0)
        end = _function_body_end_line(lines, getattr(sym, "line", 1))
        chunk_lines = lines[start:end]
        chunk = strip_comments("\n".join(chunk_lines))
        if not call_pat.search(chunk):
            continue
        call_line = start + 1
        for offset, raw in enumerate(chunk_lines):
            if call_pat.search(strip_comments(raw)) and not is_definition_line(raw, callee_name):
                call_line = start + offset + 1
                break
        seen.add(caller)
        edges.append(
            EdgeEvidence(
                edge_type=EDGE_SAME_FILE_CALLER,
                target_file=file_path,
                target_symbol=caller,
                target_kind=getattr(sym, "kind", "function"),
                line=call_line,
                evidence=f"{caller}() calls {callee_name}() at line {call_line} (same file, static evidence)",
                direction="backward",
                source_symbol=caller,
                source_file=file_path,
            )
        )
    return edges


def edge_priority(edge_type: str) -> int:
    return EDGE_PRIORITY.get(edge_type, 0)
