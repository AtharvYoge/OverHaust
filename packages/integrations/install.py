"""
Install OverHaust agent hook integrations (Codex, Claude Code, Cursor).
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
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


def install_cursor_hooks(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    project_local: bool = True,
    dry_run: bool = False,
) -> str:
    """Write Cursor hooks.json without OverHaust model-injection commands.

    Cursor Agent context comes from MCP get_relevant_context + alwaysApply rules.
    """
    base = root or repo_root()
    if target:
        path = target
    elif project_local:
        path = str(base / ".cursor" / "hooks.json")
    else:
        path = os.path.expanduser("~/.cursor/hooks.json")

    incoming = _load_rendered_template("cursor/hooks.json", base, python)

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


def install_cursor_mcp(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    dry_run: bool = False,
) -> str:
    base = root or repo_root()
    path = os.path.expanduser(target or "~/.cursor/mcp.json")
    incoming = _load_rendered_template("cursor/mcp.json", base, python)

    existing: Dict[str, Any] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            existing = json.load(fh)

    merged = dict(existing)
    servers = dict(existing.get("mcpServers", {}))
    servers["overhaust"] = incoming["mcpServers"]["overhaust"]
    merged["mcpServers"] = servers

    if dry_run:
        return path

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=2)
        fh.write("\n")
    return path


def install_cursor_rules(
    target: Optional[str] = None,
    *,
    root: Optional[Path] = None,
    dry_run: bool = False,
) -> str:
    base = root or repo_root()
    if target:
        path = Path(target)
    else:
        path = base / ".cursor" / "rules" / "overhaust-context.mdc"

    src = _template_file("cursor/rules/overhaust-context.mdc", base)
    if dry_run:
        return str(path)

    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, path)
    return str(path)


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


def install_agent(
    agent: str,
    *,
    root: Optional[Path] = None,
    python: Optional[str] = None,
    dry_run: bool = False,
) -> List[str]:
    """Install integration for one host adapter; returns list of written paths."""
    from packages.integrations.adapters.registry import get_adapter, list_adapters

    python = resolve_python(python)
    if agent == "all":
        written: List[str] = []
        for adapter in list_adapters():
            written.extend(adapter.install(root=root, python=python, dry_run=dry_run))
        return written

    adapter = get_adapter(agent)
    if adapter is None:
        raise ValueError(f"unsupported agent: {agent}")
    return adapter.install(root=root, python=python, dry_run=dry_run)
