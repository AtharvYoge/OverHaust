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
    assert str(mcp_path) in dry
    assert _rule(project).is_file()
    assert "overhaust" in json.loads(mcp_path.read_text(encoding="utf-8"))["mcpServers"]

    code = main(["disconnect", "cursor", "-y", "--project", str(project)])
    live = capsys.readouterr().out
    assert code == 0, live
    assert "removed" in live
    assert "would remove" not in live
    assert not _rule(project).exists()
    assert user_rule.read_text(encoding="utf-8") == "keep me\n"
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
