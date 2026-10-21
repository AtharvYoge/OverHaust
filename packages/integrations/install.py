"""
Install OverHaust agent hook integrations (Codex, Claude Code, Cursor).
"""

from __future__ import annotations

import inspect
import json
import os
import shlex
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


def resolve_python(python: Optional[str] = None) -> str:
    """Interpreter written into generated host config.

    Defaults to the absolute ``sys.executable`` of the environment running
    OverHaust. ``--python`` (or an explicit argument) overrides that.
    """
    if python:
        return python
    return sys.executable


def repo_root() -> Path:
    """OverHaust monorepo root (packages/integrations → packages → root).

    After a wheel install this is site-packages. Callers that need templates
    or hook scripts fall back to files shipped inside the ``overhaust`` package.
    """
    return Path(__file__).resolve().parents[2]


def _same_path(left: Path, right: Path) -> bool:
    try:
        return Path(left).resolve() == Path(right).resolve()
    except OSError:
        return False


def _allow_package_data(root: Optional[Path]) -> bool:
    """Use shipped package data for the install tree, not for fixture roots.

    An explicit root other than ``repo_root()`` (tests, a temp checkout) keeps
    the filesystem lookup and does not silently read the real templates.
    """
    if root is None:
        return True
    return _same_path(Path(root), repo_root())


def _script_file(filename: str, root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else repo_root()
    candidate = base / "scripts" / "integrations" / filename
    if candidate.is_file() or not _allow_package_data(root):
        return candidate
    try:
        from overhaust.resources import packaged_hook_path
    except ImportError:
        return candidate
    packaged = packaged_hook_path(filename)
    return packaged if packaged is not None else candidate


def _template_file(rel_path: str, root: Optional[Path] = None) -> Path:
    base = Path(root) if root is not None else repo_root()
    path = base / "integrations" / "templates" / rel_path
    if path.is_file() or not _allow_package_data(root):
        return path
    try:
        from overhaust.resources import packaged_template_path
    except ImportError:
        return path
    packaged = packaged_template_path(rel_path)
    return packaged if packaged is not None else path


def hook_script_path(root: Optional[Path] = None) -> Path:
    return _script_file("overhaust_user_prompt_hook.py", root)


def hook_command(root: Optional[Path] = None, python: Optional[str] = None) -> str:
    """Shell command for a UserPromptSubmit hook.

    The interpreter is shell-quoted so an absolute path that contains spaces
    stays one argument. The script path keeps its existing double quotes.
    """
    script = hook_script_path(root)
    return f'{shlex.quote(resolve_python(python))} "{script}"'


def _load_template(rel_path: str, root: Optional[Path] = None) -> str:
    path = _template_file(rel_path, root)
    if path.is_file():
        return path.read_text(encoding="utf-8")
    if _allow_package_data(root):
        try:
            from overhaust.resources import packaged_template_text
        except ImportError:
            pass
        else:
            text = packaged_template_text(rel_path)
            if text is not None:
                return text
    return path.read_text(encoding="utf-8")


def _substitute_placeholders(value: Any, root: Path, python: Optional[str] = None) -> Any:
    python = resolve_python(python)
    command = hook_command(root, python)
    repo = str(root)

    if isinstance(value, str):
        return (
            value.replace("{{HOOK_COMMAND}}", command)
            .replace("{{REPO_ROOT}}", repo)
            .replace("{{PYTHON}}", python)
        )
    if isinstance(value, list):
        return [_substitute_placeholders(item, root, python) for item in value]
    if isinstance(value, dict):
        return {k: _substitute_placeholders(v, root, python) for k, v in value.items()}
    return value


def _load_rendered_template(rel_path: str, root: Path, python: Optional[str] = None) -> Dict[str, Any]:
    raw = json.loads(_load_template(rel_path, root))
    rendered = _substitute_placeholders(raw, root, python)
    assert isinstance(rendered, dict)
    return rendered


def _deep_merge_hooks(existing: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """Merge hook event lists without duplicating identical command entries."""
    merged_hooks: Dict[str, Any] = dict(existing.get("hooks", {}))
    for event, groups in incoming.get("hooks", {}).items():
        if event not in merged_hooks:
            merged_hooks[event] = groups
            continue
        existing_groups = merged_hooks[event]
        if not isinstance(existing_groups, list):
            merged_hooks[event] = groups
            continue
        for group in groups:
            cmd = _extract_command(group)
            if cmd and any(_extract_command(g) == cmd for g in existing_groups):
                continue
            existing_groups.append(group)
        merged_hooks[event] = existing_groups
    return merged_hooks


def _extract_command(group: Any) -> Optional[str]:
    if not isinstance(group, dict):
        return None
    if "command" in group:
        return str(group["command"])
    hooks = group.get("hooks")
    if isinstance(hooks, list) and hooks:
        first = hooks[0]
        if isinstance(first, dict):
            return str(first.get("command", "")) or None
    return None


# Script basename, with or without the ``.py`` suffix. Stale entries from
# another interpreter or venv still contain this name.
_OVERHAUST_HOOK_SCRIPT = "overhaust_user_prompt_hook"
# statusMessage written by the Codex/Claude hook template.
_OVERHAUST_HOOK_STATUS = "OverHaust context"


def _is_overhaust_command(command: str) -> bool:
    return _OVERHAUST_HOOK_SCRIPT in command


def _hook_object_is_overhaust(entry: Dict[str, Any]) -> bool:
    """True for one hook object, not for a parent group that merely contains one.

    Matched by the hook script name inside ``command``, or by the OverHaust
    status marker. The full command string is not compared, so a different
    interpreter or install path still counts as the same entry.
    """
    command = entry.get("command")
    if isinstance(command, str) and _is_overhaust_command(command):
        return True
    status = entry.get("statusMessage")
    return isinstance(status, str) and status.strip() == _OVERHAUST_HOOK_STATUS


def install_codex(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    base = root or repo_root()
    path = os.path.expanduser(target or "~/.codex/hooks.json")
    incoming = _load_rendered_template("codex/hooks.json", base, python)

    existing: Dict[str, Any] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            existing = json.load(fh)

    # Drop every previous OverHaust hook (any interpreter or path) before
    # merging, so a second connect replaces the entry instead of appending.
    existing_hooks = existing.get("hooks") if isinstance(existing.get("hooks"), dict) else {}
    cleaned = dict(existing)
    cleaned["hooks"] = _strip_overhaust_hook_commands(existing_hooks)
    merged = dict(cleaned)
    merged["hooks"] = _deep_merge_hooks(cleaned, incoming)
    if "description" not in merged and incoming.get("description"):
        merged["description"] = incoming["description"]

    if dry_run:
        return path

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=2)
        fh.write("\n")
    return path


def install_claude(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    project_local: bool = False,
    dry_run: bool = False,
) -> str:
    base = root or repo_root()
    if target:
        path = target
    elif project_local:
        path = str(base / ".claude" / "settings.json")
    else:
        path = os.path.expanduser("~/.claude/settings.json")

    template = _load_rendered_template("claude/settings.json", base, python)
    incoming = template

    existing: Dict[str, Any] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            existing = json.load(fh)

    merged = dict(existing)
    merged["hooks"] = _deep_merge_hooks(existing, incoming)

    if dry_run:
        return path

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=2)
        fh.write("\n")
    return path


def _is_overhaust_hook_entry(entry: Any) -> bool:
    """True when this node itself is an OverHaust command hook."""
    return isinstance(entry, dict) and _hook_object_is_overhaust(entry)


def _strip_hook_node(entry: Any) -> Any:
    """Remove OverHaust commands from one hook node.

    A parent group that also contains user commands is kept, with only the
    OverHaust children removed. A node that is itself an OverHaust command,
    or a group whose hooks are all OverHaust, is dropped (``None``).
    """
    if isinstance(entry, list):
        kept = []
        for item in entry:
            cleaned = _strip_hook_node(item)
            if cleaned is not None:
                kept.append(cleaned)
        return kept
    if not isinstance(entry, dict):
        return entry

    nested = entry.get("hooks")
    if isinstance(nested, list):
        if not nested:
            return entry
        kept_children = []
        for child in nested:
            cleaned = _strip_hook_node(child)
            if cleaned is not None:
                kept_children.append(cleaned)
        if not kept_children:
            return None
        updated = dict(entry)
        if _hook_object_is_overhaust(entry):
            updated.pop("command", None)
            if updated.get("statusMessage") == _OVERHAUST_HOOK_STATUS:
                updated.pop("statusMessage", None)
        updated["hooks"] = kept_children
        return updated

    if _hook_object_is_overhaust(entry):
        return None
    return entry


def _strip_overhaust_hook_commands(hooks: Dict[str, Any]) -> Dict[str, Any]:
    """Remove OverHaust injection commands; keep unrelated third-party hooks.

    Identification uses the hook script name (``overhaust_user_prompt_hook.py``)
    or the OverHaust status marker, so stale interpreter paths are included.
    """
    stripped: Dict[str, Any] = {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            stripped[event] = groups
            continue
        filtered = _strip_hook_node(groups)
        if filtered:
            stripped[event] = filtered
    return stripped


CURSOR_RULE_FILENAME = "overhaust-context.mdc"
_MCP_SERVER_NAME = "overhaust"
_ABSENT = object()
# Distinctive sentence from the Cursor hooks template. A hooks file that
# carries this description and no user commands is OverHaust's file.
_CURSOR_HOOK_DESCRIPTION_MARK = "beforeSubmitPrompt is not a model-injection path"
_CURSOR_HOOK_OWNED_KEYS = {"version", "description", "hooks"}
_CURSOR_PROJECT_STATE = "cursor-project.json"


def cursor_rule_path(project: Path) -> Path:
    """Project Cursor rule written by connect and removed by disconnect."""
    return Path(project) / ".cursor" / "rules" / CURSOR_RULE_FILENAME


def cursor_hooks_path(project: Path) -> Path:
    return Path(project) / ".cursor" / "hooks.json"


def _absolute_directory(path: Path) -> Path:
    return Path(path).expanduser().resolve()


def _is_within(child: Path, parent: Path) -> bool:
    """True when ``child`` is ``parent`` or a directory inside it."""
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
    except (OSError, ValueError):
        return False
    return True


def _reject_unsafe_cursor_project(project: Path) -> Path:
    """Refuse the home directory and anything inside ``~/.cursor``.

    Project rules and hooks are written under ``<project>/.cursor``. Using
    the home directory would overwrite ``~/.cursor/hooks.json`` and
    ``~/.cursor/rules``.
    """
    root = _absolute_directory(project)
    home = Path.home().resolve()
    cursor_dir = (home / ".cursor").resolve()
    if root == home or root == cursor_dir or _is_within(root, cursor_dir):
        raise ValueError(
            f"refusing to use {root} as the Cursor project: "
            "it is the home directory or inside ~/.cursor. "
            "Pass --project with the repository to connect."
        )
    return root


def _refuse_cursor_global_project_file(path: Path) -> None:
    """Block writes of project hooks or rules into the user-global Cursor dir."""
    cursor_dir = (Path.home() / ".cursor").resolve()
    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        resolved = Path(os.path.expanduser(str(path)))
    rules = cursor_dir / "rules"
    if resolved == cursor_dir / "hooks.json" or resolved == rules or _is_within(resolved, rules):
        raise ValueError(
            f"refusing to write {resolved}: Cursor project files must not be written "
            "under ~/.cursor. Pass --project with the repository to connect."
        )


def _cursor_destination(project: Optional[Path]) -> Path:
    """User project that receives Cursor rules and hooks.

    A project is required. The package root is not a fallback destination.
    """
    if project is None or not str(project).strip():
        raise ValueError(
            "Cursor project is required. Pass --project with the repository to connect."
        )
    return _reject_unsafe_cursor_project(Path(project))


def cursor_project_state_path() -> Path:
    """Record of the project last connected for Cursor, under ``~/.overhaust``."""
    return Path.home() / ".overhaust" / _CURSOR_PROJECT_STATE


def read_cursor_project_path() -> Optional[Path]:
    path = cursor_project_state_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("project")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return Path(raw)


def record_cursor_project(project: Path) -> None:
    _write_json(cursor_project_state_path(), {"project": str(_absolute_directory(project))})


def forget_cursor_project(project: Path) -> None:
    recorded = read_cursor_project_path()
    if recorded is None:
        return
    try:
        same = recorded.expanduser().resolve() == Path(project).expanduser().resolve()
    except OSError:
        same = os.path.abspath(os.path.expanduser(str(recorded))) == os.path.abspath(
            os.path.expanduser(str(project))
        )
    if same:
        cursor_project_state_path().unlink(missing_ok=True)


def resolve_cursor_project(
    project: Optional[object] = None,
    *,
    cwd: Optional[Path] = None,
    use_recorded: bool = False,
) -> Path:
    """Resolve the Cursor project, refusing home and ``~/.cursor``.

    ``--project`` wins. Disconnect with no ``--project`` uses the path
    recorded at connect time so a later working directory does not retarget
    the cleanup. Otherwise the git root (or the working directory) is used.
    """
    from overhaust.project_commands import resolve_root

    explicit = project is not None and str(project).strip()
    if use_recorded and not explicit:
        recorded = read_cursor_project_path()
        if recorded is not None:
            return _reject_unsafe_cursor_project(recorded)
    start = Path(cwd) if cwd is not None else Path.cwd()
    if not explicit:
        try:
            start_resolved = start.expanduser().resolve()
        except OSError as exc:
            detail = exc.strerror or str(exc)
            raise ValueError(f"cannot resolve the working directory: {detail}") from exc
        home = Path.home().resolve()
        if start_resolved == home and not (start_resolved / ".git").exists():
            raise ValueError(
                "refusing to use the home directory as the Cursor project "
                "(no git root, and the working directory is home). "
                "Pass --project with the repository to connect."
            )
    root = resolve_root(str(project).strip() if explicit else None, cwd=start)
    return _reject_unsafe_cursor_project(root)


def _render_cursor_rule(template: str, project: Path) -> str:
    """Fill project identity. Unknown placeholders are left untouched."""
    from overhaust.project_commands import project_id_for_root

    absolute = _absolute_directory(project)
    project_id = project_id_for_root(absolute)
    return (
        template.replace("{{PROJECT_ID}}", project_id)
        .replace("{{PROJECT_ROOT}}", str(absolute))
    )


def assess_cursor_rule(project: Path) -> tuple:
    """Return ``(ok, detail)`` for the project Cursor rule."""
    from overhaust.project_commands import ProjectCommandError, project_id_for_root

    root = _absolute_directory(project)
    path = cursor_rule_path(root)
    if not path.is_file():
        return False, f"project rule missing: {path}"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        detail = exc.strerror or str(exc)
        return False, f"project rule unreadable: {path} ({detail})"
    try:
        project_id = project_id_for_root(root)
    except ProjectCommandError as exc:
        return False, str(exc)
    except Exception as exc:
        return False, f"could not resolve project id: {exc}"
    absolute = str(root)
    missing = []
    if "alwaysApply: true" not in text:
        missing.append("alwaysApply: true")
    if "get_relevant_context" not in text:
        missing.append("get_relevant_context")
    if "root_path" not in text:
        missing.append("root_path")
    if absolute not in text:
        missing.append("absolute root_path")
    if project_id not in text:
        missing.append(f"project_id {project_id}")
    if missing:
        return False, f"project rule {path} is missing {', '.join(missing)}"
    return True, str(path)


def command_is_executable(command: Any) -> bool:
    """True when ``command`` is an existing executable file."""
    if not isinstance(command, str) or not command.strip():
        return False
    command = command.strip()
    if os.path.isabs(command):
        candidate = Path(command)
    else:
        found = shutil.which(command)
        if not found:
            return False
        candidate = Path(found)
    try:
        return candidate.is_file() and os.access(candidate, os.X_OK)
    except OSError:
        return False


def read_overhaust_mcp_entry(path: Path) -> tuple:
    """Return ``(entry_or_none, error)`` for the overhaust MCP server object.

    A missing file is ``(None, "")``. Invalid JSON or a non-object
    ``mcpServers`` value is reported in ``error`` and does not count as a
    configured server. The word "overhaust" inside some other server does
    not match.
    """
    if not path.is_file():
        return None, ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return None, f"{path} is not valid JSON ({exc})"
    except OSError as exc:
        detail = exc.strerror or str(exc)
        return None, f"cannot read {path} ({detail})"
    if not isinstance(data, dict):
        return None, f"{path} is not a JSON object"
    servers = data.get("mcpServers")
    if servers is None:
        return None, ""
    if not isinstance(servers, dict):
        return None, f"{path} mcpServers is not an object"
    entry = servers.get(_MCP_SERVER_NAME)
    if entry is None:
        return None, ""
    if not isinstance(entry, dict):
        return None, f"{path} mcpServers.{_MCP_SERVER_NAME} is not an object"
    return entry, ""


def _write_json(path: Path, data: Dict[str, Any]) -> None:
    """Atomically replace JSON, keeping the previous mode and any symlink.

    ``os.replace`` on a symlink path replaces the link itself. When ``path``
    is a symlink, the bytes are written to the resolved target so the link
    stays a link. An existing file's mode is copied onto the temporary file
    before that replace.
    """
    destination = Path(path)
    if destination.is_symlink():
        destination = Path(os.path.realpath(destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    temporary = destination.with_name(destination.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    try:
        if destination.exists():
            shutil.copymode(destination, temporary)
        os.replace(temporary, destination)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise


def _load_json_object(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path} is not valid JSON; refusing to overwrite it ({exc})") from exc
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise ValueError(f"cannot read {path} ({detail})") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object; refusing to overwrite it")
    return data


def _timestamped_backup_path(path: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    candidate = path.with_name(f"{path.name}.bak.{stamp}")
    index = 0
    while candidate.exists():
        index += 1
        candidate = path.with_name(f"{path.name}.bak.{stamp}.{index}")
    return candidate


def _brief(value: Any) -> str:
    if value is _ABSENT:
        return "(absent)"
    try:
        text = json.dumps(value, ensure_ascii=False)
    except TypeError:
        text = str(value)
    if len(text) > 300:
        return text[:297] + "..."
    return text


def _changed_lines(old: Any, new: Dict[str, Any]) -> List[str]:
    old_map = old if isinstance(old, dict) else {"value": old}
    preferred = ["command", "args", "cwd", "env"]
    keys: List[str] = []
    for key in preferred:
        if key in old_map or key in new:
            keys.append(key)
    for key in list(old_map) + list(new):
        if key not in keys:
            keys.append(key)
    lines: List[str] = []
    for key in keys:
        before = old_map[key] if key in old_map else _ABSENT
        after = new[key] if key in new else _ABSENT
        if before != after:
            lines.append(f"    {key}: {_brief(before)} -> {_brief(after)}")
    return lines


def _notice_mcp_replace(
    path: Path,
    old: Any,
    new: Dict[str, Any],
    *,
    dry_run: bool,
    backup: Optional[Path],
) -> None:
    action = "would replace" if dry_run else "replacing"
    lines = [f'Warning: {action} existing Cursor MCP server "overhaust" in {path}']
    if dry_run:
        lines.append(f"  would back up to {backup}")
    elif backup is not None:
        lines.append(f"  backup: {backup}")
    lines.append("  changed:")
    lines.extend(_changed_lines(old, new))
    print("\n".join(lines), file=sys.stderr)


def install_cursor_hooks(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    project_local: bool = True,
    dry_run: bool = False,
    project: Optional[Path] = None,
) -> str:
    """Write Cursor hooks.json without OverHaust model-injection commands.

    Cursor Agent context comes from MCP get_relevant_context + alwaysApply rules.
    Project hooks are written under ``project`` (the user's repository), not
    under the package install root.
    """
    package = root or repo_root()
    if target:
        path = target
    elif not project_local:
        raise ValueError(
            "refusing to write ~/.cursor/hooks.json. "
            "Pass --project with the repository to connect."
        )
    else:
        path = str(cursor_hooks_path(_cursor_destination(project)))
    _refuse_cursor_global_project_file(Path(path))

    incoming = _load_rendered_template("cursor/hooks.json", package, python)

    existing: Dict[str, Any] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            existing = json.load(fh)

    merged = dict(existing)
    existing_hooks = _strip_overhaust_hook_commands(existing.get("hooks") or {})
    incoming_hooks = incoming.get("hooks") or {}
    combined = dict(existing_hooks)
    for event, groups in incoming_hooks.items():
        if event not in combined:
            combined[event] = groups
    merged["hooks"] = combined
    merged["version"] = incoming.get("version", existing.get("version", 1))
    if incoming.get("description"):
        merged["description"] = incoming["description"]

    if dry_run:
        return path

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=2)
        fh.write("\n")
    return path


def ensure_cursor_mcp_editable(target: Optional[str] = None) -> None:
    """Refuse to continue when ``mcp.json`` cannot be updated safely.

    A missing file is fine. Invalid JSON, a non-object document, or a
    non-object ``mcpServers`` value raises before any host file is written.
    """
    path = Path(os.path.expanduser(target or "~/.cursor/mcp.json"))
    if not path.is_file():
        return
    data = _load_json_object(path)
    raw_servers = data.get("mcpServers", {})
    if raw_servers is None:
        return
    if not isinstance(raw_servers, dict):
        raise ValueError(f"{path} mcpServers is not an object; refusing to overwrite it")


def install_cursor_mcp(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    """Merge the OverHaust server into ~/.cursor/mcp.json.

    ``root`` is the package or checkout directory substituted into
    PYTHONPATH. It is not a project working directory. Cursor ignores
    ``cwd`` in this file, so the generated entry does not set one.

    Replacing an existing ``overhaust`` entry that differs writes a
    timestamped backup of the current file first and prints a notice of
    what changed. Other servers are preserved as JSON values. An identical
    entry is left untouched, including its bytes.
    """
    package = root or repo_root()
    path = Path(os.path.expanduser(target or "~/.cursor/mcp.json"))
    incoming = _load_rendered_template("cursor/mcp.json", package, python)
    new_entry = incoming["mcpServers"][_MCP_SERVER_NAME]

    data: Dict[str, Any] = {}
    if path.is_file():
        data = _load_json_object(path)
    raw_servers = data.get("mcpServers", {})
    if raw_servers is None:
        raw_servers = {}
    if not isinstance(raw_servers, dict):
        raise ValueError(f"{path} mcpServers is not an object; refusing to overwrite it")

    old_entry = raw_servers.get(_MCP_SERVER_NAME, _ABSENT)
    if old_entry is not _ABSENT and old_entry == new_entry:
        return str(path)

    if old_entry is not _ABSENT:
        backup = _timestamped_backup_path(path)
        if dry_run:
            _notice_mcp_replace(path, old_entry, new_entry, dry_run=True, backup=backup)
            return str(path)
        shutil.copy2(path, backup)
        _notice_mcp_replace(path, old_entry, new_entry, dry_run=False, backup=backup)
    elif dry_run:
        return str(path)

    servers = dict(raw_servers)
    servers[_MCP_SERVER_NAME] = new_entry
    merged = dict(data)
    merged["mcpServers"] = servers
    _write_json(path, merged)
    return str(path)


def _notice_rule_replace(path: Path, *, dry_run: bool, backup: Path) -> None:
    action = "would replace" if dry_run else "replacing"
    lines = [f"Warning: {action} existing Cursor rule {path}"]
    if dry_run:
        lines.append(f"  would back up to {backup}")
    else:
        lines.append(f"  backup: {backup}")
    print("\n".join(lines), file=sys.stderr)


def install_cursor_rules(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    dry_run: bool = False,
    project: Optional[Path] = None,
) -> str:
    """Write the alwaysApply rule into the user's project, not the install root.

    A differing existing rule is copied to a timestamped backup first, and a
    warning is printed. Identical bytes are left untouched.
    """
    package = root or repo_root()
    destination = _cursor_destination(project)
    if target:
        path = Path(target)
    else:
        path = cursor_rule_path(destination)
    _refuse_cursor_global_project_file(path)

    rendered = _render_cursor_rule(
        _load_template("cursor/rules/overhaust-context.mdc", package),
        destination,
    )
    if not rendered.endswith("\n"):
        rendered += "\n"
    new_bytes = rendered.encode("utf-8")
    if path.is_file():
        current = path.read_bytes()
        if current == new_bytes:
            return str(path)
        backup = _timestamped_backup_path(path)
        if dry_run:
            _notice_rule_replace(path, dry_run=True, backup=backup)
            return str(path)
        shutil.copy2(path, backup)
        _notice_rule_replace(path, dry_run=False, backup=backup)
    elif dry_run:
        return str(path)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rendered, encoding="utf-8")
    return str(path)


def uninstall_cursor_mcp(
    target: Optional[str] = None,
    *,
    dry_run: bool = False,
) -> Optional[str]:
    """Remove only the ``overhaust`` MCP server. Leave every other entry.

    Other servers are preserved as parsed JSON values (key order kept). The
    file is not rewritten when OverHaust is not present, so those bytes stay
    as they were. Invalid JSON is left untouched and reported.
    """
    path = Path(os.path.expanduser(target or "~/.cursor/mcp.json"))
    if not path.is_file():
        return None
    data = _load_json_object(path)
    raw_servers = data.get("mcpServers")
    if raw_servers is None:
        return None
    if not isinstance(raw_servers, dict):
        raise ValueError(f"{path} mcpServers is not an object; refusing to overwrite it")
    if _MCP_SERVER_NAME not in raw_servers:
        return None
    if dry_run:
        return str(path)
    servers = dict(raw_servers)
    del servers[_MCP_SERVER_NAME]
    updated = dict(data)
    updated["mcpServers"] = servers
    _write_json(path, updated)
    return str(path)


def _cursor_hooks_only_overhaust(data: Dict[str, Any]) -> bool:
    """True when the hooks file has no user commands or extra settings."""
    if set(data) - _CURSOR_HOOK_OWNED_KEYS:
        return False
    hooks = data.get("hooks") or {}
    if not isinstance(hooks, dict):
        return False
    if _strip_overhaust_hook_commands(hooks):
        return False
    description = data.get("description", "")
    if isinstance(description, str) and _CURSOR_HOOK_DESCRIPTION_MARK in description:
        return True
    return bool(hooks)


def uninstall_cursor_hooks(
    project: Path,
    *,
    dry_run: bool = False,
) -> Optional[str]:
    """Drop OverHaust hook entries. Delete the file when nothing user-owned remains.

    Invalid JSON is left byte-identical. A file that still has user commands
    is rewritten with only those commands.
    """
    path = cursor_hooks_path(_absolute_directory(project))
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(data, dict):
        return None
    hooks = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
    stripped = _strip_overhaust_hook_commands(hooks)
    if _cursor_hooks_only_overhaust(data):
        if not dry_run:
            path.unlink()
        return str(path)
    if stripped == hooks:
        return None
    if dry_run:
        return str(path)
    updated = dict(data)
    updated["hooks"] = stripped
    _write_json(path, updated)
    return str(path)


def _remove_dir_if_empty(directory: Path, *, dry_run: bool) -> Optional[str]:
    if not directory.is_dir():
        return None
    try:
        if any(directory.iterdir()):
            return None
    except OSError:
        return None
    if not dry_run:
        directory.rmdir()
    return str(directory)


def uninstall_cursor(
    *,
    project: Path,
    mcp_target: Optional[str] = None,
    dry_run: bool = False,
) -> List[str]:
    """Remove the Cursor MCP entry, project rule, and OverHaust project hooks.

    User hook commands stay in ``.cursor/hooks.json``. The hooks file is
    deleted only when it contains nothing but OverHaust entries. ``.cursor/rules``
    and ``.cursor`` are removed when that leaves them empty.
    """
    removed: List[str] = []
    root = _absolute_directory(project)
    mcp_path = uninstall_cursor_mcp(mcp_target, dry_run=dry_run)
    if mcp_path:
        removed.append(mcp_path)
    hooks_path = uninstall_cursor_hooks(root, dry_run=dry_run)
    if hooks_path:
        removed.append(hooks_path)
    rule = cursor_rule_path(root)
    if rule.is_file():
        removed.append(str(rule))
        if not dry_run:
            rule.unlink()
    rules_dir = _remove_dir_if_empty(root / ".cursor" / "rules", dry_run=dry_run)
    if rules_dir:
        removed.append(rules_dir)
    cursor_dir = _remove_dir_if_empty(root / ".cursor", dry_run=dry_run)
    if cursor_dir:
        removed.append(cursor_dir)
    return removed


def install_continue_mcp(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    """Write Continue workspace MCP YAML under .continue/mcpServers/."""
    base = root or repo_root()
    python = resolve_python(python)
    if target:
        path = Path(target)
    else:
        path = base / ".continue" / "mcpServers" / "overhaust.yaml"

    raw = _load_template("continue/mcpServers/overhaust.yaml", base)
    rendered = (
        raw.replace("{{HOOK_COMMAND}}", hook_command(base, python))
        .replace("{{REPO_ROOT}}", str(base))
        .replace("{{PYTHON}}", python)
    )
    if dry_run:
        return str(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rendered if rendered.endswith("\n") else rendered + "\n", encoding="utf-8")
    return str(path)


def install_continue_rules(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    dry_run: bool = False,
) -> str:
    """Copy Continue alwaysApply rule into .continue/rules/."""
    base = root or repo_root()
    if target:
        path = Path(target)
    else:
        path = base / ".continue" / "rules" / "overhaust-context.md"
    src = _template_file("continue/rules/overhaust-context.md", base)
    if dry_run:
        return str(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, path)
    return str(path)


def uninstall_continue(
    *,
    root: Optional[Path] = None,
    dry_run: bool = False,
) -> List[str]:
    """Remove OverHaust-owned Continue project files only."""
    base = root or repo_root()
    paths = [
        base / ".continue" / "mcpServers" / "overhaust.yaml",
        base / ".continue" / "rules" / "overhaust-context.md",
    ]
    removed: List[str] = []
    for path in paths:
        if not path.exists():
            continue
        removed.append(str(path))
        if not dry_run:
            path.unlink()
    return removed


def cline_hook_script_path(root: Optional[Path] = None) -> Path:
    return _script_file("overhaust_cline_user_prompt_hook.py", root)


def install_cline_hook(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    """Install project-local Cline UserPromptSubmit wrapper (contextModification)."""
    base = root or repo_root()
    python = resolve_python(python)
    if target:
        path = Path(target)
    else:
        path = base / ".clinerules" / "hooks" / "UserPromptSubmit"

    template = _load_template("cline/hooks/UserPromptSubmit", base)
    script = cline_hook_script_path(base)
    rendered = (
        template.replace("{{PYTHON}}", python)
        .replace("{{CLINE_HOOK_SCRIPT}}", str(script))
        .replace("{{REPO_ROOT}}", str(base))
    )
    if dry_run:
        return str(path)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rendered if rendered.endswith("\n") else rendered + "\n", encoding="utf-8")
    # Executable bit required by Cline hooks on macOS/Linux
    mode = path.stat().st_mode
    path.chmod(mode | 0o111)
    return str(path)


def uninstall_cline(
    *,
    root: Optional[Path] = None,
    dry_run: bool = False,
) -> List[str]:
    """Remove OverHaust-owned Cline UserPromptSubmit hook if present."""
    base = root or repo_root()
    path = base / ".clinerules" / "hooks" / "UserPromptSubmit"
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    if "overhaust_cline_user_prompt_hook" not in text:
        return []
    if dry_run:
        return [str(path)]
    path.unlink()
    return [str(path)]


def uninstall_codex(
    target: Optional[str] = None,
    *,
    dry_run: bool = False,
) -> Optional[str]:
    """Remove OverHaust UserPromptSubmit entries from Codex hooks.json."""
    path = os.path.expanduser(target or "~/.codex/hooks.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        existing = json.load(fh)
    hooks = existing.get("hooks") or {}
    stripped = _strip_overhaust_hook_commands(hooks if isinstance(hooks, dict) else {})
    if dry_run:
        return path
    existing["hooks"] = stripped
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, indent=2)
        fh.write("\n")
    return path


def uninstall_claude(
    target: Optional[str] = None,
    *,
    dry_run: bool = False,
) -> Optional[str]:
    """Remove OverHaust UserPromptSubmit entries; preserve unrelated hooks."""
    path = os.path.expanduser(target or "~/.claude/settings.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        existing = json.load(fh)
    hooks = existing.get("hooks") or {}
    stripped = _strip_overhaust_hook_commands(hooks if isinstance(hooks, dict) else {})
    if dry_run:
        return path
    existing["hooks"] = stripped
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, indent=2)
        fh.write("\n")
    return path


def _install_adapter(
    adapter: Any,
    *,
    root: Optional[Path],
    python: str,
    dry_run: bool,
    project: Optional[Path],
) -> List[str]:
    kwargs: Dict[str, Any] = {"root": root, "python": python, "dry_run": dry_run}
    try:
        params = inspect.signature(adapter.install).parameters
    except (TypeError, ValueError):
        params = {}
    if project is not None and "project" in params:
        kwargs["project"] = project
    return list(adapter.install(**kwargs) or [])


def install_agent(
    agent: str,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    dry_run: bool = False,
    project: Optional[Path] = None,
) -> List[str]:
    """Install integration for one host adapter; returns list of written paths.

    ``project`` is the user's repository for hosts that write project files
    (Cursor rules and hooks). Other adapters ignore it.
    """
    from packages.integrations.adapters.registry import get_adapter, list_adapters

    python = resolve_python(python)
    if agent == "all":
        written: List[str] = []
        for adapter in list_adapters():
            written.extend(
                _install_adapter(
                    adapter,
                    root=root,
                    python=python,
                    dry_run=dry_run,
                    project=project,
                )
            )
        return written

    adapter = get_adapter(agent)
    if adapter is None:
        raise ValueError(f"unsupported agent: {agent}")
    return _install_adapter(
        adapter,
        root=root,
        python=python,
        dry_run=dry_run,
        project=project,
    )
