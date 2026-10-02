"""
Cursor condition toggle, isolation, and cli-config guard.

Baseline and OverHaust use the same cursor-agent argv. The only intended
difference is a project-level `.cursor/hooks.json` `sessionStart` hook on the
OverHaust workspace copy. Baseline has no hooks file. Neither workspace gets
OverHaust `.cursor/rules` or MCP config. The harness checks that on disk.

`--model` rewrites `~/.cursor/cli-config.json` model keys. The guard snapshots
those keys and the other files the CLI rewrites, and restores them after the
run, including when a session fails.

`mcp-toggle` is workspace-scoped. CLI 2026.09.26 writes
`~/.cursor/projects/<slug>/mcp-disabled.json`, and the slug comes from
`process.cwd()`. Disabling from the user home does not hide OverHaust in a
later session workspace, and it leaves that file behind. Each session runs
`mcp disable` and `mcp list` with cwd set to its own temp workspace. Those
two commands start MCP servers, so each workspace calls each of them once.
Cleanup deletes only project slug directories that appeared during that
call, and it refuses to modify a slug that already existed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from benchmarks.layer4.cursor_afi import (
    AFI_BASELINE_HOOK_DESCRIPTION,
    AFI_BASELINE_SCRIPT,
    AFI_OVERHAUST_HOOK_DESCRIPTION,
    AFI_OVERHAUST_SCRIPT,
    INTEGRATION_AFI_BASELINE,
    require_variant,
)
from benchmarks.layer4.cursor_parse import OVERHAUST_MCP_TOOL_NAMES, TELEMETRY_CATALOG
from benchmarks.repro import capture_repository_snapshot, restore_repository_snapshot


INTEGRATION_NONE = "none"
INTEGRATION_HOOK = "cursor_session_start_hook"
ISOLATION_HOME = "isolated-home"
ISOLATION_MCP = "mcp-toggle"
ISOLATIONS = (ISOLATION_HOME, ISOLATION_MCP)
CURSOR_DEFAULT_MODEL = "gpt-5.5-medium"
TARGET_CURSOR_AGENT_VERSION = "2026.09.26-dd393fe"
PROMPT_CACHE_POLICY = (
    "Provider-side prompt caching was not independently controlled; "
    "cached-input usage was recorded and retained as part of the measured "
    "session usage."
)
HOOK_SCRIPT_NAME = "overhaust_cursor_session_start_hook.py"
# Inherited from an outer Cursor agent. They must not reach a measured child.
CURSOR_AGENT_ENV_STRIP = (
    "CURSOR_AGENT",
    "CURSOR_CONVERSATION_ID",
    "CURSOR_REQUEST_ID",
)

CLI_CONFIG_MODEL_KEYS = (
    "model",
    "selectedModel",
    "modelParameters",
    "hasChangedDefaultModel",
    "modelSelectionHistory",
)
REWRITTEN_CURSOR_FILES = (
    "cli-config.json",
    "agent-cli-state.json",
    "statsig-cache.json",
    "mcp.json",
)
MCP_DISABLED_FILE = "mcp-disabled.json"
MCP_COMMANDS_NOTE = (
    "cursor-agent `mcp list` and `mcp disable` start configured MCP servers. "
    "Each workspace calls disable once and list once. Cleanup is a filesystem "
    "check and does not call either command again."
)

CURSOR_PERMISSIONS = {
    "print": True,
    "output_format": "stream-json",
    "trust": True,
    "force": False,
    "sandbox": None,
    "approve_mcps": False,
    "stdin": "/dev/null",
}

# cursor-agent 2026.09.26 reads <root>/.cursor/settings.json and loads only
# plugins entries with enabled:true (bundle functions Uc/Wc). An empty object
# enables none. --plugin-dir is the only plugin-loading CLI flag and is not
# passed. --approve-mcps is not passed. Account cursor-public sync is not
# controlled by this file; see PLUGIN_ACCOUNT_SYNC_LIMIT.
PLUGIN_SETTINGS_RELATIVE = ".cursor/settings.json"
PLUGIN_SETTINGS_DOCUMENT = {"plugins": {}}
PLUGIN_DISABLE_MECHANISM = (
    "temp HOME .cursor/settings.json plugins:{}; "
    "--plugin-dir and --approve-mcps omitted"
)
PLUGIN_ACCOUNT_SYNC_LIMIT = (
    "cursor-agent 2026.09.26 authenticated profiles "
    "(src/local-agent-profile.ts remote and local-authenticated) set "
    "enableMarketplacePlugins and enableFirstPartyPlugins true. "
    "Those flags are false only on local-authless, which also disables "
    "Cursor auth. No CLI flag, env var, or cli-config.json field disables "
    "account plugin sync for an authenticated session. "
    "cursor-agent plugin has only marketplace add/list/remove/update. "
    "The temp-home scan is the fail-closed check."
)
PLUGIN_INVALID_PREFIX = "unexpected MCP/plugin present: "
# The preflight probe writes this sentinel into the temp HOME mcp.json.
# OverHaust is not a harness server. An OverHaust MCP entry in the temp HOME
# is an unexpected server and must be reported.
_HARNESS_MCP_NAMES = frozenset({"layer4-home-sentinel"})
PLUGIN_CONNECTION_DETECTION = (
    "Detectable connection evidence is the server name in mcp-auth.json "
    "and the package name of an .npm/_npx fetch. "
    "cursor-agent mcp list does not show plugin MCP servers. "
    "The harness does not read the process table or sockets, so a plugin MCP "
    "process that exits without writing mcp-auth.json or an npx package is not visible."
)
# Exact npx package name only. Not a prefix, suffix, substring, or glob.
# Does not apply to plugin cache, settings plugins, mcp.json, or mcp-auth.json.
NPX_PACKAGE_ALLOWLIST = frozenset({"typescript-language-server"})
NPX_ALLOWLIST_REASON = (
    "Allowlist is the exact .npm/_npx package name typescript-language-server. "
    "cursor-agent fetches that language server for the TypeScript fixture. "
    "The fetch is identical in both conditions and is not an MCP server or plugin. "
    "The same name in plugin cache, settings plugins, mcp.json, or mcp-auth.json "
    "is still a finding. Every other package stays fail-closed."
)
_SECRET_KEY = re.compile(
    r"^(?:client_secret|client_id|access_token|refresh_token|id_token|api_key|"
    r"apikey|password|secret|token|authorization|credential|private_key|auth_token)$",
    re.IGNORECASE,
)
_PLUGIN_NAME = re.compile(r"^@?[A-Za-z0-9][A-Za-z0-9._@/+-]{0,119}$")
_NAME_FIELDS = frozenset({
    "name",
    "serverName",
    "server_name",
    "clientName",
    "client_name",
    "identifier",
    "pluginId",
    "plugin_id",
})
_CONTAINER_KEYS = frozenset({
    "mcpServers",
    "servers",
    "clients",
    "registrations",
    "entries",
    "metadata",
    "plugins",
    "marketplaces",
})
_PLUGIN_SCAN_ROOTS = (
    ".cursor/settings.json",
    ".cursor/plugins/cache",
    ".cursor/plugins/local",
    ".cursor/plugins/local-marketplaces.json",
    ".cursor/plugins/marketplaces",
    ".cursor/mcp.json",
    ".cursor/projects",
    ".claude/settings.json",
    ".claude/plugins",
    ".npm/_npx",
)


@dataclass
class HookLayout:
    ok: bool
    hooks_present: bool
    events: List[str]
    command: Optional[str]
    problems: List[str] = field(default_factory=list)
    extra_paths: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "hooks_present": self.hooks_present,
            "events": list(self.events),
            "command": self.command,
            "problems": list(self.problems),
            "extra_paths": list(self.extra_paths),
        }


@dataclass
class PreparedWorkspace:
    root: Path
    restore_verified: bool
    fixture_hash: str
    pre_agent_hash: Optional[str]
    layout: HookLayout
    hook_command: Optional[str]
    integration_path: str
    detail: Optional[str] = None


def cursor_hook_command(repo_root: Path, python: str) -> str:
    script = repo_root / "scripts" / "integrations" / HOOK_SCRIPT_NAME
    return f'{python} "{script}"'


def build_cursor_command(*, binary: str, prompt: str, model: str) -> List[str]:
    """Argv checked against cursor-agent 2026.09.26. The prompt is one argument."""
    if not model:
        raise ValueError("cursor-agent requires an explicit --model")
    if prompt == "-" or prompt.startswith("-"):
        raise ValueError("Refusing a prompt cursor-agent would treat as a flag.")
    command = [
        binary,
        "-p",
        "--output-format", "stream-json",
        "--trust",
        "--model", model,
        prompt,
    ]
    # Plugin isolation is a temp-HOME settings file, not an argv flag.
    # --plugin-dir would load extra plugins. --approve-mcps would approve MCP servers.
    if "--plugin-dir" in command or "--approve-mcps" in command:
        raise ValueError("cursor command must not load plugins or approve MCP servers")
    return command


def plugin_invalid_reason(names: Sequence[str]) -> str:
    return PLUGIN_INVALID_PREFIX + ", ".join(names)


def seed_isolated_plugin_disable(home: Path) -> None:
    """Write the empty local-plugin list into a temp HOME. Never touch another home."""
    root = home.resolve()
    cursor_dir = root / ".cursor"
    cursor_dir.mkdir(parents=True, exist_ok=True)
    path = cursor_dir / "settings.json"
    if root not in path.resolve().parents:
        raise ValueError("refusing to write plugin settings outside the temp HOME")
    existing: Dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = {}
        if isinstance(loaded, dict):
            existing = loaded
    existing["plugins"] = {}
    path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")


def scan_isolated_home_plugins(home: Path) -> Dict[str, Any]:
    """
    Names only. File bodies, tokens, and secret values are not copied out.

    A clean result still lists the paths that were checked.
    """
    root = home.resolve()
    names: List[str] = []
    npx_names: List[str] = []
    files: List[str] = []
    for relative in _PLUGIN_SCAN_ROOTS:
        path = root / relative
        files.append(relative)
        if not path.exists() or path.is_symlink():
            continue
        if path.is_dir():
            found = _names_under_dir(root, path, relative, files)
            if relative == ".npm/_npx":
                npx_names.extend(found)
            else:
                names.extend(found)
        elif path.is_file():
            names.extend(_names_in_file(path, relative))
    allowed = sorted({name for name in npx_names if name in NPX_PACKAGE_ALLOWLIST})
    names.extend(name for name in npx_names if name not in NPX_PACKAGE_ALLOWLIST)
    unique = sorted({name for name in names if name and name.lower() not in _HARNESS_MCP_NAMES})
    return {
        "names": unique,
        "allowed_packages_seen": allowed,
        "npx_allowlist": sorted(NPX_PACKAGE_ALLOWLIST),
        "npx_allowlist_reason": NPX_ALLOWLIST_REASON,
        "files_checked": files,
        "clean": not unique,
        "mechanism": PLUGIN_DISABLE_MECHANISM,
        "account_sync": PLUGIN_ACCOUNT_SYNC_LIMIT,
        "connection_detection": PLUGIN_CONNECTION_DETECTION,
    }


def _rel(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root).as_posix()


def _inside(root: Path, path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    return resolved == root or root in resolved.parents


def _names_under_dir(root: Path, path: Path, relative: str, files: List[str]) -> List[str]:
    found: List[str] = []
    if relative == ".cursor/plugins/cache":
        found.extend(_plugin_cache_names(path))
    elif relative in {".cursor/plugins/local", ".claude/plugins"}:
        prefix = "local" if relative.endswith("/local") else "claude"
        found.extend(_child_dir_names(path, prefix))
    elif relative == ".cursor/plugins/marketplaces":
        found.extend(_child_dir_names(path, "marketplace"))
    elif relative == ".cursor/projects":
        found.extend(_project_plugin_names(root, path, files))
    elif relative == ".npm/_npx":
        found.extend(_npx_package_names(root, path, files))
    return found


def _child_dir_names(path: Path, prefix: str) -> List[str]:
    names: List[str] = []
    try:
        children = list(path.iterdir())
    except OSError:
        return names
    for child in children:
        if child.is_symlink() or not child.is_dir() or child.name.startswith("."):
            continue
        safe = _safe_plugin_name(child.name)
        if safe:
            names.append(f"{prefix}/{safe}")
    return names


def _plugin_cache_names(cache: Path) -> List[str]:
    names: List[str] = []
    try:
        marketplaces = list(cache.iterdir())
    except OSError:
        return names
    for marketplace in marketplaces:
        if marketplace.is_symlink() or not marketplace.is_dir() or marketplace.name.startswith("."):
            continue
        market = _safe_plugin_name(marketplace.name)
        if not market:
            continue
        try:
            plugins = list(marketplace.iterdir())
        except OSError:
            names.append(market)
            continue
        plugin_dirs = [
            child for child in plugins
            if not child.is_symlink() and child.is_dir() and not child.name.startswith(".")
        ]
        if not plugin_dirs:
            if any(not child.name.startswith(".") for child in plugins):
                names.append(market)
            continue
        for plugin in plugin_dirs:
            plugin_name = _safe_plugin_name(plugin.name)
            if plugin_name:
                names.append(f"{market}/{plugin_name}")
    return names


def _project_plugin_names(root: Path, projects: Path, files: List[str]) -> List[str]:
    names: List[str] = []
    for path in _walk_files(root, projects, {"mcp-auth.json", "mcp.json"}):
        relative = _rel(root, path)
        files.append(relative)
        names.extend(_names_in_file(path, relative))
    return names


def _npx_package_names(root: Path, npx: Path, files: List[str]) -> List[str]:
    names: List[str] = []
    for path in _walk_files(root, npx, {"package.json"}):
        files.append(_rel(root, path))
        names.extend(_package_json_name(path))
    for modules in _walk_dirs(root, npx, "node_modules"):
        names.extend(_node_module_names(modules))
    return names


def _walk_files(root: Path, start: Path, names: set) -> List[Path]:
    found: List[Path] = []
    if not _inside(root, start):
        return found
    for dirpath, dirnames, filenames in os.walk(start, followlinks=False):
        current = Path(dirpath)
        if not _inside(root, current):
            dirnames[:] = []
            continue
        dirnames[:] = [name for name in dirnames if not name.startswith(".") and not (current / name).is_symlink()]
        for filename in filenames:
            if filename in names:
                path = current / filename
                if not path.is_symlink() and _inside(root, path):
                    found.append(path)
    return found


def _walk_dirs(root: Path, start: Path, dirname: str) -> List[Path]:
    found: List[Path] = []
    if not _inside(root, start):
        return found
    for dirpath, dirnames, _filenames in os.walk(start, followlinks=False):
        current = Path(dirpath)
        if not _inside(root, current):
            dirnames[:] = []
            continue
        dirnames[:] = [name for name in dirnames if not (current / name).is_symlink()]
        if current.name == dirname:
            found.append(current)
            dirnames[:] = []
    return found


def _names_in_file(path: Path, relative: str) -> List[str]:
    if path.name == "mcp-auth.json":
        return _json_identifier_names(path, relative, top_level_keys=True)
    if path.name == "mcp.json":
        return _mcp_json_names(path, relative)
    if path.name == "settings.json":
        return _settings_plugin_names(path)
    if path.name == "local-marketplaces.json":
        return _marketplace_file_names(path)
    return []


def _read_json(path: Path) -> Any:
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size > 2_000_000:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _json_identifier_names(path: Path, relative: str, *, top_level_keys: bool) -> List[str]:
    data = _read_json(path)
    if data is None:
        return [f"unparsed:{relative}"]
    names: List[str] = []
    _collect_identifiers(data, names, top=top_level_keys)
    return names


def _collect_identifiers(value: Any, names: List[str], *, top: bool) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or _is_secret_key(key):
                continue
            if top and key not in _CONTAINER_KEYS:
                safe = _safe_plugin_name(key)
                if safe:
                    names.append(safe)
            if key in _NAME_FIELDS and isinstance(item, str):
                safe = _safe_plugin_name(item)
                if safe:
                    names.append(safe)
            _collect_identifiers(item, names, top=False)
        return
    if isinstance(value, list):
        for item in value:
            _collect_identifiers(item, names, top=False)


def _mcp_json_names(path: Path, relative: str) -> List[str]:
    data = _read_json(path)
    if not isinstance(data, dict):
        return [f"unparsed:{relative}"]
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        return []
    names: List[str] = []
    for key in servers:
        if not isinstance(key, str):
            continue
        safe = _safe_plugin_name(key)
        if safe and safe.lower() not in _HARNESS_MCP_NAMES:
            names.append(safe)
    return names


def _settings_plugin_names(path: Path) -> List[str]:
    data = _read_json(path)
    if not isinstance(data, dict):
        return []
    names: List[str] = []
    plugins = data.get("plugins")
    if isinstance(plugins, dict):
        for key, entry in plugins.items():
            enabled = entry is True or (isinstance(entry, dict) and entry.get("enabled") is True)
            if not enabled or not isinstance(key, str):
                continue
            safe = _safe_plugin_name(key)
            if safe:
                names.append(safe)
    enabled_plugins = data.get("enabledPlugins")
    if isinstance(enabled_plugins, dict):
        for key, entry in enabled_plugins.items():
            if entry is True and isinstance(key, str):
                safe = _safe_plugin_name(key)
                if safe:
                    names.append(safe)
    return names


def _marketplace_file_names(path: Path) -> List[str]:
    data = _read_json(path)
    if not isinstance(data, dict):
        return []
    names: List[str] = []
    marketplaces = data.get("marketplaces")
    if not isinstance(marketplaces, list):
        return names
    for marketplace in marketplaces:
        if not isinstance(marketplace, dict):
            continue
        market = marketplace.get("name") if isinstance(marketplace.get("name"), str) else ""
        plugins = marketplace.get("plugins")
        if not isinstance(plugins, list):
            continue
        for plugin in plugins:
            if not isinstance(plugin, dict) or plugin.get("enabled") is not True:
                continue
            plugin_name = plugin.get("name")
            if not isinstance(plugin_name, str):
                continue
            safe = _safe_plugin_name(plugin_name)
            if not safe:
                continue
            market_safe = _safe_plugin_name(market) if market else None
            names.append(f"{market_safe}/{safe}" if market_safe else safe)
    return names


def _package_json_name(path: Path) -> List[str]:
    data = _read_json(path)
    if not isinstance(data, dict):
        return []
    name = data.get("name")
    if not isinstance(name, str):
        return []
    safe = _safe_plugin_name(name)
    return [safe] if safe else []


def _node_module_names(modules: Path) -> List[str]:
    names: List[str] = []
    try:
        children = list(modules.iterdir())
    except OSError:
        return names
    for child in children:
        if child.is_symlink() or not child.is_dir():
            continue
        if child.name.startswith("@") and not child.name.startswith("."):
            try:
                scoped = list(child.iterdir())
            except OSError:
                continue
            for package in scoped:
                if package.is_symlink() or not package.is_dir():
                    continue
                safe = _safe_plugin_name(f"{child.name}/{package.name}")
                if safe:
                    names.append(safe)
            continue
        if child.name.startswith("."):
            continue
        safe = _safe_plugin_name(child.name)
        if safe:
            names.append(safe)
    return names


def _is_secret_key(key: str) -> bool:
    return bool(_SECRET_KEY.match(key.replace("-", "_")))


def _safe_plugin_name(value: str) -> Optional[str]:
    text = value.strip()
    if not text or not _PLUGIN_NAME.match(text):
        return None
    if text.lower() in _HARNESS_MCP_NAMES:
        return None
    return text


def write_prompt_file(
    path: Path,
    *,
    harness_session_id: str,
    workspace_root: Path,
    prompt: str,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "harness_session_id": harness_session_id,
        "workspace_root": str(workspace_root),
        "prompt": prompt,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def cursor_agent_env(
    base: Dict[str, str],
    *,
    home: Optional[Path] = None,
) -> Dict[str, str]:
    """
    Environment for a cursor-agent child.

    Drops `CURSOR_AGENT`, `CURSOR_CONVERSATION_ID`, and `CURSOR_REQUEST_ID`.
    Those are inherited from an outer agent and are not part of the session.
    `CURSOR_API_KEY` is kept when the caller set it. `home` replaces HOME.
    """
    env = dict(base)
    for key in CURSOR_AGENT_ENV_STRIP:
        env.pop(key, None)
    if home is not None:
        env["HOME"] = str(home)
    return env


def build_cursor_env(
    base: Dict[str, str],
    *,
    db_path: str,
    project_id: str,
    hook_debug_path: Path,
    prompt_file: Optional[Path],
    harness_session_id: str,
    home: Optional[Path],
    afi_context_file: Optional[Path] = None,
    additional_context_file: Optional[Path] = None,
) -> Dict[str, str]:
    """
    Child environment. The task prompt is not copied into an env var.

    `OVERHAUST_CURSOR_PROMPT_FILE` is set only for the OverHaust condition.
    `isolated-home` sets HOME to an empty per-session directory. Credentials
    are not copied into that directory. `CURSOR_API_KEY` is left in the
    environment when the caller already set it. `afi_context_file` is set
    only when the caller passes it. Omitted, that variable is not added.
    ``additional_context_file`` sets ``OVERHAUST_ADDITIONAL_CONTEXT_FILE``
    only when the caller passes it. Omitted, that variable is removed.
    """
    env = cursor_agent_env(base, home=home)
    env["OVERHAUST_DB_PATH"] = db_path
    env["OVERHAUST_PROJECT_ID"] = project_id
    env["OVERHAUST_INTEGRATION_DEBUG"] = "1"
    env["OVERHAUST_INTEGRATION_DEBUG_FILE"] = str(hook_debug_path)
    env.pop("OVERHAUST_CURSOR_PROMPT_FILE", None)
    env.pop("OVERHAUST_CURSOR_SESSION_ID", None)
    if prompt_file is not None:
        env["OVERHAUST_CURSOR_PROMPT_FILE"] = str(prompt_file)
        env["OVERHAUST_CURSOR_SESSION_ID"] = harness_session_id
    if afi_context_file is not None:
        env["OVERHAUST_AFI_CONTEXT_FILE"] = str(afi_context_file)
    env.pop("OVERHAUST_ADDITIONAL_CONTEXT_FILE", None)
    if additional_context_file is not None:
        env["OVERHAUST_ADDITIONAL_CONTEXT_FILE"] = str(additional_context_file)
    return env


def _cursor_tree(root: Path) -> List[str]:
    cursor = root / ".cursor"
    if not cursor.exists():
        return []
    return sorted(
        path.relative_to(root).as_posix()
        for path in cursor.rglob("*")
        if path.is_file()
    )


def _hook_commands(data: Dict[str, Any]) -> List[str]:
    commands: List[str] = []
    groups = (data.get("hooks") or {}).get("sessionStart") or []
    if not isinstance(groups, list):
        return commands
    for group in groups:
        if isinstance(group, dict) and group.get("command"):
            commands.append(str(group["command"]))
        elif isinstance(group, dict):
            nested = group.get("hooks")
            if isinstance(nested, list):
                for entry in nested:
                    if isinstance(entry, dict) and entry.get("command"):
                        commands.append(str(entry["command"]))
    return commands


def _write_hooks_file(dest: Path, *, description: str, hook_command: str) -> None:
    cursor_dir = dest / ".cursor"
    cursor_dir.mkdir(parents=True, exist_ok=True)
    hooks = {
        "version": 1,
        "description": description,
        "hooks": {
            "sessionStart": [
                {"command": hook_command},
            ],
        },
    }
    (cursor_dir / "hooks.json").write_text(
        json.dumps(hooks, indent=2) + "\n",
        encoding="utf-8",
    )


def _verify_afi_hook_layout(
    root: Path,
    *,
    condition: str,
    hook_command: str,
    variant: str,
) -> HookLayout:
    """Both afi-v1 conditions have one sessionStart hook and no other Cursor config."""
    require_variant(variant)
    problems: List[str] = []
    files = _cursor_tree(root)
    hooks_path = root / ".cursor" / "hooks.json"
    rules = root / ".cursor" / "rules"
    mcp = root / ".cursor" / "mcp.json"
    if rules.exists():
        problems.append("workspace contains .cursor/rules")
    if mcp.exists():
        problems.append("workspace contains .cursor/mcp.json")
    if condition == "baseline":
        label = "baseline"
        script_name = AFI_BASELINE_SCRIPT
        forbidden = (HOOK_SCRIPT_NAME, AFI_OVERHAUST_SCRIPT)
    elif condition == "overhaust":
        label = "overhaust"
        script_name = AFI_OVERHAUST_SCRIPT
        forbidden = ()
    else:
        return HookLayout(False, False, [], None, [f"unknown condition {condition}"])
    events: List[str] = []
    command: Optional[str] = None
    if not hooks_path.is_file():
        problems.append(f"{label} workspace is missing .cursor/hooks.json")
    else:
        try:
            data = json.loads(hooks_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = None
            problems.append(f"{label} hooks.json is not JSON")
        if isinstance(data, dict):
            hook_map = data.get("hooks") or {}
            if isinstance(hook_map, dict):
                events = sorted(str(name) for name in hook_map.keys())
            if events != ["sessionStart"]:
                problems.append(
                    f"{label} hooks.json events must be only sessionStart, got {events}"
                )
            commands = _hook_commands(data)
            command = commands[0] if commands else None
            if command != hook_command:
                problems.append("sessionStart command does not match the harness hook")
            if command and "overhaust_user_prompt_hook.py" in command:
                problems.append("sessionStart points at the Codex UserPromptSubmit hook")
            if command and script_name not in command:
                problems.append(f"sessionStart command is not the {label} afi-v1 hook")
            for name in forbidden:
                if command and name in command:
                    problems.append(f"baseline sessionStart points at {name}")
    unexpected = [path for path in files if path != ".cursor/hooks.json"]
    if unexpected:
        problems.append(f"{label} workspace has extra .cursor files: " + ", ".join(unexpected))
    return HookLayout(
        ok=not problems,
        hooks_present=hooks_path.is_file(),
        events=events,
        command=command,
        problems=problems,
        extra_paths=files,
    )


def verify_hook_layout(
    root: Path,
    *,
    condition: str,
    hook_command: str,
    variant: Optional[str] = None,
) -> HookLayout:
    """Read the workspace. Do not assume the condition was applied."""
    if variant is not None:
        return _verify_afi_hook_layout(
            root,
            condition=condition,
            hook_command=hook_command,
            variant=variant,
        )
    problems: List[str] = []
    files = _cursor_tree(root)
    hooks_path = root / ".cursor" / "hooks.json"
    rules = root / ".cursor" / "rules"
    mcp = root / ".cursor" / "mcp.json"
    if rules.exists():
        problems.append("workspace contains .cursor/rules")
    if mcp.exists():
        problems.append("workspace contains .cursor/mcp.json")
    events: List[str] = []
    command: Optional[str] = None
    if condition == "baseline":
        if hooks_path.exists():
            problems.append("baseline workspace contains .cursor/hooks.json")
        if files:
            problems.append("baseline workspace contains .cursor files: " + ", ".join(files))
    elif condition == "overhaust":
        if not hooks_path.is_file():
            problems.append("overhaust workspace is missing .cursor/hooks.json")
        else:
            try:
                data = json.loads(hooks_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                data = None
                problems.append("overhaust hooks.json is not JSON")
            if isinstance(data, dict):
                hook_map = data.get("hooks") or {}
                if isinstance(hook_map, dict):
                    events = sorted(str(name) for name in hook_map.keys())
                if events != ["sessionStart"]:
                    problems.append(
                        "overhaust hooks.json events must be only sessionStart, "
                        f"got {events}"
                    )
                commands = _hook_commands(data)
                command = commands[0] if commands else None
                if command != hook_command:
                    problems.append("sessionStart command does not match the harness hook")
                if command and "overhaust_user_prompt_hook.py" in command:
                    problems.append("sessionStart points at the Codex UserPromptSubmit hook")
                if command and HOOK_SCRIPT_NAME not in command:
                    problems.append("sessionStart command is not the Cursor sessionStart hook")
        unexpected = [path for path in files if path != ".cursor/hooks.json"]
        if unexpected:
            problems.append("overhaust workspace has extra .cursor files: " + ", ".join(unexpected))
    else:
        problems.append(f"unknown condition {condition}")
    return HookLayout(
        ok=not problems,
        hooks_present=hooks_path.is_file(),
        events=events,
        command=command,
        problems=problems,
        extra_paths=files,
    )


def prepare_session_workspace(
    canonical: Path,
    canonical_snapshot: Dict[str, Any],
    dest: Path,
    *,
    condition: str,
    hook_command: str,
    variant: Optional[str] = None,
) -> PreparedWorkspace:
    """
    Restore the shared fixture, copy it, then install hooks only for OverHaust.

    A fixture that already contains `.cursor` is rejected. The copy is verified
    before the agent starts.
    """
    fixture_hash = str(canonical_snapshot.get("tree_hash") or "")
    restore = restore_repository_snapshot(str(canonical), canonical_snapshot)
    current = capture_repository_snapshot(str(canonical))
    current_hash = str(current.get("tree_hash") or "")
    if not restore.get("verified") or current_hash != fixture_hash:
        layout = HookLayout(False, False, [], None, ["snapshot restore was not verified"])
        return PreparedWorkspace(
            root=dest,
            restore_verified=False,
            fixture_hash=fixture_hash,
            pre_agent_hash=None,
            layout=layout,
            hook_command=None,
            integration_path=INTEGRATION_NONE if condition == "baseline" else INTEGRATION_HOOK,
            detail=restore.get("detail") or "snapshot restore was not verified",
        )
    if _cursor_tree(canonical):
        layout = HookLayout(
            False,
            False,
            [],
            None,
            ["fixture contains .cursor config and cannot be used as a Cursor workspace"],
        )
        return PreparedWorkspace(
            root=dest,
            restore_verified=True,
            fixture_hash=fixture_hash,
            pre_agent_hash=None,
            layout=layout,
            hook_command=None,
            integration_path=INTEGRATION_NONE if condition == "baseline" else INTEGRATION_HOOK,
            detail="fixture contains .cursor config",
        )
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(canonical, dest)
    require_variant(variant)
    if condition == "overhaust":
        if variant is None:
            description = (
                "Layer 4 OverHaust condition. sessionStart calls "
                "invoke_context_request. No MCP server is configured here."
            )
        else:
            description = AFI_OVERHAUST_HOOK_DESCRIPTION
        _write_hooks_file(dest, description=description, hook_command=hook_command)
        integration = INTEGRATION_HOOK
        installed = hook_command
    elif condition == "baseline":
        if variant is None:
            integration = INTEGRATION_NONE
            installed = None
        else:
            _write_hooks_file(
                dest,
                description=AFI_BASELINE_HOOK_DESCRIPTION,
                hook_command=hook_command,
            )
            integration = INTEGRATION_AFI_BASELINE
            installed = hook_command
    else:
        raise ValueError(f"invalid condition: {condition}")
    layout = verify_hook_layout(
        dest,
        condition=condition,
        hook_command=hook_command,
        variant=variant,
    )
    pre_agent = capture_repository_snapshot(str(dest))
    return PreparedWorkspace(
        root=dest,
        restore_verified=True,
        fixture_hash=fixture_hash,
        pre_agent_hash=str(pre_agent.get("tree_hash") or "") or None,
        layout=layout,
        hook_command=installed,
        integration_path=integration,
        detail=None if layout.ok else "; ".join(layout.problems),
    )


def _file_sha256(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


class CursorStateGuard:
    """Snapshot and restore the Cursor CLI files a headless run rewrites."""

    def __init__(self, state_home: Path) -> None:
        self.state_home = state_home
        self.cursor_dir = state_home / ".cursor"
        self._blobs: Dict[str, Optional[bytes]] = {}
        self._model_keys: Dict[str, Any] = {}
        self._missing_keys: List[str] = []

    def snapshot(self) -> Dict[str, Any]:
        self.cursor_dir.mkdir(parents=True, exist_ok=True)
        for name in REWRITTEN_CURSOR_FILES:
            path = self.cursor_dir / name
            self._blobs[name] = path.read_bytes() if path.is_file() else None
        self._model_keys, self._missing_keys = _read_model_keys(self.cursor_dir / "cli-config.json")
        return {
            "model_keys": self._model_keys,
            "absent_model_keys": list(self._missing_keys),
            "files": {name: _file_sha256(self.cursor_dir / name) for name in REWRITTEN_CURSOR_FILES},
            "mcp_json_sha256": _file_sha256(self.cursor_dir / "mcp.json"),
        }

    def restore(self) -> Dict[str, Any]:
        """Put the snapshotted files back, then check the model keys."""
        self.cursor_dir.mkdir(parents=True, exist_ok=True)
        for name, blob in self._blobs.items():
            path = self.cursor_dir / name
            if blob is None:
                if path.exists():
                    path.unlink()
            else:
                path.write_bytes(blob)
        after_keys, after_missing = _read_model_keys(self.cursor_dir / "cli-config.json")
        keys_ok = after_keys == self._model_keys and set(after_missing) == set(self._missing_keys)
        files_ok = all(
            _file_sha256(self.cursor_dir / name) == (
                hashlib.sha256(blob).hexdigest() if blob is not None else None
            )
            for name, blob in self._blobs.items()
        )
        mcp_blob = self._blobs.get("mcp.json")
        mcp_path = self.cursor_dir / "mcp.json"
        if mcp_blob is None:
            mcp_identical = not mcp_path.exists()
        else:
            mcp_identical = mcp_path.is_file() and mcp_path.read_bytes() == mcp_blob
        return {
            "model_keys_restored": keys_ok,
            "files_restored": files_ok,
            "mcp_json_byte_identical": mcp_identical,
            "model_keys": after_keys,
            "absent_model_keys": after_missing,
        }


def _read_model_keys(path: Path) -> tuple[Dict[str, Any], List[str]]:
    if not path.is_file():
        return {}, list(CLI_CONFIG_MODEL_KEYS)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}, list(CLI_CONFIG_MODEL_KEYS)
    if not isinstance(data, dict):
        return {}, list(CLI_CONFIG_MODEL_KEYS)
    present = {key: data[key] for key in CLI_CONFIG_MODEL_KEYS if key in data}
    missing = [key for key in CLI_CONFIG_MODEL_KEYS if key not in data]
    return present, missing


def _reject_home_cwd(workspace: Path, state_home: Path) -> None:
    """mcp disable is scoped to process.cwd(). Never use the user home."""
    cwd = workspace.resolve()
    forbidden = {state_home.resolve(), Path.home().resolve()}
    if cwd in forbidden:
        raise ValueError(
            "Refusing to run cursor-agent mcp commands with cwd set to the "
            "user home or the Cursor state home."
        )


def _disabled_files(projects_root: Path) -> Dict[str, Optional[bytes]]:
    """Map each direct project slug to its mcp-disabled.json bytes."""
    found: Dict[str, Optional[bytes]] = {}
    if not projects_root.exists() or projects_root.is_symlink() or not projects_root.is_dir():
        return found
    for child in projects_root.iterdir():
        if child.is_symlink() or not child.is_dir():
            continue
        path = child / MCP_DISABLED_FILE
        if path.is_symlink():
            found[child.name] = b"\0symlink"
        elif path.is_file():
            found[child.name] = path.read_bytes()
        else:
            found[child.name] = None
    return found


class ProjectSlugGuard:
    """
    Snapshot `~/.cursor/projects` and delete only slugs created afterward.

    A directory that already existed is never modified, including when the
    CLI writes `mcp-disabled.json` inside it.
    """

    def __init__(self, state_home: Path) -> None:
        self.state_home = state_home
        self.projects_root = state_home / ".cursor" / "projects"
        self._before_names: set[str] = set()
        self._before_disabled: Dict[str, Optional[bytes]] = {}
        self._projects_existed = False
        self._snapshotted = False
        self.created_slugs: List[str] = []
        self.preexisting_touched: List[str] = []

    def snapshot(self) -> None:
        self._projects_existed = (
            self.projects_root.exists() and not self.projects_root.is_symlink()
        )
        self._before_disabled = _disabled_files(self.projects_root)
        self._before_names = set(self._before_disabled)
        self._snapshotted = True
        self.created_slugs = []
        self.preexisting_touched = []

    def refresh(self) -> None:
        if not self._snapshotted:
            return
        current = _disabled_files(self.projects_root)
        self.created_slugs = sorted(set(current) - self._before_names)
        touched: List[str] = []
        for name, before in self._before_disabled.items():
            after = current.get(name, before)
            if after != before:
                touched.append(name)
        self.preexisting_touched = sorted(touched)

    def cleanup(self) -> Dict[str, Any]:
        if not self._snapshotted:
            return {
                "removed_slugs": [],
                "created_slugs_remaining": [],
                "refused_preexisting_slugs": [],
                "created_slugs_removed": False,
                "preexisting_dirs_preserved": False,
                "cleanup_verified": False,
                "detail": "no projects snapshot; refusing to delete anything",
            }
        self.refresh()
        created = list(self.created_slugs)
        removed: List[str] = []
        root = self.projects_root.resolve() if self.projects_root.exists() else None
        for slug in created:
            if slug in self._before_names:
                continue
            path = self.projects_root / slug
            if path.is_symlink() or not path.is_dir():
                continue
            if root is None:
                continue
            resolved = path.resolve()
            if root != resolved and root not in resolved.parents:
                continue
            shutil.rmtree(path)
            removed.append(slug)
        if (
            not self._projects_existed
            and self.projects_root.is_dir()
            and not self.projects_root.is_symlink()
            and not any(self.projects_root.iterdir())
        ):
            self.projects_root.rmdir()
        remaining = [slug for slug in created if (self.projects_root / slug).exists()]
        preserved = all((self.projects_root / name).exists() for name in self._before_names)
        created_gone = not remaining
        return {
            "removed_slugs": removed,
            "created_slugs_remaining": remaining,
            "refused_preexisting_slugs": list(self.preexisting_touched),
            "created_slugs_removed": created_gone,
            "preexisting_dirs_preserved": preserved,
            "cleanup_verified": created_gone and preserved and not self.preexisting_touched,
        }


class WorkspaceMcpDisable:
    """
    Disable `overhaust` for one workspace cwd, then delete only new slugs.

    The CLI writes `~/.cursor/projects/<slug>/mcp-disabled.json` for
    `process.cwd()`. This class snapshots the project directory listing,
    runs disable and list with cwd set to `workspace`, and afterwards
    removes slug directories that were not in the snapshot. A slug that
    already existed is never modified, even when the CLI wrote
    `mcp-disabled.json` inside it.
    """

    def __init__(
        self,
        state_home: Path,
        workspace: Path,
        binary: str,
        runner: Callable[..., Any],
        env: Dict[str, str],
    ) -> None:
        self.state_home = state_home
        self.workspace = workspace
        self.binary = binary
        self.runner = runner
        self.env = cursor_agent_env(env)
        self.slugs = ProjectSlugGuard(state_home)

    @property
    def created_slugs(self) -> List[str]:
        return self.slugs.created_slugs

    @property
    def preexisting_touched(self) -> List[str]:
        return self.slugs.preexisting_touched

    def snapshot(self) -> None:
        _reject_home_cwd(self.workspace, self.state_home)
        self.slugs.snapshot()

    def _refresh_created(self) -> None:
        self.slugs.refresh()

    def disable_and_verify(self) -> Dict[str, Any]:
        """One `mcp disable` and one `mcp list`, both with workspace cwd."""
        if not self.slugs._snapshotted:
            self.snapshot()
        _reject_home_cwd(self.workspace, self.state_home)
        disabled = self.runner(
            [self.binary, "mcp", "disable", "overhaust"],
            dict(self.env),
            str(self.workspace),
            20,
        )
        self._refresh_created()
        listed = self.runner(
            [self.binary, "mcp", "list"],
            dict(self.env),
            str(self.workspace),
            20,
        )
        self._refresh_created()
        text = (listed.stdout or "") + (listed.stderr or "")
        list_failed = bool(listed.timed_out) or listed.returncode not in (0,)
        overhaust_listed = list_failed or _mentions_overhaust(text)
        return {
            "strategy": ISOLATION_MCP,
            "applied": True,
            "mcp_disable_called": True,
            "disable_exit_code": disabled.returncode,
            "disable_timed_out": bool(disabled.timed_out),
            "list_exit_code": listed.returncode,
            "list_timed_out": bool(listed.timed_out),
            "overhaust_listed": overhaust_listed,
            "created_slugs": list(self.created_slugs),
            "refused_preexisting_slugs": list(self.preexisting_touched),
            "mcp_commands": ["mcp disable overhaust", "mcp list"],
            "note": MCP_COMMANDS_NOTE,
        }

    def cleanup(self) -> Dict[str, Any]:
        """Remove slug dirs created after the snapshot. Pre-existing slugs stay."""
        return self.slugs.cleanup()


def _mentions_overhaust(text: str) -> bool:
    lowered = (text or "").lower()
    if "overhaust" in lowered:
        return True
    return any(name in lowered for name in OVERHAUST_MCP_TOOL_NAMES)


def redact_cursor(text: str, env: Dict[str, str]) -> str:
    redacted = text or ""
    for key in ("CURSOR_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY"):
        secret = (env.get(key) or "").strip()
        if len(secret) >= 8:
            redacted = redacted.replace(secret, "[redacted]")
    return redacted


def telemetry_catalog_lines() -> List[str]:
    lines = []
    for item in TELEMETRY_CATALOG:
        lines.append(f"{item['field']}: {item['label']} — {item['detail']}")
    return lines
