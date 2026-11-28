"""Index-time application entry roles for Python, Dart, Go, JavaScript, Rust, Java, C#, and Ruby.

Roles are derived from a root manifest plus executable declarations.
A filename that contains ``main`` or ``entry`` is not a role.
The pass only reads text. It does not import or execute project code.
"""

from __future__ import annotations

import json
import posixpath
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROLE_ROOT = "root"
ROLE_EFFECT = "effect"
ROLE_SECONDARY = "secondary"
ROLE_AMBIGUOUS = "ambiguous"

_ROLE_RANK = {
    "": 0,
    ROLE_EFFECT: 1,
    ROLE_SECONDARY: 2,
    ROLE_AMBIGUOUS: 3,
    ROLE_ROOT: 4,
}

_MAIN_GUARD = re.compile(
    r"""^if\s+__name__\s*==\s*['\"]__main__['\"]\s*:""",
    re.M,
)
_DART_MAIN = re.compile(
    r"^\s*(?:[\w.<>,?\[\] ]+\s+)?main\s*\(",
    re.M,
)
_DART_RUN_APP = re.compile(
    r"\brunApp\s*\(\s*(?:const\s+)?([A-Za-z_]\w*)",
)
_DART_IMPORT = re.compile(
    r"""^\s*import\s+['\"]([^'\"]+)['\"]""",
    re.M,
)
_GO_PACKAGE = re.compile(r"^package\s+([A-Za-z_]\w*)", re.M)
_GO_FUNC = re.compile(r"^func\s+([A-Za-z_]\w*)\s*\(", re.M)
_GO_CALL = re.compile(r"\b([A-Za-z_]\w*)\s*\(")
_GO_BUILTINS = frozenset({
    "append", "cap", "close", "complex", "copy", "delete", "imag", "len",
    "make", "new", "panic", "print", "println", "real", "recover",
})


def assign_entry_roles(root: Path, files: list) -> None:
    """Set ``entry_role`` and ``entry_name`` on every file. Idempotent."""
    by_path = {_norm(getattr(f, "path", "")): f for f in files if getattr(f, "path", "")}
    for record in by_path.values():
        record.entry_role = ""
        record.entry_name = ""
    _assign_python(root, by_path)
    _assign_dart(root, by_path)
    _assign_go(root, by_path)
    _assign_javascript(root, by_path)
    _assign_rust(root, by_path)
    _assign_java(root, by_path)
    _assign_csharp(root, by_path)
    _assign_ruby(root, by_path)


def _norm(path: str) -> str:
    return (path or "").replace("\\", "/").lstrip("./")


def _read(root: Path, rel: str) -> str:
    try:
        data = (root / rel).read_bytes()
    except OSError:
        return ""
    if len(data) > 1_000_000:
        return ""
    return data.decode("utf-8", errors="replace")


def _set(record, role: str, name: str = "") -> None:
    current = getattr(record, "entry_role", "") or ""
    if _ROLE_RANK.get(role, 0) > _ROLE_RANK.get(current, 0):
        record.entry_role = role
        record.entry_name = name


def _is_test_path(path: str) -> bool:
    parts = _norm(path).split("/")
    name = parts[-1]
    if name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py":
        return True
    return any(part in {"test", "tests"} for part in parts[:-1])


_MODULE_NAME = re.compile(r"[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*")


# Returned when a root pyproject.toml exists but no TOML parser can be imported.
# Callers must not guess script targets or fall through to ``__main__`` guards.
_TOML_PARSER_MISSING = object()


def _import_toml_module(name: str):
    if name == "tomllib":
        import tomllib
        return tomllib
    import tomli
    return tomli


def _select_toml_parser(version: Tuple[int, ...], load):
    """3.11+ uses stdlib ``tomllib``. Older versions use ``tomli`` only."""
    if version >= (3, 11):
        return load("tomllib")
    try:
        return load("tomli")
    except ModuleNotFoundError:
        return None


def _toml_parser():
    return _select_toml_parser(sys.version_info, _import_toml_module)


def _parse_python_scripts(text: str):
    """``[project.scripts]`` name to module.

    ``None`` means the table is absent or the document is malformed.
    ``_TOML_PARSER_MISSING`` means the document was not read because no parser
    is installed. An empty dict means the table was present but empty of
    usable targets. Malformed TOML does not raise.
    """
    parser = _toml_parser()
    if parser is None:
        return _TOML_PARSER_MISSING
    try:
        data = parser.loads(text or "")
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    project = data.get("project")
    if not isinstance(project, dict) or "scripts" not in project:
        return None
    scripts = project.get("scripts")
    if not isinstance(scripts, dict):
        return None
    cleaned: Dict[str, str] = {}
    for key, value in scripts.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        module = _script_module(value)
        if module:
            cleaned[key.strip()] = module
    return cleaned


def _script_module(spec: str) -> Optional[str]:
    """Module portion of ``module:attr``. Invalid targets are dropped."""
    module = (spec or "").strip().split(":", 1)[0].strip()
    if not module or not _MODULE_NAME.fullmatch(module):
        return None
    return module


def _module_path(module: str, by_path: Dict[str, object]) -> Optional[str]:
    rel = module.strip().replace(".", "/")
    if not rel:
        return None
    # A plain package wins. ``src/`` is only the packaging directory used when
    # the module is not importable from the repository root.
    for prefix in ("", "src/"):
        for candidate in (f"{prefix}{rel}.py", f"{prefix}{rel}/__init__.py"):
            if candidate in by_path:
                return candidate
    return None


def _importable_package_main(path: str, by_path: Dict[str, object]) -> bool:
    """True for ``python -m package`` launchers, not a loose nested ``__main__.py``."""
    if _is_test_path(path) or not path.endswith("__main__.py"):
        return False
    if path == "__main__.py":
        return True
    if not path.endswith("/__main__.py"):
        return False
    parent = path[: -len("/__main__.py")]
    parts = parent.split("/")
    prefix = ""
    # ``src`` without ``__init__.py`` is a packaging root, not a Python package.
    # ``python -m tideharbor`` still works from ``src/tideharbor/__main__.py``.
    if parts and parts[0] == "src" and "src/__init__.py" not in by_path:
        prefix = "src"
        parts = parts[1:]
    if not parts:
        return False
    accumulated: List[str] = []
    for part in parts:
        accumulated.append(part)
        package = "/".join(accumulated)
        if prefix:
            package = prefix + "/" + package
        if package + "/__init__.py" not in by_path:
            return False
    return True


def _launcher_name(path: str, by_path: Optional[Dict[str, object]] = None) -> str:
    if path == "__main__.py":
        return "main"
    if path.endswith("/__main__.py"):
        parent = path[: -len("/__main__.py")]
        parts = parent.split("/")
        if (
            by_path is not None
            and parts
            and parts[0] == "src"
            and "src/__init__.py" not in by_path
            and len(parts) > 1
        ):
            parent = "/".join(parts[1:])
        return parent.replace("/", ".")
    return Path(path).stem


def indirect_import_targets(files) -> set:
    """One hop past a direct launcher import. Not a guessed call."""
    direct = direct_import_targets(files)
    by_path = {
        _norm(getattr(record, "path", "")): record
        for record in files if getattr(record, "path", "")
    }
    launch_roles = {ROLE_ROOT, ROLE_AMBIGUOUS, ROLE_SECONDARY}
    targets = set()
    for path in direct:
        record = by_path.get(path)
        if record is None:
            continue
        for imported in getattr(record, "imports", []) or []:
            target = _module_path(str(imported), by_path)
            if not target or target in direct or target == path:
                continue
            role = getattr(by_path[target], "entry_role", "") or ""
            if role in launch_roles:
                continue
            targets.add(target)
    return targets


def direct_import_targets(files) -> set:
    """Indexed modules imported directly by a launcher. Not transitive."""
    by_path = {_norm(getattr(record, "path", "")): record for record in files if getattr(record, "path", "")}
    launch_roles = {ROLE_ROOT, ROLE_AMBIGUOUS, ROLE_SECONDARY}
    targets = set()
    for record in by_path.values():
        if (getattr(record, "entry_role", "") or "") not in launch_roles:
            continue
        for imported in getattr(record, "imports", []) or []:
            target = _module_path(str(imported), by_path)
            if target and target != _norm(getattr(record, "path", "")):
                targets.add(target)
    return targets


def _assign_python(root: Path, by_path: Dict[str, object]) -> None:
    manifest = by_path.get("pyproject.toml")
    scripts: Dict[str, str] = {}
    scripts_known = False
    if manifest is not None:
        parsed = _parse_python_scripts(_read(root, "pyproject.toml"))
        if parsed is _TOML_PARSER_MISSING:
            return
        if parsed is not None:
            scripts = parsed
            scripts_known = True

    launchers: List[Tuple[str, str]] = []
    seen = set()
    if scripts_known:
        for name, module in scripts.items():
            path = _module_path(module, by_path)
            if path and path not in seen:
                launchers.append((path, name))
                seen.add(path)
    for path in sorted(by_path):
        if path in seen or not _importable_package_main(path, by_path):
            continue
        launchers.append((path, _launcher_name(path, by_path)))
        seen.add(path)

    if not launchers:
        guards = []
        for path in by_path:
            if not path.endswith(".py") or "/" in path or _is_test_path(path):
                continue
            if _MAIN_GUARD.search(_read(root, path)):
                guards.append(path)
        if len(guards) == 1:
            _set(by_path[guards[0]], ROLE_ROOT, "")
        elif len(guards) > 1:
            for path in guards:
                _set(by_path[path], ROLE_AMBIGUOUS, Path(path).stem)
        return

    if len(launchers) == 1:
        path, name = launchers[0]
        _set(by_path[path], ROLE_ROOT, name)
    else:
        for path, name in launchers:
            _set(by_path[path], ROLE_AMBIGUOUS, name)

    launcher_paths = {path for path, _name in launchers}
    for path, name in launchers:
        record = by_path[path]
        for imported in getattr(record, "imports", []) or []:
            target = _module_path(str(imported), by_path)
            if target and target not in launcher_paths:
                _set(by_path[target], ROLE_EFFECT, name)


def _pubspec_name(text: str) -> Optional[str]:
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("name:"):
            continue
        value = stripped.split(":", 1)[1].strip().strip("\"'")
        if value:
            return value
    return None


def _dart_widget(text: str) -> Optional[str]:
    match = _DART_RUN_APP.search(text or "")
    return match.group(1) if match else None


def _dart_is_entry(text: str) -> bool:
    return bool(_DART_MAIN.search(text or "")) and _dart_widget(text) is not None


def _dart_import_path(entry_path: str, imported: str, package_name: str) -> Optional[str]:
    """Resolve one import to a repo path. Package imports use the pubspec name."""
    if imported.startswith("dart:"):
        return None
    if imported.startswith("package:"):
        rest = imported[len("package:"):]
        package, separator, relative = rest.partition("/")
        if not separator or package != package_name or not relative:
            return None
        return posixpath.normpath(posixpath.join("lib", relative))
    base = posixpath.dirname(entry_path)
    return posixpath.normpath(posixpath.join(base, imported))


def _file_declares_class(record, widget: str) -> bool:
    for symbol in getattr(record, "symbols", []) or []:
        if getattr(symbol, "name", "") == widget and getattr(symbol, "kind", "") == "class":
            return True
    return False


def _resolve_dart_widgets(
    entry_path: str,
    widget: str,
    text: str,
    by_path: Dict[str, object],
    package_name: str,
) -> List[str]:
    """Imported files that declare ``widget``.

    One file is the effect. Several files are an explicit ambiguity, not a
    discarded effect. A package import for a different package is not a match.
    """
    matches = []
    for imported in _DART_IMPORT.findall(text or ""):
        candidate = _dart_import_path(entry_path, imported, package_name)
        if not candidate:
            continue
        record = by_path.get(candidate)
        if record is not None and _file_declares_class(record, widget):
            matches.append(candidate)
    return sorted(set(matches))


def _assign_dart(root: Path, by_path: Dict[str, object]) -> None:
    if "pubspec.yaml" not in by_path:
        return
    package_name = _pubspec_name(_read(root, "pubspec.yaml"))
    if not package_name:
        return
    for path, record in by_path.items():
        match = re.fullmatch(r"lib/main_([A-Za-z0-9_]+)\.dart", path)
        if not match:
            continue
        text = _read(root, path)
        if not _dart_is_entry(text):
            continue
        _set(record, ROLE_SECONDARY, match.group(1))
        widget = _dart_widget(text)
        if widget:
            for effect in _resolve_dart_widgets(path, widget, text, by_path, package_name):
                _set(by_path[effect], ROLE_EFFECT, widget)

    primary = by_path.get("lib/main.dart")
    if primary is None:
        return
    text = _read(root, "lib/main.dart")
    if not _dart_is_entry(text):
        return
    _set(primary, ROLE_ROOT, "")
    widget = _dart_widget(text)
    if not widget:
        return
    for effect in _resolve_dart_widgets("lib/main.dart", widget, text, by_path, package_name):
        _set(by_path[effect], ROLE_EFFECT, widget)


def _go_mod_usable(text: str) -> bool:
    return any(line.startswith("module ") and line[7:].strip() for line in text.splitlines())


def _func_body(text: str, name: str) -> str:
    match = re.search(rf"^func\s+{re.escape(name)}\s*\(", text, re.M)
    if not match:
        return ""
    start = text.find("{", match.end())
    if start < 0:
        return ""
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index]
    return ""


def _go_command_name(directory: str, path: str) -> str:
    """Command name for one executable package, not for each ``func main`` file."""
    parts = [part for part in directory.split("/") if part]
    if len(parts) >= 2 and parts[0] == "cmd":
        return parts[1]
    if parts:
        return parts[-1]
    return Path(path).stem


def _assign_go(root: Path, by_path: Dict[str, object]) -> None:
    if "go.mod" not in by_path or not _go_mod_usable(_read(root, "go.mod")):
        return
    found = []
    texts: Dict[str, str] = {}
    packages: Dict[str, str] = {}
    for path in by_path:
        if not path.endswith(".go"):
            continue
        text = _read(root, path)
        texts[path] = text
        package = _GO_PACKAGE.search(text)
        if not package:
            continue
        packages[path] = package.group(1)
        if package.group(1) != "main":
            continue
        if not re.search(r"^func\s+main\s*\(", text, re.M):
            continue
        found.append(path)

    by_dir: Dict[str, List[str]] = {}
    for path in found:
        by_dir.setdefault(posixpath.dirname(path), []).append(path)
    clean = []
    repeated = []
    for directory, paths in by_dir.items():
        ordered = sorted(paths)
        if len(ordered) == 1:
            clean.append((directory, ordered[0]))
        else:
            repeated.append((directory, ordered))

    # One package with one func main is the executable. A second func main in
    # that package is another declaration, not another command. Separate
    # directories are separate commands.
    if len(clean) == 1 and not repeated:
        directory, path = clean[0]
        _set(by_path[path], ROLE_ROOT, _go_command_name(directory, path))
        _mark_go_effects(path, texts, packages, by_path)
        return
    for directory, path in clean:
        _set(by_path[path], ROLE_AMBIGUOUS, _go_command_name(directory, path))
    for directory, paths in repeated:
        name = _go_command_name(directory, paths[0])
        for path in paths:
            _set(by_path[path], ROLE_AMBIGUOUS, name)


def _mark_go_effects(entry_path: str, texts: Dict[str, str], packages: Dict[str, str], by_path: Dict[str, object]) -> None:
    directory = posixpath.dirname(entry_path)
    package = packages.get(entry_path)
    calls = {
        name for name in _GO_CALL.findall(_func_body(texts.get(entry_path, ""), "main"))
        if name not in _GO_BUILTINS and name != "main"
    }
    if not calls or not package:
        return
    for path, record in by_path.items():
        if path == entry_path or not path.endswith(".go"):
            continue
        if posixpath.dirname(path) != directory or packages.get(path) != package:
            continue
        defined = {
            match.group(1) for match in _GO_FUNC.finditer(texts.get(path, ""))
        }
        if calls & defined:
            _set(record, ROLE_EFFECT, "")


_JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_HTML_SCRIPT = re.compile(
    r"<script\b[^>]*\bsrc\s*=\s*['\"]([^'\"]+)['\"]",
    re.I,
)


def _load_toml(text: str):
    parser = _toml_parser()
    if parser is None:
        return _TOML_PARSER_MISSING
    try:
        return parser.loads(text or "")
    except Exception:
        return None


def _json_object(text: str):
    try:
        data = json.loads(text or "")
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _resolve_declared_path(spec, by_path, base_dir: str = "") -> Optional[str]:
    """Map a manifest or HTML path onto one indexed source file."""
    if not isinstance(spec, str):
        return None
    text = spec.strip()
    if not text or text.startswith(("http://", "https://", "//", "data:")):
        return None
    text = text.split("#", 1)[0].split("?", 1)[0]
    joined = posixpath.normpath(posixpath.join(base_dir, text)) if base_dir else posixpath.normpath(text)
    if joined.startswith("../"):
        return None
    joined = joined[2:] if joined.startswith("./") else joined
    candidates = [joined]
    root_name, ext = posixpath.splitext(joined)
    if ext in {".js", ".mjs", ".cjs"}:
        for alt in (".ts", ".tsx", ".js", ".jsx"):
            candidates.append(root_name + alt)
    elif ext not in _JS_EXTS:
        for alt in _JS_EXTS:
            candidates.append(joined + alt)
            candidates.append(joined + "/index" + alt)
    for candidate in candidates:
        if candidate in by_path:
            return candidate
    return None


def _export_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key in ("import", "default", "require", "browser", "node"):
            item = value.get(key)
            if isinstance(item, str):
                yield item


def _assign_named_launchers(by_path, launchers: List[Tuple[str, str]]) -> None:
    ordered: List[Tuple[str, str]] = []
    seen = set()
    for path, name in launchers:
        if path not in by_path or path in seen:
            continue
        seen.add(path)
        ordered.append((path, name or Path(path).stem))
    if len(ordered) == 1:
        path, name = ordered[0]
        _set(by_path[path], ROLE_ROOT, name)
    elif len(ordered) > 1:
        for path, name in ordered:
            _set(by_path[path], ROLE_AMBIGUOUS, name)


def _javascript_launchers(data: dict, by_path) -> List[Tuple[str, str]]:
    found: List[Tuple[str, str]] = []
    package_name = data.get("name") if isinstance(data.get("name"), str) else ""
    bin_field = data.get("bin")
    if isinstance(bin_field, str):
        path = _resolve_declared_path(bin_field, by_path)
        if path:
            found.append((path, package_name or "main"))
    elif isinstance(bin_field, dict):
        for name, spec in bin_field.items():
            path = _resolve_declared_path(spec, by_path)
            if path and isinstance(name, str):
                found.append((path, name))
    main_field = data.get("main")
    if isinstance(main_field, str):
        path = _resolve_declared_path(main_field, by_path)
        if path:
            found.append((path, package_name or "main"))
    exports = data.get("exports")
    root_export = exports if isinstance(exports, str) else None
    if isinstance(exports, dict):
        root_export = exports.get(".")
    for spec in _export_strings(root_export):
        path = _resolve_declared_path(spec, by_path)
        if path:
            found.append((path, package_name or "main"))
    return found


def _assign_javascript(root: Path, by_path: Dict[str, object]) -> None:
    launchers: List[Tuple[str, str]] = []
    manifest = by_path.get("package.json")
    if manifest is not None:
        data = _json_object(_read(root, "package.json"))
        if isinstance(data, dict):
            launchers.extend(_javascript_launchers(data, by_path))
    for path in sorted(by_path):
        if not path.endswith(".html") or _is_test_path(path):
            continue
        base = posixpath.dirname(path)
        for spec in _HTML_SCRIPT.findall(_read(root, path)):
            target = _resolve_declared_path(spec, by_path, base)
            if target:
                launchers.append((target, Path(target).stem))
    _assign_named_launchers(by_path, launchers)


def _crate_cargo(root: Path, crate_dir: str, by_path) -> Optional[dict]:
    rel = f"{crate_dir}/Cargo.toml" if crate_dir else "Cargo.toml"
    if rel not in by_path:
        return None
    parsed = _load_toml(_read(root, rel))
    if parsed is _TOML_PARSER_MISSING or not isinstance(parsed, dict):
        return None
    return parsed


def _assign_rust(root: Path, by_path: Dict[str, object]) -> None:
    if "Cargo.toml" not in by_path:
        return
    parsed = _load_toml(_read(root, "Cargo.toml"))
    if parsed is _TOML_PARSER_MISSING or not isinstance(parsed, dict):
        return
    crate_dirs = []
    workspace = parsed.get("workspace") if isinstance(parsed.get("workspace"), dict) else {}
    members = workspace.get("members") if isinstance(workspace, dict) else None
    if isinstance(members, list):
        for member in members:
            if isinstance(member, str) and member.strip() and not any(ch in member for ch in "*?["):
                crate_dirs.append(member.strip("/"))
    if isinstance(parsed.get("package"), dict):
        crate_dirs.insert(0, "")
    if not crate_dirs:
        return
    launchers: List[Tuple[str, str]] = []
    seen = set()
    for crate_dir in crate_dirs:
        cargo = parsed if crate_dir == "" else _crate_cargo(root, crate_dir, by_path)
        if not isinstance(cargo, dict):
            cargo = {}
        package = cargo.get("package") if isinstance(cargo.get("package"), dict) else {}
        package_name = package.get("name") if isinstance(package.get("name"), str) and package.get("name") else (
            Path(crate_dir).name if crate_dir else "main"
        )
        autobins = package.get("autobins") is not False
        named: Dict[str, str] = {}
        if autobins:
            main_path = f"{crate_dir}/src/main.rs" if crate_dir else "src/main.rs"
            if main_path in by_path:
                named[main_path] = package_name
            prefix = f"{crate_dir}/src/bin/" if crate_dir else "src/bin/"
            for path in sorted(by_path):
                if path.startswith(prefix) and path.endswith(".rs") and "/" not in path[len(prefix):]:
                    named.setdefault(path, Path(path).stem)
        for item in cargo.get("bin") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name") if isinstance(item.get("name"), str) else ""
            spec = item.get("path") if isinstance(item.get("path"), str) else ""
            if spec:
                rel = posixpath.normpath(posixpath.join(crate_dir, spec)) if crate_dir else _norm(spec)
            elif name:
                rel = f"{crate_dir}/src/bin/{name}.rs" if crate_dir else f"src/bin/{name}.rs"
            else:
                continue
            if rel in by_path:
                named[rel] = name or named.get(rel) or Path(rel).stem
        for path, name in named.items():
            if path in seen:
                continue
            seen.add(path)
            launchers.append((path, name))
    _assign_named_launchers(by_path, launchers)


_JAVA_MAIN = re.compile(
    r"public\s+static\s+void\s+main\s*\(\s*String\s*(?:\[\]\s*\w+|\w+\s*\[\]|\.\.\.\s*\w+)\s*\)",
)
_CS_MAIN = re.compile(
    r"^[ \t]*(?:\[[^\]]+\][ \t]*)*"
    r"(?:(?:public|private|protected|internal|unsafe|new|partial)[ \t]+)*"
    r"static[ \t]+(?:async[ \t]+)?(?:void|int|Task(?:<int>)?)[ \t]+Main[ \t]*\(",
    re.M,
)
_RUBY_SHEBANG = re.compile(r"^#![^\n]*\bruby\b")
_RUBY_GUARD = re.compile(
    r"if\s+__FILE__\s*==\s*\$0\b|if\s+\$0\s*==\s*__FILE__\b|"
    r"if\s+\$PROGRAM_NAME\s*==\s*__FILE__\b|if\s+__FILE__\s*==\s*\$PROGRAM_NAME\b",
)
_RUBY_REQUIRE = re.compile(r"""^[ \t]*require(?:_relative)?\s+['\"]([^'\"]+)['\"]""", re.M)
_TYPE_CALL = re.compile(
    r"\bnew\s+([A-Z][A-Za-z0-9_]*)\s*\("
    r"|\b([A-Z][A-Za-z0-9_]*)\s*\.\s*[A-Za-z_][A-Za-z0-9_]*\s*\("
)
_EXAMPLE_DIRS = frozenset({
    "example", "examples", "sample", "samples", "demo", "demos",
})


def _is_example_or_test_path(path: str) -> bool:
    """Tests and examples can contain a main method. They are not the application."""
    if _is_test_path(path):
        return True
    parts = _norm(path).split("/")
    if any(part.lower() in _EXAMPLE_DIRS for part in parts[:-1]):
        return True
    stem = parts[-1].rsplit(".", 1)[0]
    return bool(re.search(r"(?:Test|Tests)$", stem))


def _without_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text or "", flags=re.S)
    text = re.sub(r"//.*?$", "", text, flags=re.M)
    return re.sub(r"#.*?$", "", text, flags=re.M)


def _code_without_comments(text: str) -> str:
    """Drop comments and quoted text before looking for calls.

    A type named only inside a comment or a string is not an invocation.
    Quoted Ruby require paths are removed by the caller only after the
    require line itself has been read.
    """
    text = _without_comments(text)
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', text)
    text = re.sub(r"'(?:\\.|[^'\\])*'", "''", text)
    return text


def _brace_body(text: str, open_at: int) -> str:
    depth = 0
    for index in range(open_at, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[open_at:index]
    return ""


def _declared_type_files(by_path: Dict[str, object], extensions: Tuple[str, ...]) -> Dict[str, List[str]]:
    found: Dict[str, List[str]] = {}
    for path, record in by_path.items():
        if not path.endswith(extensions):
            continue
        for symbol in getattr(record, "symbols", []) or []:
            if getattr(symbol, "kind", "") not in {"class", "struct", "interface"}:
                continue
            name = getattr(symbol, "name", "") or ""
            if not name or not name[0].isupper():
                continue
            found.setdefault(name, [])
            if path not in found[name]:
                found[name].append(path)
    return found


def _effect_files(text: str, entry_path: str, declared: Dict[str, List[str]]) -> List[str]:
    """Types this entry constructs or calls, when exactly one indexed file declares them.

    A bare name, a comment, or a string does not count. ``new HarborApplication()``
    and ``HarborBootstrap.Prepare()`` do.
    """
    effects = []
    for groups in _TYPE_CALL.findall(_code_without_comments(text)):
        name = groups[0] or groups[1]
        paths = declared.get(name) or []
        if len(paths) != 1 or paths[0] == entry_path:
            continue
        if paths[0] not in effects:
            effects.append(paths[0])
    return effects


def _mark_launchers(by_path: Dict[str, object], launchers: List[Tuple[str, str]], effects: Dict[str, str]) -> None:
    """Several real launchers stay ``ambiguous``.

    They rank as entries. The existing abstention gate can still withhold
    them when trust stays under its current floor. This pass does not change
    that threshold.
    """
    ordered = []
    seen = set()
    for path, name in launchers:
        if path not in by_path or path in seen or _is_example_or_test_path(path):
            continue
        seen.add(path)
        ordered.append((path, name or Path(path).stem))
    if len(ordered) == 1:
        path, name = ordered[0]
        _set(by_path[path], ROLE_ROOT, name)
    elif ordered:
        for path, name in ordered:
            _set(by_path[path], ROLE_AMBIGUOUS, name)
    launcher_paths = {path for path, _name in ordered}
    for path, name in effects.items():
        if path in launcher_paths or path not in by_path or _is_example_or_test_path(path):
            continue
        _set(by_path[path], ROLE_EFFECT, name)


def _assign_java(root: Path, by_path: Dict[str, object]) -> None:
    declared = _declared_type_files(by_path, (".java",))
    launchers: List[Tuple[str, str]] = []
    effects: Dict[str, str] = {}
    for path in sorted(by_path):
        if not path.endswith(".java") or _is_example_or_test_path(path):
            continue
        text = _code_without_comments(_read(root, path))
        match = _JAVA_MAIN.search(text)
        if not match:
            continue
        launchers.append((path, Path(path).stem))
        body_at = text.find("{", match.end())
        body = _brace_body(text, body_at) if body_at >= 0 else ""
        for effect in _effect_files(body, path, declared):
            effects.setdefault(effect, Path(path).stem)
    _mark_launchers(by_path, launchers, effects)


def _csharp_projects(root: Path) -> List[Tuple[str, str]]:
    """Project directory and OutputType. A missing type is a library."""
    found = []
    try:
        paths = sorted(root.rglob("*.csproj"))
    except OSError:
        return []
    for path in paths:
        if any(part in {".git", "node_modules", "bin", "obj"} for part in path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r"<OutputType>\s*(\w+)\s*</OutputType>", text, re.I)
        kind = match.group(1).lower() if match else "library"
        try:
            directory = path.parent.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        if directory == ".":
            directory = ""
        found.append((directory, kind))
    return found


def _csharp_project_kind(path: str, projects: List[Tuple[str, str]]) -> Optional[str]:
    directory = posixpath.dirname(path)
    best: Optional[Tuple[str, str]] = None
    for project_dir, kind in projects:
        if project_dir in {"", directory} or directory.startswith(project_dir + "/"):
            if best is None or len(project_dir) > len(best[0]):
                best = (project_dir, kind)
    return best[1] if best else None


def _csharp_toplevel(text: str) -> bool:
    """True when an executable file has statements outside every type."""
    depth = 0
    for line in text.splitlines():
        stripped = line.strip()
        if depth == 0 and stripped and not stripped.startswith("using ") and not stripped.startswith("namespace ") and not stripped.startswith("["):
            if not re.match(
                r"(?:public|private|protected|internal|static|abstract|sealed|partial|file|unsafe|readonly|ref|record|class|struct|interface|enum|delegate)\b",
                stripped,
            ):
                return True
        depth += line.count("{") - line.count("}")
        if depth < 0:
            depth = 0
    return False


def _assign_csharp(root: Path, by_path: Dict[str, object]) -> None:
    projects = _csharp_projects(root)
    declared = _declared_type_files(by_path, (".cs",))
    launchers: List[Tuple[str, str]] = []
    effects: Dict[str, str] = {}
    for path in sorted(by_path):
        if not path.endswith(".cs") or _is_example_or_test_path(path):
            continue
        kind = _csharp_project_kind(path, projects)
        if kind is not None and kind not in {"exe", "winexe"}:
            continue
        text = _code_without_comments(_read(root, path))
        main = _CS_MAIN.search(text)
        toplevel = kind in {"exe", "winexe"} and not main and _csharp_toplevel(text)
        if not main and not toplevel:
            continue
        name = Path(posixpath.dirname(path)).name or Path(path).stem
        launchers.append((path, name))
        if main:
            body_at = text.find("{", main.end())
            body = _brace_body(text, body_at) if body_at >= 0 else ""
        else:
            body = text
        for effect in _effect_files(body, path, declared):
            effects.setdefault(effect, name)
    _mark_launchers(by_path, launchers, effects)


def _ruby_executable(path: str, raw: str, code: str) -> bool:
    """A Ruby shebang or an execution guard in code, not in a comment or string."""
    if _RUBY_SHEBANG.search(raw or ""):
        return True
    return path.endswith(".rb") and bool(_RUBY_GUARD.search(code or ""))


def _ruby_require_target(launcher: str, spec: str, by_path: Dict[str, object]) -> Optional[str]:
    spec = (spec or "").strip()
    if not spec or spec.startswith(("http://", "https://")):
        return None
    relative = spec.startswith(".")
    leaf = spec if spec.endswith(".rb") else spec + ".rb"
    if relative:
        candidates = [posixpath.normpath(posixpath.join(posixpath.dirname(launcher), leaf))]
    else:
        candidates = [leaf, "lib/" + leaf]
    found = [
        candidate for candidate in candidates
        if candidate in by_path and not candidate.startswith("../")
    ]
    if len(found) == 1:
        return found[0]
    return None


def _assign_ruby(root: Path, by_path: Dict[str, object]) -> None:
    launchers: List[Tuple[str, str]] = []
    effects: Dict[str, str] = {}
    for path in sorted(by_path):
        if _is_example_or_test_path(path):
            continue
        raw = _read(root, path)
        code = _without_comments(raw)
        if not _ruby_executable(path, raw, _code_without_comments(raw)):
            continue
        name = Path(path).stem or Path(path).name
        launchers.append((path, name))
        for spec in _RUBY_REQUIRE.findall(code):
            target = _ruby_require_target(path, spec, by_path)
            if target and target != path:
                effects.setdefault(target, name)
    _mark_launchers(by_path, launchers, effects)


def _is_project_import(imported: str) -> bool:
    text = (imported or "").strip()
    if not text or text.startswith(("dart:", "package:", "node:", "http://", "https://")):
        return False
    if text.startswith("."):
        return True
    if text.endswith((".dart", ".py", ".ts", ".tsx", ".js", ".jsx")):
        return True
    if "." in text and "/" not in text:
        return True
    return "/" in text


def resolve_import(importer: str, imported: str, by_path) -> List[str]:
    """Indexed files named by one import. Empty when the import does not resolve."""
    text = (imported or "").strip()
    if not text:
        return []
    module = _module_path(text, by_path)
    if module:
        return [module]
    if text.startswith(".") or text.endswith((".dart", ".ts", ".tsx", ".js", ".jsx")):
        base = posixpath.dirname(importer)
        rel = posixpath.normpath(posixpath.join(base, text))
        found = _resolve_declared_path(rel, by_path)
        return [found] if found else []
    if "/" in text:
        parts = [part for part in text.split("/") if part]
        for start in range(len(parts)):
            directory = "/".join(parts[start:])
            files = sorted(
                path for path in by_path
                if path.endswith(".go") and posixpath.dirname(path) == directory
            )
            if files:
                return files
    return []
