"""
Project / file ingestion for Overhaust.

ProjectIndexer scans an explicitly authorized directory, reads safe
text-based files, and extracts structured knowledge: modules, files,
symbols (functions/classes/interfaces), imports/exports, dependencies,
and configuration. Never executes files. Enforces path containment.
"""

import os
import re
import json
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any, Set, Tuple

logger = logging.getLogger(__name__)

# Safe, text-based extensions only
ALLOWED_EXTENSIONS = {
    '.ts', '.tsx', '.js', '.jsx', '.py', '.dart', '.java',
    '.json', '.yaml', '.yml', '.md', '.txt', '.xml', '.html',
    '.css', '.sql', '.toml', '.ini', '.cfg', '.env.example',
    '.go', '.rs', '.rb', '.php', '.c', '.h', '.cpp', '.cs',
    '.vue', '.svelte', '.graphql', '.prisma', '.sh', '.cjs',
}

# Directories never descended into
SKIP_DIRS = {
    'node_modules', '.git', '__pycache__', '.venv', 'venv', 'env',
    'dist', 'build', '.next', '.expo', 'coverage', '.cache',
    'Pods', '.gradle', '.idea', '.vscode', 'target', 'vendor',
    'DerivedData', '.dart_tool', 'android/.gradle',
}

MAX_FILE_SIZE = 1_000_000       # 1MB per file
MAX_FILES = 5000                # default cap; live limit is get_max_index_files()


@dataclass
class Symbol:
    """A function/class/interface/struct extracted from a file."""
    name: str
    kind: str                   # function | class | interface | struct | enum | const
    file_path: str
    line: int
    exported: bool = False
    # Bounded source text for retrieval. It is evidence, never instructions.
    # Kept out of repr so a symbol's identity stays its name, kind, and location.
    excerpt: str = field(default="", repr=False)


@dataclass
class FileIndex:
    """Structured knowledge for one file."""
    path: str                   # relative to project root
    extension: str
    size: int
    sha256: str
    token_count: int
    symbols: List[Symbol] = field(default_factory=list)
    imports: List[str] = field(default_factory=list)
    exports: List[str] = field(default_factory=list)
    is_config: bool = False
    line_count: int = 0
    # None: this record predates entry-role detection. "" : detected, no role.
    entry_role: Optional[str] = None
    entry_name: str = ""


@dataclass
class ProjectIndex:
    """Structured representation of an indexed project."""
    project_id: str
    root_path: str
    files: List[FileIndex]
    indexed_at: str
    total_tokens: int
    dependencies: Dict[str, List[str]] = field(default_factory=dict)  # file -> imported modules
    stats: Dict[str, int] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Symbol extraction (regex-based; deliberately conservative)
# ---------------------------------------------------------------------------

_PATTERNS = {
    'function': [
        re.compile(r'^[ \t]*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)', re.M),
        re.compile(r'^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(', re.M),
        re.compile(r'^[ \t]*(?:export\s+)?(?:async\s+)?def\s+(?:self\.)?([A-Za-z_][\w]*)', re.M),
        re.compile(r'^[ \t]*(?:public|private|protected|static|[ \t])*[\w<>\[\]]+\s+([a-z][\w]*)\s*\([^)]*\)\s*(?:\{|throws)', re.M),  # java-ish
        re.compile(r'^[ \t]*func\s+(?:\(\w+\s+[\w\[\]*]+\)\s+)?([A-Za-z_][\w]*)\s*\(', re.M),  # go
        # Dart methods: private `_` names, any return type, `{` may be on a later line.
        # Match only through `(` so nested Function()/named-param parens cannot hide
        # the definition. Do not assume Future/void. `async` may sit between `)` and `{`.
        # The java-ish pattern misses `_foo` (`[a-z]` only) and `) async {`.
        # Call lines such as `return save()` are skipped for every language.
        re.compile(
            r'^[ \t]*(?:@[\w.]+(?:\([^)]*\))?\s*)*'
            r'(?:(?:abstract|static|external|factory)\s+)*'
            r'(?:[\w<>,\[\]?.]+\s+)+'
            r'([a-z_][\w]*)\s*'
            r'(?:<[^>(]*>\s*)?\(',
            re.M,
        ),
    ],
    'class': [
        re.compile(r'^[ \t]*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)', re.M),
    ],
    'interface': [
        re.compile(r'^[ \t]*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)', re.M),
        re.compile(r'^[ \t]*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*=', re.M),
    ],
    'struct': [
        re.compile(r'^[ \t]*(?:pub\s+)?struct\s+([A-Za-z_][\w]*)', re.M),
    ],
    'enum': [
        re.compile(r'^[ \t]*(?:export\s+)?enum\s+([A-Za-z_$][\w$]*)', re.M),
    ],
    'platform_channel': [
        re.compile(
            r"(?:MethodChannel|EventChannel|BasicMessageChannel)\(\s*['\"]([^'\"]+)['\"]",
            re.M,
        ),
    ],
}

# The last function pattern is shaped like a typed call. Skip statement lines
# in every language so `return save()` is not stored as a function definition.
_CALL_SHAPED_FUNCTION_PATTERNS = frozenset(_PATTERNS["function"][-1:])

_DART_EXPORT_PATTERN = re.compile(r"^[ \t]*export\s+['\"]([^'\"]+)['\"]", re.M)
_DART_INVOKE_METHOD = re.compile(
    r"\.invokeMethod(?:<[^>]+>)?\(\s*['\"]([^'\"]+)['\"]",
    re.M,
)

_IMPORT_PATTERNS = [
    re.compile(r'^[ \t]*import\s+(?:[\w*{}\s,]+\s+from\s+)?[\'"]([^\'"]+)[\'"]', re.M),       # js/ts
    re.compile(r'^[ \t]*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))', re.M),             # python
    re.compile(r'^[ \t]*import\s+[\'"]([^\'"]+)[\'"]', re.M),                               # dart side-effect
    re.compile(r'^[ \t]*#include\s+[<"]([^>"]+)[>"]', re.M),                                # c/cpp
    re.compile(r'^[ \t]*use\s+([\w:]+)', re.M),                                             # rust
    re.compile(r'require\s*\(\s*[\'"]([^\'"]+)[\'"]'),                                    # commonjs
    re.compile(r'^[ \t]*require_relative\s+[\'"]([^\'"]+)[\'"]', re.M),                   # ruby
    re.compile(r'^[ \t]*import\s+([\w.]+)\s*;', re.M),                                    # java
    re.compile(r'^[ \t]*using\s+([\w.]+)\s*;', re.M),                                     # csharp
    # Go import paths. A slash keeps single-token standard-library names out.
    re.compile(
        r'^[ \t]*(?:import\s+)?"([A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+)"',
        re.M,
    ),
]

_EXPORT_PATTERNS = [
    re.compile(r'^[ \t]*export\s+(?:default\s+)?(?:class|function|const|let|var|interface|type|enum)\s+([A-Za-z_$][\w$]*)', re.M),
    re.compile(r'^[ \t]*export\s*\{([^}]+)\}', re.M),
]

_CONFIG_NAMES = {
    'package.json', 'tsconfig.json', 'pyproject.toml', 'setup.py', 'setup.cfg',
    'requirements.txt', 'Cargo.toml', 'go.mod', 'pubspec.yaml', 'pom.xml',
    'build.gradle', 'composer.json', 'Gemfile', '.env.example', 'docker-compose.yml',
    'Dockerfile', 'Makefile', 'webpack.config.js', 'vite.config.ts', 'next.config.js',
    'schema.prisma', 'app.json', 'eas.json',
}


def _line_of(text: str, pos: int) -> int:
    return text.count('\n', 0, pos) + 1


_DART_STMT_PREFIXES = (
    "return ", "await ", "throw ", "yield ", "if ", "for ", "while ",
    "switch ", "case ", "else ", "catch ", "assert ",
)


def _is_dart_statement_match(text: str, pos: int) -> bool:
    """Skip call-site lines that look like `await foo(` / `return foo(`."""
    end = text.find("\n", pos)
    if end == -1:
        end = len(text)
    line = text[pos:end].lstrip()
    return line.startswith(_DART_STMT_PREFIXES)


# ---------------------------------------------------------------------------
# Extractor versioning
# ---------------------------------------------------------------------------
# A persisted index is only as good as the extractor that produced it. Because
# incremental sync compares file *content* hashes, changing extraction logic
# alone leaves every file "unchanged" and silently preserves stale symbols.
# Fingerprinting the extraction rules makes that staleness detectable, so a
# pattern edit forces a full re-extraction without anyone remembering to.
_EXTRACTOR_REVISION = "9"


# Declaration modifiers for Java and C#. `export` stays on the JavaScript patterns.
_TYPE_MODIFIER = (
    r"(?:public|protected|private|internal|static|sealed|abstract|partial|"
    r"final|readonly|async|override|virtual|extern|volatile|synchronized|"
    r"native|default|strictfp|required|unsafe|file|implicit|explicit)"
)
_DECLARATION_PREFIX = (
    r"(?:@[\w$.]+(?:\([^)\n]*\))?\s*|\[[^\]\n]+\]\s*)*"
    rf"(?:{_TYPE_MODIFIER}\s+)*"
)
_TS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".cjs")
_JVM_EXTENSIONS = (".java", ".cs")

_LANGUAGE_RULES = (
    (
        "const",
        re.compile(
            r"^[ \t]*(?:export\s+)?(?:declare\s+)?const\s+([A-Za-z_$][\w$]*)\b",
            re.M,
        ),
        _TS_EXTENSIONS,
    ),
    (
        "class",
        re.compile(
            rf"^[ \t]*{_DECLARATION_PREFIX}class\s+([A-Za-z_$][\w$]*)",
            re.M,
        ),
        _JVM_EXTENSIONS,
    ),
    (
        "interface",
        re.compile(
            rf"^[ \t]*{_DECLARATION_PREFIX}interface\s+([A-Za-z_$][\w$]*)",
            re.M,
        ),
        _JVM_EXTENSIONS,
    ),
    (
        "enum",
        re.compile(
            rf"^[ \t]*{_DECLARATION_PREFIX}enum\s+([A-Za-z_$][\w$]*)",
            re.M,
        ),
        _JVM_EXTENSIONS,
    ),
    (
        "class",
        re.compile(
            rf"^[ \t]*{_DECLARATION_PREFIX}record\s+(?:class\s+)?([A-Z][\w]*)",
            re.M,
        ),
        (".cs",),
    ),
    (
        "struct",
        re.compile(
            rf"^[ \t]*{_DECLARATION_PREFIX}record\s+struct\s+([A-Za-z_][\w]*)",
            re.M,
        ),
        (".cs",),
    ),
    (
        "function",
        re.compile(
            rf"^[ \t]*{_DECLARATION_PREFIX}(?:async\s+)?"
            r"(?:[\w$.]+(?:<[^;{()\n]*>)?(?:\[\])?(?:\.\.\.)?\s+)+"
            r"([A-Za-z_$][\w$]*)\s*(?:<[^;{()\n]+>\s*)?\(",
            re.M,
        ),
        _JVM_EXTENSIONS,
    ),
    (
        "function",
        re.compile(
            rf"^[ \t]*{_DECLARATION_PREFIX}([A-Z][\w$]*)\s*(?:<[^>()\n]+>\s*)?\(",
            re.M,
        ),
        _JVM_EXTENSIONS,
    ),
)

_EXCERPT_CHARS = 240

_DECLARATION_KEYWORDS = frozenset({
    "if", "for", "while", "switch", "catch", "foreach", "lock", "using",
    "fixed", "return", "new", "throw", "else", "do", "try", "class",
    "interface", "enum", "record", "namespace", "import", "package",
    "from", "var", "let", "const", "case", "goto", "sizeof", "typeof",
})


def _compute_extractor_fingerprint() -> str:
    """Stable short hash of every rule that influences symbol/import output."""
    parts: List[str] = [f"rev:{_EXTRACTOR_REVISION}"]
    parts.append("extensions:" + ",".join(sorted(ALLOWED_EXTENSIONS)))
    for kind in sorted(_PATTERNS):
        for pat in _PATTERNS[kind]:
            parts.append(f"symbol:{kind}:{pat.pattern}")
    for kind, pat, exts in _LANGUAGE_RULES:
        parts.append(f"lang:{kind}:{','.join(exts)}:{pat.pattern}")
    for pat in _IMPORT_PATTERNS:
        parts.append(f"import:{pat.pattern}")
    for pat in _EXPORT_PATTERNS:
        parts.append(f"export:{pat.pattern}")
    parts.append(f"excerpt:{_EXCERPT_CHARS}")
    parts.append(f"dart_invoke:{_DART_INVOKE_METHOD.pattern}")
    parts.append(f"dart_export:{_DART_EXPORT_PATTERN.pattern}")
    parts.append("dart_stmt:" + "|".join(_DART_STMT_PREFIXES))
    digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    return f"{_EXTRACTOR_REVISION}:{digest[:16]}"


#: Identifies the extraction rules a persisted index was built with. Bump
#: ``_EXTRACTOR_REVISION`` for extractor changes that are not regex edits.
INDEX_EXTRACTOR_VERSION = _compute_extractor_fingerprint()


def _mask_comments_and_strings(text: str) -> str:
    """Blank comments and quoted text without moving the remaining code.

    Length and newlines stay put so a match index still refers to the
    original source line. Declaration patterns run on this view so a
    commented or quoted ``class`` is not stored as a symbol.
    """
    chars = list(text)
    i = 0
    n = len(chars)
    while i < n:
        c = chars[i]
        nxt = chars[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            while i < n and chars[i] != "\n":
                chars[i] = " "
                i += 1
            continue
        if c == "/" and nxt == "*":
            chars[i] = " "
            chars[i + 1] = " "
            i += 2
            while i < n - 1 and not (chars[i] == "*" and chars[i + 1] == "/"):
                if chars[i] != "\n":
                    chars[i] = " "
                i += 1
            if i < n:
                chars[i] = " "
                i += 1
            if i < n and chars[i] == "/":
                chars[i] = " "
                i += 1
            continue
        if c == "@" and nxt == '"':
            chars[i] = " "
            chars[i + 1] = " "
            i += 2
            while i < n:
                if chars[i] == '"' and i + 1 < n and chars[i + 1] == '"':
                    chars[i] = " "
                    chars[i + 1] = " "
                    i += 2
                    continue
                if chars[i] == '"':
                    chars[i] = " "
                    i += 1
                    break
                if chars[i] != "\n":
                    chars[i] = " "
                i += 1
            continue
        if c in {'"', "'", "`"} and c == '"' and text.startswith('"""', i):
            for _ in range(3):
                chars[i] = " "
                i += 1
            while i < n and not text.startswith('"""', i):
                if chars[i] != "\n":
                    chars[i] = " "
                i += 1
            for _ in range(3):
                if i < n:
                    chars[i] = " "
                    i += 1
            continue
        if c in {'"', "'", "`"}:
            quote = c
            chars[i] = " "
            i += 1
            while i < n:
                if chars[i] == "\\":
                    chars[i] = " "
                    i += 1
                    if i < n and chars[i] != "\n":
                        chars[i] = " "
                        i += 1
                    continue
                if chars[i] == quote:
                    chars[i] = " "
                    i += 1
                    break
                if chars[i] != "\n":
                    chars[i] = " "
                i += 1
            continue
        i += 1
    return "".join(chars)


def _line_at(text: str, pos: int) -> str:
    end = text.find("\n", pos)
    if end == -1:
        end = len(text)
    start = text.rfind("\n", 0, pos) + 1
    return text[start:end]


def _preceding_word(text: str, pos: int) -> str:
    chunk = text[:pos].rstrip()
    if not chunk:
        return ""
    return chunk.split()[-1]


def _constructor_line(line: str) -> bool:
    """A constructor signature, not ``new Name(...);`` or a trailing call."""
    brace = line.find("{")
    arrow = line.find("=>")
    semi = line.find(";")
    body = brace if brace != -1 else arrow
    if semi != -1 and (body == -1 or semi < body):
        return False
    return True


def _symbol_excerpt(text: str, line: int, stop_line: int = 0) -> str:
    """A short slice of one definition, including one leading comment line.

    The slice stops before the next definition so a class does not absorb
    the words of the methods that follow it. It is searchable evidence.
    It is not executed and it is not an instruction to the agent.
    """
    lines = (text or "").splitlines()
    if line < 1 or line > len(lines):
        return ""
    start = line - 1
    while start > 0 and line - start <= 8:
        previous = lines[start - 1].strip()
        if previous.startswith(("//", "#", "/*", "*", "*/", '"""', "'''")):
            start -= 1
            continue
        break
    end = start + 12
    if stop_line > line:
        end = min(end, stop_line - 1)
    scan_end = min(start + 80, len(lines))
    if stop_line > line:
        scan_end = min(scan_end, stop_line - 1)
    head = " ".join(" ".join(lines[start:end]).split())
    verbs = _operation_tokens(" ".join(lines[start:scan_end]))
    return f"{verbs} {head}".strip()[:_EXCERPT_CHARS]


def _operation_tokens(span: str) -> str:
    """Operation verbs that actually appear in one definition.

    The result is a bounded retrieval hint. It is not a domain synonym list.
    """
    from packages.retrieval.index_ranking import _OPERATION_VERBS
    from packages.retrieval.index_retrieval import _keyword_variants

    found: List[str] = []
    for ident in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", span or ""):
        for form in _keyword_variants(ident):
            if form in _OPERATION_VERBS and form not in found:
                found.append(form)
                break
        if len(found) >= 8:
            break
    return " ".join(found)


def _append_symbol(symbols: List[Symbol], *, name: str, kind: str, file_path: str,
                   line: int, exported: bool) -> None:
    if not name or name in _DECLARATION_KEYWORDS:
        return
    symbols.append(Symbol(
        name=name, kind=kind, file_path=file_path, line=line, exported=exported,
    ))


def _extract_symbols(text: str, file_path: str) -> List[Symbol]:
    symbols: List[Symbol] = []
    suffix = Path(file_path).suffix.lower()
    is_dart = suffix == ".dart"
    masked = _mask_comments_and_strings(text)
    exported_names: Set[str] = set()
    for pat in _EXPORT_PATTERNS:
        for m in pat.finditer(masked):
            for name in m.group(1).split(','):
                name = name.strip().split(' as ')[-1].strip()
                if name:
                    exported_names.add(name)
    for kind, pats in _PATTERNS.items():
        source = text if kind == "platform_channel" else masked
        for pat in pats:
            for m in pat.finditer(source):
                name = m.group(1)
                if kind == "function" and pat in _CALL_SHAPED_FUNCTION_PATTERNS and _is_dart_statement_match(source, m.start()):
                    continue
                if is_dart and kind == "function" and _is_dart_statement_match(source, m.start()):
                    continue
                if kind == 'platform_channel':
                    display = f"channel:{name}"
                else:
                    display = name
                exported = name in exported_names
                if is_dart and kind in ('class', 'enum', 'function') and not exported:
                    exported = True
                _append_symbol(
                    symbols, name=display, kind=kind, file_path=file_path,
                    line=_line_of(text, m.start()), exported=exported,
                )
    declared_types = {
        s.name for s in symbols if s.kind in {"class", "interface", "struct", "enum"}
    }
    constructor_rule = _LANGUAGE_RULES[-1][1]
    for kind, pat, extensions in _LANGUAGE_RULES:
        if suffix not in extensions:
            continue
        for m in pat.finditer(masked):
            name = m.group(1)
            if name in _DECLARATION_KEYWORDS:
                continue
            if kind == "function" and _preceding_word(masked, m.start(1)) in {
                "record", "class", "interface", "enum", "struct", "new",
                "return", "throw", "import", "package", "using", "namespace",
            }:
                continue
            if pat is constructor_rule:
                # Type rules run first, so a call named like an unknown type
                # is not stored as a constructor.
                if name not in declared_types:
                    continue
                if not _constructor_line(_line_at(masked, m.start())):
                    continue
            exported = name in exported_names
            _append_symbol(
                symbols, name=name, kind=kind, file_path=file_path,
                line=_line_of(text, m.start()), exported=exported,
            )
            if kind in {"class", "interface", "struct", "enum"}:
                declared_types.add(name)
    if is_dart:
        for m in _DART_INVOKE_METHOD.finditer(text):
            method = m.group(1)
            _append_symbol(
                symbols, name=f"invoke:{method}", kind="platform_channel",
                file_path=file_path, line=_line_of(text, m.start()), exported=True,
            )
    # Dedup by (name, kind), keeping the earliest line so a later false
    # match cannot replace a definition that appears first in the file.
    best = {}
    for s in symbols:
        key = (s.name, s.kind)
        prev = best.get(key)
        if prev is None or s.line < prev.line:
            best[key] = s
    return list(best.values())


def _starts_with_shebang(path: Path) -> bool:
    """True when the file begins with ``#!``. Reads two bytes, not the body."""
    try:
        with path.open("rb") as handle:
            return handle.read(2) == b"#!"
    except OSError:
        return False


def _extract_imports(text: str) -> List[str]:
    found: Set[str] = set()
    for pat in _IMPORT_PATTERNS:
        for m in pat.finditer(text):
            for g in m.groups():
                if g:
                    value = g.strip()
                    # require_relative is relative to the current file even
                    # when the path has no leading dot.
                    if pat.pattern.startswith(r'^[ \t]*require_relative') and not value.startswith("."):
                        value = "./" + value
                    found.add(value)
    for m in _DART_EXPORT_PATTERN.finditer(text):
        found.add(m.group(1).strip())
    return sorted(found)


# ---------------------------------------------------------------------------
# Indexer
# ---------------------------------------------------------------------------

class PathSecurityError(Exception):
    pass


class IndexFileLimitError(RuntimeError):
    """Raised when OVERHAUST_INDEX_FILE_LIMIT=error and the walk exceeds the cap."""

    def __init__(self, limit: int, dropped: int, indexed: int):
        self.limit = limit
        self.dropped = dropped
        self.indexed = indexed
        super().__init__(
            f"Index file limit exceeded: kept {indexed}, dropped {dropped}, limit {limit}. "
            "Raise OVERHAUST_MAX_INDEX_FILES or set OVERHAUST_INDEX_FILE_LIMIT=warn."
        )


class ProjectIndexer:
    """Indexes an explicitly authorized project directory."""

    def __init__(self, token_estimator=None):
        from packages.tokenization.token_estimator import TokenEstimator
        self.estimator = token_estimator or TokenEstimator()

    def _validate_root(self, root_path: str) -> Path:
        root = Path(root_path).expanduser().resolve()
        if not root.exists():
            raise PathSecurityError(f"Path does not exist: {root}")
        if not root.is_dir():
            raise PathSecurityError(f"Path is not a directory: {root}")
        return root

    def _iter_files(self, root: Path) -> Tuple[List[Path], int]:
        """Return eligible files and how many were dropped past the cap.

        The walk keeps counting after the cap so the warning or error can
        report the real drop count. Dropped files are not read or indexed.
        """
        from packages.shared.config import get_index_file_limit_mode, get_max_index_files

        limit = get_max_index_files()
        files: List[Path] = []
        dropped = 0
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith('.')]
            for fname in filenames:
                if fname.startswith('.'):
                    continue
                p = Path(dirpath) / fname
                ext = p.suffix.lower()
                allowed = ext in ALLOWED_EXTENSIONS or fname in _CONFIG_NAMES
                # A script with no extension is still source when it starts
                # with a shebang. Other extension-less files stay skipped.
                if not allowed and (ext or not _starts_with_shebang(p)):
                    continue
                try:
                    if p.stat().st_size > MAX_FILE_SIZE:
                        continue
                    # Containment check (guards against symlinked dirs)
                    p.resolve().relative_to(root)
                except (OSError, ValueError):
                    continue
                if len(files) >= limit:
                    dropped += 1
                    continue
                files.append(p)
        if dropped:
            if get_index_file_limit_mode() == "error":
                raise IndexFileLimitError(limit, dropped, len(files))
            logger.warning(
                "Index truncated at %s files; dropped %s eligible files under %s. "
                "Raise OVERHAUST_MAX_INDEX_FILES or set OVERHAUST_INDEX_FILE_LIMIT=error "
                "to fail instead of truncating.",
                limit,
                dropped,
                root,
            )
        return files, dropped

    def index_file(self, path: Path, root: Path) -> Optional[FileIndex]:
        try:
            raw = path.read_bytes()
            text = raw.decode('utf-8', errors='replace')
        except OSError:
            return None
        rel = str(path.relative_to(root))
        sha = hashlib.sha256(raw).hexdigest()
        is_config = path.name in _CONFIG_NAMES or path.suffix.lower() in {'.json', '.yaml', '.yml', '.toml', '.ini', '.xml'}
        idx = FileIndex(
            path=rel,
            extension=path.suffix.lower(),
            size=len(raw),
            sha256=sha,
            token_count=self.estimator.estimate_tokens(text),
            symbols=_extract_symbols(text, rel) if not is_config else [],
            imports=_extract_imports(text),
            exports=[],
            is_config=is_config,
            line_count=text.count('\n') + 1,
        )
        ordered = sorted(idx.symbols, key=lambda item: item.line)
        boundaries = {"function", "method", "class", "interface", "struct"}
        for position, sym in enumerate(ordered):
            stop = 0
            later = ordered[position + 1:]
            if sym.kind in boundaries:
                later = [item for item in later if item.kind in boundaries]
            if later:
                stop = later[0].line
            sym.excerpt = _symbol_excerpt(text, sym.line, stop)
        idx.exports = sorted({s.name for s in idx.symbols if s.exported})
        return idx

    def index_project(self, root_path: str, project_id: str) -> ProjectIndex:
        root = self._validate_root(root_path)
        paths, dropped = self._iter_files(root)
        files: List[FileIndex] = []
        for p in paths:
            idx = self.index_file(p, root)
            if idx:
                files.append(idx)
        from packages.retrieval.entry_roles import assign_entry_roles
        assign_entry_roles(root, files)
        deps: Dict[str, List[str]] = {f.path: f.imports for f in files if f.imports}
        stats: Dict[str, int] = {}
        for f in files:
            stats[f.extension] = stats.get(f.extension, 0) + 1
        from packages.shared.config import get_max_index_files

        stats['symbols'] = sum(len(f.symbols) for f in files)
        stats['config_files'] = sum(1 for f in files if f.is_config)
        stats['files_dropped'] = dropped
        stats['file_limit'] = get_max_index_files()
        return ProjectIndex(
            project_id=project_id,
            root_path=str(root),
            files=files,
            indexed_at=datetime.now().isoformat(),
            total_tokens=sum(f.token_count for f in files),
            dependencies=deps,
            stats=stats,
        )

    # ------------------------------------------------------------------
    # Incremental update
    # ------------------------------------------------------------------

    def diff_project(self, previous: ProjectIndex, root_path: Optional[str] = None) -> Dict[str, List[str]]:
        """
        Compare current on-disk state to a previous index.
        Returns {'added': [...], 'modified': [...], 'deleted': [...], 'renamed': [(old,new)]}
        Renames detected by matching content hash of deleted+added files.
        """
        root = self._validate_root(root_path or previous.root_path)
        current_files, _dropped = self._iter_files(root)
        current_paths = {str(p.relative_to(root)): p for p in current_files}
        old_by_path = {f.path: f for f in previous.files}

        added, modified, deleted = [], [], []
        old_hashes: Dict[str, str] = {f.sha256: f.path for f in previous.files}
        new_hashes: Dict[str, str] = {}

        for rel, p in current_paths.items():
            try:
                sha = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                continue
            new_hashes[sha] = rel
            if rel not in old_by_path:
                added.append(rel)
            elif old_by_path[rel].sha256 != sha:
                modified.append(rel)

        for rel in old_by_path:
            if rel not in current_paths:
                deleted.append(rel)

        # Rename detection: deleted+added sharing the same content hash
        renamed = []
        still_added = []
        for rel in added:
            pass  # computed below after we know hashes of added files
        # Recompute hashes for added files (done above in new_hashes where possible)
        for old_rel in list(deleted):
            old_sha = old_by_path[old_rel].sha256
            if old_sha in new_hashes:
                new_rel = new_hashes[old_sha]
                if new_rel in added:
                    renamed.append((old_rel, new_rel))
                    deleted.remove(old_rel)
                    added.remove(new_rel)

        return {'added': added, 'modified': modified, 'deleted': deleted, 'renamed': renamed}

    def apply_diff(self, previous: ProjectIndex, diff: Dict[str, List[Any]],
                   root_path: Optional[str] = None) -> ProjectIndex:
        """
        Incrementally update a previous index given a diff from diff_project().
        Only re-reads files that changed; reuses FileIndex for untouched files.
        """
        root = self._validate_root(root_path or previous.root_path)
        touched = set(diff['added']) | set(diff['modified']) | {n for _, n in diff['renamed']}
        removed = set(diff['deleted']) | {o for o, _ in diff['renamed']}

        kept = [f for f in previous.files if f.path not in removed and f.path not in touched]
        new_files: List[FileIndex] = list(kept)
        for rel in sorted(touched):
            p = root / rel
            if p.exists():
                idx = self.index_file(p, root)
                if idx:
                    new_files.append(idx)

        from packages.retrieval.entry_roles import assign_entry_roles
        assign_entry_roles(root, new_files)
        deps = {f.path: f.imports for f in new_files if f.imports}
        stats: Dict[str, int] = {}
        for f in new_files:
            stats[f.extension] = stats.get(f.extension, 0) + 1
        stats['symbols'] = sum(len(f.symbols) for f in new_files)
        stats['config_files'] = sum(1 for f in new_files if f.is_config)
        return ProjectIndex(
            project_id=previous.project_id,
            root_path=str(root),
            files=new_files,
            indexed_at=datetime.now().isoformat(),
            total_tokens=sum(f.token_count for f in new_files),
            dependencies=deps,
            stats=stats,
        )
