"""Clean-venv smoke: generated host commands use that venv's Python.

``pip install .`` (not editable) into a fresh virtualenv, then connect with
``HOME`` pointed at a temp directory. The Cursor MCP command must be that
venv's absolute interpreter and must answer initialize + tools/list. The
Codex hook command must print JSON for a sample payload.
"""

from __future__ import annotations

import json
import os
import queue
import shlex
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _venv_python_output(python: str, code: str) -> str:
    """Run ``code`` in an installed interpreter, not the checkout on cwd's path."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONSAFEPATH", None)
    return subprocess.check_output(
        [python, "-c", code],
        cwd="/tmp",
        env=env,
        text=True,
    ).strip()


def _readline(proc: subprocess.Popen, lines: queue.Queue, timeout: float) -> str:
    try:
        line = lines.get(timeout=timeout)
    except queue.Empty as exc:
        raise AssertionError(f"timed out waiting for MCP stdout (exit={proc.poll()})") from exc
    if line is None:
        raise AssertionError(f"MCP stdout closed (exit={proc.poll()})")
    return line


def _mcp_handshake(
    command: str,
    args: list,
    cwd: str,
    env: dict,
    *,
    expected_version: str | None = None,
    call_tool: dict | None = None,
) -> dict | None:
    proc = subprocess.Popen(
        [command, *args],
        cwd=cwd or None,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None and proc.stdin is not None and proc.stderr is not None
    lines: queue.Queue = queue.Queue()
    err_lines: list[str] = []

    def _pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    def _pump_err() -> None:
        assert proc.stderr is not None
        err_lines.extend(proc.stderr)

    threading.Thread(target=_pump, daemon=True).start()
    threading.Thread(target=_pump_err, daemon=True).start()
    try:
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "overhaust-connect-smoke", "version": "0"},
            },
        }
        proc.stdin.write(json.dumps(init) + "\n")
        proc.stdin.flush()
        line = _readline(proc, lines, 60)
        initialized = json.loads(line)
        assert initialized.get("id") == 1, initialized
        info = initialized.get("result", {}).get("serverInfo", {})
        assert info.get("name") == "overhaust", initialized
        if expected_version is not None:
            assert info.get("version") == expected_version, initialized
            assert info.get("version"), initialized

        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        listed = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        proc.stdin.write(json.dumps(listed) + "\n")
        proc.stdin.flush()
        for _ in range(10):
            line = _readline(proc, lines, 60)
            message = json.loads(line)
            if message.get("id") != 2:
                continue
            names = {tool["name"] for tool in message["result"]["tools"]}
            assert "get_relevant_context" in names
            assert "search_memory" in names
            break
        else:
            raise AssertionError("no tools/list response")
        if call_tool is None:
            return None
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": call_tool})
            + "\n"
        )
        proc.stdin.flush()
        for _ in range(10):
            line = _readline(proc, lines, 90)
            message = json.loads(line)
            if message.get("id") != 3:
                continue
            result = message.get("result") or {}
            content = result.get("content") or []
            text = content[0].get("text") if content else ""
            assert not result.get("isError"), text or message
            payload = json.loads(text)
            assert "error" not in payload, payload
            return payload
        raise AssertionError("no tools/call response")
    finally:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        stderr = "".join(err_lines)
        assert "ModuleNotFoundError" not in stderr, stderr


def test_clean_venv_connect_uses_venv_python(tmp_path):
    venv = tmp_path / "venv"
    home = tmp_path / "home"
    workdir = tmp_path / "work"
    home.mkdir()
    workdir.mkdir()
    subprocess.check_call([sys.executable, "-m", "venv", str(venv)])
    pip = venv / "bin" / "pip"
    overhaust = venv / "bin" / "overhaust"
    subprocess.check_call([str(pip), "install", str(ROOT)], cwd=str(workdir))

    shebang = overhaust.read_text(encoding="utf-8").splitlines()[0]
    assert shebang.startswith("#!")
    installed = shebang[2:].strip()
    reported = subprocess.check_output(
        [installed, "-c", "import sys; print(sys.executable)"],
        text=True,
    ).strip()
    assert reported == installed
    assert os.path.isabs(reported)
    assert Path(reported).resolve() == (venv / "bin" / "python").resolve()
    reported_version = _venv_python_output(
        installed,
        "import importlib.metadata; print(importlib.metadata.version('overhaust'))",
    )
    assert reported_version == _venv_python_output(
        installed, "import overhaust; print(overhaust.__version__)"
    )
    site = Path(
        _venv_python_output(
            installed,
            "import overhaust, pathlib; print(pathlib.Path(overhaust.__file__).resolve().parents[1])",
        )
    )

    env = os.environ.copy()
    env["HOME"] = str(home)
    env.pop("OVERHAUST_DB_PATH", None)
    env.pop("XDG_DATA_HOME", None)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONSAFEPATH", None)
    env["OVERHAUST_EMBEDDINGS"] = "0"

    dry = subprocess.run(
        [str(overhaust), "connect", "cursor", "--dry-run"],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stdout + "\n" + dry.stderr
    assert "would write" in dry.stdout
    assert "wrote" not in dry.stdout
    assert str(home / ".cursor" / "mcp.json") in dry.stdout
    assert not (home / ".cursor" / "mcp.json").exists()
    assert not (home / ".codex" / "hooks.json").exists()

    live = subprocess.run(
        [str(overhaust), "connect", "cursor", "-y"],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert live.returncode == 0, live.stdout + "\n" + live.stderr
    assert "Traceback" not in live.stderr
    assert "wrote " in live.stdout
    assert "would write" not in live.stdout
    mcp_path = home / ".cursor" / "mcp.json"
    assert mcp_path.is_file()
    mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    server = mcp["mcpServers"]["overhaust"]
    assert server["command"] == reported
    assert server["command"] != "python3"
    assert server["args"][:2] == ["-m", "services.mcp_server.server"]
    assert "cwd" not in server
    assert Path(server["env"]["PYTHONPATH"]).resolve() == site.resolve()
    rule = workdir / ".cursor" / "rules" / "overhaust-context.mdc"
    assert rule.is_file()
    assert str(workdir.resolve()) in rule.read_text(encoding="utf-8")
    assert not (site / ".cursor" / "rules" / "overhaust-context.mdc").exists()
    assert not (site / ".cursor" / "hooks.json").exists()

    mcp_env = {
        "PATH": env.get("PATH", ""),
        "HOME": str(home),
        "OVERHAUST_EMBEDDINGS": "0",
        "LANG": env.get("LANG", "C.UTF-8"),
    }
    mcp_env.update({key: str(value) for key, value in (server.get("env") or {}).items()})
    _mcp_handshake(
        server["command"],
        list(server["args"]),
        server.get("cwd") or "",
        mcp_env,
        expected_version=reported_version,
    )

    codex_dry = subprocess.run(
        [str(overhaust), "connect", "codex", "--dry-run"],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert codex_dry.returncode == 0, codex_dry.stdout + "\n" + codex_dry.stderr
    assert "would write" in codex_dry.stdout
    assert "wrote" not in codex_dry.stdout
    assert not (home / ".codex" / "hooks.json").exists()

    codex = subprocess.run(
        [str(overhaust), "connect", "codex", "-y"],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert codex.returncode == 0, codex.stdout + "\n" + codex.stderr
    hooks = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
    hook_cmd = hooks["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert hook_cmd.startswith(f'{reported} "')
    assert not hook_cmd.startswith("python3 ")

    hook_env = {
        "PATH": env.get("PATH", ""),
        "HOME": str(home),
        "OVERHAUST_EMBEDDINGS": "0",
        "LANG": env.get("LANG", "C.UTF-8"),
    }
    hook = subprocess.run(
        shlex.split(hook_cmd),
        input=json.dumps({"prompt": "where is connect configured?", "cwd": str(workdir)}),
        text=True,
        capture_output=True,
        env=hook_env,
        timeout=60,
        check=False,
    )
    assert hook.returncode == 0, hook.stderr
    assert "ModuleNotFoundError" not in hook.stderr
    payload = json.loads(hook.stdout)
    assert "hookSpecificOutput" in payload
    assert "additionalContext" in payload["hookSpecificOutput"]


def test_clean_venv_cursor_rule_follows_project_and_disconnects(tmp_path):
    """Wheel install: rules land in the git project, context uses root_path, disconnect cleans up."""
    venv = tmp_path / "venv"
    home = tmp_path / "home"
    home.mkdir()
    subprocess.check_call([sys.executable, "-m", "venv", str(venv)])
    pip = venv / "bin" / "pip"
    overhaust = venv / "bin" / "overhaust"
    subprocess.check_call([str(pip), "install", str(ROOT)], cwd=str(tmp_path))

    installed = overhaust.read_text(encoding="utf-8").splitlines()[0][2:].strip()
    reported_version = _venv_python_output(
        installed,
        "import importlib.metadata; print(importlib.metadata.version('overhaust'))",
    )
    assert reported_version == _venv_python_output(
        installed, "import overhaust; print(overhaust.__version__)"
    )
    site = Path(
        _venv_python_output(
            installed,
            "import overhaust, pathlib; print(pathlib.Path(overhaust.__file__).resolve().parents[1])",
        )
    )

    repo = tmp_path / "sample-app"
    (repo / "src").mkdir(parents=True)
    (repo / "README.md").write_text("# sample app\n", encoding="utf-8")
    (repo / "src" / "greeting.py").write_text("def greeting():\n    return 'hello sample'\n", encoding="utf-8")
    (repo / "notes.txt").write_text("alpha notes\n", encoding="utf-8")
    subprocess.check_call(["git", "init"], cwd=str(repo), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    env = os.environ.copy()
    env["HOME"] = str(home)
    env.pop("OVERHAUST_DB_PATH", None)
    env.pop("XDG_DATA_HOME", None)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONSAFEPATH", None)
    env["OVERHAUST_EMBEDDINGS"] = "0"

    init = subprocess.run(
        [str(overhaust), "init"],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert init.returncode == 0, init.stdout + "\n" + init.stderr
    assert "project id: sample-app" in init.stdout

    mcp_path = home / ".cursor" / "mcp.json"
    mcp_path.parent.mkdir(parents=True)
    unrelated = {
        "mcpServers": {
            "other-editor": {
                "command": "node",
                "args": ["keep-me.js"],
                "env": {"TOKEN": "SMOKE_OTHER_zz"},
            }
        },
        "editor": {"fontSize": 14, "formatOnSave": True},
    }
    mcp_path.write_text(json.dumps(unrelated, indent=2) + "\n", encoding="utf-8")

    live = subprocess.run(
        [str(overhaust), "connect", "cursor", "-y"],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert live.returncode == 0, live.stdout + "\n" + live.stderr
    assert "Traceback" not in live.stderr

    rule = repo / ".cursor" / "rules" / "overhaust-context.mdc"
    hooks = repo / ".cursor" / "hooks.json"
    assert rule.is_file()
    assert hooks.is_file()
    rule_text = rule.read_text(encoding="utf-8")
    assert str(repo.resolve()) in rule_text
    assert "`sample-app`" in rule_text
    assert "root_path" in rule_text
    assert "monorepo: `overhaust`" not in rule_text
    assert not (site / ".cursor" / "rules" / "overhaust-context.mdc").exists()
    assert not (site / ".cursor" / "hooks.json").exists()

    mcp = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["other-editor"] == unrelated["mcpServers"]["other-editor"]
    assert mcp["editor"] == unrelated["editor"]
    server = mcp["mcpServers"]["overhaust"]
    assert "cwd" not in server
    assert server["command"] == installed
    assert Path(server["env"]["PYTHONPATH"]).resolve() == site.resolve()
    assert Path(server["env"]["PYTHONPATH"]).resolve() != repo.resolve()

    alien = tmp_path / "alien-cwd"
    alien.mkdir()
    mcp_env = {
        "PATH": env.get("PATH", ""),
        "HOME": str(home),
        "OVERHAUST_EMBEDDINGS": "0",
        "LANG": env.get("LANG", "C.UTF-8"),
    }
    mcp_env.update({key: str(value) for key, value in (server.get("env") or {}).items()})
    payload = _mcp_handshake(
        server["command"],
        list(server["args"]),
        str(alien),
        mcp_env,
        expected_version=reported_version,
        call_tool={
            "name": "get_relevant_context",
            "arguments": {
                "root_path": str(repo.resolve()),
                "prompt": "Where is greeting defined?",
            },
        },
    )
    assert payload is not None
    assert payload.get("project_id") == "sample-app"
    relevant = payload.get("relevant_files")
    assert isinstance(relevant, list) and relevant, payload
    assert any(
        isinstance(item, dict) and "greeting.py" in str(item.get("path", ""))
        for item in relevant
    ), payload

    disconnected = subprocess.run(
        [str(overhaust), "disconnect", "cursor", "-y"],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert disconnected.returncode == 0, disconnected.stdout + "\n" + disconnected.stderr
    assert "removed" in disconnected.stdout
    assert not rule.exists()
    assert not hooks.exists()
    assert not (repo / ".cursor").exists()
    assert list(site.glob(".cursor/**")) == []
    cleaned = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "overhaust" not in cleaned.get("mcpServers", {})
    assert cleaned["mcpServers"]["other-editor"] == unrelated["mcpServers"]["other-editor"]
    assert cleaned["editor"] == unrelated["editor"]
