"""Layer 4 Cursor adapter tests. Recorded stream-json only; no live cursor-agent."""

from __future__ import annotations

import gc
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from benchmarks.layer4.adapters import require_adapter
from benchmarks.layer4.cli import build_parser, main
from benchmarks.layer4.cursor_adapter import (
    CursorAdapter,
    CursorProbe,
    CursorSessionCapture,
    prompt_sha256,
    session_from_capture,
)
from benchmarks.layer4.cursor_condition import (
    CURSOR_DEFAULT_MODEL,
    CURSOR_PERMISSIONS,
    PROMPT_CACHE_POLICY,
    CursorStateGuard,
    cursor_agent_env,
    build_cursor_command,
    prepare_session_workspace,
    scan_isolated_home_plugins,
    seed_isolated_plugin_disable,
    verify_hook_layout,
)
from benchmarks.layer4.cursor_keychain import (
    KEYCHAIN_SERVICES,
    KeychainGuard,
    compare_keychain,
    keychain_argv,
    read_keychain_items,
    reject_secret_flags,
)
from benchmarks.layer4.cursor_parse import (
    OVERHAUST_MCP_TOOL_NAMES,
    parse_stream_json,
)
import benchmarks.layer4.cursor_runner as cursor_runner

from benchmarks.layer4.cursor_runner import (
    CURSOR_CLAIM_POLICY,
    CursorRunConfig,
    default_cursor_command_runner,
    format_cursor_dry_run,
    run_cursor,
    run_cursor_preflight,
)
from benchmarks.layer4.cursor_store import inspect_session_store
from benchmarks.layer4.matrix import load_full_tasks, load_pilot_tasks, plan_matrix, preset_reps
from benchmarks.layer4.runner import (
    EXECUTION_ORDER_POLICY,
    Layer4Workspace,
    PreflightError,
    ProcessResult,
    RunConfig,
    run_pilot,
)
from benchmarks.layer4.schema import Layer4SessionResult
from benchmarks.repro import capture_repository_snapshot
from benchmarks.tasks_loader import load_task_set
from packages.integrations.interception import CONTEXT_MARKER

_DEFAULT_SECURITY_CALLS: list[list[str]] = []
_SECRET_FLAG_TOKENS = frozenset({"-w", "-g", "--password"})
# Token boundaries, not substrings. `layer4-cursor-webumqiq` contains `-w`
# and must not count. A JSON string `"-w"` or a spaced `-g` still counts.
_SECRET_FLAG_TEXT = re.compile(
    r"""(?:^|[\s"'\[,])-(?:w|g)(?:[\s"'\],]|$)"""
    r"""|(?:^|[\s"'\[,])--password(?:=|[\s"'\],]|$)"""
)


def _argv_reads_secret(argv) -> bool:
    """True when an argv element is a secret-reading flag."""
    for part in argv:
        token = os.fsdecode(part) if isinstance(part, bytes) else str(part)
        if token in _SECRET_FLAG_TOKENS or token.startswith("--password="):
            return True
    return False


def _unchanged_security(argv):
    """Metadata-only fake. Same dates on every read. Never a real `security`."""
    command = [str(part) for part in argv]
    if _argv_reads_secret(command):
        raise AssertionError("security fake was asked to read a secret")
    return ProcessResult(
        0,
        '"cdat"<timedate>=0x1  "20260101000000Z\\000"\n'
        '"mdat"<timedate>=0x1  "20260101000000Z\\000"\n',
        "",
        1,
        False,
    )


def _preflight(**kwargs):
    """Preflight with an explicit platform and fake keychain runner."""
    kwargs.setdefault("platform", "linux")
    kwargs.setdefault("security_runner", _unchanged_security)
    return run_cursor_preflight(**kwargs)


def _argv_is_security(argv) -> bool:
    if isinstance(argv, (str, bytes)):
        text = os.fsdecode(argv) if isinstance(argv, bytes) else argv
        first = text.split()[0] if text.split() else ""
    elif argv:
        first = argv[0]
        if isinstance(first, bytes):
            first = os.fsdecode(first)
        first = str(first)
    else:
        return False
    return os.path.basename(first) == "security"


@pytest.fixture(autouse=True)
def _forbid_real_security_runner(monkeypatch):
    """No Cursor test may execute the real `security` binary.

    Test-only instrumentation. Production still calls `security` on macOS
    through `default_security_runner`.
    """
    def boom(argv):
        _DEFAULT_SECURITY_CALLS.append([str(part) for part in argv])
        raise AssertionError("Cursor tests invoked the default security runner")

    def _reject_security(argv, label):
        if not _argv_is_security(argv):
            return
        if isinstance(argv, bytes):
            recorded = [os.fsdecode(argv)]
        elif isinstance(argv, str):
            recorded = [argv]
        else:
            recorded = [
                os.fsdecode(part) if isinstance(part, bytes) else str(part)
                for part in argv
            ]
        _DEFAULT_SECURITY_CALLS.append(recorded)
        raise AssertionError(f"Cursor tests invoked the real security binary via {label}")

    real_run = subprocess.run
    real_popen = subprocess.Popen
    real_check_output = subprocess.check_output

    def wrapped_run(argv, *args, **kwargs):
        _reject_security(argv, "subprocess.run")
        return real_run(argv, *args, **kwargs)

    def wrapped_popen(argv, *args, **kwargs):
        _reject_security(argv, "subprocess.Popen")
        return real_popen(argv, *args, **kwargs)

    def wrapped_check_output(argv, *args, **kwargs):
        _reject_security(argv, "subprocess.check_output")
        return real_check_output(argv, *args, **kwargs)

    monkeypatch.setattr(
        "benchmarks.layer4.cursor_keychain.default_security_runner",
        boom,
    )
    monkeypatch.setattr(subprocess, "run", wrapped_run)
    monkeypatch.setattr(subprocess, "Popen", wrapped_popen)
    monkeypatch.setattr(subprocess, "check_output", wrapped_check_output)
    original_init = KeychainGuard.__init__

    def guarded_init(self, runner=None, platform=None):
        if runner is None or platform is None:
            raise AssertionError(
                "Cursor tests must pass platform and security_runner explicitly"
            )
        original_init(self, runner, platform)

    monkeypatch.setattr(KeychainGuard, "__init__", guarded_init)
    before = len(_DEFAULT_SECURITY_CALLS)
    yield
    assert len(_DEFAULT_SECURITY_CALLS) == before


@pytest.fixture(autouse=True)
def _finalize_native_resources_before_the_next_test():
    """Close sqlite finalizers while the interpreter is still healthy.

    A full-suite run on macOS can abort at shutdown with
    `recursive_mutex lock failed` if sqlite or tokenizer objects are still
    alive after another native library (faiss, torch) has been imported.
    """
    yield
    gc.collect()


FIXTURES = Path(__file__).resolve().parent / "fixtures"
SUCCESS = (FIXTURES / "cursor_stream_success.jsonl").read_text(encoding="utf-8")
SERVER = Path(__file__).resolve().parents[2] / "services" / "mcp_server" / "server.py"


def _workspace(tmp_path: Path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "kot_generator.ts").write_text(
        "export function generateKOT(orderId: string) { return { orderId }; }\n",
        encoding="utf-8",
    )
    snapshot = capture_repository_snapshot(str(root))

    def builder(_tasks):
        return Layer4Workspace(
            root=root,
            db_path=str(tmp_path / "bench.db"),
            project_id="bench-labkot",
            snapshot=snapshot,
            snapshot_hash=snapshot["tree_hash"],
            repo_size="medium",
        )

    return builder, root, snapshot


def _hook_line() -> str:
    return json.dumps({
        "fired": True,
        "error": None,
        "context_bytes": 240,
        "context_bytes_kind": "exact",
        "estimated_context_tokens": 60,
        "estimated_context_tokens_kind": "estimated",
        "latency_ms": 18,
        "latency_ms_kind": "exact",
        "injection_mode": "cursor_session_start_additional_context",
        "project_id": "bench-labkot",
        "prompt_hash": "abc",
        "prompt_length": 40,
        "harness_session_id": "bound",
        "cursor_session_id": "sess-1",
    })


def _write_store(home: Path, session_id: str, text: str) -> None:
    directory = home / ".cursor" / "chats" / "hash" / session_id
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "meta.json").write_text("{}\n", encoding="utf-8")
    connection = sqlite3.connect(directory / "store.db")
    try:
        connection.execute("CREATE TABLE blobs (data TEXT)")
        connection.execute("INSERT INTO blobs (data) VALUES (?)", (text,))
        connection.commit()
    finally:
        connection.close()


class FakeCursor:
    def __init__(
        self,
        *,
        stream: str = SUCCESS,
        timeout: bool = False,
        fail: bool = False,
        mutate_home: Path | None = None,
        projects_state: Path | None = None,
        disable_mode: str = "new-slug",
        model_failure: str | None = None,
        store_extra: str | None = None,
    ):
        self.stream = stream
        self.timeout = timeout
        self.fail = fail
        self.mutate_home = mutate_home
        self.projects_state = projects_state
        self.disable_mode = disable_mode
        self.model_failure = model_failure
        self.store_extra = store_extra
        self.calls: list[list[str]] = []
        self.cwds: list[str] = []
        self.envs: list[dict] = []
        self.launches: list[dict] = []

    def __call__(self, command, env, cwd, timeout):
        argv = [str(part) for part in command]
        self.calls.append(argv)
        self.cwds.append(str(cwd))
        self.envs.append(dict(env))
        if "--version" in argv:
            return ProcessResult(0, "2026.09.26-dd393fe\n", "", 1, False)
        if "status" in argv:
            return ProcessResult(0, "logged in\n", "", 1, False)
        if "models" in argv or "--list-models" in argv:
            return ProcessResult(0, "gpt-5.5-medium\nGPT-5.5 272K Medium\n", "", 1, False)
        if len(argv) >= 3 and argv[1] == "mcp" and argv[2] == "list":
            if self.projects_state is not None:
                return ProcessResult(0, self._mcp_list_text(), "", 1, False)
            home = Path(env.get("HOME") or cwd)
            mcp = home / ".cursor" / "mcp.json"
            text = mcp.read_text(encoding="utf-8") if mcp.is_file() else ""
            return ProcessResult(0, text, "", 1, False)
        if len(argv) >= 3 and argv[1] == "mcp" and argv[2] == "disable":
            if self.projects_state is not None:
                self._write_disabled_slug(Path(cwd))
            return ProcessResult(0, "disabled overhaust\n", "", 1, False)
        if "-p" in argv and self.model_failure == "raise":
            raise RuntimeError("model exploded")
        if "-p" in argv and self.model_failure == "interrupt":
            raise KeyboardInterrupt()
        if "-p" not in argv:
            return ProcessResult(1, "", "unexpected command", 1, False)
        root = Path(cwd)
        hooks = root / ".cursor" / "hooks.json"
        self.launches.append({
            "command": argv,
            "cwd": cwd,
            "hooks": hooks.is_file(),
            "hooks_text": hooks.read_text(encoding="utf-8") if hooks.is_file() else "",
            "rules": (root / ".cursor" / "rules").exists(),
            "mcp": (root / ".cursor" / "mcp.json").exists(),
            "cursor_files": sorted(path.name for path in (root / ".cursor").rglob("*")) if (root / ".cursor").exists() else [],
            "prompt_file": env.get("OVERHAUST_CURSOR_PROMPT_FILE"),
            "prompt_payload": (
                json.loads(Path(env["OVERHAUST_CURSOR_PROMPT_FILE"]).read_text(encoding="utf-8"))
                if env.get("OVERHAUST_CURSOR_PROMPT_FILE")
                else None
            ),
            "session_env": env.get("OVERHAUST_CURSOR_SESSION_ID"),
            "home": env.get("HOME"),
            "db": env.get("OVERHAUST_DB_PATH"),
            "project": env.get("OVERHAUST_PROJECT_ID"),
        })
        if self.mutate_home is not None:
            path = self.mutate_home / ".cursor" / "cli-config.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["model"] = "gpt-5.5-medium"
            data["selectedModel"] = "gpt-5.5-medium"
            data["hasChangedDefaultModel"] = True
            path.write_text(json.dumps(data), encoding="utf-8")
            (self.mutate_home / ".cursor" / "agent-cli-state.json").write_text('{"mutated": true}', encoding="utf-8")
            (self.mutate_home / ".cursor" / "statsig-cache.json").write_text('{"mutated": true}', encoding="utf-8")
        prompt_file = env.get("OVERHAUST_CURSOR_PROMPT_FILE")
        debug = env.get("OVERHAUST_INTEGRATION_DEBUG_FILE")
        if prompt_file and debug:
            Path(debug).write_text(_hook_line() + "\n", encoding="utf-8")
        if env.get("HOME"):
            marker = CONTEXT_MARKER + "\n\nrelevant files"
            if prompt_file:
                body = marker
            else:
                body = "baseline session has no overhaust marker"
            if self.store_extra:
                body = body + "\n" + self.store_extra
            _write_store(Path(env["HOME"]), "sess-1", body)
        (root / "notes.txt").write_text("agent wrote this\n", encoding="utf-8")
        if self.timeout:
            return ProcessResult(None, "", "timed out", timeout * 1000, True)
        if self.fail:
            failed = SUCCESS.replace('"is_error":false', '"is_error":true').replace(
                '"subtype":"success"',
                '"subtype":"error"',
            )
            return ProcessResult(1, failed, "", 20, False)
        return ProcessResult(0, self.stream, "", 20, False)

    def _projects(self) -> Path:
        assert self.projects_state is not None
        return self.projects_state / ".cursor" / "projects"

    def _mcp_list_text(self) -> str:
        projects = self._projects()
        hidden = False
        if projects.is_dir():
            for child in projects.iterdir():
                disabled = child / "mcp-disabled.json"
                if disabled.is_file() and b"overhaust" in disabled.read_bytes():
                    hidden = True
        if hidden:
            return "gmail\nprisma\n"
        return "overhaust\nget_relevant_context\n"

    def _write_disabled_slug(self, cwd: Path) -> None:
        projects = self._projects()
        projects.mkdir(parents=True, exist_ok=True)
        session_workspace = (cwd / "src").is_dir()
        if self.disable_mode == "preexisting" and session_workspace:
            slug = projects / "user-project"
            slug.mkdir(parents=True, exist_ok=True)
            path = slug / "mcp-disabled.json"
            previous = path.read_bytes() if path.is_file() else b""
            path.write_bytes(previous + b'["overhaust"]\n')
            return
        digest = hashlib.sha256(str(cwd).encode()).hexdigest()[:12]
        slug = projects / f"slug-{digest}"
        slug.mkdir(parents=True, exist_ok=True)
        (slug / "mcp-disabled.json").write_text('["overhaust"]\n', encoding="utf-8")


def _config(tmp_path: Path, fake: FakeCursor, **overrides) -> CursorRunConfig:
    builder, _root, _snapshot = _workspace(tmp_path)
    state = tmp_path / "userhome"
    (state / ".cursor").mkdir(parents=True, exist_ok=True)
    (state / ".cursor" / "cli-config.json").write_text(json.dumps({
        "model": "user-default",
        "selectedModel": "user-default",
        "modelParameters": {"thinking": "medium"},
        "hasChangedDefaultModel": False,
        "modelSelectionHistory": ["user-default"],
        "unrelated": "keep-me",
    }), encoding="utf-8")
    (state / ".cursor" / "agent-cli-state.json").write_text('{"ok": true}', encoding="utf-8")
    (state / ".cursor" / "statsig-cache.json").write_text('{"ok": true}', encoding="utf-8")
    values = dict(
        model="gpt-5.5-medium",
        seed=1,
        results_dir=tmp_path / "results",
        cursor_bin="cursor-agent",
        isolation="isolated-home",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        command_runner=fake,
        workspace_builder=builder,
        state_home=state,
        stamp="cursor-test",
        preset="pilot",
        platform="linux",
        security_runner=_unchanged_security,
    )
    values.update(overrides)
    return CursorRunConfig(**values)


def test_adapter_init_probes_version_only():
    seen = []

    def runner(command, env, cwd, timeout):
        seen.append(list(command))
        return ProcessResult(0, "2026.09.26-dd393fe\n", "", 1, False)

    adapter = require_adapter("cursor")("cursor-agent", runner=runner)
    assert isinstance(adapter, CursorAdapter)
    assert adapter.agent_id == "cursor"
    probe = adapter.probe()
    assert probe.version == "2026.09.26-dd393fe"
    assert seen == [["cursor-agent", "--version"]]
    assert "-p" not in seen[0]


def test_stream_json_usage_tools_and_derived_sum_are_labeled():
    obs = parse_stream_json(SUCCESS)
    assert obs.model_display_name == "GPT-5.5 272K Medium"
    assert obs.session_id == "sess-1"
    assert obs.duration_ms == 1200
    assert obs.duration_api_ms == 900
    assert obs.usage == {
        "inputTokens": 451,
        "outputTokens": 80,
        "cacheReadTokens": 29696,
        "cacheWriteTokens": 12,
    }
    assert obs.tool_call_types == {"readToolCall": 1, "grepToolCall": 1}
    assert obs.read_paths == ["src/kitchen/kot_generator.ts"]
    assert len(obs.tool_invocations) == 2
    task = next(task for task in load_task_set("initial") if task.task_id == "sym_generate_kot")
    capture = _capture(stdout=SUCCESS, hook_debug=_hook_line() + "\n")
    session = session_from_capture(capture, task)
    assert session.agent_input_tokens.value == 451
    assert session.agent_input_tokens.kind == "exact"
    assert session.agent_cached_input_tokens.value == 29696
    assert session.agent_cached_input_tokens.is_exact
    assert session.agent_output_tokens.value == 80
    assert session.agent_cache_write_input_tokens.value == 12
    assert session.agent_reasoning_output_tokens.is_unavailable
    assert session.agent_total_tokens.is_unavailable
    assert session.agent_total_tokens.value is None
    derived = session.supplemental_telemetry["derived_usage_component_sum"]
    assert derived["kind"] == "DERIVED"
    assert derived["value"] == 451 + 80 + 29696 + 12
    assert derived["complete"] is True
    assert session.tool_calls.value == 2
    assert session.files_inspected.value == 1
    assert session.supplemental_telemetry["files_inspected_paths"] == ["src/kitchen/kot_generator.ts"]
    assert session.overhaust_context_tokens.is_estimated
    assert session.overhaust_context_bytes.value == 240
    assert session.overhaust_retrieval_latency_ms.is_unavailable
    assert session.correctness is True
    assert session.evidence_score is not None
    assert session.primary_metric_status == "complete"
    round_trip = Layer4SessionResult.from_dict(session.to_dict())
    assert round_trip.agent_input_tokens.value == 451
    assert round_trip.agent_cached_input_tokens.value == 29696
    assert "total_tokens" not in (round_trip.agent_total_tokens.source)


def test_missing_usage_is_unavailable_not_zero():
    text = SUCCESS.replace(
        '"usage":{"inputTokens":451,"outputTokens":80,"cacheReadTokens":29696,"cacheWriteTokens":12}',
        '"usage":{"inputTokens":451,"outputTokens":80}',
    )
    task = next(task for task in load_task_set("initial") if task.task_id == "sym_generate_kot")
    session = session_from_capture(_capture(stdout=text, hook_debug=_hook_line() + "\n"), task)
    assert session.agent_input_tokens.value == 451
    assert session.agent_cached_input_tokens.is_unavailable
    assert session.agent_cached_input_tokens.value is None
    assert session.agent_cache_write_input_tokens.is_unavailable
    assert session.primary_metric_status == "partial"
    derived = session.supplemental_telemetry["derived_usage_component_sum"]
    assert derived["value"] is None
    assert derived["complete"] is False
    assert derived["partial_sum"] == 451 + 80


def test_reported_zero_cache_read_stays_exact_zero():
    text = SUCCESS.replace('"cacheReadTokens":29696', '"cacheReadTokens":0')
    obs = parse_stream_json(text)
    assert obs.usage["cacheReadTokens"] == 0


def test_mcp_tool_names_match_the_production_server():
    source = SERVER.read_text(encoding="utf-8")
    for name in OVERHAUST_MCP_TOOL_NAMES:
        assert f'name="{name}"' in source


def test_store_marker_and_unreadable_store(tmp_path: Path):
    home = tmp_path / "home"
    _write_store(home, "sess-1", CONTEXT_MARKER + "\ncontext")
    found = inspect_session_store([home], "sess-1")
    assert found.parseable is True
    assert found.verification == "store+hook"
    assert found.marker_present is True
    assert found.overhaust_tools == []

    catalog = home / ".cursor" / "chats" / "hash" / "sess-2"
    catalog.mkdir(parents=True)
    connection = sqlite3.connect(catalog / "store.db")
    try:
        connection.execute("CREATE TABLE blobs (data TEXT)")
        connection.execute(
            "INSERT INTO blobs (data) VALUES (?)",
            (CONTEXT_MARKER + '\n{"name": "get_relevant_context", "server": "overhaust"}',),
        )
        connection.commit()
    finally:
        connection.close()
    tools = inspect_session_store([home], "sess-2")
    assert "get_relevant_context" in tools.overhaust_tools
    assert "server:overhaust" in tools.overhaust_tools

    broken = home / ".cursor" / "chats" / "hash" / "sess-3"
    broken.mkdir(parents=True)
    (broken / "store.db").write_text("this is not sqlite", encoding="utf-8")
    missed = inspect_session_store([home], "sess-3")
    assert missed.parseable is False
    assert missed.verification == "hook-log-only"
    absent = inspect_session_store([home], "missing-session")
    assert absent.verification == "hook-log-only"


def test_condition_separation_and_cli_config_restore(tmp_path: Path):
    state = tmp_path / "userhome"
    fake = FakeCursor(mutate_home=state)
    # state dir is created by _config; point mutate at that same path.
    report = run_cursor(_config(tmp_path, fake, state_home=state))
    assert report["recorded_session_count"] == 10
    assert report["dropped_session_count"] == 0
    assert report["planned_session_count"] == 10
    launches = fake.launches
    assert len(launches) == 10
    baseline = [item for item in launches if not item["hooks"]]
    over = [item for item in launches if item["hooks"]]
    assert len(baseline) == 5 and len(over) == 5
    for item in baseline:
        assert item["rules"] is False
        assert item["mcp"] is False
        assert item["cursor_files"] == []
        assert item["prompt_file"] is None
        assert item["home"]
        assert "test-cursor-key" not in item["home"]
    for item in over:
        assert item["rules"] is False
        assert item["mcp"] is False
        assert item["cursor_files"] == ["hooks.json"]
        assert "overhaust_cursor_session_start_hook.py" in item["hooks_text"]
        assert "overhaust_user_prompt_hook.py" not in item["hooks_text"]
        assert item["prompt_file"]
        payload = item["prompt_payload"]
        assert payload["harness_session_id"] == item["session_env"]
        assert payload["prompt"]
        assert item["session_env"] not in (item.get("command") or [])
    commands = {item["command"][-1] for item in launches}
    assert len({tuple(item["command"][:-1]) for item in launches}) == 1
    assert "--trust" in launches[0]["command"]
    assert "--force" not in launches[0]["command"]
    assert "-p" in launches[0]["command"]
    assert not any(call[1:3] == ["mcp", "disable"] for call in fake.calls)
    forbidden_cwd = {state.resolve(), Path.home().resolve()}
    assert all(Path(cwd).resolve() not in forbidden_cwd for cwd in fake.cwds)
    assert commands
    for session in report["sessions"]:
        assert session["agent"] == "cursor"
        if session["condition"] == "overhaust":
            assert session["integration_path"] == "cursor_session_start_hook"
            assert session["context_injected"] is True
            assert session["supplemental_telemetry"]["injection_verification"] == "store+hook"
            assert session["valid"] is True
        else:
            assert session["integration_path"] == "none"
            assert session["hook_fired"] is False
            assert session["valid"] is True
        assert "notes.txt" in session["files_changed_paths"]
        assert ".cursor/hooks.json" not in session["files_changed_paths"]
        assert session["files_changed"]["value"] == 1
        assert session["files_changed"]["kind"] == "exact"
    restored = json.loads((state / ".cursor" / "cli-config.json").read_text(encoding="utf-8"))
    assert restored["model"] == "user-default"
    assert restored["selectedModel"] == "user-default"
    assert restored["hasChangedDefaultModel"] is False
    assert restored["unrelated"] == "keep-me"
    assert json.loads((state / ".cursor" / "agent-cli-state.json").read_text(encoding="utf-8")) == {"ok": True}
    assert report["state_restore"]["model_keys_restored"] is True
    assert report["state_restore"]["files_restored"] is True
    md = Path(report["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert PROMPT_CACHE_POLICY in md
    assert CURSOR_CLAIM_POLICY in md
    assert "hook-log-only" in md or "store+hook" in md
    assert "Do not compare" in md
    assert Path(report["_output_paths"]["json"]).name.startswith("layer4-cursor-")


def test_mcp_violation_marks_the_session_invalid_and_stops_the_run(tmp_path: Path):
    stream = SUCCESS.replace(
        '"grepToolCall":{"args":{"pattern":"generateKOT","path":"src"}}',
        '"mcpToolCall":{"args":{"server":"overhaust","toolName":"get_relevant_context","name":"get_relevant_context"}}',
    )
    for condition in ("baseline", "overhaust"):
        state = tmp_path / "userhome"
        fake = FakeCursor(stream=stream, mutate_home=state)
        report = run_cursor(_config(
            tmp_path,
            fake,
            state_home=state,
            conditions=[condition],
            stamp=f"mcp-stop-{condition}",
            results_dir=tmp_path / f"results-{condition}",
        ))
        assert report["planned_session_count"] == 5
        assert report["recorded_session_count"] == 1
        assert report["dropped_session_count"] == 4
        assert len(fake.launches) == 1
        assert report["stopped_early"] is True
        assert report["stopped_at_session"] == report["sessions"][0]["session_id"]
        assert "Neither condition may have the OverHaust MCP" in report["stop_reason"]
        session = report["sessions"][0]
        assert session["condition"] == condition
        assert session["outcome"] == "invalid"
        assert session["valid"] is False
        assert "overhaust_mcp_tool_called" in session["invalid_reasons"]
        assert session["agent_input_tokens"]["value"] == 451
        assert Path(report["_output_paths"]["json"]).is_file()
        restored = json.loads((state / ".cursor" / "cli-config.json").read_text(encoding="utf-8"))
        assert restored["model"] == "user-default"
        assert report["state_restore"]["files_restored"] is True
        assert report["state_restore"]["mcp_json_byte_identical"] is True
        md = Path(report["_output_paths"]["md"]).read_text(encoding="utf-8")
        assert "Stopped early" in md


def test_mcp_catalog_marks_the_session_invalid_and_stops_the_run(tmp_path: Path):
    catalog = '{"name": "get_relevant_context", "serverName": "overhaust"}'
    for condition in ("baseline", "overhaust"):
        state = tmp_path / "userhome"
        fake = FakeCursor(store_extra=catalog, mutate_home=state)
        report = run_cursor(_config(
            tmp_path,
            fake,
            state_home=state,
            conditions=[condition],
            stamp=f"mcp-catalog-{condition}",
            results_dir=tmp_path / f"catalog-{condition}",
        ))
        assert report["recorded_session_count"] == 1
        assert report["dropped_session_count"] == 4
        assert len(fake.launches) == 1
        assert report["stopped_early"] is True
        session = report["sessions"][0]
        assert session["condition"] == condition
        assert session["valid"] is False
        assert "overhaust_mcp_tool_available" in session["invalid_reasons"]
        assert "overhaust_mcp_tool_called" not in session["invalid_reasons"]
        assert Path(report["_output_paths"]["json"]).is_file()
        assert report["state_restore"]["mcp_json_byte_identical"] is True
        restored = json.loads((state / ".cursor" / "cli-config.json").read_text(encoding="utf-8"))
        assert restored["model"] == "user-default"


def test_timeout_and_failed_sessions_stay_in_the_dataset(tmp_path: Path):
    timeout = FakeCursor(timeout=True)
    timed = run_cursor(_config(tmp_path, timeout, conditions=["baseline"], stamp="timeout"))
    assert timed["recorded_session_count"] == 5
    assert all(session["timed_out"] is True for session in timed["sessions"])
    assert all(session["outcome"] == "error" for session in timed["sessions"])
    assert all(session["valid"] is True for session in timed["sessions"])
    assert timed["cache_analysis"]["by_task_condition"]

    failed = FakeCursor(fail=True)
    report = run_cursor(_config(
        tmp_path,
        failed,
        conditions=["overhaust"],
        stamp="failed",
        results_dir=tmp_path / "failed-results",
    ))
    assert report["dropped_session_count"] == 0
    assert any(session["outcome"] == "failed" for session in report["sessions"])
    assert all(session["valid"] is True for session in report["sessions"])
    assert any(session["correctness"] is True for session in report["sessions"])
    means = report["cache_analysis"]["by_task_condition"]
    assert means
    assert all(row["n_sessions"] == 1 for row in means)


def test_fixture_with_cursor_rules_is_rejected(tmp_path: Path):
    builder, root, _snapshot = _workspace(tmp_path)
    rules = root / ".cursor" / "rules"
    rules.mkdir(parents=True)
    (rules / "overhaust-context.mdc").write_text("alwaysApply: true\n", encoding="utf-8")
    # Rebuild the snapshot so the planted rules are part of the fixture the
    # preparer sees, which it must reject.
    snapshot = capture_repository_snapshot(str(root))

    def planted(_tasks):
        return Layer4Workspace(
            root=root,
            db_path=str(tmp_path / "bench.db"),
            project_id="bench-labkot",
            snapshot=snapshot,
            snapshot_hash=snapshot["tree_hash"],
            repo_size="medium",
        )

    fake = FakeCursor()
    report = run_cursor(_config(tmp_path, fake, workspace_builder=planted, conditions=["baseline"]))
    assert fake.launches == []
    assert report["recorded_session_count"] == 5
    assert all("hook_layout_mismatch" in session["invalid_reasons"] for session in report["sessions"])


def test_prepare_workspace_hooks_only_on_overhaust(tmp_path: Path):
    _builder, root, snapshot = _workspace(tmp_path)
    command = 'python3 "/repo/scripts/integrations/overhaust_cursor_session_start_hook.py"'
    baseline = prepare_session_workspace(
        root, snapshot, tmp_path / "base", condition="baseline", hook_command=command,
    )
    over = prepare_session_workspace(
        root, snapshot, tmp_path / "over", condition="overhaust", hook_command=command,
    )
    assert baseline.layout.ok
    assert not (baseline.root / ".cursor").exists()
    assert over.layout.ok
    checked = verify_hook_layout(over.root, condition="overhaust", hook_command=command)
    assert checked.ok
    assert checked.events == ["sessionStart"]
    data = json.loads((over.root / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
    assert list(data["hooks"]) == ["sessionStart"]


def test_cli_config_guard_restores_model_keys_after_mutation(tmp_path: Path):
    home = tmp_path / "home"
    cursor = home / ".cursor"
    cursor.mkdir(parents=True)
    original = {
        "model": "user-default",
        "selectedModel": "user-default",
        "modelParameters": {"a": 1},
        "hasChangedDefaultModel": False,
        "modelSelectionHistory": ["user-default"],
    }
    (cursor / "cli-config.json").write_text(json.dumps(original), encoding="utf-8")
    (cursor / "agent-cli-state.json").write_text("{}", encoding="utf-8")
    (cursor / "statsig-cache.json").write_text("{}", encoding="utf-8")
    guard = CursorStateGuard(home)
    guard.snapshot()
    mutated = dict(original)
    mutated["model"] = "gpt-5.5-medium"
    mutated["hasChangedDefaultModel"] = True
    (cursor / "cli-config.json").write_text(json.dumps(mutated), encoding="utf-8")
    (cursor / "statsig-cache.json").write_text('{"changed": true}', encoding="utf-8")
    restored = guard.restore()
    assert restored["model_keys_restored"] is True
    assert restored["files_restored"] is True
    assert json.loads((cursor / "cli-config.json").read_text(encoding="utf-8"))["model"] == "user-default"


def test_dry_run_prints_plan_and_launches_nothing(tmp_path: Path):
    fake = FakeCursor()

    def explode(*_args, **_kwargs):
        raise AssertionError("dry run launched cursor-agent")

    report = run_cursor(_config(tmp_path, fake, dry_run=True, command_runner=explode, cursor_bin="cursor-agent-missing"))
    assert report["mode"] == "dry_run"
    assert report["planned_session_count"] == 10
    assert report["recorded_session_count"] == 0
    assert report["model_requested"] == CURSOR_DEFAULT_MODEL
    assert report["isolation"] == "isolated-home"
    assert report["integration_mode"] == "cursor_session_start_hook"
    assert report["snapshot_hash"]
    text = format_cursor_dry_run(report)
    assert "Launching nothing" in text
    assert "fixture_hash:" in text
    assert "commit:" in text
    assert "isolation: isolated-home" in text
    assert "agent_input_tokens: EXACT|UNAVAILABLE" in text
    assert "agent_reasoning_output_tokens: UNAVAILABLE" in text
    assert "derived_usage_component_sum: DERIVED" in text
    assert "overhaust_context_tokens: ESTIMATED|UNAVAILABLE" in text
    assert PROMPT_CACHE_POLICY in text
    assert fake.calls == []
    again = run_cursor(_config(
        tmp_path,
        fake,
        dry_run=True,
        command_runner=explode,
        results_dir=tmp_path / "other",
        stamp="cursor-test-2",
    ))
    assert [row["session_id"] for row in report["planned_execution_order"]] == [
        row["session_id"] for row in again["planned_execution_order"]
    ]
    pairs = [row["pair_id"] for row in report["planned_execution_order"]]
    assert pairs[0::2] == pairs[1::2]


def test_full_preset_matches_shared_pair_order_and_codex_pilot_stays_eight(tmp_path: Path):
    fake = FakeCursor()
    full = run_cursor(_config(tmp_path, fake, preset="full", dry_run=True, command_runner=lambda *a, **k: (_ for _ in ()).throw(AssertionError("launched"))))
    expected = plan_matrix(load_full_tasks(), reps=2, seed=1)
    assert full["planned_session_count"] == 20
    assert [row["session_id"] for row in full["planned_execution_order"]] == [plan.session_id for plan in expected]
    codex_pilot = plan_matrix(load_pilot_tasks(), reps=preset_reps("pilot"), seed=1)
    assert len(codex_pilot) == 8
    cursor_pilot = plan_matrix(load_full_tasks(), reps=1, seed=1)
    assert len(cursor_pilot) == 10


def test_codex_dry_run_is_unchanged(tmp_path: Path):
    tasks = load_pilot_tasks()
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    snapshot = capture_repository_snapshot(str(root))

    def builder(_tasks):
        return Layer4Workspace(
            root=root,
            db_path=str(tmp_path / "bench.db"),
            project_id=tasks[0].project_id,
            snapshot=snapshot,
            snapshot_hash=snapshot["tree_hash"],
            repo_size="medium",
        )

    report = run_pilot(RunConfig(
        dry_run=True,
        results_dir=tmp_path / "results",
        env={},
        command_runner=lambda *a, **k: (_ for _ in ()).throw(AssertionError("codex launched")),
        workspace_builder=builder,
        stamp="codex-still",
    ))
    assert report["agent"] == "codex"
    assert report["planned_session_count"] == 8
    assert report["schema_version"] == "layer4-run-v2"


def test_preflight_checks_isolation_without_a_model_session(tmp_path: Path):
    fake = FakeCursor()
    state = tmp_path / "userhome"
    state.mkdir()
    report = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=fake,
    )
    assert report["model_session_launched"] is False
    assert report["selected_usable"] is True
    assert report["isolated_home"]["usable"] is True
    assert report["isolated_home"]["checked"] is True
    assert report["mcp_toggle"]["checked"] is False
    assert report["cli_present"] is True
    assert report["model_listed"] is True
    assert all("-p" not in call for call in fake.calls)
    assert not any(call[1:3] == ["mcp", "disable"] for call in fake.calls)
    forbidden_cwd = {state.resolve(), Path.home().resolve()}
    assert all(Path(cwd).resolve() not in forbidden_cwd for cwd in fake.cwds)

    seen = []

    def ignores_home(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        seen.append((argv, str(cwd)))
        if "--version" in argv:
            return ProcessResult(0, "2026.09.26-dd393fe\n", "", 1, False)
        if "models" in argv:
            return ProcessResult(0, "gpt-5.5-medium\n", "", 1, False)
        if "mcp" in argv and "list" in argv:
            return ProcessResult(0, "overhaust\nget_relevant_context\n", "", 1, False)
        if "mcp" in argv and "disable" in argv:
            return ProcessResult(0, "", "", 1, False)
        return ProcessResult(0, "", "", 1, False)

    blocked = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=ignores_home,
    )
    assert blocked["isolated_home"]["usable"] is False
    assert blocked["mcp_toggle"]["checked"] is False
    assert blocked["selected_usable"] is False
    assert not any(argv[1:3] == ["mcp", "disable"] for argv, _cwd in seen)
    assert all(Path(cwd).resolve() not in forbidden_cwd for _argv, cwd in seen)


def test_cli_dry_run_and_preflight_flags(tmp_path: Path, monkeypatch, capsys):
    tasks = load_full_tasks()
    builder, _root, _snapshot = _workspace(tmp_path)
    monkeypatch.setattr("benchmarks.layer4.cursor_runner.build_fixture_workspace", builder)
    results = tmp_path / "cli-results"
    code = main([
        "--agent", "cursor",
        "--dry-run",
        "--preset", "pilot",
        "--results-dir", str(results),
        "--seed", "1",
        "--isolation", "mcp-toggle",
        "--cursor-bin", "cursor-agent",
    ])
    assert code == 0
    out = capsys.readouterr().out
    assert "Launching nothing" in out
    assert "planned 10 sessions, launched 0." in out
    assert "model: gpt-5.5-medium" in out
    assert "isolation: mcp-toggle" in out
    assert PROMPT_CACHE_POLICY in out
    report = json.loads(next(results.glob("layer4-cursor-*.json")).read_text(encoding="utf-8"))
    assert report["planned_session_count"] == 10
    assert report["agent"] == "cursor"
    assert "cacheReadTokens is not included in inputTokens" in report["token_accounting_note"]

    seen_timeouts = []

    def fake_preflight(**kwargs):
        assert kwargs["isolation"] == "isolated-home"
        assert kwargs["model"] == "gpt-5.5-medium"
        seen_timeouts.append(kwargs["probe_timeout_s"])
        return {
            "selected_usable": False,
            "model_session_launched": False,
            "isolation_requested": kwargs["isolation"],
        }

    monkeypatch.setattr("benchmarks.layer4.cursor_runner.run_cursor_preflight", fake_preflight)
    code = main([
        "--agent", "cursor",
        "--preflight",
        "--isolation", "isolated-home",
        "--model", "gpt-5.5-medium",
    ])
    assert code == 2
    printed = json.loads(capsys.readouterr().out)
    assert printed["model_session_launched"] is False
    assert seen_timeouts == [120]

    code = main([
        "--agent", "cursor",
        "--preflight",
        "--probe-timeout", "45",
        "--isolation", "isolated-home",
    ])
    assert code == 2
    assert seen_timeouts[-1] == 45
    capsys.readouterr()

    code = main(["--preflight", "--dry-run", "--results-dir", str(tmp_path / "nope")])
    assert code == 2
    code = main(["--probe-timeout", "30", "--dry-run", "--results-dir", str(tmp_path / "codex-probe")])
    assert code == 2
    assert "--probe-timeout is only valid with --agent cursor" in capsys.readouterr().err
    code = main(["--agent", "cursor", "--preflight", "--probe-timeout", "0"])
    assert code == 2
    assert "--probe-timeout must be >= 1" in capsys.readouterr().err

    def stopped_run(_config):
        return {
            "mode": "pilot",
            "recorded_session_count": 1,
            "dropped_session_count": 9,
            "stopped_early": True,
            "stop_reason": "OverHaust MCP tool was available or called.",
            "state_restore": {"model_keys_restored": True, "files_restored": True},
            "_output_paths": {"json": "report.json", "md": "report.md"},
        }

    monkeypatch.setattr("benchmarks.layer4.cursor_runner.run_cursor", stopped_run)
    code = main([
        "--agent", "cursor",
        "--results-dir", str(tmp_path / "stopped"),
        "--cursor-bin", "cursor-agent",
    ])
    assert code == 2
    assert "OverHaust MCP tool was available or called." in capsys.readouterr().err


def _assert_cwd_is_throwaway(fake: FakeCursor, state: Path) -> None:
    forbidden = {state.resolve(), Path.home().resolve()}
    assert fake.cwds
    assert all(Path(cwd).resolve() not in forbidden for cwd in fake.cwds)


def test_preflight_probes_only_the_selected_isolation(tmp_path: Path):
    state = tmp_path / "userhome"
    state.mkdir()
    kept = state / ".cursor" / "projects" / "user-project"
    kept.mkdir(parents=True)
    (kept / "keep.txt").write_text("leave-me\n", encoding="utf-8")
    home_fake = FakeCursor()
    home = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=home_fake,
    )
    assert home["selected_usable"] is True
    assert home["isolated_home"]["checked"] is True
    assert home["mcp_toggle"]["checked"] is False
    assert not any(call[1:3] == ["mcp", "disable"] for call in home_fake.calls)
    _assert_cwd_is_throwaway(home_fake, state)
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"

    toggle_fake = FakeCursor(projects_state=state)
    toggled = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="mcp-toggle",
        model="gpt-5.5-medium",
        state_home=state,
        runner=toggle_fake,
    )
    assert toggled["selected_usable"] is True
    assert toggled["mcp_toggle"]["checked"] is True
    assert toggled["isolated_home"]["checked"] is False
    disables = [call for call in toggle_fake.calls if call[1:3] == ["mcp", "disable"]]
    lists = [call for call in toggle_fake.calls if call[1:3] == ["mcp", "list"]]
    assert disables == [["cursor-agent", "mcp", "disable", "overhaust"]]
    assert lists == [["cursor-agent", "mcp", "list"]]
    assert not any("layer4-home-sentinel" in "".join(call) for call in toggle_fake.calls)
    _assert_cwd_is_throwaway(toggle_fake, state)
    projects = state / ".cursor" / "projects"
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"
    assert not (kept / "mcp-disabled.json").exists()


def test_mcp_toggle_disables_per_workspace_and_cleans_created_slugs(tmp_path: Path):
    state = tmp_path / "userhome"
    kept = state / ".cursor" / "projects" / "user-project"
    kept.mkdir(parents=True)
    (kept / "keep.txt").write_text("leave-me\n", encoding="utf-8")
    fake = FakeCursor(projects_state=state)
    report = run_cursor(_config(
        tmp_path,
        fake,
        state_home=state,
        isolation="mcp-toggle",
    ))
    assert report["recorded_session_count"] == 10
    launches = fake.launches
    assert len(launches) == 10
    assert sum(1 for item in launches if item["hooks"]) == 5
    assert sum(1 for item in launches if not item["hooks"]) == 5
    disable_cwds = [
        cwd for argv, cwd in zip(fake.calls, fake.cwds) if argv[1:3] == ["mcp", "disable"]
    ]
    list_cwds = [
        cwd for argv, cwd in zip(fake.calls, fake.cwds) if argv[1:3] == ["mcp", "list"]
    ]
    # One preflight pair, then one pair per session. No extra mcp calls.
    assert len(disable_cwds) == 11
    assert len(list_cwds) == 11
    launch_cwds = [item["cwd"] for item in launches]
    assert disable_cwds[1:] == launch_cwds
    assert list_cwds[1:] == launch_cwds
    _assert_cwd_is_throwaway(fake, state)
    projects = state / ".cursor" / "projects"
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"
    assert report["mcp_cleanup"]["cleanup_verified"] is True
    for session in report["sessions"]:
        evidence = session["supplemental_telemetry"]["isolation_evidence"]
        assert evidence["applied"] is True
        assert evidence["overhaust_listed"] is False
        assert evidence["cleanup_verified"] is True
        assert evidence["refused_preexisting_slugs"] == []
        assert evidence["created_slugs"]
        assert evidence["removed_slugs"] == evidence["created_slugs"]
        assert session["valid"] is True
        assert "user-project" not in evidence["created_slugs"]


def test_mcp_toggle_refuses_preexisting_project_slugs(tmp_path: Path):
    state = tmp_path / "userhome"
    kept = state / ".cursor" / "projects" / "user-project"
    kept.mkdir(parents=True)
    (kept / "keep.txt").write_text("leave-me\n", encoding="utf-8")
    fake = FakeCursor(projects_state=state, disable_mode="preexisting")
    report = run_cursor(_config(
        tmp_path,
        fake,
        state_home=state,
        isolation="mcp-toggle",
        conditions=["baseline"],
    ))
    assert report["recorded_session_count"] == 5
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"
    assert kept.is_dir()
    disabled = (kept / "mcp-disabled.json").read_bytes()
    assert b"overhaust" in disabled
    projects = state / ".cursor" / "projects"
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert report["mcp_cleanup"]["cleanup_verified"] is False
    for session in report["sessions"]:
        evidence = session["supplemental_telemetry"]["isolation_evidence"]
        assert evidence["refused_preexisting_slugs"] == ["user-project"]
        assert evidence["removed_slugs"] == []
        assert session["valid"] is False
        assert "mcp_toggle_preexisting_slug" in session["invalid_reasons"]
        assert "user-project" not in (evidence.get("created_slugs") or [])


def test_mcp_toggle_cleans_up_when_the_model_command_fails(tmp_path: Path):
    state = tmp_path / "userhome"
    kept = state / ".cursor" / "projects" / "user-project"
    kept.mkdir(parents=True)
    (kept / "keep.txt").write_text("leave-me\n", encoding="utf-8")
    fake = FakeCursor(projects_state=state, model_failure="raise")
    report = run_cursor(_config(
        tmp_path,
        fake,
        state_home=state,
        isolation="mcp-toggle",
        conditions=["baseline"],
    ))
    assert report["recorded_session_count"] == 5
    assert fake.launches == []
    projects = state / ".cursor" / "projects"
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert not (kept / "mcp-disabled.json").exists()
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"
    assert report["mcp_cleanup"]["cleanup_verified"] is True
    for session in report["sessions"]:
        evidence = session["supplemental_telemetry"]["isolation_evidence"]
        assert evidence["cleanup_verified"] is True
        assert evidence["overhaust_listed"] is False
        assert session["valid"] is True
        assert session["outcome"] == "error"
        assert "model exploded" in (session["error"] or "")

    interrupt = FakeCursor(projects_state=state, model_failure="interrupt")
    with pytest.raises(KeyboardInterrupt):
        run_cursor(_config(
            tmp_path,
            interrupt,
            state_home=state,
            isolation="mcp-toggle",
            conditions=["baseline"],
            stamp="cursor-interrupt",
        ))
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert not (kept / "mcp-disabled.json").exists()
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"


def _mutate_cursor_state(state: Path, command) -> None:
    argv = [str(part) for part in command]
    cursor = state / ".cursor"
    cursor.mkdir(parents=True, exist_ok=True)
    config = cursor / "cli-config.json"
    data = json.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
    data["model"] = "mutated-by-" + (argv[1] if len(argv) > 1 else "cmd")
    config.write_text(json.dumps(data), encoding="utf-8")
    (cursor / "agent-cli-state.json").write_text('{"mutated": true}', encoding="utf-8")
    (cursor / "statsig-cache.json").write_text('{"mutated": true}', encoding="utf-8")
    (cursor / "mcp.json").write_text('{"mcpServers": {"mutated": {}}}', encoding="utf-8")
    if any(part in argv for part in ("--version", "status", "models", "mcp")):
        projects = cursor / "projects"
        projects.mkdir(parents=True, exist_ok=True)
        slug = projects / ("slug-" + hashlib.sha256(" ".join(argv).encode()).hexdigest()[:8])
        slug.mkdir(exist_ok=True)
        (slug / "mcp-disabled.json").write_text('["overhaust"]\n', encoding="utf-8")


def test_preflight_restores_cursor_state_and_new_slugs(tmp_path: Path):
    state = tmp_path / "userhome"
    cursor = state / ".cursor"
    cursor.mkdir(parents=True)
    original_mcp = '{"mcpServers": {"gmail": {}}}\n'
    (cursor / "cli-config.json").write_text(
        json.dumps({"model": "user-default", "selectedModel": "user-default"}),
        encoding="utf-8",
    )
    (cursor / "agent-cli-state.json").write_text('{"ok": true}', encoding="utf-8")
    (cursor / "statsig-cache.json").write_text('{"ok": true}', encoding="utf-8")
    (cursor / "mcp.json").write_text(original_mcp, encoding="utf-8")
    kept = cursor / "projects" / "user-project"
    kept.mkdir(parents=True)
    (kept / "keep.txt").write_text("leave-me\n", encoding="utf-8")

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        assert Path(cwd).resolve() != state.resolve()
        assert Path(cwd).resolve() != Path.home().resolve()
        _mutate_cursor_state(state, command)
        if "--version" in argv:
            return ProcessResult(0, "2026.09.26-dd393fe\n", "", 1, False)
        if "models" in argv:
            return ProcessResult(0, "gpt-5.5-medium\n", "", 1, False)
        if "mcp" in argv and "list" in argv:
            return ProcessResult(0, "layer4-home-sentinel\n", "", 1, False)
        return ProcessResult(0, "", "", 1, False)

    report = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=runner,
    )
    assert report["mcp_json_byte_identical"] is True
    assert report["state_restore"]["files_restored"] is True
    assert report["state_restore"]["mcp_json_byte_identical"] is True
    assert (cursor / "mcp.json").read_text(encoding="utf-8") == original_mcp
    assert json.loads((cursor / "cli-config.json").read_text(encoding="utf-8"))["model"] == "user-default"
    assert json.loads((cursor / "agent-cli-state.json").read_text(encoding="utf-8")) == {"ok": True}
    projects = cursor / "projects"
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"
    assert report["preflight_projects_cleanup"]["cleanup_verified"] is True
    assert not any(call for call in report["preflight_projects_cleanup"]["removed_slugs"] if call == "user-project")

    def boom(command, env, cwd, timeout):
        _mutate_cursor_state(state, command)
        argv = [str(part) for part in command]
        if "--version" in argv:
            return ProcessResult(0, "2026.09.26-dd393fe\n", "", 1, False)
        raise RuntimeError("models exploded")

    with pytest.raises(RuntimeError, match="models exploded"):
        _preflight(
            binary="cursor-agent",
            env={"CURSOR_API_KEY": "test-cursor-key"},
            isolation="isolated-home",
            model="gpt-5.5-medium",
            state_home=state,
            runner=boom,
        )
    assert (cursor / "mcp.json").read_text(encoding="utf-8") == original_mcp
    assert json.loads((cursor / "cli-config.json").read_text(encoding="utf-8"))["model"] == "user-default"
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"


def test_isolated_home_preflight_treats_a_real_projects_slug_as_not_honoring_home(tmp_path: Path):
    state = tmp_path / "userhome"
    cursor = state / ".cursor"
    cursor.mkdir(parents=True)
    (cursor / "mcp.json").write_text("{}\n", encoding="utf-8")
    kept = cursor / "projects" / "user-project"
    kept.mkdir(parents=True)
    (kept / "keep.txt").write_text("leave-me\n", encoding="utf-8")

    def ignores_home(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if "--version" in argv:
            return ProcessResult(0, "2026.09.26-dd393fe\n", "", 1, False)
        if "models" in argv:
            return ProcessResult(0, "gpt-5.5-medium\n", "", 1, False)
        if "mcp" in argv and "list" in argv:
            leaked = cursor / "projects" / "ignored-home"
            leaked.mkdir(parents=True, exist_ok=True)
            (leaked / "mcp-disabled.json").write_text("[]\n", encoding="utf-8")
            return ProcessResult(0, "layer4-home-sentinel\n", "", 1, False)
        return ProcessResult(0, "", "", 1, False)

    report = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=ignores_home,
    )
    assert report["isolated_home"]["usable"] is False
    assert report["isolated_home"]["wrote_real_projects_slug"] is True
    assert report["selected_usable"] is False
    assert report["mcp_json_byte_identical"] is True
    projects = cursor / "projects"
    assert sorted(path.name for path in projects.iterdir()) == ["user-project"]
    assert (kept / "keep.txt").read_text(encoding="utf-8") == "leave-me\n"
    assert not (projects / "ignored-home").exists()


_KEYCHAIN_SECRET = "keychain-secret-must-not-leak"


def _security_stdout(mdat: str, *, present: bool = True) -> str:
    if not present:
        return ""
    return (
        '"acct"<blob>="cursor-user"\n'
        '"svce"<blob>="cursor-access-token"\n'
        f'"cdat"<timedate>=0x1  "20260101000000Z\\000"\n'
        f'"mdat"<timedate>=0x1  "{mdat}\\000"\n'
        f"password: {_KEYCHAIN_SECRET}\n"
    )


class FakeSecurity:
    """Metadata-only stand-in for `security`. Never accepts -w or -g."""

    def __init__(self, *, mutate_on_call: int | None = None, absent_then_present: bool = False):
        self.counts: dict[str, int] = {}
        self.argvs: list[list[str]] = []
        self.mutate_on_call = mutate_on_call
        self.absent_then_present = absent_then_present

    def __call__(self, argv):
        command = [str(part) for part in argv]
        self.argvs.append(command)
        assert not _argv_reads_secret(command)
        service = command[command.index("-s") + 1]
        n = self.counts.get(service, 0)
        self.counts[service] = n + 1
        if self.absent_then_present and n == 0:
            return ProcessResult(44, "", "The specified item could not be found in the keychain.", 1, False)
        mdat = "20260202010101Z" if self.mutate_on_call is not None and n == self.mutate_on_call else "20260101000000Z"
        return ProcessResult(0, _security_stdout(mdat), "", 1, False)


def _string_argvs(value):
    """Lists whose elements are all strings. Those are argv candidates."""
    found = []
    if isinstance(value, (list, tuple)):
        if all(isinstance(part, (str, bytes)) for part in value):
            found.append(value)
        else:
            for part in value:
                found.extend(_string_argvs(part))
    elif isinstance(value, dict):
        for part in value.values():
            found.extend(_string_argvs(part))
    return found


def _assert_no_secret(payload, argvs=()) -> None:
    """Secret values stay absent. Flags are argv tokens, not substrings.

    A temp directory such as ``/tmp/layer4-cursor-wabc123`` contains ``-w``
    and must pass. An argv element equal to ``-w``, ``-g``, or
    ``--password`` (or starting with ``--password=``) fails. Prose is checked
    with the same token boundaries.
    """
    text = json.dumps(payload)
    assert _KEYCHAIN_SECRET not in text
    assert _SECRET_FLAG_TEXT.search(text) is None
    for argv in list(argvs) + _string_argvs(payload):
        for part in argv:
            token = os.fsdecode(part) if isinstance(part, bytes) else str(part)
            assert _KEYCHAIN_SECRET not in token
        assert not _argv_reads_secret(argv)


def test_keychain_metadata_compare_sees_add_remove_and_modify():
    absent = {"present": False, "created": None, "modified": None, "read_error": False}
    present = {"present": True, "created": "20260101000000Z", "modified": "20260101000000Z", "read_error": False}
    moved = {"present": True, "created": "20260101000000Z", "modified": "20260202010101Z", "read_error": False}
    before = {"kind": "exact", "items": {service: dict(absent) for service in KEYCHAIN_SERVICES}}
    added = {"kind": "exact", "items": {service: dict(absent) for service in KEYCHAIN_SERVICES}}
    added["items"]["cursor-api-key"] = dict(present)
    diff = compare_keychain(before, added)
    assert diff["unchanged"] is False
    assert diff["changed_items"] == ["cursor-api-key"]
    assert diff["secret_read"] is False

    removed = compare_keychain(added, before)
    assert removed["unchanged"] is False
    assert removed["changed_items"] == ["cursor-api-key"]

    both = {"kind": "exact", "items": {service: dict(present) for service in KEYCHAIN_SERVICES}}
    later = {"kind": "exact", "items": {service: dict(present) for service in KEYCHAIN_SERVICES}}
    later["items"]["cursor-access-token"] = dict(moved)
    modified = compare_keychain(both, later)
    assert modified["changed_items"] == ["cursor-access-token"]

    same = compare_keychain(both, both)
    assert same["unchanged"] is True

    unavailable = read_keychain_items(lambda _argv: ProcessResult(0, "", "", 1, False), platform="linux")
    assert unavailable["kind"] == "unavailable"
    assert unavailable["checked"] is False
    assert unavailable["unchanged"] is None
    assert compare_keychain(unavailable, unavailable)["unchanged"] is None

    argv = keychain_argv("cursor-access-token")
    assert argv[:2] == ["security", "find-generic-password"]
    assert not _argv_reads_secret(argv)
    with pytest.raises(ValueError):
        reject_secret_flags(["security", "find-generic-password", "-w"])


def _process_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    listed = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    text = (listed.stdout or "").strip()
    return (not text) or text.startswith("Z")


def test_timeout_kills_the_child_process_group(tmp_path: Path):
    script = tmp_path / "sleeper.py"
    script.write_text(
        "import os, subprocess, sys, time\n"
        "grand = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "with open(sys.argv[1], 'w', encoding='utf-8') as handle:\n"
        "    handle.write(f'{os.getpid()} {grand.pid}\\n')\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    pidfile = tmp_path / "pids"
    result = default_cursor_command_runner(
        [sys.executable, str(script), str(pidfile)],
        {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "")},
        str(tmp_path),
        2,
    )
    assert result.timed_out is True
    assert result.returncode is None
    parent_text, grand_text = pidfile.read_text(encoding="utf-8").split()
    deadline = time.time() + 3
    while time.time() < deadline:
        if _process_gone(int(parent_text)) and _process_gone(int(grand_text)):
            break
        time.sleep(0.05)
    assert _process_gone(int(parent_text))
    assert _process_gone(int(grand_text))


def test_default_security_runner_is_not_called(tmp_path: Path):
    assert _DEFAULT_SECURITY_CALLS == []
    state = tmp_path / "userhome"
    state.mkdir()
    fake = FakeCursor()
    linux = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=fake,
        platform="linux",
        security_runner=_unchanged_security,
    )
    assert linux["keychain"]["kind"] == "unavailable"
    darwin = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=FakeCursor(),
        platform="darwin",
        security_runner=FakeSecurity(),
    )
    assert darwin["keychain"]["kind"] == "exact"
    assert darwin["keychain"]["unchanged"] is True
    run_cursor(_config(
        tmp_path,
        FakeCursor(),
        conditions=["baseline"],
        stamp="hermetic-security",
        results_dir=tmp_path / "hermetic",
        platform="linux",
        security_runner=_unchanged_security,
    ))
    assert _DEFAULT_SECURITY_CALLS == []


def test_cursor_agent_env_strips_outer_agent_ids():
    env = cursor_agent_env({
        "CURSOR_API_KEY": "test-cursor-key",
        "CURSOR_AGENT": "outer",
        "CURSOR_CONVERSATION_ID": "conv",
        "CURSOR_REQUEST_ID": "req",
        "HOME": "/real/home",
    }, home=Path("/tmp/probe-home"))
    assert env["HOME"] == "/tmp/probe-home"
    assert env["CURSOR_API_KEY"] == "test-cursor-key"
    assert "CURSOR_AGENT" not in env
    assert "CURSOR_CONVERSATION_ID" not in env
    assert "CURSOR_REQUEST_ID" not in env


def test_isolated_home_preflight_uses_temp_home_and_configurable_timeout(tmp_path: Path):
    state = tmp_path / "userhome"
    state.mkdir()
    seen = []

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        seen.append((argv, dict(env), str(cwd), timeout))
        assert "CURSOR_AGENT" not in env
        assert "CURSOR_CONVERSATION_ID" not in env
        assert "CURSOR_REQUEST_ID" not in env
        if "--version" in argv:
            return ProcessResult(0, "2026.09.26-dd393fe\n", "", 12, False)
        if "models" in argv:
            return ProcessResult(0, "gpt-5.5-medium\n", "", 40, False)
        if "mcp" in argv and "list" in argv:
            return ProcessResult(
                0,
                "layer4-home-sentinel: not loaded (needs approval)\n",
                "",
                32900,
                False,
            )
        return ProcessResult(0, "", "", 1, False)

    base_env = {
        "CURSOR_API_KEY": "test-cursor-key",
        "CURSOR_AGENT": "outer",
        "CURSOR_CONVERSATION_ID": "conv",
        "CURSOR_REQUEST_ID": "req",
        "HOME": str(Path.home()),
    }
    report = _preflight(
        binary="cursor-agent",
        env=base_env,
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=runner,
        probe_timeout_s=90,
        platform="linux",
        security_runner=_unchanged_security,
    )
    homes = {env["HOME"] for _argv, env, _cwd, _timeout in seen}
    assert len(homes) == 1
    probe_home = Path(next(iter(homes)))
    assert probe_home.resolve() not in {state.resolve(), Path.home().resolve()}
    assert all(Path(cwd).resolve() == probe_home.resolve() for _argv, _env, cwd, _timeout in seen)
    assert all(timeout == 90 for *_rest, timeout in seen)
    assert any(argv[1:3] == ["mcp", "list"] for argv, *_rest in seen)
    assert not any(argv[1:3] == ["mcp", "disable"] for argv, *_rest in seen)
    assert report["probe_timeout_s"] == 90
    assert report["command_timeout_s"] == 90
    assert report["elapsed_ms"]["version"] == 12
    assert report["elapsed_ms"]["models"] == 40
    assert report["elapsed_ms"]["mcp_list"] == 32900
    assert report["isolated_home"]["elapsed_ms"] == 32900
    assert report["isolated_home"]["probe_timeout_s"] == 90
    assert report["isolated_home"]["usable"] is True
    assert report["preflight_home"] == "temp"
    assert report["keychain"]["kind"] == "unavailable"
    assert report["keychain"]["unchanged"] is None
    assert report["isolated_home"]["keychain_unchanged"] is None
    assert report["keychain"]["checked"] is False
    assert report["keychain"]["secret_read"] is False

    seen.clear()
    security = FakeSecurity()
    darwin = _preflight(
        binary="cursor-agent",
        env=base_env,
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=runner,
        probe_timeout_s=90,
        platform="darwin",
        security_runner=security,
    )
    assert darwin["keychain"]["kind"] == "exact"
    assert darwin["keychain"]["unchanged"] is True
    assert darwin["keychain"]["secret_read"] is False
    assert darwin["isolated_home"]["keychain_unchanged"] is True
    assert darwin["isolated_home"]["usable"] is True
    assert darwin["selected_usable"] is True
    assert darwin["elapsed_ms"]["mcp_list"] == 32900
    assert security.argvs
    assert all(not _argv_reads_secret(argv) for argv in security.argvs)
    assert all(argv[0] == "security" and argv[1] == "find-generic-password" for argv in security.argvs)
    _assert_no_secret(darwin, security.argvs)
    assert _DEFAULT_SECURITY_CALLS == []

    timeouts = []

    def default_timeout(command, env, cwd, timeout):
        timeouts.append(timeout)
        return runner(command, env, cwd, timeout)

    default = _preflight(
        binary="cursor-agent",
        env={"CURSOR_API_KEY": "test-cursor-key"},
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=default_timeout,
        platform="linux",
        security_runner=_unchanged_security,
    )
    assert timeouts
    assert set(timeouts) == {120}
    assert default["probe_timeout_s"] == 120


def test_keychain_change_during_preflight_marks_isolated_home_unusable(tmp_path: Path):
    state = tmp_path / "userhome"
    cursor = state / ".cursor"
    cursor.mkdir(parents=True)
    original = '{"mcpServers": {"gmail": {}}}\n'
    (cursor / "mcp.json").write_text(original, encoding="utf-8")
    security = FakeSecurity(mutate_on_call=1)
    fake = FakeCursor()
    report = _preflight(
        binary="cursor-agent",
        env={
            "CURSOR_API_KEY": "test-cursor-key",
            "CURSOR_AGENT": "outer",
            "CURSOR_CONVERSATION_ID": "conv",
            "CURSOR_REQUEST_ID": "req",
        },
        isolation="isolated-home",
        model="gpt-5.5-medium",
        state_home=state,
        runner=fake,
        security_runner=security,
        platform="darwin",
    )
    assert report["selected_usable"] is False
    assert report["isolated_home"]["usable"] is False
    assert report["isolated_home"]["keychain_unchanged"] is False
    assert report["keychain"]["kind"] == "exact"
    assert report["keychain"]["unchanged"] is False
    assert report["keychain"]["changed_items"]
    assert report["keychain"]["secret_read"] is False
    assert (cursor / "mcp.json").read_text(encoding="utf-8") == original
    assert report["mcp_json_byte_identical"] is True
    assert security.argvs
    assert all(not _argv_reads_secret(argv) for argv in security.argvs)
    assert all(argv[1] == "find-generic-password" for argv in security.argvs)
    assert not any("-p" in call for call in fake.calls)
    forbidden = {state.resolve(), Path.home().resolve()}
    assert fake.envs
    for env in fake.envs:
        assert Path(env["HOME"]).resolve() not in forbidden
        assert "CURSOR_AGENT" not in env
        assert "CURSOR_CONVERSATION_ID" not in env
        assert "CURSOR_REQUEST_ID" not in env
    _assert_no_secret(report, security.argvs)


def test_keychain_change_during_a_session_stops_either_condition(tmp_path: Path):
    for condition in ("baseline", "overhaust"):
        state = tmp_path / "userhome"
        security = FakeSecurity(mutate_on_call=3)
        fake = FakeCursor(mutate_home=state)
        seen = []

        def runner(command, env, cwd, timeout, _fake=fake, _seen=seen):
            _seen.append(dict(env))
            return _fake(command, env, cwd, timeout)

        report = run_cursor(_config(
            tmp_path,
            fake,
            state_home=state,
            conditions=[condition],
            stamp=f"keychain-{condition}",
            results_dir=tmp_path / f"keychain-{condition}",
            command_runner=runner,
            platform="darwin",
            security_runner=security,
            env={
                "CURSOR_API_KEY": "test-cursor-key",
                "CURSOR_AGENT": "outer",
                "CURSOR_CONVERSATION_ID": "conv",
                "CURSOR_REQUEST_ID": "req",
            },
        ))
        assert report["recorded_session_count"] == 1
        assert report["dropped_session_count"] == 4
        assert len(fake.launches) == 1
        assert report["stopped_early"] is True
        assert "login keychain" in report["stop_reason"]
        session = report["sessions"][0]
        assert session["condition"] == condition
        assert session["valid"] is False
        assert "keychain_modified" in session["invalid_reasons"]
        assert Path(report["_output_paths"]["json"]).is_file()
        restored = json.loads((state / ".cursor" / "cli-config.json").read_text(encoding="utf-8"))
        assert restored["model"] == "user-default"
        assert report["state_restore"]["files_restored"] is True
        assert report["preflight"]["keychain"]["unchanged"] is True
        assert all(not _argv_reads_secret(argv) for argv in security.argvs)
        assert seen
        for env in seen:
            assert "CURSOR_AGENT" not in env
            assert "CURSOR_CONVERSATION_ID" not in env
            assert "CURSOR_REQUEST_ID" not in env
            assert env["CURSOR_API_KEY"] == "test-cursor-key"
        _assert_no_secret(report, security.argvs)


def test_secret_check_ignores_temp_path_suffixes():
    report = {
        "scratch": "/tmp/layer4-cursor-wabc123",
        "stamp": "layer4-cursor-webumqiq",
        "note": "sentinel -gxyz is not a flag",
    }
    clean = ["security", "find-generic-password", "-a", "cursor-user", "-s", "cursor-access-token"]
    _assert_no_secret(report, [clean])
    with pytest.raises(AssertionError):
        _assert_no_secret(report, [clean + ["-w"]])
    with pytest.raises(AssertionError):
        _assert_no_secret(report, [["security", "-g"]])
    with pytest.raises(AssertionError):
        _assert_no_secret(report, [["security", "--password"]])
    with pytest.raises(AssertionError):
        _assert_no_secret(report, [["security", "--password=hidden"]])
    with pytest.raises(AssertionError):
        _assert_no_secret({"detail": "find-generic-password -g", "scratch": report["scratch"]})
    with pytest.raises(AssertionError):
        _assert_no_secret({"leak": _KEYCHAIN_SECRET, "scratch": report["scratch"]})


def test_preset_help_states_cursor_pilot_is_ten_sessions():
    parser = build_parser()
    preset_help = parser._option_string_actions["--preset"].help
    assert "10 sessions" in preset_help
    assert "8 sessions" in preset_help
    assert "20 sessions" in preset_help


def test_prompt_hashes_are_stable():
    assert prompt_sha256("abc") == prompt_sha256("abc")
    assert len(prompt_sha256("abc")) == 64


def _capture(**overrides) -> CursorSessionCapture:
    from benchmarks.layer4.cursor_store import StoreInspection

    values = dict(
        session_id="sym_generate_kot-overhaust-r0",
        condition="overhaust",
        task_id="sym_generate_kot",
        rep=0,
        seed=1,
        execution_order=0,
        pair_id="sym_generate_kot-r0",
        order_in_pair=1,
        condition_order="baseline->overhaust",
        snapshot_hash="abc",
        prompt="Where is generateKOT defined and what does it return?",
        model_requested="gpt-5.5-medium",
        agent_version="2026.09.26-dd393fe",
        agent_version_source="cursor_agent_cli_version",
        agent_version_warning=None,
        stdout=SUCCESS,
        stderr="",
        exit_code=0,
        timed_out=False,
        elapsed_ms=50,
        hook_debug=_hook_line() + "\n",
        command=["cursor-agent", "-p", "--output-format", "stream-json", "--trust", "--model", "gpt-5.5-medium",
                 "Where is generateKOT defined and what does it return?"],
        hook_command="python3 hook.py",
        integration_path="cursor_session_start_hook",
        isolation="isolated-home",
        hook_layout={"ok": True, "problems": []},
        store=StoreInspection(False, "hook-log-only", detail="test"),
        raw_telemetry_paths={},
        files_changed_paths=[],
        files_changed_measured=True,
        restore_verified=True,
        prompt_file_written=True,
    )
    values.update(overrides)
    return CursorSessionCapture(**values)


_DEFAULT_CURSOR_ORDER_POLICY = (
    EXECUTION_ORDER_POLICY
    + " Cursor pilot uses all 5 tasks and 1 rep. Cursor full uses "
    "all 5 tasks and 2 reps. The generator is the shared pair plan."
)


def test_reps_override_plans_thirty_sessions_and_defaults_stay(tmp_path: Path, monkeypatch):
    explode = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched"))
    report = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        preset="full",
        reps=3,
        seed=1,
        dry_run=True,
        command_runner=explode,
        stamp="reps-30",
        results_dir=tmp_path / "reps30",
        model="gpt-5.5-medium",
        isolation="isolated-home",
    ))
    order = report["planned_execution_order"]
    assert report["planned_session_count"] == 30
    assert report["recorded_session_count"] == 0
    assert report["reps"] == 3
    assert report["reps_overridden"] is True
    assert report["preset_reps"] == 2
    assert sum(1 for row in order if row["condition"] == "baseline") == 15
    assert sum(1 for row in order if row["condition"] == "overhaust") == 15
    counts: dict[tuple[str, str], int] = {}
    for row in order:
        key = (row["task_id"], row["condition"])
        counts[key] = counts.get(key, 0) + 1
    assert set(counts.values()) == {3}
    expected = plan_matrix(load_full_tasks(), reps=3, seed=1)
    assert [row["session_id"] for row in order] == [plan.session_id for plan in expected]
    assert order[0]["task_id"] == "impact_change_generate_kot"
    assert order[0]["rep"] == 1
    assert order[0]["condition"] == "baseline"
    assert order[1]["task_id"] == "impact_change_generate_kot"
    assert order[1]["rep"] == 1
    assert order[1]["condition"] == "overhaust"
    assert report["execution_order_policy"].startswith(_DEFAULT_CURSOR_ORDER_POLICY)
    assert "This run uses 3 reps (--reps override of the full preset, whose default is 2)." in report["execution_order_policy"]
    md = Path(report["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert "This run uses all 5 tasks and 3 reps." in md
    assert "--reps override" in md
    assert "full default is 2" in md

    pilot = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        preset="pilot",
        dry_run=True,
        command_runner=explode,
        stamp="pilot-default",
        results_dir=tmp_path / "pilot-default",
    ))
    full = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        preset="full",
        dry_run=True,
        command_runner=explode,
        stamp="full-default",
        results_dir=tmp_path / "full-default",
    ))
    assert pilot["planned_session_count"] == 10
    assert pilot["reps"] == 1
    assert "reps_overridden" not in pilot
    assert "gate_after" not in pilot
    assert full["planned_session_count"] == 20
    assert full["reps"] == 2
    assert "reps_overridden" not in full
    assert "gate_after" not in full
    assert pilot["execution_order_policy"] == _DEFAULT_CURSOR_ORDER_POLICY
    assert full["execution_order_policy"] == _DEFAULT_CURSOR_ORDER_POLICY
    for path in (pilot["_output_paths"]["md"], full["_output_paths"]["md"]):
        text = Path(path).read_text(encoding="utf-8")
        assert text.startswith("# Layer 4 Cursor instrumentation run\n")
        assert "--reps override" not in text
        assert "INTERIM" not in text

    with pytest.raises(PreflightError, match="--reps must be >= 1"):
        run_cursor(_config(tmp_path, FakeCursor(), dry_run=True, command_runner=explode, reps=0))

    builder, _root, _snapshot = _workspace(tmp_path)
    monkeypatch.setattr("benchmarks.layer4.cursor_runner.build_fixture_workspace", builder)
    cli_results = tmp_path / "cli-reps"
    code = main([
        "--agent", "cursor",
        "--dry-run",
        "--preset", "full",
        "--reps", "3",
        "--seed", "1",
        "--model", "gpt-5.5-medium",
        "--isolation", "isolated-home",
        "--results-dir", str(cli_results),
        "--cursor-bin", "cursor-agent",
    ])
    assert code == 0
    cli_report = json.loads(next(cli_results.glob("layer4-cursor-*.json")).read_text(encoding="utf-8"))
    assert cli_report["planned_session_count"] == 30
    assert cli_report["reps"] == 3
    assert [row["session_id"] for row in cli_report["planned_execution_order"]] == [
        plan.session_id for plan in expected
    ]


def test_cli_rejects_reps_and_gate_for_codex(tmp_path: Path, capsys):
    code = main(["--reps", "3", "--dry-run", "--results-dir", str(tmp_path / "codex-reps")])
    assert code == 2
    assert "--reps is only valid with --agent cursor" in capsys.readouterr().err
    code = main(["--gate-after", "0,1", "--dry-run", "--results-dir", str(tmp_path / "codex-gate")])
    assert code == 2
    assert "--gate-after is only valid with --agent cursor" in capsys.readouterr().err
    code = main(["--agent", "cursor", "--reps", "0", "--dry-run"])
    assert code == 2
    assert "--reps must be >= 1" in capsys.readouterr().err
    code = main(["--agent", "cursor", "--gate-after", "nope", "--dry-run"])
    assert code == 2
    assert "not an integer" in capsys.readouterr().err
    code = main(["--agent", "cursor", "--gate-after", "0,0", "--dry-run", "--results-dir", str(tmp_path / "dup")])
    assert code == 2
    assert "repeated" in capsys.readouterr().err


def test_gate_continue_stop_interim_and_no_agent_while_waiting(tmp_path: Path, capsys):
    plain_security = FakeSecurity()
    plain = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        conditions=["baseline"],
        stamp="gate-plain",
        results_dir=tmp_path / "plain",
        platform="darwin",
        security_runner=plain_security,
    ))
    assert plain["recorded_session_count"] == 5
    assert plain_security.argvs

    results = tmp_path / "gate-go"
    stamp = "gate-go"
    gate = results / f"layer4-cursor-{stamp}.gate"
    running = {"n": 0}
    security = FakeSecurity()
    waits = {"n": 0, "sec": None}

    def runner(command, env, cwd, timeout):
        running["n"] += 1
        try:
            return FakeCursor()(command, env, cwd, timeout)
        finally:
            running["n"] -= 1

    def sleeper(_delay):
        assert running["n"] == 0
        waits["n"] += 1
        if waits["n"] == 1:
            waits["sec"] = len(security.argvs)
            gate.write_text("hold\n", encoding="utf-8")
            return
        assert len(security.argvs) == waits["sec"]
        gate.write_text("continue\n", encoding="utf-8")

    continued = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        conditions=["baseline"],
        stamp=stamp,
        results_dir=results,
        platform="darwin",
        security_runner=security,
        command_runner=runner,
        gate_after=[0],
        gate_sleeper=sleeper,
    ))
    assert continued["recorded_session_count"] == 5
    assert continued["stopped_early"] is False
    assert continued["gate_after"] == [0]
    assert [event["decision"] for event in continued["gate_events"]] == ["continue"]
    assert continued["gate_events"][0]["index"] == 0
    assert continued["gate_events"][0]["time"]
    assert waits["n"] >= 2
    assert len(security.argvs) == len(plain_security.argvs)
    assert all("-w" not in argv and "-g" not in argv and "--password" not in argv for argv in security.argvs)
    assert "Gate file:" in capsys.readouterr().out
    interim = Path(continued["gate_events"][0]["interim_json"])
    interim_md = Path(continued["gate_events"][0]["interim_md"])
    assert interim.is_file() and interim_md.is_file()
    assert interim.resolve() != Path(continued["_output_paths"]["json"]).resolve()
    body = json.loads(interim.read_text(encoding="utf-8"))
    assert body["report_status"] == "INTERIM"
    assert body["interim"] is True
    assert body["interim_after_session"] == 0
    assert body["recorded_session_count"] == 1
    assert interim_md.read_text(encoding="utf-8").startswith(
        "# Layer 4 Cursor instrumentation run (INTERIM)\n"
    )
    final_md = Path(continued["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert final_md.startswith("# Layer 4 Cursor instrumentation run\n")
    assert "Gate after session 0 at " in final_md
    assert ": continue" in final_md

    stop_results = tmp_path / "gate-stop"
    stop_stamp = "gate-stop"
    planted = stop_results / f"layer4-cursor-{stop_stamp}-interim-after-0.json"
    planted_md = stop_results / f"layer4-cursor-{stop_stamp}-interim-after-0.md"
    planted.parent.mkdir(parents=True)
    planted.write_text("keep\n", encoding="utf-8")
    planted_md.write_text("keep\n", encoding="utf-8")
    stop_gate = stop_results / f"layer4-cursor-{stop_stamp}.gate"
    script = iter(("continue", "stop"))
    phase = {"n": 0}

    def stop_sleeper(_delay):
        assert running["n"] == 0
        phase["n"] += 1
        if phase["n"] % 2 == 1:
            stop_gate.write_text("hold\n", encoding="utf-8")
        else:
            stop_gate.write_text(next(script) + "\n", encoding="utf-8")

    stopped = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        conditions=["baseline"],
        stamp=stop_stamp,
        results_dir=stop_results,
        command_runner=runner,
        gate_after=[0, 1],
        gate_sleeper=stop_sleeper,
    ))
    assert stopped["stopped_early"] is True
    assert stopped["stop_reason"] == "gate declined after session 1"
    assert stopped["recorded_session_count"] == 2
    assert stopped["dropped_session_count"] == 3
    assert [event["decision"] for event in stopped["gate_events"]] == ["continue", "stop"]
    assert planted.read_text(encoding="utf-8") == "keep\n"
    assert planted_md.read_text(encoding="utf-8") == "keep\n"
    written = [Path(event["interim_json"]) for event in stopped["gate_events"]]
    assert all(path.is_file() for path in written)
    assert planted.resolve() not in {path.resolve() for path in written}
    assert json.loads(written[0].read_text(encoding="utf-8"))["report_status"] == "INTERIM"
    assert json.loads(written[1].read_text(encoding="utf-8"))["recorded_session_count"] == 2

    with pytest.raises(PreflightError, match="outside 0..9"):
        run_cursor(_config(
            tmp_path,
            FakeCursor(),
            dry_run=True,
            command_runner=explode_gate,
            gate_after=[30],
            stamp="gate-range",
            results_dir=tmp_path / "gate-range",
        ))
    with pytest.raises(PreflightError, match="outside 0..9"):
        run_cursor(_config(
            tmp_path,
            FakeCursor(),
            dry_run=True,
            command_runner=explode_gate,
            gate_after=[-1],
        ))

    def waited(_path):
        raise AssertionError("dry-run waited at the gate")

    dry = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        preset="full",
        reps=3,
        seed=1,
        dry_run=True,
        command_runner=explode_gate,
        gate_after=[0, 1],
        gate_wait=waited,
        stamp="gate-dry",
        results_dir=tmp_path / "gate-dry",
    ))
    assert dry["planned_session_count"] == 30
    assert dry["gate_events"] == []
    assert dry["gate_after"] == [0, 1]
    assert "dry-run does not wait" in dry["gate_note"]
    assert list((tmp_path / "gate-dry").glob("*interim*")) == []
    dry_md = Path(dry["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert "dry-run does not wait at the gate or write an interim report" in dry_md


def explode_gate(*_args, **_kwargs):
    raise AssertionError("launched")


def test_keyboard_interrupt_writes_a_partial_report(tmp_path: Path):
    results = tmp_path / "kbd"
    with pytest.raises(KeyboardInterrupt):
        run_cursor(_config(
            tmp_path,
            FakeCursor(model_failure="interrupt"),
            conditions=["baseline"],
            stamp="kbd",
            results_dir=results,
        ))
    written = list(results.glob("layer4-cursor-kbd.json"))
    assert len(written) == 1
    report = json.loads(written[0].read_text(encoding="utf-8"))
    assert report["stopped_early"] is True
    assert report["stop_reason"] == "interrupted"
    assert report["recorded_session_count"] == 0
    md = written[0].with_suffix(".md").read_text(encoding="utf-8")
    assert "interrupted" in md


_PLUGIN_SECRET = "plugin-client-secret-must-not-leak"


def _plant_account_plugins(home: Path) -> None:
    cache = home / ".cursor" / "plugins" / "cache" / "cursor-public"
    for name in ("agentmail", "prisma", "firebase", "gmail", "redis-development"):
        (cache / name / "1.0.0").mkdir(parents=True, exist_ok=True)
    auth = home / ".cursor" / "projects" / "ws" / "mcp-auth.json"
    auth.parent.mkdir(parents=True, exist_ok=True)
    auth.write_text(json.dumps({
        "plugin-prisma-Prisma-Remote": {
            "client_id": _PLUGIN_SECRET,
            "client_secret": _PLUGIN_SECRET,
        },
        "plugin-agentmail-agentmail": {"access_token": _PLUGIN_SECRET},
    }), encoding="utf-8")
    package = home / ".npm" / "_npx" / "abc" / "node_modules" / "firebase-tools"
    package.mkdir(parents=True, exist_ok=True)
    (package / "package.json").write_text(
        json.dumps({"name": "firebase-tools", "token": _PLUGIN_SECRET}),
        encoding="utf-8",
    )


def test_plugin_scan_clean_home_passes_and_dirty_home_records_names_only(tmp_path: Path):
    clean = tmp_path / "clean"
    clean.mkdir()
    seed_isolated_plugin_disable(clean)
    (clean / ".cursor" / "mcp.json").write_text(
        json.dumps({
            "mcpServers": {
                "layer4-home-sentinel": {"command": "true"},
            }
        }),
        encoding="utf-8",
    )
    scan = scan_isolated_home_plugins(clean)
    assert scan["clean"] is True
    assert scan["names"] == []
    assert ".cursor/plugins/cache" in scan["files_checked"]
    assert ".cursor/settings.json" in scan["files_checked"]
    assert ".npm/_npx" in scan["files_checked"]
    settings = json.loads((clean / ".cursor" / "settings.json").read_text(encoding="utf-8"))
    assert settings["plugins"] == {}

    dirty = tmp_path / "dirty"
    dirty.mkdir()
    _plant_account_plugins(dirty)
    found = scan_isolated_home_plugins(dirty)
    assert found["clean"] is False
    assert found["names"] == [
        "cursor-public/agentmail",
        "cursor-public/firebase",
        "cursor-public/gmail",
        "cursor-public/prisma",
        "cursor-public/redis-development",
        "firebase-tools",
        "plugin-agentmail-agentmail",
        "plugin-prisma-Prisma-Remote",
    ]
    blob = json.dumps(found)
    assert _PLUGIN_SECRET not in blob
    assert "access_token" not in blob
    assert "client_secret" not in blob
    assert ".cursor/projects/ws/mcp-auth.json" in found["files_checked"]


def test_A_account_plugins_are_blocked_in_the_isolated_environment(tmp_path: Path):
    assert CURSOR_PERMISSIONS["approve_mcps"] is False
    state = tmp_path / "userhome"
    fake = FakeCursor()
    seen = []

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        home = Path(env["HOME"])
        if argv[1:2] == ["--version"] or "-p" in argv:
            settings_path = home / ".cursor" / "settings.json"
            assert settings_path.is_file()
            settings = json.loads(settings_path.read_text(encoding="utf-8"))
            assert settings["plugins"] == {}
            assert "--plugin-dir" not in argv
            assert "--approve-mcps" not in argv
            assert home.resolve() != state.resolve()
        if "-p" in argv:
            hooks = Path(cwd) / ".cursor" / "hooks.json"
            text = hooks.read_text(encoding="utf-8") if hooks.is_file() else ""
            seen.append("sessionStart" in text)
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        state_home=state,
        conditions=["baseline", "overhaust"],
        stamp="plugin-off",
        results_dir=tmp_path / "plugin-off",
    ))
    assert seen.count(False) == 5
    assert seen.count(True) == 5
    assert not (state / ".cursor" / "settings.json").exists()
    assert report["recorded_session_count"] == 10
    md = Path(report["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert "## MCP and plugin scan" in md
    for session in report["sessions"]:
        scan = session["supplemental_telemetry"]["mcp_plugin_scan"]
        assert scan["names"] == []
        assert scan["clean"] is True
        assert "settings.json" in scan["mechanism"]
        assert "--plugin-dir" in scan["mechanism"]
        assert "--approve-mcps" in scan["mechanism"]
        assert ".cursor/plugins/cache" in scan["files_checked"]
        assert session["valid"] is True
        assert f"`{session['session_id']}`: names `(none)`" in md


def test_detection_stops_the_run_before_session_0(tmp_path: Path):
    state = tmp_path / "userhome"
    fake = FakeCursor()

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if argv[1:3] == ["mcp", "list"]:
            _plant_account_plugins(Path(env["HOME"]))
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        state_home=state,
        conditions=["baseline"],
        stamp="plugin-preflight",
        results_dir=tmp_path / "plugin-preflight",
    ))
    assert report["recorded_session_count"] == 0
    assert report["stopped_early"] is True
    assert report["stopped_at_session"] == "preflight"
    reason = report["stop_reason"]
    assert "unexpected MCP/plugin present:" in reason
    assert "before session 0" in reason
    assert "cursor-public/agentmail" in reason
    assert "plugin-prisma-Prisma-Remote" in reason
    assert "firebase-tools" in reason
    assert _PLUGIN_SECRET not in reason
    assert _PLUGIN_SECRET not in json.dumps(report)
    assert not any("-p" in call for call in fake.calls)
    assert not (state / ".cursor" / "settings.json").exists()
    md = Path(report["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert "cursor-public/agentmail" in md
    assert _PLUGIN_SECRET not in md


def test_detection_stops_the_run_after_a_contaminated_session(tmp_path: Path):
    state = tmp_path / "userhome"
    fake = FakeCursor()

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if "-p" in argv:
            _plant_account_plugins(Path(env["HOME"]))
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        state_home=state,
        conditions=["baseline"],
        stamp="plugin-session",
        results_dir=tmp_path / "plugin-session",
    ))
    assert report["recorded_session_count"] == 1
    assert report["dropped_session_count"] == 4
    assert report["stopped_early"] is True
    assert "unexpected MCP/plugin present:" in report["stop_reason"]
    assert "stopped before the next session" in report["stop_reason"]
    assert len([call for call in fake.calls if "-p" in call]) == 1
    blob = json.dumps(report)
    assert _PLUGIN_SECRET not in blob
    session = report["sessions"][0]
    scan = session["supplemental_telemetry"]["mcp_plugin_scan"]
    assert "cursor-public/prisma" in scan["names"]
    assert "plugin-agentmail-agentmail" in scan["names"]
    assert "firebase-tools" in scan["names"]
    assert session["valid"] is False
    assert session["invalid_reasons"] == [
        "unexpected MCP/plugin present: "
        + ", ".join(scan["names"])
    ]
    md = Path(report["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert "cursor-public/agentmail" in md
    assert _PLUGIN_SECRET not in md


def test_B_unexpected_plugin_is_detected(tmp_path: Path):
    home = tmp_path / "home"
    cache = home / ".cursor" / "plugins" / "cache" / "cursor-public" / "agentmail" / "1.0.0"
    cache.mkdir(parents=True)
    (cache / "secret.txt").write_text(_PLUGIN_SECRET, encoding="utf-8")
    scan = scan_isolated_home_plugins(home)
    assert scan["clean"] is False
    assert scan["names"] == ["cursor-public/agentmail"]
    assert _PLUGIN_SECRET not in json.dumps(scan)


def test_C_unexpected_mcp_server_is_detected(tmp_path: Path):
    home = tmp_path / "home"
    cursor = home / ".cursor"
    cursor.mkdir(parents=True)
    (cursor / "mcp.json").write_text(json.dumps({
        "mcpServers": {
            "layer4-home-sentinel": {"command": "true"},
            "some-other-server": {
                "command": "npx",
                "env": {"TOKEN": _PLUGIN_SECRET},
            },
        }
    }), encoding="utf-8")
    scan = scan_isolated_home_plugins(home)
    assert scan["names"] == ["some-other-server"]
    assert "layer4-home-sentinel" not in scan["names"]
    assert _PLUGIN_SECRET not in json.dumps(scan)


def test_D_unexpected_connection_is_detected(tmp_path: Path):
    """mcp-auth.json registration names are the detectable connection.

    Spawned MCP processes and sockets are not scanned. cursor-agent mcp list
    does not show plugin MCP servers, and the CLI exposes no connection list.
    A process that exits without mcp-auth.json or an npx package is not visible.
    """
    home = tmp_path / "home"
    auth = home / ".cursor" / "projects" / "ws" / "mcp-auth.json"
    auth.parent.mkdir(parents=True)
    auth.write_text(json.dumps({
        "plugin-prisma-Prisma-Remote": {
            "client_id": _PLUGIN_SECRET,
            "client_secret": _PLUGIN_SECRET,
            "access_token": _PLUGIN_SECRET,
        }
    }), encoding="utf-8")
    scan = scan_isolated_home_plugins(home)
    assert scan["names"] == ["plugin-prisma-Prisma-Remote"]
    blob = json.dumps(scan)
    assert _PLUGIN_SECRET not in blob
    assert "access_token" not in blob
    assert "client_secret" not in blob
    assert "client_id" not in blob
    assert "process table" in scan["connection_detection"]
    assert "not visible" in scan["connection_detection"]


def test_E_overhaust_mcp_in_the_temp_home_is_unexpected(tmp_path: Path):
    home = tmp_path / "home"
    cursor = home / ".cursor"
    cursor.mkdir(parents=True)
    (cursor / "mcp.json").write_text(json.dumps({
        "mcpServers": {
            "layer4-home-sentinel": {"command": "true"},
            "overhaust": {
                "command": "secret-overhaust-bin",
                "env": {"TOKEN": _PLUGIN_SECRET},
            },
        }
    }), encoding="utf-8")
    scan = scan_isolated_home_plugins(home)
    assert scan["names"] == ["overhaust"]
    blob = json.dumps(scan)
    assert _PLUGIN_SECRET not in blob
    assert "secret-overhaust-bin" not in blob

    state = tmp_path / "userhome"
    fake = FakeCursor()

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if "-p" in argv:
            mcp = Path(env["HOME"]) / ".cursor" / "mcp.json"
            mcp.parent.mkdir(parents=True, exist_ok=True)
            mcp.write_text(
                json.dumps({"mcpServers": {"overhaust": {"command": "true"}}}),
                encoding="utf-8",
            )
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        state_home=state,
        conditions=["baseline"],
        stamp="overhaust-mcp",
        results_dir=tmp_path / "overhaust-mcp",
    ))
    assert report["recorded_session_count"] == 1
    assert report["stopped_early"] is True
    assert report["sessions"][0]["valid"] is False
    found = report["sessions"][0]["supplemental_telemetry"]["mcp_plugin_scan"]["names"]
    assert found == ["overhaust"]
    assert "overhaust" in report["stop_reason"]
    assert _PLUGIN_SECRET not in json.dumps(report)
    assert len([call for call in fake.calls if "-p" in call]) == 1


def test_F_baseline_has_no_session_start_hook(tmp_path: Path):
    _builder, root, snapshot = _workspace(tmp_path)
    dest = tmp_path / "baseline"
    prepared = prepare_session_workspace(
        root,
        snapshot,
        dest,
        condition="baseline",
        hook_command='python "scripts/integrations/overhaust_cursor_session_start_hook.py"',
    )
    assert prepared.layout.ok is True
    assert prepared.layout.hooks_present is False
    assert prepared.layout.events == []
    assert not (dest / ".cursor" / "hooks.json").exists()
    assert "sessionStart" not in json.dumps(prepared.layout.to_dict())


def test_G_overhaust_has_the_session_start_hook(tmp_path: Path):
    _builder, root, snapshot = _workspace(tmp_path)
    dest = tmp_path / "overhaust"
    command = 'python "scripts/integrations/overhaust_cursor_session_start_hook.py"'
    prepared = prepare_session_workspace(
        root,
        snapshot,
        dest,
        condition="overhaust",
        hook_command=command,
    )
    assert prepared.layout.ok is True
    assert prepared.layout.hooks_present is True
    assert prepared.layout.events == ["sessionStart"]
    assert prepared.layout.command == command
    hooks = json.loads((dest / ".cursor" / "hooks.json").read_text(encoding="utf-8"))
    assert list(hooks["hooks"]) == ["sessionStart"]
    assert hooks["hooks"]["sessionStart"] == [{"command": command}]
    assert not (dest / ".cursor" / "mcp.json").exists()


def test_H_scanner_runs_before_cleanup(tmp_path: Path, monkeypatch):
    real = cursor_runner.scan_isolated_home_plugins
    seen: list[Path] = []

    def wrapped(home):
        path = Path(home)
        assert path.is_dir()
        seen.append(path)
        return real(path)

    monkeypatch.setattr(cursor_runner, "scan_isolated_home_plugins", wrapped)
    fake = FakeCursor()

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if "-p" in argv:
            (Path(env["HOME"]) / "still-here.txt").write_text("present\n", encoding="utf-8")
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        conditions=["baseline"],
        stamp="scan-before-cleanup",
        results_dir=tmp_path / "scan-before-cleanup",
    ))
    assert report["recorded_session_count"] == 5
    assert len(seen) >= 6  # probe home plus one home per session
    assert all(not path.exists() for path in seen)
    for session in report["sessions"]:
        assert session["supplemental_telemetry"]["mcp_plugin_scan"]["names"] == []


def test_I_scanner_runs_even_if_the_session_fails(tmp_path: Path, monkeypatch):
    real = cursor_runner.scan_isolated_home_plugins
    scanned_after_failure: list[Path] = []
    failed = {"count": 0}

    def wrapped(home):
        path = Path(home)
        assert path.is_dir()
        result = real(path)
        if failed["count"]:
            scanned_after_failure.append(path)
        return result

    monkeypatch.setattr(cursor_runner, "scan_isolated_home_plugins", wrapped)
    fake = FakeCursor()

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if "-p" in argv:
            failed["count"] += 1
            raise RuntimeError("model exploded")
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        conditions=["baseline"],
        stamp="scan-on-failure",
        results_dir=tmp_path / "scan-on-failure",
    ))
    assert len(scanned_after_failure) == 5
    assert all(not path.exists() for path in scanned_after_failure)
    assert report["recorded_session_count"] == 5
    assert report["stopped_early"] is False
    for session in report["sessions"]:
        scan = session["supplemental_telemetry"]["mcp_plugin_scan"]
        assert scan["names"] == []
        assert ".cursor/plugins/cache" in scan["files_checked"]
        assert session["outcome"] == "error"
        assert "model exploded" in (session["error"] or "")


def test_I_scanner_runs_when_session_assembly_raises(tmp_path: Path, monkeypatch):
    real_scan = cursor_runner.scan_isolated_home_plugins
    order: list[str] = []

    def wrapped_scan(home):
        assert Path(home).is_dir()
        order.append("scan")
        return real_scan(home)

    def wrapped_from(*_args, **_kwargs):
        order.append("assemble")
        raise RuntimeError("assembly exploded")

    monkeypatch.setattr(cursor_runner, "scan_isolated_home_plugins", wrapped_scan)
    monkeypatch.setattr(cursor_runner, "session_from_capture", wrapped_from)
    report = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        conditions=["baseline"],
        stamp="scan-on-assembly-failure",
        results_dir=tmp_path / "scan-on-assembly-failure",
    ))
    assert "scan" in order and "assemble" in order
    assert order.index("scan") < order.index("assemble")
    assert report["recorded_session_count"] == 5
    for session in report["sessions"]:
        scan = session["supplemental_telemetry"]["mcp_plugin_scan"]
        assert scan["files_checked"]
        assert "assembly exploded" in (session["error"] or "")


def test_J_plugin_mcp_names_are_recorded_without_secrets(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    _plant_account_plugins(home)
    scan = scan_isolated_home_plugins(home)
    blob = json.dumps(scan)
    assert "cursor-public/agentmail" in scan["names"]
    assert "plugin-prisma-Prisma-Remote" in scan["names"]
    assert "firebase-tools" in scan["names"]
    assert _PLUGIN_SECRET not in blob
    assert "access_token" not in blob
    assert "client_secret" not in blob
    assert "client_id" not in blob
    reason = "unexpected MCP/plugin present: " + ", ".join(scan["names"])
    assert _PLUGIN_SECRET not in reason


def test_K_tests_read_no_real_credentials_or_keychain_values(tmp_path: Path):
    with pytest.raises(AssertionError, match="platform and security_runner"):
        KeychainGuard()
    argv = keychain_argv("cursor-access-token")
    assert argv[0] == "security"
    assert "-w" not in argv
    assert "-g" not in argv
    assert "--password" not in argv
    home = tmp_path / "home"
    home.mkdir()
    _plant_account_plugins(home)
    blob = json.dumps(scan_isolated_home_plugins(home))
    assert _PLUGIN_SECRET not in blob
    assert _KEYCHAIN_SECRET not in blob
    api_key = os.environ.get("CURSOR_API_KEY") or ""
    if api_key:
        assert api_key not in blob


def test_L_existing_isolation_behavior_remains_intact(tmp_path: Path):
    assert CURSOR_PERMISSIONS["approve_mcps"] is False
    command = build_cursor_command(
        binary="cursor-agent",
        prompt="hello",
        model="gpt-5.5-medium",
    )
    assert "--plugin-dir" not in command
    assert "--approve-mcps" not in command
    assert "--trust" in command
    state = tmp_path / "userhome"
    fake = FakeCursor(projects_state=state)
    report = run_cursor(_config(
        tmp_path,
        fake,
        state_home=state,
        isolation="mcp-toggle",
        conditions=["baseline"],
        stamp="isolation-intact",
        results_dir=tmp_path / "isolation-intact",
    ))
    assert report["recorded_session_count"] == 5
    assert report["stopped_early"] is False
    assert not (state / ".cursor" / "settings.json").exists()
    for session in report["sessions"]:
        scan = session["supplemental_telemetry"]["mcp_plugin_scan"]
        assert scan["applicable"] is False
        assert scan["names"] == []
        evidence = session["supplemental_telemetry"]["isolation_evidence"]
        assert evidence["strategy"] == "mcp-toggle"
        assert session["valid"] is True


def _plant_npx_package(home: Path, package: str) -> None:
    modules = home / ".npm" / "_npx" / "hash" / "node_modules"
    if package.startswith("@") and "/" in package:
        scope, name = package.split("/", 1)
        dest = modules / scope / name
    else:
        dest = modules / package
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "package.json").write_text(
        json.dumps({"name": package}),
        encoding="utf-8",
    )


def test_npx_allowlist_typescript_language_server_alone_is_clean_and_recorded(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    _plant_npx_package(home, "typescript-language-server")
    scan = scan_isolated_home_plugins(home)
    assert scan["clean"] is True
    assert scan["names"] == []
    assert scan["allowed_packages_seen"] == ["typescript-language-server"]
    assert scan["npx_allowlist"] == ["typescript-language-server"]


def test_npx_allowlist_with_another_package_keeps_only_the_other_name(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    _plant_npx_package(home, "typescript-language-server")
    _plant_npx_package(home, "firebase-tools")
    scan = scan_isolated_home_plugins(home)
    assert scan["clean"] is False
    assert scan["names"] == ["firebase-tools"]
    assert scan["allowed_packages_seen"] == ["typescript-language-server"]


def test_npx_allowlist_near_miss_names_are_findings(tmp_path: Path):
    home = tmp_path / "home"
    home.mkdir()
    for package in (
        "typescript-language-server-evil",
        "@scope/typescript-language-server",
        "typescript",
    ):
        _plant_npx_package(home, package)
    scan = scan_isolated_home_plugins(home)
    assert scan["allowed_packages_seen"] == []
    assert scan["names"] == [
        "@scope/typescript-language-server",
        "typescript",
        "typescript-language-server-evil",
    ]


def test_npx_allowlist_does_not_apply_outside_npx(tmp_path: Path):
    home = tmp_path / "home"
    cursor = home / ".cursor"
    cache = cursor / "plugins" / "cache" / "cursor-public" / "typescript-language-server" / "1.0.0"
    cache.mkdir(parents=True)
    (cursor / "settings.json").write_text(json.dumps({
        "plugins": {"typescript-language-server": {"enabled": True}},
    }), encoding="utf-8")
    (cursor / "mcp.json").write_text(json.dumps({
        "mcpServers": {"typescript-language-server": {"command": "true"}},
    }), encoding="utf-8")
    auth = cursor / "projects" / "ws" / "mcp-auth.json"
    auth.parent.mkdir(parents=True, exist_ok=True)
    auth.write_text(json.dumps({
        "typescript-language-server": {"client_secret": _PLUGIN_SECRET},
    }), encoding="utf-8")
    scan = scan_isolated_home_plugins(home)
    assert scan["allowed_packages_seen"] == []
    assert "typescript-language-server" in scan["names"]
    assert "cursor-public/typescript-language-server" in scan["names"]
    assert _PLUGIN_SECRET not in json.dumps(scan)


def test_npx_allowlist_other_package_still_stops_the_run(tmp_path: Path):
    state = tmp_path / "userhome"
    fake = FakeCursor()

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if "-p" in argv:
            home = Path(env["HOME"])
            _plant_npx_package(home, "typescript-language-server")
            _plant_npx_package(home, "firebase-tools")
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        state_home=state,
        conditions=["baseline"],
        stamp="npx-stop",
        results_dir=tmp_path / "npx-stop",
    ))
    assert report["recorded_session_count"] == 1
    assert report["stopped_early"] is True
    assert "unexpected MCP/plugin present:" in report["stop_reason"]
    assert "firebase-tools" in report["stop_reason"]
    assert "typescript-language-server" not in report["stop_reason"]
    scan = report["sessions"][0]["supplemental_telemetry"]["mcp_plugin_scan"]
    assert scan["names"] == ["firebase-tools"]
    assert scan["allowed_packages_seen"] == ["typescript-language-server"]
    assert report["sessions"][0]["valid"] is False
    assert len([call for call in fake.calls if "-p" in call]) == 1


def test_report_shows_the_allowlisted_npx_package(tmp_path: Path):
    state = tmp_path / "userhome"
    fake = FakeCursor()

    def runner(command, env, cwd, timeout):
        argv = [str(part) for part in command]
        if argv[1:3] == ["mcp", "list"] or "-p" in argv:
            _plant_npx_package(Path(env["HOME"]), "typescript-language-server")
        return fake(command, env, cwd, timeout)

    report = run_cursor(_config(
        tmp_path,
        fake,
        command_runner=runner,
        state_home=state,
        conditions=["baseline"],
        stamp="npx-allowed",
        results_dir=tmp_path / "npx-allowed",
    ))
    assert report["stopped_early"] is False
    assert report["recorded_session_count"] == 5
    preflight_scan = report["preflight"]["mcp_plugin_scan"]
    assert preflight_scan["names"] == []
    assert preflight_scan["allowed_packages_seen"] == ["typescript-language-server"]
    md = Path(report["_output_paths"]["md"]).read_text(encoding="utf-8")
    assert "TypeScript fixture" in md
    assert "not an MCP server or plugin" in md
    assert "fail-closed" in md
    for session in report["sessions"]:
        scan = session["supplemental_telemetry"]["mcp_plugin_scan"]
        assert scan["names"] == []
        assert scan["allowed_packages_seen"] == ["typescript-language-server"]
        assert session["valid"] is True
        assert (
            f"`{session['session_id']}`: names `(none)`; "
            "allowed npx packages `typescript-language-server`"
        ) in md
