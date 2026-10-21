"""Connect UX: absolute interpreter, positional host, dry-run labels, CLI hints.

These tests exercise config generation and the ``overhaust`` CLI. They do not
change retrieval, ranking, indexing, or context assembly.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

_FORBIDDEN_HINTS = (
    "install_agent_integration.py",
    "ensure_overhaust_indexed.py",
    "verify_codex",
    "verify_claude",
    "verify_cursor",
    "overhaust_doctor.py",
    "python3 scripts/",
)


def _linked_project(tmp_path: Path) -> Path:
    """Temp project whose templates and hook scripts are the checkout copies."""
    root = tmp_path / "project"
    root.mkdir()
    (root / "integrations").symlink_to(ROOT / "integrations", target_is_directory=True)
    (root / "scripts").symlink_to(ROOT / "scripts", target_is_directory=True)
    return root


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    project = _linked_project(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("OVERHAUST_DB_PATH", raising=False)
    monkeypatch.setattr("overhaust.cli.ROOT", project)
    monkeypatch.chdir(project)
    return home, project


def _hook_command(hooks: dict) -> str:
    return hooks["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]


def _silence_codex_version_probe(monkeypatch):
    """Stop ``codex --version`` from creating ``~/.codex/tmp`` during detection.

    The probe is a host side effect, not an OverHaust config write. Tests that
    check dry-run still assert the specific files the command would change.
    """
    import packages.integrations.adapters.codex as codex_mod

    monkeypatch.setattr(codex_mod, "_version_of", lambda _binary: "test")


def test_generated_cursor_and_codex_configs_default_to_sys_executable(tmp_path):
    from packages.integrations.install import install_codex, install_cursor_mcp

    mcp_path = tmp_path / "mcp.json"
    hooks_path = tmp_path / "hooks.json"
    install_cursor_mcp(str(mcp_path), root=ROOT)
    install_codex(str(hooks_path), root=ROOT)

    mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    command = mcp["mcpServers"]["overhaust"]["command"]
    assert command == sys.executable
    assert os.path.isabs(command)

    hook_cmd = _hook_command(json.loads(hooks_path.read_text(encoding="utf-8")))
    assert hook_cmd.startswith(f'{sys.executable} "')
    assert os.path.isabs(hook_cmd.split('"', 1)[0].strip())
    script = hook_cmd.split('"', 2)[1]
    assert os.path.isabs(script)
    assert script.endswith("overhaust_user_prompt_hook.py")


def test_generated_configs_honor_python_override(tmp_path):
    from packages.integrations.install import install_codex, install_cursor_mcp

    override = "/opt/overhaust/bin/python"
    mcp_path = tmp_path / "mcp.json"
    hooks_path = tmp_path / "hooks.json"
    install_cursor_mcp(str(mcp_path), root=ROOT, python=override)
    install_codex(str(hooks_path), root=ROOT, python=override)

    mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["overhaust"]["command"] == override
    hook_cmd = _hook_command(json.loads(hooks_path.read_text(encoding="utf-8")))
    assert hook_cmd.startswith(f'{override} "')


def test_positional_and_flag_host_parsing():
    from overhaust.cli import build_parser

    connect = build_parser().parse_args(["connect", "cursor"])
    assert connect.command == "connect"
    assert connect.hosts == ["cursor"]
    assert connect.adapters is None

    codex = build_parser().parse_args(["connect", "codex", "--dry-run"])
    assert codex.hosts == ["codex"]
    assert codex.dry_run is True

    both = build_parser().parse_args(["connect", "cursor", "--host", "codex"])
    assert both.hosts == ["cursor"]
    assert both.adapters == ["codex"]

    flag = build_parser().parse_args(["disconnect", "--host", "codex"])
    assert flag.command == "disconnect"
    assert flag.hosts == []
    assert flag.adapters == ["codex"]

    positional = build_parser().parse_args(["disconnect", "cursor", "codex"])
    assert positional.hosts == ["cursor", "codex"]
    assert positional.adapters is None


def test_dry_run_says_would_write_and_writes_nothing(isolated, monkeypatch, capsys):
    from overhaust.cli import main

    _silence_codex_version_probe(monkeypatch)
    home, project = isolated
    code = main(["connect", "cursor", "codex", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "would write" in out
    assert "wrote" not in out
    assert str(home / ".cursor" / "mcp.json") in out
    assert str(home / ".codex" / "hooks.json") in out
    assert not (home / ".cursor" / "mcp.json").exists()
    assert not (home / ".codex" / "hooks.json").exists()
    assert not (project / ".cursor" / "hooks.json").exists()
    assert not (project / ".cursor" / "rules" / "overhaust-context.mdc").exists()


def test_connect_writes_sys_executable_and_honors_python_override(isolated, capsys):
    from overhaust.cli import main

    home, _project = isolated
    assert main(["connect", "cursor", "-y"]) == 0
    wrote = capsys.readouterr().out
    assert "wrote " in wrote
    assert "would write" not in wrote

    mcp = json.loads((home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["overhaust"]["command"] == sys.executable
    assert os.path.isabs(mcp["mcpServers"]["overhaust"]["command"])

    assert main(["connect", "codex", "-y"]) == 0
    capsys.readouterr()
    hooks = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    hook_cmd = _hook_command(hooks)
    assert hook_cmd.startswith(f'{sys.executable} "')

    override = "/opt/overhaust/bin/python"
    assert main(["connect", "--host", "cursor", "-y", "--python", override]) == 0
    capsys.readouterr()
    mcp = json.loads((home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["overhaust"]["command"] == override

    assert main(["connect", "--host", "codex", "-y", "--python", override]) == 0
    capsys.readouterr()
    hooks = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    commands = [
        hook["command"]
        for group in hooks["hooks"]["UserPromptSubmit"]
        for hook in group["hooks"]
    ]
    overhaust = [command for command in commands if "overhaust_user_prompt_hook" in command]
    assert len(overhaust) == 1
    assert overhaust[0].startswith(f'{override} "')


def test_connect_codex_twice_replaces_hook_and_disconnect_clears_all(isolated, capsys):
    from overhaust.cli import main

    home, _project = isolated
    assert main(["connect", "codex", "-y", "--python", "/old/venv/bin/python"]) == 0
    capsys.readouterr()
    hooks_path = home / ".codex" / "hooks.json"
    data = json.loads(hooks_path.read_text(encoding="utf-8"))
    data["hooks"]["UserPromptSubmit"].extend([
        {"hooks": [{"type": "command", "command": "echo keep-user-hook"}]},
        {
            "hooks": [
                {"type": "command", "command": "echo also-keep"},
                {
                    "type": "command",
                    "command": '/stale/python "/stale/overhaust_user_prompt_hook.py"',
                },
            ]
        },
    ])
    hooks_path.write_text(json.dumps(data), encoding="utf-8")

    assert main(["connect", "codex", "-y", "--python", "/new/venv/bin/python"]) == 0
    capsys.readouterr()
    data = json.loads(hooks_path.read_text(encoding="utf-8"))
    commands = [
        hook["command"]
        for group in data["hooks"]["UserPromptSubmit"]
        for hook in group["hooks"]
    ]
    overhaust = [command for command in commands if "overhaust_user_prompt_hook" in command]
    assert overhaust == [command for command in overhaust if command.startswith('/new/venv/bin/python "')]
    assert len(overhaust) == 1
    assert "echo keep-user-hook" in commands
    assert "echo also-keep" in commands
    assert not any("/old/venv" in command or "/stale/" in command for command in commands)

    assert main(["disconnect", "codex", "-y"]) == 0
    disconnected = capsys.readouterr().out
    assert "removed 1 item(s)" in disconnected
    assert "would remove" not in disconnected
    data = json.loads(hooks_path.read_text(encoding="utf-8"))
    blob = json.dumps(data)
    assert "overhaust_user_prompt_hook" not in blob
    assert "echo keep-user-hook" in blob
    assert "echo also-keep" in blob


def test_disconnect_positional_dry_run_leaves_files(isolated, capsys):
    from overhaust.cli import main

    home, _project = isolated
    assert main(["connect", "codex", "-y"]) == 0
    capsys.readouterr()
    hooks_path = home / ".codex" / "hooks.json"
    before_bytes = hooks_path.read_bytes()
    code = main(["disconnect", "codex", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "would remove 1 item(s)" in out
    assert str(hooks_path) in out
    assert "removed " not in out
    assert hooks_path.read_bytes() == before_bytes

    code = main(["disconnect", "codex", "-y"])
    removed = capsys.readouterr().out
    assert code == 0, removed
    assert "removed 1 item(s)" in removed
    assert "would remove" not in removed
    assert hooks_path.read_bytes() != before_bytes
    assert "overhaust_user_prompt_hook" not in hooks_path.read_text(encoding="utf-8")

    code = main(["disconnect", "cursor", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "would remove 0 item(s)" in out
    assert "cursor" in out.lower()


def test_host_flag_alone_still_selects_that_host(isolated, monkeypatch, capsys):
    from overhaust.cli import main

    _silence_codex_version_probe(monkeypatch)
    home, _project = isolated
    code = main(["connect", "--host", "codex", "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert str(home / ".codex" / "hooks.json") in out
    assert str(home / ".cursor" / "mcp.json") not in out
    assert "would write" in out
    assert not (home / ".codex" / "hooks.json").exists()


def test_doctor_and_installer_hints_use_overhaust_commands(tmp_path, monkeypatch, capsys):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("OVERHAUST_DB_PATH", raising=False)
    _silence_codex_version_probe(monkeypatch)

    from overhaust.cli import main

    code = main(["doctor"])
    captured = capsys.readouterr()
    assert code in {0, 1}
    text = captured.out + captured.err
    assert "overhaust connect cursor" in text
    for forbidden in _FORBIDDEN_HINTS:
        assert forbidden not in text, forbidden

    script = ROOT / "scripts" / "install_agent_integration.py"
    spec = importlib.util.spec_from_file_location("install_agent_integration_under_test", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    argv = sys.argv
    sys.argv = [str(script), "--agent", "all", "--dry-run"]
    try:
        code = module.main()
    finally:
        sys.argv = argv
    captured_install = capsys.readouterr()
    assert code == 0, captured_install.err
    combined = captured_install.out + captured_install.err
    assert "would write" in combined
    assert "overhaust init" in combined
    assert "overhaust doctor --host cursor" in combined
    assert "overhaust doctor --host codex" in combined
    for forbidden in _FORBIDDEN_HINTS:
        assert forbidden not in combined, forbidden
    assert not (home / ".cursor" / "mcp.json").exists()
    assert not (home / ".codex" / "hooks.json").exists()
    assert not (home / ".claude" / "settings.json").exists()
    assert "Wrote:" not in combined

    adapter_dir = ROOT / "packages" / "integrations" / "adapters"
    sources = "\n".join(path.read_text(encoding="utf-8") for path in adapter_dir.glob("*.py"))
    sources += (ROOT / "scripts" / "install_agent_integration.py").read_text(encoding="utf-8")
    for host in ("cursor", "codex", "claude", "continue", "cline"):
        assert f"overhaust connect {host}" in sources
    for forbidden in _FORBIDDEN_HINTS:
        assert forbidden not in sources, forbidden
