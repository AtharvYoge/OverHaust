"""Cursor connect writes into the user's project and disconnect removes only OverHaust.

Covers S1-5: project rules and hooks, generic project_id / absolute root_path,
no cwd dependency, disconnect, backup-before-replace, and doctor/verify checks.
Retrieval, ranking, and context assembly are not under test here.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RULE_NAME = "overhaust-context.mdc"


@pytest.fixture
def cursor_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)
    package_rule = ROOT / ".cursor" / "rules" / RULE_NAME
    package_hooks = ROOT / ".cursor" / "hooks.json"
    before = (package_rule.exists(), package_hooks.exists())
    yield home
    assert package_rule.exists() == before[0]
    assert package_hooks.exists() == before[1]


def _rule(project: Path) -> Path:
    return project / ".cursor" / "rules" / RULE_NAME


def _mcp(home: Path) -> Path:
    return home / ".cursor" / "mcp.json"


def _connect(project: Path, *extra: str) -> int:
    from overhaust.cli import main

    return main(["connect", "cursor", "-y", "--project", str(project), *extra])


def _server(home: Path) -> dict:
    data = json.loads(_mcp(home).read_text(encoding="utf-8"))
    return data["mcpServers"]["overhaust"]


def test_cursor_files_land_in_the_project_not_the_package_root(cursor_home, tmp_path, capsys):
    project = tmp_path / "acme-widget"
    project.mkdir()
    (project / "README.md").write_text("acme\n", encoding="utf-8")

    assert _connect(project) == 0
    out = capsys.readouterr().out
    rule = _rule(project)
    hooks = project / ".cursor" / "hooks.json"
    assert rule.is_file()
    assert hooks.is_file()
    assert str(rule) in out
    assert str(hooks) in out
    assert not (ROOT / ".cursor" / "rules" / RULE_NAME).exists()
    assert not (ROOT / ".cursor" / "hooks.json").exists()

    text = rule.read_text(encoding="utf-8")
    assert "alwaysApply: true" in text
    assert "get_relevant_context" in text
    assert "root_path" in text
    assert str(project.resolve()) in text
    assert "`acme-widget`" in text
    assert "monorepo: `overhaust`" not in text
    assert "{{PROJECT_ID}}" not in text
    assert "{{PROJECT_ROOT}}" not in text

    server = _server(cursor_home)
    assert "cwd" not in server
    assert server["command"] == sys.executable
    assert os.path.isabs(server["command"])
    assert Path(server["env"]["PYTHONPATH"]).resolve() == ROOT.resolve()
    assert Path(server["env"]["PYTHONPATH"]).resolve() != project.resolve()


def test_rule_uses_registered_init_project_id(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    (project / "README.md").write_text("acme\n", encoding="utf-8")
    assert main(["init", "--root", str(project), "--project-id", "custom-acme"]) == 0
    capsys.readouterr()

    assert _connect(project) == 0
    capsys.readouterr()
    text = _rule(project).read_text(encoding="utf-8")
    assert "`custom-acme`" in text
    assert str(project.resolve()) in text
    assert "root_path" in text
    assert "monorepo: `overhaust`" not in text


def test_rule_project_id_follows_init_directory_rules(cursor_home, tmp_path, capsys):
    spaced = tmp_path / "Widget App"
    spaced.mkdir()
    assert _connect(spaced) == 0
    capsys.readouterr()
    spaced_text = _rule(spaced).read_text(encoding="utf-8")
    assert "`widget-app`" in spaced_text
    assert str(spaced.resolve()) in spaced_text

    mixed = tmp_path / "MyApp"
    mixed.mkdir()
    assert _connect(mixed) == 0
    text = _rule(mixed).read_text(encoding="utf-8")
    assert "`MyApp`" in text
    assert "`myapp`" not in text


def test_git_subdirectory_targets_the_repository_root(cursor_home, tmp_path, monkeypatch, capsys):
    import subprocess

    from overhaust.cli import main

    repo = tmp_path / "sample-repo"
    nested = repo / "nested"
    nested.mkdir(parents=True)
    (repo / "README.md").write_text("repo\n", encoding="utf-8")
    subprocess.check_call(["git", "init"], cwd=str(repo), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    monkeypatch.chdir(nested)

    assert main(["connect", "cursor", "-y"]) == 0
    capsys.readouterr()
    assert _rule(repo).is_file()
    assert not (nested / ".cursor").exists()
    assert str(repo.resolve()) in _rule(repo).read_text(encoding="utf-8")
    assert "`sample-repo`" in _rule(repo).read_text(encoding="utf-8")


def test_replacing_a_different_mcp_entry_backs_up_and_notifies(cursor_home, tmp_path, capsys):
    project = tmp_path / "acme-widget"
    project.mkdir()
    mcp_path = _mcp(cursor_home)
    mcp_path.parent.mkdir(parents=True)
    original = {
        "mcpServers": {
            "alpha": {
                "command": "node",
                "args": ["server.js"],
                "env": {"TOKEN": "UNIQUE_ALPHA_zz", "label": "café"},
            },
            "overhaust": {
                "command": "/old/python",
                "args": ["-m", "services.mcp_server.server"],
                "cwd": "/somewhere/else",
            },
        },
        "editor": "cursor",
    }
    mcp_path.write_text(json.dumps(original, indent=2) + "\n", encoding="utf-8")
    before = mcp_path.read_bytes()

    assert _connect(project, "--python", "/new/python") == 0
    captured = capsys.readouterr()
    assert 'Warning: replacing existing Cursor MCP server "overhaust"' in captured.err
    assert "warning" in captured.err.lower()
    assert "backup:" in captured.err
    assert "/old/python" in captured.err
    assert "/new/python" in captured.err
    assert "cwd" in captured.err

    backups = list((cursor_home / ".cursor").glob("mcp.json.bak.*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == before

    current = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert current["editor"] == "cursor"
    assert current["mcpServers"]["alpha"] == original["mcpServers"]["alpha"]
    assert current["mcpServers"]["overhaust"]["command"] == "/new/python"
    assert "cwd" not in current["mcpServers"]["overhaust"]
    assert "UNIQUE_ALPHA_zz" in mcp_path.read_text(encoding="utf-8")
    assert "café" in mcp_path.read_text(encoding="utf-8")

    snap = mcp_path.read_bytes()
    assert _connect(project, "--python", "/new/python") == 0
    again = capsys.readouterr()
    assert "Warning:" not in again.err
    assert mcp_path.read_bytes() == snap
    assert list((cursor_home / ".cursor").glob("mcp.json.bak.*")) == backups


def test_dry_run_replace_does_not_write_a_backup(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    mcp_path = _mcp(cursor_home)
    mcp_path.parent.mkdir(parents=True)
    mcp_path.write_text(
        json.dumps({"mcpServers": {"overhaust": {"command": "/old/python", "args": ["-m", "x"]}}}) + "\n",
        encoding="utf-8",
    )
    before = mcp_path.read_bytes()

    code = main(["connect", "cursor", "--dry-run", "--project", str(project), "--python", "/new/python"])
    captured = capsys.readouterr()
    assert code == 0, captured.out + captured.err
    assert "would replace" in captured.err
    assert "would back up" in captured.err
    assert mcp_path.read_bytes() == before
    assert list((cursor_home / ".cursor").glob("mcp.json.bak.*")) == []
    assert not _rule(project).exists()


def test_disconnect_preserves_unrelated_servers_and_reconnects(cursor_home, tmp_path, capsys):
    """Connect then disconnect is selective; a later connect restores OverHaust only."""
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    (project / "README.md").write_text("acme\n", encoding="utf-8")
    mcp_path = _mcp(cursor_home)
    mcp_path.parent.mkdir(parents=True)
    original = {
        "mcpServers": {
            "alpha": {
                "command": "node",
                "args": ["server.js", "--flag"],
                "env": {"TOKEN": "UNIQUE_ALPHA_zz", "label": "café"},
            }
        },
        "editor": {"fontSize": 14, "formatOnSave": True},
    }
    mcp_path.write_text(json.dumps(original, indent=4) + "\n", encoding="utf-8")

    assert _connect(project) == 0
    capsys.readouterr()
    connected = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "overhaust" in connected["mcpServers"]
    assert connected["mcpServers"]["alpha"] == original["mcpServers"]["alpha"]
    assert connected["editor"] == original["editor"]
    assert _rule(project).is_file()

    code = main(["disconnect", "cursor", "-y", "--project", str(project)])
    disconnected = capsys.readouterr().out
    assert code == 0, disconnected
    cleaned = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "overhaust" not in cleaned["mcpServers"]
    assert cleaned["mcpServers"]["alpha"] == original["mcpServers"]["alpha"]
    assert cleaned["editor"] == original["editor"]
    assert not _rule(project).exists()

    assert _connect(project) == 0
    capsys.readouterr()
    restored = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "overhaust" in restored["mcpServers"]
    assert restored["mcpServers"]["overhaust"]["command"] == sys.executable
    assert restored["mcpServers"]["alpha"] == original["mcpServers"]["alpha"]
    assert restored["editor"] == original["editor"]
    assert _rule(project).is_file()


def test_disconnect_removes_only_the_overhaust_entry_and_rule(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    (project / "README.md").write_text("acme\n", encoding="utf-8")
    assert _connect(project) == 0
    capsys.readouterr()

    mcp_path = _mcp(cursor_home)
    data = json.loads(mcp_path.read_text(encoding="utf-8"))
    data["mcpServers"]["alpha"] = {
        "command": "node",
        "args": ["server.js", "--flag"],
        "env": {"TOKEN": "UNIQUE_ALPHA_zz"},
    }
    data["mcpServers"]["beta"] = {"command": "uvx", "args": ["pkg"]}
    data["editor"] = "cursor"
    mcp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    user_rule = project / ".cursor" / "rules" / "mine.mdc"
    user_rule.write_text("keep me\n", encoding="utf-8")
    argv = cursor_home / ".cursor" / "argv.json"
    argv.write_bytes(b"{ not-json-on-purpose\n")

    code = main(["disconnect", "cursor", "--dry-run", "--project", str(project)])
    dry = capsys.readouterr().out
    assert code == 0, dry
    assert "would remove" in dry
    assert str(_rule(project)) in dry
    assert str(project / ".cursor" / "hooks.json") in dry
    assert str(mcp_path) in dry
    assert _rule(project).is_file()
    assert "overhaust" in json.loads(mcp_path.read_text(encoding="utf-8"))["mcpServers"]

    code = main(["disconnect", "cursor", "-y", "--project", str(project)])
    live = capsys.readouterr().out
    assert code == 0, live
    assert "removed" in live
    assert "would remove" not in live
    assert not _rule(project).exists()
    assert not (project / ".cursor" / "hooks.json").exists()
    assert user_rule.read_text(encoding="utf-8") == "keep me\n"
    assert (project / ".cursor" / "rules").is_dir()
    assert (project / ".cursor").is_dir()
    assert argv.read_bytes() == b"{ not-json-on-purpose\n"

    cleaned = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "overhaust" not in cleaned["mcpServers"]
    assert cleaned["mcpServers"]["alpha"] == data["mcpServers"]["alpha"]
    assert cleaned["mcpServers"]["beta"] == data["mcpServers"]["beta"]
    assert cleaned["editor"] == "cursor"
    assert "UNIQUE_ALPHA_zz" in mcp_path.read_text(encoding="utf-8")


def test_disconnect_without_overhaust_keeps_mcp_bytes(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    mcp_path = _mcp(cursor_home)
    mcp_path.parent.mkdir(parents=True)
    raw = b'{"mcpServers":{"alpha":{"command":"node","args":["overhaust-helper"]}}}\n'
    mcp_path.write_bytes(raw)

    code = main(["disconnect", "cursor", "-y", "--project", str(project)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert mcp_path.read_bytes() == raw
    assert "removed 0 item(s)" in out


def test_invalid_mcp_json_is_not_overwritten(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    mcp_path = _mcp(cursor_home)
    mcp_path.parent.mkdir(parents=True)
    raw = b"{not json"
    mcp_path.write_bytes(raw)

    code = _connect(project)
    captured = capsys.readouterr()
    assert code == 1, captured.out + captured.err
    assert "not valid JSON" in (captured.out + captured.err)
    assert "refusing to overwrite" in (captured.out + captured.err)
    assert mcp_path.read_bytes() == raw
    assert not _rule(project).exists()
    assert not (project / ".cursor" / "hooks.json").exists()

    code = main(["disconnect", "cursor", "-y", "--project", str(project)])
    captured = capsys.readouterr()
    assert code == 1, captured.out + captured.err
    assert "not valid JSON" in (captured.out + captured.err)
    assert "refusing to overwrite" in (captured.out + captured.err)
    assert mcp_path.read_bytes() == raw


def test_verify_and_doctor_require_executable_command_and_project_rule(cursor_home, tmp_path, capsys):
    from overhaust.cli import main
    from packages.integrations.adapters.cursor import CursorAdapter
    from packages.integrations.host import IntegrationResult

    project = tmp_path / "acme-widget"
    project.mkdir()
    (project / "README.md").write_text("acme\n", encoding="utf-8")
    assert _connect(project) == 0
    capsys.readouterr()

    adapter = CursorAdapter()
    ready = adapter.verify(project=project)
    assert ready.result == IntegrationResult.READY
    assert ready.extras["command_executable"] is True
    assert ready.mcp == "CONFIGURED"

    doctor = main(["doctor", "--host", "cursor", "--project", str(project)])
    doctor_out = capsys.readouterr().out
    assert doctor == 0, doctor_out
    assert "executable" in doctor_out.lower() or "installed" in doctor_out.lower()

    mcp_path = _mcp(cursor_home)
    data = json.loads(mcp_path.read_text(encoding="utf-8"))
    data["mcpServers"]["overhaust"]["command"] = str(tmp_path / "missing-python")
    mcp_path.write_text(json.dumps(data), encoding="utf-8")
    missing = adapter.verify(project=project)
    assert missing.result == IntegrationResult.ACTION_REQUIRED
    assert "not an existing executable" in missing.message
    doctor = main(["doctor", "--host", "cursor", "--project", str(project)])
    doctor_out = capsys.readouterr().out
    assert doctor == 1
    assert "not an existing executable" in doctor_out

    nonexec = tmp_path / "not-exec"
    nonexec.write_text("#!/bin/sh\n", encoding="utf-8")
    nonexec.chmod(0o644)
    data["mcpServers"]["overhaust"]["command"] = str(nonexec)
    mcp_path.write_text(json.dumps(data), encoding="utf-8")
    assert "not an existing executable" in adapter.verify(project=project).message

    data["mcpServers"]["overhaust"]["command"] = sys.executable
    mcp_path.write_text(json.dumps(data), encoding="utf-8")
    _rule(project).unlink()
    absent = adapter.verify(project=project)
    assert absent.result == IntegrationResult.ACTION_REQUIRED
    assert "project rule missing" in absent.message
    doctor = main(["doctor", "--host", "cursor", "--project", str(project)])
    doctor_out = capsys.readouterr().out
    assert doctor == 1
    assert "project rule missing" in doctor_out


def test_verify_ignores_overhaust_substring_on_another_server(cursor_home, tmp_path):
    from packages.integrations.adapters.cursor import CursorAdapter
    from packages.integrations.host import IntegrationResult

    project = tmp_path / "acme-widget"
    project.mkdir()
    mcp_path = _mcp(cursor_home)
    mcp_path.parent.mkdir(parents=True)
    mcp_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "other": {
                        "command": sys.executable,
                        "args": ["overhaust"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    status = CursorAdapter().verify(project=project)
    assert status.result != IntegrationResult.READY
    assert status.mcp != "CONFIGURED"
    assert status.extras["command_executable"] is False


def test_cursor_install_requires_a_project(tmp_path):
    from packages.integrations.install import install_cursor_hooks, install_cursor_rules

    with pytest.raises(ValueError, match="--project"):
        install_cursor_hooks(root=tmp_path)
    with pytest.raises(ValueError, match="--project"):
        install_cursor_rules(root=tmp_path)


def test_connect_refuses_home_and_paths_inside_cursor_config(cursor_home, tmp_path, monkeypatch, capsys):
    """Home and ~/.cursor are not project destinations, with or without a git root."""
    import subprocess

    from overhaust.cli import main

    monkeypatch.chdir(cursor_home)
    code = main(["connect", "cursor", "-y"])
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 1, text
    assert "--project" in text
    assert "home" in text.lower()
    assert not (cursor_home / ".cursor" / "hooks.json").exists()
    assert not (cursor_home / ".cursor" / "rules").exists()

    code = main(["disconnect", "cursor", "-y"])
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 1, text
    assert "--project" in text
    assert not (cursor_home / ".cursor" / "hooks.json").exists()
    assert not (cursor_home / ".cursor" / "rules").exists()

    subprocess.check_call(
        ["git", "init"], cwd=str(cursor_home), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    code = main(["connect", "cursor", "-y"])
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 1, text
    assert "--project" in text
    assert "home" in text.lower()
    assert not (cursor_home / ".cursor" / "hooks.json").exists()
    assert not (cursor_home / ".cursor" / "rules").exists()

    monkeypatch.chdir(tmp_path)
    code = main(["connect", "cursor", "-y", "--project", str(cursor_home)])
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 1, text
    assert "--project" in text
    assert not (cursor_home / ".cursor" / "hooks.json").exists()
    assert not (cursor_home / ".cursor" / "rules").exists()

    inside = cursor_home / ".cursor" / "nested-proj"
    inside.mkdir(parents=True)
    code = main(["connect", "cursor", "-y", "--project", str(inside)])
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 1, text
    assert "--project" in text
    assert ".cursor" in text
    assert not (cursor_home / ".cursor" / "hooks.json").exists()
    assert not (cursor_home / ".cursor" / "rules").exists()
    assert not (inside / ".cursor").exists()

    code = main(["disconnect", "cursor", "-y", "--project", str(inside)])
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == 1, text
    assert "--project" in text
    assert not (inside / ".cursor").exists()


def test_explicit_project_from_home_cwd_still_connects(cursor_home, tmp_path, monkeypatch, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    monkeypatch.chdir(cursor_home)
    assert main(["connect", "cursor", "-y", "--project", str(project)]) == 0
    capsys.readouterr()
    assert _rule(project).is_file()
    assert (project / ".cursor" / "hooks.json").is_file()
    assert not (cursor_home / ".cursor" / "hooks.json").exists()
    assert not (cursor_home / ".cursor" / "rules").exists()
    assert (_mcp(cursor_home)).is_file()


def test_connect_codex_is_not_blocked_by_project_resolution(cursor_home, tmp_path, monkeypatch, capsys):
    from overhaust.cli import main

    monkeypatch.chdir(cursor_home)
    missing = tmp_path / "does-not-exist"
    code = main(["connect", "codex", "-y", "--project", str(missing)])
    captured = capsys.readouterr()
    assert code == 0, captured.out + captured.err
    assert (cursor_home / ".codex" / "hooks.json").is_file()
    assert not (cursor_home / ".cursor" / "hooks.json").exists()
    assert not (cursor_home / ".cursor" / "rules").exists()

    monkeypatch.chdir(tmp_path)
    code = main(["connect", "cursor", "codex", "-y", "--project", str(missing)])
    captured = capsys.readouterr()
    assert code == 1, captured.out + captured.err
    assert "path does not exist" in (captured.out + captured.err)
    assert (cursor_home / ".codex" / "hooks.json").is_file()
    assert not (cursor_home / ".cursor" / "hooks.json").exists()


def test_disconnect_removes_only_overhaust_hooks_and_empty_dirs(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    assert _connect(project) == 0
    capsys.readouterr()
    assert (project / ".cursor" / "hooks.json").is_file()
    assert _rule(project).is_file()

    code = main(["disconnect", "cursor", "-y", "--project", str(project)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert not (project / ".cursor").exists()

    assert _connect(project) == 0
    capsys.readouterr()
    hooks = project / ".cursor" / "hooks.json"
    hooks.write_text(
        json.dumps(
            {
                "version": 1,
                "hooks": {
                    "beforeSubmitPrompt": [
                        {"command": "echo keep-me"},
                        {"command": 'python3 "/tmp/overhaust_user_prompt_hook.py"'},
                    ]
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    code = main(["disconnect", "cursor", "-y", "--project", str(project)])
    out = capsys.readouterr().out
    assert code == 0, out
    kept = json.loads(hooks.read_text(encoding="utf-8"))
    dumped = json.dumps(kept)
    assert "echo keep-me" in dumped
    assert "overhaust_user_prompt_hook" not in dumped
    assert not _rule(project).exists()
    assert not (project / ".cursor" / "rules").exists()
    assert hooks.is_file()
    assert (project / ".cursor").is_dir()


def test_disconnect_from_unrelated_cwd_uses_recorded_project(cursor_home, tmp_path, monkeypatch, capsys):
    import subprocess

    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    (project / "README.md").write_text("acme\n", encoding="utf-8")
    assert _connect(project) == 0
    capsys.readouterr()
    state = cursor_home / ".overhaust" / "cursor-project.json"
    recorded = json.loads(state.read_text(encoding="utf-8"))
    assert recorded["project"] == str(project.resolve())

    other = tmp_path / "other-repo"
    other.mkdir()
    subprocess.check_call(
        ["git", "init"], cwd=str(other), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    decoy = other / ".cursor" / "rules" / RULE_NAME
    decoy.parent.mkdir(parents=True)
    decoy.write_text("leave me\n", encoding="utf-8")
    (other / ".cursor" / "hooks.json").write_text(
        '{"hooks":{"beforeSubmitPrompt":[{"command":"echo stay"}]}}\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(other)

    code = main(["disconnect", "cursor", "--dry-run"])
    dry = capsys.readouterr().out
    assert code == 0, dry
    assert str(_rule(project)) in dry
    assert _rule(project).is_file()
    assert decoy.read_text(encoding="utf-8") == "leave me\n"

    code = main(["disconnect", "cursor", "-y"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert not (project / ".cursor").exists()
    assert decoy.read_text(encoding="utf-8") == "leave me\n"
    assert "echo stay" in (other / ".cursor" / "hooks.json").read_text(encoding="utf-8")
    assert not state.exists()


def test_disconnect_project_flag_overrides_recorded_path(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    other = tmp_path / "other-app"
    project.mkdir()
    other.mkdir()
    assert _connect(project) == 0
    capsys.readouterr()
    state = cursor_home / ".overhaust" / "cursor-project.json"
    decoy = other / ".cursor" / "rules" / RULE_NAME
    decoy.parent.mkdir(parents=True)
    decoy.write_text("other rule\n", encoding="utf-8")
    (other / ".cursor" / "hooks.json").write_text(
        json.dumps(
            {
                "version": 1,
                "description": "Cursor uses alwaysApply rules + MCP get_relevant_context. beforeSubmitPrompt is not a model-injection path.",
                "hooks": {},
            }
        )
        + "\n",
        encoding="utf-8",
    )

    code = main(["disconnect", "cursor", "-y", "--project", str(other)])
    out = capsys.readouterr().out
    assert code == 0, out
    assert not (other / ".cursor").exists()
    assert _rule(project).is_file()
    assert (project / ".cursor" / "hooks.json").is_file()
    assert json.loads(state.read_text(encoding="utf-8"))["project"] == str(project.resolve())

    code = main(["disconnect", "cursor", "-y"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert not (project / ".cursor").exists()
    assert not state.exists()


def test_mcp_json_keeps_mode_and_symlink(cursor_home, tmp_path, capsys):
    import stat

    project = tmp_path / "acme-widget"
    project.mkdir()
    mcp = _mcp(cursor_home)
    mcp.parent.mkdir(parents=True)
    mcp.write_text(
        json.dumps({"mcpServers": {"alpha": {"command": "node"}}}) + "\n",
        encoding="utf-8",
    )
    mcp.chmod(0o600)
    assert _connect(project) == 0
    capsys.readouterr()
    assert stat.S_IMODE(mcp.stat().st_mode) == 0o600
    assert not mcp.is_symlink()
    assert "overhaust" in json.loads(mcp.read_text(encoding="utf-8"))["mcpServers"]

    real = tmp_path / "real-mcp.json"
    real.write_text(
        json.dumps({"editor": "keep", "mcpServers": {"alpha": {"command": "node"}}}) + "\n",
        encoding="utf-8",
    )
    real.chmod(0o600)
    mcp.unlink()
    mcp.symlink_to(real)
    assert _connect(project) == 0
    capsys.readouterr()
    assert mcp.is_symlink()
    assert mcp.resolve() == real.resolve()
    updated = json.loads(real.read_text(encoding="utf-8"))
    assert updated["editor"] == "keep"
    assert "overhaust" in updated["mcpServers"]
    assert stat.S_IMODE(real.stat().st_mode) == 0o600


def test_replacing_a_different_rule_backs_up_and_warns(cursor_home, tmp_path, capsys):
    from overhaust.cli import main

    project = tmp_path / "acme-widget"
    project.mkdir()
    assert _connect(project) == 0
    capsys.readouterr()
    rule = _rule(project)
    original = rule.read_bytes()
    rule.write_bytes(b"custom rule that differs\n")
    before = rule.read_bytes()

    assert _connect(project) == 0
    captured = capsys.readouterr()
    assert "Warning: replacing existing Cursor rule" in captured.err
    assert "backup:" in captured.err
    backups = sorted(rule.parent.glob(RULE_NAME + ".bak.*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == before
    assert rule.read_bytes() == original

    snap = rule.read_bytes()
    assert _connect(project) == 0
    again = capsys.readouterr()
    assert "Warning:" not in again.err
    assert rule.read_bytes() == snap
    assert sorted(rule.parent.glob(RULE_NAME + ".bak.*")) == backups

    rule.write_bytes(b"different again\n")
    code = main(["connect", "cursor", "--dry-run", "--project", str(project)])
    dry = capsys.readouterr()
    assert code == 0, dry.out + dry.err
    assert "would replace" in dry.err
    assert "would back up" in dry.err
    assert rule.read_bytes() == b"different again\n"
    assert sorted(rule.parent.glob(RULE_NAME + ".bak.*")) == backups
