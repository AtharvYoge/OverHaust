"""
Plan and execute the Layer 4 Cursor matrix.

Pilot is all 5 Layer 3 tasks × baseline/overhaust × 1 rep (10 sessions).
Full is the same tasks × 2 reps (20 sessions). Order is the shared
pair-counterbalanced plan. Codex presets are unchanged.

Results are `benchmarks/results/layer4-cursor-<UTC stamp>.json` and `.md`.
Existing files are never overwritten. Failed and incorrect sessions stay in
the file.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from benchmarks import BENCHMARK_VERSION
from benchmarks.layer4 import SCHEMA_VERSION
from benchmarks.layer4.cursor_saved_context import (
    SAVE_CONTEXT_METHODOLOGY,
    preview_saved_context,
)
from benchmarks.layer4.cursor_afi import (
    AFI_METHODOLOGY,
    INSTRUCTION,
    cursor_afi_hook_command,
    is_afi,
    preview_answer_format,
    require_variant,
    result_prefix,
    wrapper_record,
)
from benchmarks.layer4.cursor_adapter import (
    CursorProbe,
    CursorSessionCapture,
    error_session,
    prompt_sha256,
    session_from_capture,
)
from benchmarks.layer4.cursor_condition import (
    CURSOR_DEFAULT_MODEL,
    CURSOR_PERMISSIONS,
    ISOLATION_HOME,
    ISOLATION_MCP,
    ISOLATIONS,
    MCP_COMMANDS_NOTE,
    PROMPT_CACHE_POLICY,
    CursorStateGuard,
    ProjectSlugGuard,
    WorkspaceMcpDisable,
    build_cursor_command,
    build_cursor_env,
    cursor_agent_env,
    NPX_ALLOWLIST_REASON,
    PLUGIN_INVALID_PREFIX,
    cursor_hook_command,
    plugin_invalid_reason,
    prepare_session_workspace,
    redact_cursor,
    scan_isolated_home_plugins,
    seed_isolated_plugin_disable,
    telemetry_catalog_lines,
    verify_hook_layout,
    write_prompt_file,
)
from benchmarks.layer4.cursor_parse import (
    CURSOR_TOKEN_ACCOUNTING,
    TELEMETRY_CATALOG,
    parse_stream_json,
)
from benchmarks.layer4.cursor_keychain import (
    ISOLATED_HOME_PROBE_TIMEOUT_S,
    KeychainGuard,
)
from benchmarks.layer4.cursor_store import inspect_session_store, release_sqlite_resources
from benchmarks.tasks_loader import filter_tasks, load_task_set
from benchmarks.layer4.matrix import (
    FULL_NAME,
    PILOT_NAME,
    PILOT_SEED,
    SessionPlan,
    load_full_tasks,
    normalize_conditions,
    plan_matrix,
)
from benchmarks.layer4.runner import (
    EXECUTION_ORDER_POLICY,
    Layer4Workspace,
    PreflightError,
    ProcessResult,
    _exact_values,
    _fmt_number,
    _mean,
    _now,
    _order_entry,
    _stamp,
    agent_behavior,
    build_fixture_workspace,
    cache_analysis,
    default_results_dir,
    diff_snapshot_paths,
)
from benchmarks.layer4.schema import Layer4SessionResult
from benchmarks.repro import capture_repository_snapshot
from benchmarks.schemas import BenchmarkTask


CURSOR_PROTOCOL_VERSION = "layer4-cursor-protocol-v1"
CURSOR_RUN_SCHEMA_VERSION = "layer4-cursor-run-v1"
CURSOR_PILOT_REPS = 1
CURSOR_FULL_REPS = 2

CURSOR_CLAIM_POLICY = (
    "Layer 4 instrumentation record. Session totals are whatever the Cursor "
    "agent reported. OverHaust context tokens are separate and were not "
    "subtracted. This file is not a product token-reduction result. "
    "Cursor token figures are not comparable to Codex token figures."
)

CURSOR_CACHE_NOTE = (
    "Cursor result.usage.cacheReadTokens is a separate bucket. It is not "
    "included in inputTokens and is not subtracted from inputTokens. Means "
    "use valid sessions whose figure is exact, including failed and incorrect "
    "sessions. Invalid sessions stay in the dataset and are excluded from "
    "means. A missing figure is unavailable and is not treated as zero. "
    "cached_input_rate is sum(cacheReadTokens)/sum(inputTokens) over valid "
    "sessions where both are exact. That rate is a ratio of two separate "
    "buckets, not a share of input. mean total uses a provider-reported total "
    "only; Cursor does not report one, so that mean stays unavailable and is "
    "not replaced with the derived component sum. Estimated OverHaust context "
    "tokens are not included. Do not compare these figures to Codex."
)

MEANS_POLICY = (
    "Primary means include every valid session, including failed outcomes and "
    "incorrect answers. Invalid sessions (isolation, hook, or MCP-catalog "
    "failures) stay in the dataset and are excluded from means. Unavailable "
    "figures are left out of a mean and are not stored as zero."
)

PROMPT_FILE_POLICY = (
    "sessionStart stdin has no user prompt, and Cursor's session_id does not "
    "exist until the hook runs. The harness writes a mode-0600 JSON file per "
    "session containing the harness session id, the workspace root, and the "
    "task prompt. The child environment receives OVERHAUST_CURSOR_PROMPT_FILE "
    "and OVERHAUST_CURSOR_SESSION_ID, not the prompt text. The hook reads the "
    "file only when both the harness session id and the workspace root match. "
    "Baseline does not get the file or the hook."
)


@dataclass
class CursorRunConfig:
    model: Optional[str] = None
    seed: int = PILOT_SEED
    timeout_s: int = 600
    results_dir: Optional[Path] = None
    dry_run: bool = False
    cursor_bin: Optional[str] = None
    isolation: str = ISOLATION_HOME
    repo_root: Optional[Path] = None
    env: Optional[Dict[str, str]] = None
    command_runner: Optional[Callable[..., ProcessResult]] = None
    workspace_builder: Optional[Callable[..., Layer4Workspace]] = None
    probe: Optional[CursorProbe] = None
    python: Optional[str] = None
    stamp: Optional[str] = None
    preset: str = PILOT_NAME
    conditions: Optional[Sequence[str]] = None
    state_home: Optional[Path] = None
    probe_timeout_s: int = ISOLATED_HOME_PROBE_TIMEOUT_S
    security_runner: Optional[Callable[..., ProcessResult]] = None
    platform: Optional[str] = None
    # None keeps the preset rep count. A positive int is a --reps override.
    reps: Optional[int] = None
    # None means no gate. Live runs wait; dry-run validates and does not wait.
    gate_after: Optional[Sequence[int]] = None
    gate_wait: Optional[Callable[[Path], str]] = None
    gate_sleeper: Optional[Callable[[float], None]] = None
    # None is the default harness. "afi-v1" is the opt-in instruction experiment.
    answer_format_instruction: Optional[str] = None
    # None runs every loaded task. A list keeps those ids in full-task order.
    task_ids: Optional[Sequence[str]] = None
    # False leaves hook stdout, hooks.json, and the result schema unchanged.
    save_additional_context: bool = False


def cursor_reps(preset: str) -> int:
    if preset == PILOT_NAME:
        return CURSOR_PILOT_REPS
    if preset == FULL_NAME:
        return CURSOR_FULL_REPS
    raise ValueError(f"unknown preset: {preset}")


_DEFAULT_EXECUTION_ORDER_POLICY = (
    EXECUTION_ORDER_POLICY
    + " Cursor pilot uses all 5 tasks and 1 rep. Cursor full uses "
    "all 5 tasks and 2 reps. The generator is the shared pair plan."
)

_GATE_DECISIONS = frozenset({"continue", "stop"})
_GATE_DRY_RUN_NOTE = (
    "dry-run does not wait at the gate or write an interim report"
)


def resolve_cursor_reps(preset: str, reps: Optional[int]) -> Tuple[int, bool]:
    """Preset reps, unless ``reps`` was passed. The second value means overridden."""
    if reps is None:
        return cursor_reps(preset), False
    if isinstance(reps, bool) or not isinstance(reps, int) or reps < 1:
        raise PreflightError("--reps must be >= 1")
    return reps, True


def parse_gate_after(text: str) -> List[int]:
    """Comma-separated 0-based session indices. Range is checked once the plan exists."""
    parts = [part.strip() for part in str(text).split(",")]
    if not parts or any(part == "" for part in parts):
        raise PreflightError("--gate-after needs at least one 0-based session index")
    indices: List[int] = []
    for part in parts:
        try:
            indices.append(int(part))
        except ValueError as exc:
            raise PreflightError(f"--gate-after index {part!r} is not an integer") from exc
    _reject_duplicate_gates(indices)
    return indices


def _reject_duplicate_gates(indices: Sequence[int]) -> None:
    seen = set()
    for index in indices:
        if index in seen:
            raise PreflightError(f"--gate-after index {index} is repeated")
        seen.add(index)


def validate_gate_after(indices: Optional[Sequence[int]], planned: int) -> List[int]:
    if indices is None:
        return []
    values = [int(index) for index in indices]
    _reject_duplicate_gates(values)
    if not values:
        raise PreflightError("--gate-after needs at least one 0-based session index")
    if planned < 1:
        raise PreflightError("--gate-after has no sessions to wait after")
    last = planned - 1
    for index in values:
        if index < 0 or index > last:
            raise PreflightError(f"--gate-after index {index} is outside 0..{last}")
    return values


def _execution_order_policy(preset: str, reps: int, overridden: bool) -> str:
    if not overridden:
        return _DEFAULT_EXECUTION_ORDER_POLICY
    noun = "rep" if reps == 1 else "reps"
    return (
        _DEFAULT_EXECUTION_ORDER_POLICY
        + f" This run uses {reps} {noun} "
        + f"(--reps override of the {preset} preset, whose default is {cursor_reps(preset)})."
    )


def gate_file_path(results_dir: Path, stamp: str, *, prefix: str = "layer4-cursor") -> Path:
    return results_dir / f"{prefix}-{stamp}.gate"


def poll_gate_file(path: Path, sleeper: Optional[Callable[[float], None]] = None) -> str:
    """Block until ``path`` contains continue or stop. There is no timeout."""
    pause = sleeper or time.sleep
    print(f"Gate file: {path}", flush=True)
    print(
        "Write continue or stop on its own, then save. "
        "The run waits with no cursor-agent process. It does not time out.",
        flush=True,
    )
    while True:
        if path.is_file():
            decision = path.read_text(encoding="utf-8").strip().lower()
            if decision in _GATE_DECISIONS:
                path.unlink()
                return decision
        pause(0.2)


def _terminate_process_group(proc: subprocess.Popen) -> None:
    """SIGTERM the child's process group, then SIGKILL if it is still alive.

    `start_new_session=True` makes the child pid the process-group id, so
    grandchildren that did not start their own session die with it.
    """
    if proc.pid is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=0.5)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.wait()


def default_cursor_command_runner(
    command: Sequence[str],
    env: Dict[str, str],
    cwd: str,
    timeout: int,
) -> ProcessResult:
    """Run cursor-agent and always reap the child group, including on timeout."""
    import time

    started = time.perf_counter()
    proc = subprocess.Popen(
        list(command),
        cwd=cwd or None,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    timed_out = False
    stdout = ""
    stderr = ""
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_process_group(proc)
        stdout, stderr = proc.communicate()
    except KeyboardInterrupt:
        _terminate_process_group(proc)
        raise
    finally:
        if proc.poll() is None:
            _terminate_process_group(proc)
    elapsed = int((time.perf_counter() - started) * 1000)
    return ProcessResult(
        returncode=None if timed_out else proc.returncode,
        stdout=stdout or "",
        stderr=stderr or "",
        elapsed_ms=elapsed,
        timed_out=timed_out,
    )


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def allocate_cursor_result_paths(
    results_dir: Path,
    stamp: Optional[str] = None,
    *,
    prefix: str = "layer4-cursor",
) -> Dict[str, Path]:
    results_dir.mkdir(parents=True, exist_ok=True)
    base = stamp or _stamp()
    n = 0
    while True:
        suffix = "" if n == 0 else f"-{n}"
        name = f"{prefix}-{base}{suffix}"
        json_path = results_dir / f"{name}.json"
        md_path = results_dir / f"{name}.md"
        if not json_path.exists() and not md_path.exists():
            return {"json": json_path, "md": md_path, "stamp": base + suffix}
        n += 1
        if n > 1000:
            raise PreflightError(f"Could not allocate a free result name under {results_dir}")


def overhaust_commit(repo_root: Path) -> Optional[str]:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_root),
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (out or "").strip()
    return text or None


def _run_mode(config: CursorRunConfig) -> str:
    if config.dry_run:
        return "dry_run"
    if config.preset == FULL_NAME:
        return "full"
    return "pilot"


_ISOLATION_NOT_CHECKED = {
    "checked": False,
    "usable": None,
    "detail": "not checked; preflight probes only the isolation selected by --isolation",
}


def _preflight_cwd(cwd: Path, state_home: Path) -> None:
    """Every preflight process cwd is a throwaway directory."""
    resolved = cwd.resolve()
    forbidden = {state_home.resolve(), Path.home().resolve()}
    if resolved in forbidden:
        raise PreflightError(
            "Refusing to run cursor-agent preflight with cwd set to the user "
            "home or the Cursor state home."
        )


MCP_STOP_REASON = (
    "OverHaust MCP tool was available or called. That session is "
    "invalid and the run stopped before the next session. Neither "
    "condition may have the OverHaust MCP."
)
KEYCHAIN_STOP_REASON = (
    "macOS login keychain metadata for cursor-user changed during the session. "
    "That session is invalid and the run stopped before the next session. "
    "The login keychain does not follow HOME."
)


def run_cursor_preflight(
    *,
    binary: str,
    env: Dict[str, str],
    isolation: str,
    model: str,
    state_home: Path,
    runner: Callable[..., ProcessResult],
    probe_timeout_s: int = ISOLATED_HOME_PROBE_TIMEOUT_S,
    security_runner: Optional[Callable[..., ProcessResult]] = None,
    platform: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Check the CLI, auth, model list, and only the selected isolation strategy.

    Does not pass `-p` and does not start a model session. No step uses the
    user home or a project directory as cwd. `isolated-home` does not call
    `mcp disable`. `mcp-toggle` disables OverHaust in a throwaway directory
    and deletes only the project slug that command created.

    The Cursor state files, including `mcp.json`, are snapshotted before any
    CLI call and restored afterwards, including when a probe raises. The
    `~/.cursor/projects` listing is snapshotted at the start, and slug
    directories created by version, status, models, or mcp commands are
    removed. Pre-existing slugs are not modified.

    `isolated-home` runs every probe (`--version`, `status`, `models`,
    `mcp list`) with HOME set to a temp directory. The macOS login keychain
    is snapshotted before those commands and compared afterwards. A metadata
    change marks isolated-home unusable. On non-macOS the keychain check is
    UNAVAILABLE and is not recorded as passed.
    """
    if isolation not in ISOLATIONS:
        raise PreflightError(
            f"Unknown isolation {isolation!r}. Use {ISOLATION_HOME!r} or {ISOLATION_MCP!r}."
        )
    if probe_timeout_s < 1:
        raise PreflightError("--probe-timeout must be >= 1")
    guard = CursorStateGuard(state_home)
    slugs = ProjectSlugGuard(state_home)
    keychain = KeychainGuard(security_runner, platform)
    guard.snapshot()
    slugs.snapshot()
    keychain.snapshot()
    scratch = Path(tempfile.mkdtemp(prefix="layer4-cursor-preflight-"))
    restore: Dict[str, Any] = {}
    slug_cleanup: Dict[str, Any] = {}
    keychain_result: Dict[str, Any] = {}
    try:
        _preflight_cwd(scratch, state_home)
        report = _preflight_report(
            binary=binary,
            env=env,
            isolation=isolation,
            model=model,
            state_home=state_home,
            runner=runner,
            scratch=scratch,
            probe_timeout_s=probe_timeout_s,
        )
    finally:
        try:
            keychain_result = keychain.finish()
        except Exception as exc:
            on_mac = (platform or sys.platform) == "darwin"
            keychain_result = {
                "kind": "exact" if on_mac else "unavailable",
                "checked": on_mac,
                "unchanged": False if on_mac else None,
                "secret_read": False,
                "changed_items": [],
                "detail": f"{type(exc).__name__}: {exc}",
            }
        try:
            slug_cleanup = slugs.cleanup()
        except Exception as exc:
            slug_cleanup = {"cleanup_verified": False, "detail": f"{type(exc).__name__}: {exc}"}
        try:
            restore = guard.restore()
        except Exception as exc:
            restore = {
                "files_restored": False,
                "model_keys_restored": False,
                "mcp_json_byte_identical": False,
                "detail": f"{type(exc).__name__}: {exc}",
            }
        shutil.rmtree(scratch, ignore_errors=True)
    report["state_restore"] = restore
    report["mcp_json_byte_identical"] = bool(restore.get("mcp_json_byte_identical"))
    report["preflight_projects_cleanup"] = slug_cleanup
    report["keychain"] = keychain_result
    report["probe_timeout_s"] = probe_timeout_s
    if not report["mcp_json_byte_identical"] or not restore.get("files_restored"):
        report["selected_usable"] = False
        report["detail"] = (
            str(report.get("detail") or "")
            + " Cursor state restore did not leave mcp.json and the CLI files byte-identical."
        ).strip()
    if not slug_cleanup.get("cleanup_verified"):
        report["selected_usable"] = False
    home_probe = report.get("isolated_home") or {}
    if home_probe.get("wrote_real_projects_slug"):
        home_probe = dict(home_probe)
        home_probe["usable"] = False
        report["isolated_home"] = home_probe
        if isolation == ISOLATION_HOME:
            report["selected_usable"] = False
    _apply_keychain_preflight(report, isolation)
    return report


def _apply_keychain_preflight(report: Dict[str, Any], isolation: str) -> None:
    """A keychain metadata change makes isolated-home unusable. Unavailable is not a pass."""
    keychain = report.get("keychain") or {}
    if isolation != ISOLATION_HOME:
        return
    home = dict(report.get("isolated_home") or {})
    kind = keychain.get("kind")
    home["keychain_kind"] = kind
    if kind != "exact":
        home["keychain_unchanged"] = None
        report["isolated_home"] = home
        return
    unchanged = keychain.get("unchanged") is True
    home["keychain_unchanged"] = unchanged
    if not unchanged:
        home["usable"] = False
        home["detail"] = (
            str(home.get("detail") or "")
            + " "
            + str(keychain.get("detail") or "Login keychain metadata changed.")
        ).strip()
        report["selected_usable"] = False
    report["isolated_home"] = home


def _preflight_report(
    *,
    binary: str,
    env: Dict[str, str],
    isolation: str,
    model: str,
    state_home: Path,
    runner: Callable[..., ProcessResult],
    scratch: Path,
    probe_timeout_s: int,
) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "cli_present": False,
        "version": None,
        "version_source": "unavailable",
        "auth": "api_key" if (env.get("CURSOR_API_KEY") or "").strip() else "missing",
        "model": model,
        "model_listed": None,
        "model_listed_kind": "unavailable",
        "isolation_requested": isolation,
        "isolated_home": dict(_ISOLATION_NOT_CHECKED),
        "mcp_toggle": dict(_ISOLATION_NOT_CHECKED),
        "model_session_launched": False,
        "preflight_cwd": "throwaway",
        "elapsed_ms": {},
    }
    if not binary:
        report["detail"] = "cursor-agent is not on PATH"
        report["selected_usable"] = False
        return report

    probe_home: Optional[Path] = None
    try:
        if isolation == ISOLATION_HOME:
            probe_home = Path(tempfile.mkdtemp(prefix="layer4-cursor-home-"))
            seed_isolated_plugin_disable(probe_home)
            _preflight_cwd(probe_home, state_home)
            child = cursor_agent_env(env, home=probe_home)
            cwd = probe_home
            timeout = probe_timeout_s
            report["preflight_home"] = "temp"
            home_slugs = ProjectSlugGuard(state_home)
            home_slugs.snapshot()
        else:
            child = cursor_agent_env(env)
            cwd = scratch
            timeout = 20
            report["preflight_home"] = "inherited"
            home_slugs = None
        report["command_timeout_s"] = timeout

        version = runner([binary, "--version"], child, str(cwd), timeout)
        report["elapsed_ms"]["version"] = version.elapsed_ms
        version_text = (version.stdout or "").strip()
        report["cli_present"] = version.returncode == 0 and bool(version_text) and not version.timed_out
        if not report["cli_present"]:
            report["detail"] = "cursor-agent --version failed"
            report["selected_usable"] = False
            if home_slugs is not None:
                _note_home_leak(report, home_slugs)
            return report
        report["version"] = version_text.split()[-1]
        report["version_source"] = "cursor_agent_cli_version"

        if report["auth"] != "api_key":
            status = runner([binary, "status"], child, str(cwd), timeout)
            report["elapsed_ms"]["status"] = status.elapsed_ms
            blob = ((status.stdout or "") + (status.stderr or "")).lower()
            if status.returncode == 0 and ("logged in" in blob or "logged-in" in blob):
                report["auth"] = "login"

        listed, listed_kind, listed_detail, model_elapsed = _probe_model(
            runner, binary, child, cwd, model, timeout,
        )
        report["model_listed"] = listed
        report["model_listed_kind"] = listed_kind
        report["model_detail"] = listed_detail
        report["elapsed_ms"]["models"] = model_elapsed
        if isolation == ISOLATION_HOME:
            assert probe_home is not None and home_slugs is not None
            report["isolated_home"] = _probe_isolated_home(
                runner, binary, child, state_home, probe_home, timeout, home_slugs,
            )
            report["elapsed_ms"]["mcp_list"] = report["isolated_home"].get("elapsed_ms")
        else:
            report["mcp_toggle"] = _probe_mcp_toggle(runner, binary, child, state_home)

        if isolation == ISOLATION_HOME and report["auth"] != "api_key":
            home_probe = dict(report["isolated_home"])
            home_probe["usable"] = False
            home_probe["detail"] = (
                "isolated-home does not copy Cursor credentials. CURSOR_API_KEY is required. "
                + str(home_probe.get("detail") or "")
            )
            report["isolated_home"] = home_probe

        selected = report["isolated_home"] if isolation == ISOLATION_HOME else report["mcp_toggle"]
        auth_ok = report["auth"] == "api_key" or (
            isolation == ISOLATION_MCP and report["auth"] == "login"
        )
        report["selected_usable"] = bool(
            selected.get("usable") and listed is True and auth_ok and report["cli_present"]
        )
        return report
    finally:
        if probe_home is not None:
            try:
                scan = scan_isolated_home_plugins(probe_home)
            except Exception as exc:
                scan = {
                    "names": ["mcp_plugin_scan_failed"],
                    "files_checked": [],
                    "clean": False,
                    "detail": type(exc).__name__,
                }
            report["mcp_plugin_scan"] = scan
            home = dict(report.get("isolated_home") or {})
            home["mcp_plugin_scan"] = scan
            if scan.get("names"):
                home["checked"] = True
                home["usable"] = False
                reason = plugin_invalid_reason(list(scan["names"]))
                home["detail"] = (str(home.get("detail") or "") + " " + reason).strip()
                report["selected_usable"] = False
                report["detail"] = (str(report.get("detail") or "") + " " + reason).strip()
            report["isolated_home"] = home
            shutil.rmtree(probe_home, ignore_errors=True)


def _note_home_leak(report: Dict[str, Any], home_slugs: ProjectSlugGuard) -> None:
    home_slugs.refresh()
    leaked = list(dict.fromkeys(
        list(home_slugs.created_slugs) + list(home_slugs.preexisting_touched)
    ))
    if not leaked:
        return
    report["isolated_home"] = {
        "checked": True,
        "usable": False,
        "detail": (
            "cursor-agent wrote under the real ~/.cursor/projects while HOME "
            "was a temp directory, so HOME is not honored. "
            + ", ".join(leaked)
        ),
        "wrote_real_projects_slug": True,
        "leaked_slugs": leaked,
    }


def _probe_model(
    runner,
    binary,
    env,
    cwd: Path,
    model,
    timeout: int,
) -> Tuple[Optional[bool], str, str, Optional[int]]:
    attempts = (
        [binary, "models"],
        [binary, "models", "list"],
        [binary, "--list-models"],
    )
    errors: List[str] = []
    elapsed: Optional[int] = None
    for command in attempts:
        result = runner(command, dict(env), str(cwd), timeout)
        elapsed = result.elapsed_ms
        text = (result.stdout or "") + "\n" + (result.stderr or "")
        if result.returncode == 0 and (result.stdout or "").strip() and not result.timed_out:
            return (model in text), "exact", " ".join(command[1:]), elapsed
        errors.append(" ".join(command[1:]) + f" exit={result.returncode}")
    return None, "unavailable", "no models command succeeded: " + "; ".join(errors), elapsed


def _probe_isolated_home(
    runner,
    binary,
    env,
    state_home: Path,
    probe_home: Path,
    timeout: int,
    home_slugs: ProjectSlugGuard,
) -> Dict[str, Any]:
    """mcp list under the same temp HOME already used for version and models."""
    sentinel = "layer4-home-sentinel"
    cursor_dir = probe_home / ".cursor"
    cursor_dir.mkdir(parents=True, exist_ok=True)
    (cursor_dir / "mcp.json").write_text(
        json.dumps({"mcpServers": {sentinel: {"command": "true"}}}),
        encoding="utf-8",
    )
    child = cursor_agent_env(env, home=probe_home)
    listed = runner([binary, "mcp", "list"], child, str(probe_home), timeout)
    home_slugs.refresh()
    text = (listed.stdout or "") + (listed.stderr or "")
    leaked = list(dict.fromkeys(
        list(home_slugs.created_slugs) + list(home_slugs.preexisting_touched)
    ))
    list_ok = (
        not listed.timed_out
        and listed.returncode == 0
        and sentinel in text
        and "overhaust" not in text.lower()
    )
    honors = list_ok and not leaked
    if listed.timed_out:
        detail = (
            f"cursor-agent mcp list exceeded {timeout}s under the temp HOME. "
            "With CURSOR_API_KEY set, the CLI can block in "
            "`security add-generic-password` before it prints the server list."
        )
    elif leaked:
        detail = (
            "cursor-agent wrote under the real ~/.cursor/projects while HOME "
            "was a temp directory, so HOME is not honored. "
            "New slug directories are removed. Pre-existing slugs are not modified. "
            + ", ".join(leaked)
        )
    elif honors:
        detail = (
            "cursor-agent mcp list under a temp HOME showed the sentinel "
            "server and did not show overhaust. version, status, and models "
            "used that same temp HOME. "
            + MCP_COMMANDS_NOTE
            + " This probe called mcp list once and did not call mcp disable."
        )
    else:
        detail = (
            "cursor-agent did not show that it honors HOME. Global MCP "
            f"servers would still load. exit={listed.returncode}."
        )
    return {
        "checked": True,
        "usable": honors,
        "detail": detail,
        "exit_code": listed.returncode,
        "timed_out": bool(listed.timed_out),
        "elapsed_ms": listed.elapsed_ms,
        "probe_timeout_s": timeout,
        "wrote_real_projects_slug": bool(leaked),
        "leaked_slugs": leaked,
    }


def _probe_mcp_toggle(runner, binary, env, state_home: Path) -> Dict[str, Any]:
    """Disable in a throwaway cwd and delete only the slug that command created."""
    workspace = Path(tempfile.mkdtemp(prefix="layer4-cursor-mcp-probe-"))
    toggle = WorkspaceMcpDisable(state_home, workspace, binary, runner, env)
    usable = False
    detail = "mcp-toggle probe did not finish"
    evidence: Dict[str, Any] = {}
    cleanup: Dict[str, Any] = {"cleanup_verified": False}
    try:
        _preflight_cwd(workspace, state_home)
        toggle.snapshot()
        evidence = toggle.disable_and_verify()
        if evidence.get("disable_timed_out") or evidence.get("disable_exit_code") not in (0,):
            detail = "cursor-agent mcp disable overhaust failed in the throwaway workspace."
        elif evidence.get("overhaust_listed"):
            detail = (
                "cursor-agent mcp list from the throwaway workspace still shows "
                "overhaust. mcp-toggle cannot hide the OverHaust MCP tools there."
            )
        elif evidence.get("refused_preexisting_slugs"):
            detail = (
                "mcp disable wrote into a pre-existing ~/.cursor/projects slug. "
                "The harness did not modify that directory. "
                + ", ".join(evidence.get("refused_preexisting_slugs") or [])
            )
        else:
            usable = True
            detail = (
                "Disabled overhaust with cwd set to a throwaway workspace. "
                "mcp list from that cwd did not show overhaust. "
                "Other global MCP servers stay loaded. "
                + MCP_COMMANDS_NOTE
            )
    except Exception as exc:
        usable = False
        detail = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            cleanup = toggle.cleanup()
        except Exception as exc:
            cleanup = {"cleanup_verified": False, "detail": str(exc)}
        shutil.rmtree(workspace, ignore_errors=True)
    if not cleanup.get("cleanup_verified"):
        usable = False
        detail += " Cleanup of the project slug did not verify: " + json.dumps(cleanup)
    return {
        "checked": True,
        "usable": usable,
        "detail": detail,
        "cleanup": cleanup,
        "created_slugs": evidence.get("created_slugs"),
        "refused_preexisting_slugs": evidence.get("refused_preexisting_slugs"),
        "note": MCP_COMMANDS_NOTE,
    }


def _execute_session(
    plan: SessionPlan,
    task: BenchmarkTask,
    workspace: Layer4Workspace,
    config: CursorRunConfig,
    *,
    probe: CursorProbe,
    binary: str,
    env: Dict[str, str],
    run_dir: Path,
    runner: Callable[..., ProcessResult],
    hook_command: str,
    state_home: Path,
    commit: Optional[str],
) -> Layer4SessionResult:
    started = _now()
    session_dir = run_dir / plan.session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    dest = session_dir / "workspace"
    hook_debug_path = session_dir / "hook-debug.jsonl"
    prompt_path = session_dir / "task-prompt.json"
    session_home = session_dir / "home"
    session_home.mkdir(parents=True, exist_ok=True)

    prepared = prepare_session_workspace(
        workspace.root,
        workspace.snapshot,
        dest,
        condition=plan.condition,
        hook_command=hook_command,
        variant=config.answer_format_instruction,
    )
    prompt_written = False
    if plan.condition == "overhaust" and prepared.restore_verified and prepared.layout.ok:
        try:
            write_prompt_file(
                prompt_path,
                harness_session_id=plan.session_id,
                workspace_root=dest,
                prompt=plan.prompt,
            )
            prompt_written = True
        except OSError as exc:
            prepared.detail = f"prompt file was not written: {exc}"
            prepared.layout.ok = False
            prepared.layout.problems.append("prompt file was not written")

    model = config.model or CURSOR_DEFAULT_MODEL
    command = build_cursor_command(binary=binary, prompt=plan.prompt, model=model)
    child_home = session_home if config.isolation == ISOLATION_HOME else None
    save_context = (
        bool(config.save_additional_context)
        and not is_afi(config.answer_format_instruction)
    )
    afi_context_path = (
        session_dir / "additional-context.txt"
        if is_afi(config.answer_format_instruction)
        else None
    )
    saved_context_path = (
        session_dir / "additional-context.txt"
        if save_context and plan.condition == "overhaust"
        else None
    )
    child_env = build_cursor_env(
        env,
        db_path=workspace.db_path,
        project_id=plan.project_id,
        hook_debug_path=hook_debug_path,
        prompt_file=prompt_path if prompt_written else None,
        harness_session_id=plan.session_id,
        home=child_home,
        afi_context_file=afi_context_path,
        additional_context_file=saved_context_path,
    )

    stdout = ""
    stderr = ""
    exit_code: Optional[int] = None
    timed_out = False
    elapsed: Optional[int] = None
    launch_error: Optional[str] = prepared.detail
    files_changed: List[str] = []
    measured = False
    after_hash: Optional[str] = None
    before_agent = None
    toggle: Optional[WorkspaceMcpDisable] = None
    isolation_evidence: Dict[str, Any] = {
        "strategy": config.isolation,
        "applied": config.isolation != ISOLATION_MCP,
        "mcp_disable_called": False,
        "note": (
            MCP_COMMANDS_NOTE
            if config.isolation == ISOLATION_MCP
            else "isolated-home uses a temp HOME. This session does not call mcp disable or mcp list."
        ),
    }

    keychain = KeychainGuard(config.security_runner, config.platform)
    try:
        if child_home is not None:
            seed_isolated_plugin_disable(child_home)
        keychain.snapshot()
        if config.isolation == ISOLATION_MCP and dest.is_dir():
            toggle = WorkspaceMcpDisable(state_home, dest, binary, runner, child_env)
            try:
                toggle.snapshot()
                isolation_evidence = toggle.disable_and_verify()
            except Exception as exc:
                isolation_evidence = {
                    "strategy": ISOLATION_MCP,
                    "applied": False,
                    "mcp_disable_called": True,
                    "overhaust_listed": True,
                    "disable_exit_code": None,
                    "error": f"{type(exc).__name__}: {exc}",
                    "note": MCP_COMMANDS_NOTE,
                }
                launch_error = isolation_evidence["error"]

        if prepared.restore_verified and prepared.layout.ok and dest.is_dir() and launch_error is None:
            before_agent = capture_repository_snapshot(str(dest))
            launch_error = None
            try:
                result = runner(command, child_env, str(dest), config.timeout_s)
            except Exception as exc:
                launch_error = f"{type(exc).__name__}: {exc}"
                result = None
            if result is not None:
                stdout = result.stdout
                stderr = redact_cursor(result.stderr, child_env)
                exit_code = result.returncode
                timed_out = result.timed_out
                elapsed = result.elapsed_ms
                if result.timed_out:
                    launch_error = f"cursor-agent exceeded {config.timeout_s}s"
            if before_agent is not None and dest.is_dir():
                after = capture_repository_snapshot(str(dest))
                after_hash = after.get("tree_hash")
                files_changed = diff_snapshot_paths(before_agent, after)
                measured = True
    finally:
        if toggle is not None:
            try:
                isolation_evidence.update(toggle.cleanup())
            except Exception as exc:
                isolation_evidence["cleanup_verified"] = False
                isolation_evidence["cleanup_error"] = f"{type(exc).__name__}: {exc}"
        try:
            isolation_evidence["keychain"] = keychain.finish()
        except Exception as exc:
            on_mac = (config.platform or sys.platform) == "darwin"
            isolation_evidence["keychain"] = {
                "kind": "exact" if on_mac else "unavailable",
                "checked": on_mac,
                "unchanged": False if on_mac else None,
                "secret_read": False,
                "detail": f"{type(exc).__name__}: {exc}",
            }
        if config.isolation == ISOLATION_HOME:
            try:
                isolation_evidence["mcp_plugin_scan"] = scan_isolated_home_plugins(session_home)
            except Exception as exc:
                isolation_evidence["mcp_plugin_scan"] = {
                    "names": ["mcp_plugin_scan_failed"],
                    "files_checked": [],
                    "clean": False,
                    "detail": type(exc).__name__,
                }
        else:
            isolation_evidence["mcp_plugin_scan"] = {
                "names": [],
                "files_checked": [],
                "clean": True,
                "applicable": False,
                "detail": (
                    "mcp-toggle inherits the real HOME. Plugin settings are not "
                    "written there, and that HOME is not scanned."
                ),
            }

    post_layout = prepared.layout
    if dest.is_dir():
        post_layout = verify_hook_layout(
            dest,
            condition=plan.condition,
            hook_command=hook_command,
            variant=config.answer_format_instruction,
        )
        if prepared.layout.ok and not post_layout.ok:
            post_layout.problems = list(prepared.layout.problems) + [
                "hook layout changed during the session: " + "; ".join(post_layout.problems)
            ]
            post_layout.ok = False

    stream_path = session_dir / "stream.jsonl"
    stream_path.write_text(stdout, encoding="utf-8")
    hook_text = ""
    if hook_debug_path.is_file():
        hook_text = hook_debug_path.read_text(encoding="utf-8")
    if hook_text:
        (session_dir / "hook.jsonl").write_text(hook_text, encoding="utf-8")
    if prompt_path.exists():
        prompt_path.unlink()

    observed = parse_stream_json(stdout)
    homes: List[Path] = [session_home, state_home]
    store = inspect_session_store(homes, observed.session_id)
    finished = _now()
    capture = CursorSessionCapture(
        session_id=plan.session_id,
        condition=plan.condition,
        task_id=plan.task_id,
        rep=plan.rep,
        seed=plan.seed,
        execution_order=plan.execution_order,
        pair_id=plan.pair_id,
        order_in_pair=plan.order_in_pair,
        condition_order=plan.condition_order,
        original_pair_id=plan.original_pair_id,
        original_planned_position=plan.original_planned_position,
        snapshot_hash=workspace.snapshot_hash,
        prompt=plan.prompt,
        model_requested=model,
        agent_version=probe.version,
        agent_version_source=probe.version_source,
        agent_version_warning=probe.warning,
        stdout=stdout,
        stderr=stderr,
        exit_code=exit_code,
        timed_out=timed_out,
        elapsed_ms=elapsed,
        hook_debug=hook_text,
        command=command,
        hook_command=prepared.hook_command,
        integration_path=prepared.integration_path,
        isolation=config.isolation,
        hook_layout=post_layout.to_dict(),
        store=store,
        raw_telemetry_paths={
            "stream_jsonl": str(stream_path),
            "hook_debug": str(session_dir / "hook.jsonl") if hook_text else None,
            "workspace": str(dest),
        },
        snapshot_hash_before=prepared.pre_agent_hash,
        snapshot_hash_after=str(after_hash) if after_hash else None,
        files_changed_paths=files_changed,
        files_changed_measured=measured,
        restore_verified=prepared.restore_verified,
        launch_error=launch_error,
        started_at=started,
        finished_at=finished,
        overhaust_commit=commit,
        prompt_file_written=prompt_written,
        isolation_evidence=isolation_evidence,
        variant=config.answer_format_instruction,
        afi_additional_context=(
            afi_context_path.read_text(encoding="utf-8")
            if afi_context_path is not None and afi_context_path.is_file()
            else None
        ),
        afi_context_path=str(afi_context_path) if afi_context_path is not None else None,
        save_additional_context=save_context,
        saved_additional_context=(
            saved_context_path.read_text(encoding="utf-8")
            if saved_context_path is not None and saved_context_path.is_file()
            else None
        ),
        saved_additional_context_path=(
            str(saved_context_path) if saved_context_path is not None else None
        ),
    )
    try:
        return session_from_capture(capture, task)
    except Exception as exc:
        return _session_after_failure(
            plan,
            workspace,
            config,
            probe,
            model,
            session_home,
            isolation_evidence,
            exc,
        )


def _scan_home_or_failed(home: Path) -> Dict[str, Any]:
    """Scan before cleanup. A missing home or a scanner error is a finding."""
    try:
        if not home.is_dir():
            return {
                "names": ["mcp_plugin_scan_failed"],
                "files_checked": [],
                "clean": False,
                "detail": "session home missing",
            }
        return scan_isolated_home_plugins(home)
    except Exception as exc:
        return {
            "names": ["mcp_plugin_scan_failed"],
            "files_checked": [],
            "clean": False,
            "detail": type(exc).__name__,
        }


def _apply_plugin_scan(session: Layer4SessionResult, scan: Dict[str, Any]) -> None:
    supplemental = dict(session.supplemental_telemetry or {})
    supplemental["mcp_plugin_scan"] = scan
    session.supplemental_telemetry = supplemental
    names = [str(name) for name in (scan.get("names") or []) if name]
    if not names:
        return
    reason = plugin_invalid_reason(names)
    reasons = list(session.invalid_reasons or [])
    if reason not in reasons:
        reasons.append(reason)
    session.invalid_reasons = reasons
    session.valid = False


def _session_after_failure(
    plan: SessionPlan,
    workspace: Layer4Workspace,
    config: CursorRunConfig,
    probe: CursorProbe,
    model: str,
    session_home: Path,
    isolation_evidence: Dict[str, Any],
    exc: BaseException,
) -> Layer4SessionResult:
    """Record the plugin scan even when session assembly raises."""
    if config.isolation == ISOLATION_HOME and "mcp_plugin_scan" not in isolation_evidence:
        isolation_evidence["mcp_plugin_scan"] = _scan_home_or_failed(session_home)
    elif config.isolation != ISOLATION_HOME and "mcp_plugin_scan" not in isolation_evidence:
        isolation_evidence["mcp_plugin_scan"] = {
            "names": [],
            "files_checked": [],
            "clean": True,
            "applicable": False,
            "detail": (
                "mcp-toggle inherits the real HOME. Plugin settings are not "
                "written there, and that HOME is not scanned."
            ),
        }
    session = error_session(
        plan,
        snapshot_hash=workspace.snapshot_hash,
        probe=probe,
        message=f"{type(exc).__name__}: {exc}",
        started_at=_now(),
        finished_at=_now(),
        model_requested=model,
        isolation=config.isolation,
    )
    scan = isolation_evidence.get("mcp_plugin_scan")
    if isinstance(scan, dict):
        _apply_plugin_scan(session, scan)
    return session


def _persist_raw(
    sessions: Sequence[Layer4SessionResult],
    results_dir: Path,
    stamp: str,
    *,
    prefix: str = "layer4-cursor",
) -> None:
    results_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{prefix}-{stamp}"
    for session in sessions:
        paths = dict(session.raw_telemetry_paths)
        moved: Dict[str, Optional[str]] = {}
        for key, suffix in (("stream_jsonl", "stream.jsonl"), ("hook_debug", "hook.jsonl")):
            source = paths.get(key)
            if not source or not Path(source).is_file():
                moved[key] = None
                continue
            dest = results_dir / f"{stem}-{session.session_id}.{suffix}"
            if dest.exists():
                raise PreflightError(f"Refusing to overwrite raw telemetry {dest}")
            shutil.copyfile(source, dest)
            moved[key] = str(dest)
        moved["workspace"] = None
        session.raw_telemetry_paths = moved
        supplemental = dict(session.supplemental_telemetry or {})
        context_source = supplemental.get("additional_context_path")
        if context_source and Path(str(context_source)).is_file():
            context_dest = results_dir / f"{stem}-{session.session_id}.additional-context.txt"
            if context_dest.exists():
                raise PreflightError(f"Refusing to overwrite additional context {context_dest}")
            shutil.copyfile(str(context_source), context_dest)
            supplemental["additional_context_path"] = str(context_dest)
            session.supplemental_telemetry = supplemental


def _files_inspected_analysis(sessions: Sequence[Layer4SessionResult]) -> Dict[str, Any]:
    grouped: Dict[Tuple[str, str], List[Layer4SessionResult]] = {}
    for session in sessions:
        grouped.setdefault((session.task_id, session.condition), []).append(session)
    rows = []
    for (task_id, condition), group in sorted(grouped.items()):
        valid = [session for session in group if session.valid]
        values, unavailable = _exact_values(valid, "files_inspected")
        rows.append({
            "task_id": task_id,
            "condition": condition,
            "n_sessions": len(valid),
            "n_invalid_excluded": len(group) - len(valid),
            "mean_files_inspected": _mean(values),
            "n_files_inspected": len(values),
            "files_inspected_unavailable": unavailable,
        })
    return {
        "note": (
            "Files inspected are unique readToolCall paths. The count is exact "
            "only when tool events were parsed. It is never inferred from the "
            "prompt. Means use valid sessions, including failed and incorrect ones."
        ),
        "by_task_condition": rows,
    }


def _correctness_summary(sessions: Sequence[Layer4SessionResult]) -> Dict[str, Any]:
    grouped: Dict[Tuple[str, str], List[Layer4SessionResult]] = {}
    for session in sessions:
        grouped.setdefault((session.task_id, session.condition), []).append(session)
    rows = []
    for (task_id, condition), group in sorted(grouped.items()):
        valid = [session for session in group if session.valid]
        rows.append({
            "task_id": task_id,
            "condition": condition,
            "n_in_dataset": len(group),
            "n_valid": len(valid),
            "n_invalid_excluded_from_means": len(group) - len(valid),
            "n_correct": sum(1 for session in valid if session.correctness is True),
            "n_incorrect": sum(1 for session in valid if session.correctness is False),
            "n_unscored": sum(1 for session in valid if session.correctness is None),
            "n_failed_outcome": sum(1 for session in valid if session.outcome == "failed"),
            "n_error_outcome": sum(1 for session in valid if session.outcome == "error"),
        })
    return {
        "note": MEANS_POLICY,
        "by_task_condition": rows,
    }


def _context_metrics(sessions: Sequence[Layer4SessionResult]) -> Dict[str, Any]:
    rows = []
    verification_counts: Dict[str, int] = {}
    for session in sessions:
        supplemental = session.supplemental_telemetry or {}
        verification = str(supplemental.get("injection_verification") or "unavailable")
        verification_counts[verification] = verification_counts.get(verification, 0) + 1
        if session.condition != "overhaust":
            continue
        rows.append({
            "session_id": session.session_id,
            "task_id": session.task_id,
            "valid": session.valid,
            "context_tokens": session.overhaust_context_tokens.to_dict(),
            "context_bytes": session.overhaust_context_bytes.to_dict(),
            "hook_latency_ms": session.overhaust_hook_latency_ms.to_dict(),
            "retrieval_latency_ms": session.overhaust_retrieval_latency_ms.to_dict(),
            "hook_fired": session.hook_fired,
            "context_injected": session.context_injected,
            "injection_verification": verification,
        })
    return {
        "note": (
            "OverHaust context tokens are TokenEstimator counts (ESTIMATED). "
            "They are not subtracted from provider tokens. Retrieval latency "
            "stays UNAVAILABLE. injection_verification is store+hook when the "
            "local session store was readable, otherwise hook-log-only."
        ),
        "injection_verification_counts": verification_counts,
        "overhaust_sessions": rows,
    }


def _markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Layer 4 Cursor instrumentation run" + (" (INTERIM)" if report.get("interim") else ""),
        "",
    ]
    if report.get("interim"):
        lines.extend([
            "INTERIM. This is not the final run report. "
            f"It contains sessions completed through index {report.get('interim_after_session')}.",
            "",
        ])
    lines.extend([
        report["claim_policy"],
        "",
        PROMPT_CACHE_POLICY,
        "",
        "Cursor `cacheReadTokens` is a separate bucket from `inputTokens`. "
        "Do not compare these figures to Codex.",
        "",
        "## Methodology",
        "",
        report.get("methodology") or "",
        "",
        "### Telemetry availability",
        "",
        "| Field | Label |",
        "|-------|-------|",
    ])
    for item in report.get("telemetry_catalog") or []:
        lines.append(f"| `{item['field']}` | {item['label']} |")
    if report.get("variant"):
        integration_line = (
            f"- Integration: OverHaust uses `{report.get('integration_mode')}`; "
            "baseline uses `cursor_afi_instruction_hook`"
        )
    else:
        integration_line = (
            f"- Integration: OverHaust uses `{report.get('integration_mode')}`; baseline uses `none`"
        )
    if report.get("variant"):
        lines.extend([
            f"- Variant: `{report.get('variant')}`",
            "- Answer-format instruction:",
            "",
            str(report.get("answer_format_instruction") or ""),
            "",
            "The instruction block is that sentence plus one newline. "
            "The separator is `---\\n`. "
            "OverHaust additional_context is the instruction block, the separator, "
            "then the unchanged OverHaust payload. "
            "Baseline additional_context is the instruction sentence only.",
            "",
        ])
    if report.get("save_additional_context"):
        lines.extend([
            "- `--save-additional-context` is on. OverHaust saves the exact "
            "sessionStart additional_context text. Baseline injects none "
            "(`additional_context_bytes` 0).",
            "",
        ])
    lines.extend([
        "",
        f"- Mode: `{report['mode']}`",
        f"- Preset: `{report['preset']}` ({report.get('planned_session_count')} planned sessions)",
        f"- Agent: `{report.get('agent')}` {report.get('agent_version') or 'version unavailable'}",
        f"- Model requested: `{report.get('model_requested')}`",
        f"- Isolation: `{report.get('isolation')}`",
        integration_line,
        f"- Seed: `{report.get('seed')}`",
        f"- Fixture hash: `{report.get('snapshot_hash')}`",
        f"- OverHaust commit: `{report.get('overhaust_commit') or 'unavailable'}`",
        f"- Repository: `{report.get('repository')}`",
        f"- Sessions recorded: {report.get('recorded_session_count')}",
        f"- Sessions dropped: {report.get('dropped_session_count')}",
        "",
    ])
    if report.get("reps_overridden"):
        if report.get("task_filter"):
            kept = ", ".join(str(task_id) for task_id in report.get("task_filter") or [])
            lines.append(
                f"- Reps: `{report.get('reps')}` (--reps override; "
                f"{report.get('preset')} default is {report.get('preset_reps')}). "
                f"Task filter kept: {kept}."
            )
        else:
            lines.append(
                f"- Reps: `{report.get('reps')}` (--reps override; "
                f"{report.get('preset')} default is {report.get('preset_reps')}). "
                f"This run uses all 5 tasks and {report.get('reps')} reps."
            )
        lines.append("")
    if report.get("task_filter") and not report.get("reps_overridden"):
        kept = ", ".join(str(task_id) for task_id in report.get("task_filter") or [])
        lines.append(f"- Task filter kept: {kept}.")
        lines.append("")
    if report.get("gate_events"):
        for event in report["gate_events"]:
            lines.append(
                f"- Gate after session {event.get('index')} at {event.get('time')}: "
                f"{event.get('decision')}"
            )
        lines.append("")
    elif report.get("gate_note"):
        lines.append(f"- {report['gate_note']}")
        lines.append("")
    if report.get("stopped_early"):
        lines.append(
            f"- Stopped early at `{report.get('stopped_at_session')}`: "
            f"{report.get('stop_reason')}"
        )
        lines.append("")
        preflight_scan = ((report.get("preflight") or {}).get("mcp_plugin_scan") or {})
        preflight_names = preflight_scan.get("names") or []
        if preflight_names:
            lines.append(
                "- Startup scan names: `" + ", ".join(str(name) for name in preflight_names) + "`"
            )
            lines.append("")
    lines.extend([
        MEANS_POLICY,
        "",
        "## Planned execution order",
        "",
        "| Seq | Session | Task | Condition | Rep | Integration | Prompt sha256 |",
        "|----:|---------|------|-----------|----:|-------------|---------------|",
    ])
    for entry in report.get("planned_execution_order") or []:
        lines.append(
            "| {seq} | `{sid}` | `{task}` | {cond} | {rep} | `{mode}` | `{prompt}` |".format(
                seq=entry.get("sequence"),
                sid=entry.get("session_id"),
                task=entry.get("task_id"),
                cond=entry.get("condition"),
                rep=entry.get("rep"),
                mode=entry.get("integration_mode"),
                prompt=entry.get("prompt_sha256"),
            )
        )
    lines.extend(["", "## Sessions", ""])
    if not report.get("sessions"):
        lines.append("No sessions were executed.")
        lines.append("")
    else:
        lines.extend([
            "| Order | Session | Task | Condition | Rep | Outcome | Valid | Correct | Input | cacheRead | Output | Tools | Files | Context tokens |",
            "|------:|---------|------|-----------|----:|---------|-------|---------|------:|----------:|-------:|------:|------:|---------------:|",
        ])
        for session in report["sessions"]:
            lines.append(_session_row(session))
        lines.append("")
    lines.extend(_plugin_scan_lines(report.get("sessions") or []))
    lines.extend([
        "## Means by task and condition",
        "",
        (report.get("cache_analysis") or {}).get("note") or CURSOR_CACHE_NOTE,
        "",
        "| Task | Condition | n | Mean input | Mean cacheRead | cacheRead/input | Mean output | Mean total |",
        "|------|-----------|--:|-----------:|---------------:|----------------:|------------:|-----------:|",
    ])
    for row in (report.get("cache_analysis") or {}).get("by_task_condition") or []:
        lines.append(
            "| `{task}` | {cond} | {n} | {inp} | {cached} | {rate} | {out} | {total} |".format(
                task=row.get("task_id"),
                cond=row.get("condition"),
                n=row.get("n_sessions"),
                inp=_fmt_number(row.get("mean_input_tokens")),
                cached=_fmt_number(row.get("mean_cached_input_tokens")),
                rate=_fmt_number(row.get("cached_input_rate")),
                out=_fmt_number(row.get("mean_output_tokens")),
                total=_fmt_number(row.get("mean_total_tokens")),
            )
        )
    lines.extend([
        "",
        "### Tool calls",
        "",
        "| Task | Condition | n | Mean tool calls | Zero-tool sessions | Unavailable | Invalid excluded |",
        "|------|-----------|--:|----------------:|-------------------:|------------:|-----------------:|",
    ])
    for row in ((report.get("agent_behavior") or {}).get("by_task_condition")) or []:
        lines.append(
            "| `{task}` | {cond} | {n} | {mean} | {zero} | {unavail} | {invalid} |".format(
                task=row.get("task_id"),
                cond=row.get("condition"),
                n=row.get("n_sessions"),
                mean=_fmt_number(row.get("mean_tool_calls")),
                zero=row.get("zero_tool_call_sessions"),
                unavail=row.get("tool_calls_unavailable"),
                invalid=row.get("n_invalid_excluded"),
            )
        )
    lines.extend([
        "",
        "### Files inspected",
        "",
        ((report.get("files_inspected_analysis") or {}).get("note") or ""),
        "",
        "| Task | Condition | n | Mean files inspected | Unavailable | Invalid excluded |",
        "|------|-----------|--:|---------------------:|------------:|-----------------:|",
    ])
    for row in ((report.get("files_inspected_analysis") or {}).get("by_task_condition")) or []:
        lines.append(
            "| `{task}` | {cond} | {n} | {mean} | {unavail} | {invalid} |".format(
                task=row.get("task_id"),
                cond=row.get("condition"),
                n=row.get("n_sessions"),
                mean=_fmt_number(row.get("mean_files_inspected")),
                unavail=row.get("files_inspected_unavailable"),
                invalid=row.get("n_invalid_excluded"),
            )
        )
    lines.extend([
        "",
        "### Correctness",
        "",
        "| Task | Condition | In dataset | Valid | Correct | Incorrect | Unscored | Failed |",
        "|------|-----------|-----------:|------:|--------:|----------:|---------:|-------:|",
    ])
    for row in ((report.get("correctness") or {}).get("by_task_condition")) or []:
        lines.append(
            "| `{task}` | {cond} | {dataset} | {valid} | {ok} | {bad} | {none} | {failed} |".format(
                task=row.get("task_id"),
                cond=row.get("condition"),
                dataset=row.get("n_in_dataset"),
                valid=row.get("n_valid"),
                ok=row.get("n_correct"),
                bad=row.get("n_incorrect"),
                none=row.get("n_unscored"),
                failed=row.get("n_failed_outcome"),
            )
        )
    lines.extend([
        "",
        "### Context metrics",
        "",
        ((report.get("context_metrics") or {}).get("note") or ""),
        "",
        f"Injection verification counts: `{json.dumps((report.get('context_metrics') or {}).get('injection_verification_counts') or {})}`",
        "",
    ])
    if report.get("mode") == "dry_run":
        lines.extend(["## Dry run", "", "No cursor-agent process was started.", ""])
        if report.get("variant"):
            lines.append(
                "Answer-format instruction: "
                + str(report.get("answer_format_instruction") or "")
            )
            lines.append("")
            for row in report.get("answer_format_preview") or []:
                lines.append(
                    "- `{sid}` {cond} instruction_bytes={ib} "
                    "overhaust_context_bytes={ob} estimated_context_tokens={tok} "
                    "additional_context_total_bytes={tb}".format(
                        sid=row.get("session_id"),
                        cond=row.get("condition"),
                        ib=row.get("instruction_bytes"),
                        ob=row.get("overhaust_context_bytes"),
                        tok=row.get("estimated_context_tokens"),
                        tb=row.get("additional_context_total_bytes"),
                    )
                )
            lines.append("")
    lines.append(PROMPT_CACHE_POLICY)
    lines.append("")
    return "\n".join(lines)


def _cell(session: Dict[str, Any], name: str) -> str:
    figure = session.get(name) or {}
    if figure.get("kind") == "unavailable" or figure.get("value") is None:
        return "unavailable"
    return f"{figure.get('value')} ({figure.get('kind')})"


def _plugin_scan_lines(sessions: Sequence[Dict[str, Any]]) -> List[str]:
    if not sessions:
        return []
    lines = [
        "## MCP and plugin scan",
        "",
        "Each isolated-home session records `mcp_plugin_scan` before its temp "
        "HOME is deleted, including when the session fails. Empty `names` means "
        "those paths were checked and no unexpected plugin, MCP server, or "
        "MCP connection was found. OverHaust in the temp HOME is unexpected. "
        "Only the harness sentinel `layer4-home-sentinel` is ignored. "
        "The exact npx package `typescript-language-server` is allowlisted and "
        "still recorded in `allowed_packages_seen`.",
        "",
        NPX_ALLOWLIST_REASON,
        "",
    ]
    for session in sessions:
        supplemental = session.get("supplemental_telemetry") or {}
        scan = supplemental.get("mcp_plugin_scan")
        if not isinstance(scan, dict):
            evidence = supplemental.get("isolation_evidence") or {}
            scan = evidence.get("mcp_plugin_scan") if isinstance(evidence, dict) else None
        if not isinstance(scan, dict):
            continue
        names = scan.get("names") or []
        allowed = scan.get("allowed_packages_seen") or []
        shown = ", ".join(names) if names else "(none)"
        allowed_shown = ", ".join(allowed) if allowed else "(none)"
        checked = ", ".join(scan.get("files_checked") or []) or "(none)"
        lines.append(
            f"- `{session.get('session_id')}`: names `{shown}`; "
            f"allowed npx packages `{allowed_shown}`; files checked `{checked}`"
        )
    lines.append("")
    return lines


def _session_row(session: Dict[str, Any]) -> str:
    return (
        "| {order} | `{sid}` | `{task}` | {cond} | {rep} | {outcome} | {valid} | {correct} | "
        "{inp} | {cached} | {out} | {tools} | {files} | {ctx} |"
    ).format(
        order=session.get("execution_order"),
        sid=session.get("session_id"),
        task=session.get("task_id"),
        cond=session.get("condition"),
        rep=session.get("rep"),
        outcome=session.get("outcome"),
        valid=session.get("valid"),
        correct=session.get("correctness"),
        inp=_cell(session, "agent_input_tokens"),
        cached=_cell(session, "agent_cached_input_tokens"),
        out=_cell(session, "agent_output_tokens"),
        tools=_cell(session, "tool_calls"),
        files=_cell(session, "files_inspected"),
        ctx=_cell(session, "overhaust_context_tokens"),
    )


def format_cursor_dry_run(report: Dict[str, Any]) -> str:
    lines = [
        "Dry run only. Launching nothing.",
        f"preset: {report.get('preset')}",
        f"repository: {report.get('repository')}",
        f"fixture: {report.get('repo_size')}",
        f"fixture_hash: {report.get('snapshot_hash')}",
        f"commit: {report.get('overhaust_commit') or 'unavailable'}",
        f"model: {report.get('model_requested')}",
        f"isolation: {report.get('isolation')}",
        f"integration_mode: {report.get('integration_mode')}",
        f"output_dir: {report.get('output_dir')}",
        f"planned_sessions: {report.get('planned_session_count')}",
        "task_order:",
    ]
    for entry in report.get("planned_execution_order") or []:
        lines.append(
            "  {seq}. task={task} condition={cond} rep={rep} "
            "integration={mode} prompt_sha256={prompt} session={sid}".format(
                seq=entry.get("sequence"),
                task=entry.get("task_id"),
                cond=entry.get("condition"),
                rep=entry.get("rep"),
                mode=entry.get("integration_mode"),
                prompt=entry.get("prompt_sha256"),
                sid=entry.get("session_id"),
            )
        )
    preview = report.get("answer_format_preview")
    if preview:
        lines.append(
            "answer_format_instruction: " + str(report.get("answer_format_instruction") or "")
        )
        lines.append("additional_context:")
        for row in preview:
            lines.append(
                "  session={sid} condition={cond} rep={rep} "
                "instruction_bytes={ib} overhaust_context_bytes={ob} "
                "estimated_context_tokens={tok} additional_context_total_bytes={tb} "
                "overhaust_context_sha256={oh} additional_context_sha256={ah}".format(
                    sid=row.get("session_id"),
                    cond=row.get("condition"),
                    rep=row.get("rep"),
                    ib=row.get("instruction_bytes"),
                    ob=row.get("overhaust_context_bytes"),
                    tok=row.get("estimated_context_tokens"),
                    tb=row.get("additional_context_total_bytes"),
                    oh=row.get("overhaust_context_sha256"),
                    ah=row.get("additional_context_sha256"),
                )
            )
    saved_preview = report.get("additional_context_preview")
    if saved_preview:
        lines.append("save_additional_context: true")
        lines.append("additional_context:")
        for row in saved_preview:
            if row.get("condition") == "baseline":
                lines.append(
                    "  session={sid} condition=baseline rep={rep} "
                    "additional_context_bytes=0 injected=false".format(
                        sid=row.get("session_id"),
                        rep=row.get("rep"),
                    )
                )
            else:
                lines.append(
                    "  session={sid} condition={cond} rep={rep} "
                    "additional_context_bytes={nbytes} additional_context_sha256={sha}".format(
                        sid=row.get("session_id"),
                        cond=row.get("condition"),
                        rep=row.get("rep"),
                        nbytes=row.get("additional_context_bytes"),
                        sha=row.get("additional_context_sha256"),
                    )
                )
    lines.append("telemetry:")
    for row in telemetry_catalog_lines():
        lines.append(f"  {row}")
    lines.append(PROMPT_CACHE_POLICY)
    return "\n".join(lines)


def _methodology() -> str:
    return "\n".join([
        "The Cursor condition compares baseline headless `cursor-agent` sessions "
        "with the same argv plus one `sessionStart` hook. The hook calls "
        "`invoke_context_request` and returns `additional_context`. There is "
        "no benchmark-only retrieval path. The task prompts and the Layer 3 "
        "rubric are unchanged.",
        "",
        PROMPT_FILE_POLICY,
        "",
        "Two isolation strategies are implemented. `isolated-home` runs each "
        "session with HOME set to an empty directory and authenticates with "
        "CURSOR_API_KEY. No credential files are copied. Every isolated-home "
        "preflight command (`--version`, `status`, `models`, `mcp list`) uses "
        "that same kind of temp HOME, so the probe does not write the real "
        "~/.cursor. The default probe timeout is 120 seconds because "
        "`mcp list` can block in `security add-generic-password`. The preflight "
        "records each command's elapsed time. It checks whether `mcp list` "
        "shows only the sentinel and does not show overhaust, and it does not "
        "call `mcp disable`. The macOS login keychain is outside HOME. The "
        "harness compares cursor-user item metadata before and after preflight "
        "and each session, without reading secret values. A change makes "
        "isolated-home unusable and stops a real run. On non-macOS that check "
        "is UNAVAILABLE, not passed. Child environments drop CURSOR_AGENT, "
        "CURSOR_CONVERSATION_ID, and CURSOR_REQUEST_ID. `mcp-toggle` runs "
        "`cursor-agent mcp disable overhaust` "
        "with cwd set to each session's fresh temp workspace (both conditions "
        "the same way), then `mcp list` from that same cwd. The CLI writes "
        "`~/.cursor/projects/<slug>/mcp-disabled.json` for that cwd. The "
        "harness finds the slug by diffing `~/.cursor/projects` and deletes "
        "only directories that appeared for that call. A slug that already "
        "existed is not modified. Preflight does the same in a throwaway "
        "directory and probes only the strategy named by `--isolation`. "
        "No preflight command uses the user home or a project directory as "
        "cwd. `mcp list` and `mcp disable` start MCP servers, so each "
        "workspace calls each of them once. Other global MCP servers stay "
        "loaded under mcp-toggle. A session where overhaust is still listed "
        "or loaded is invalid.",
        "",
        "Isolated-home writes `{\"plugins\": {}}` to `.cursor/settings.json` in "
        "the temp HOME before any cursor-agent process, for both conditions "
        "and for preflight. That is the setting cursor-agent 2026.09.26 uses "
        "for local plugins (only entries with enabled:true load). The command "
        "does not pass `--plugin-dir` or `--approve-mcps`. Account cursor-public "
        "plugins still sync on authenticated profiles; no supported flag "
        "disables that, and plugin MCP servers bypass mcp-approvals.json. "
        "After the probe and after every session, including when the session "
        "raises or times out, and before the temp HOME is deleted, the harness "
        "scans that HOME for plugin cache entries, MCP server names (including "
        "OverHaust), mcp-auth.json registration names, and npx package fetches. "
        "Any name makes the session invalid and stops the run, except the exact "
        "npx package typescript-language-server, which is recorded in "
        "`allowed_packages_seen` and is not a finding. "
        + NPX_ALLOWLIST_REASON + " "
        "A name found in the probe stops the run before session 0 and still writes "
        "the report. The report records `mcp_plugin_scan` even when no names are found.",
        "",
        "Injection is checked from the hook debug record (fired, error, exact "
        "context bytes, ESTIMATED TokenEstimator tokens, latency). When "
        "`~/.cursor/chats/<hash>/<session>/store.db` can be scanned, the "
        "OverHaust marker must be present for OverHaust sessions and absent "
        "for baseline. If the store cannot be parsed, verification is recorded "
        "as hook-log-only.",
        "",
        "Passing `--model` rewrites `cli-config.json` model keys "
        "(`model`, `selectedModel`, `modelParameters`, `hasChangedDefaultModel`, "
        "`modelSelectionHistory`). The harness snapshots those keys, plus "
        "`agent-cli-state.json` and `statsig-cache.json`, and restores them "
        "after the run, including on failure.",
        "",
        PROMPT_CACHE_POLICY,
        "",
        CURSOR_CLAIM_POLICY,
    ])


def _stop_reason(session: Layer4SessionResult) -> Optional[str]:
    reasons = list(session.invalid_reasons or [])
    reason_set = set(reasons)
    parts: List[str] = []
    if reason_set & {"overhaust_mcp_tool_called", "overhaust_mcp_tool_available"}:
        parts.append(MCP_STOP_REASON)
    if "keychain_modified" in reason_set:
        parts.append(KEYCHAIN_STOP_REASON)
    for reason in reasons:
        if reason.startswith(PLUGIN_INVALID_PREFIX):
            parts.append(
                reason
                + " That session is invalid and the run stopped before the next session."
            )
            break
    if not parts:
        return None
    return " ".join(parts)


def _mcp_cleanup_report(
    sessions: Sequence[Layer4SessionResult],
    isolation: str,
) -> Optional[Dict[str, Any]]:
    if isolation != ISOLATION_MCP:
        return None
    rows = []
    ok = True
    for session in sessions:
        evidence = (session.supplemental_telemetry or {}).get("isolation_evidence") or {}
        verified = evidence.get("cleanup_verified") is True
        ok = ok and verified
        rows.append({
            "session_id": session.session_id,
            "cleanup_verified": verified,
            "created_slugs": evidence.get("created_slugs"),
            "removed_slugs": evidence.get("removed_slugs"),
            "refused_preexisting_slugs": evidence.get("refused_preexisting_slugs"),
            "overhaust_listed": evidence.get("overhaust_listed"),
        })
    return {"cleanup_verified": ok, "restored": ok, "sessions": rows}


def _integration_mode(condition: str, variant: Optional[str] = None) -> str:
    if condition == "overhaust":
        return "cursor_session_start_hook"
    if is_afi(variant):
        return "cursor_afi_instruction_hook"
    return "none"


def _planned_entry(
    plan: SessionPlan,
    index: int,
    variant: Optional[str] = None,
) -> Dict[str, Any]:
    entry = _order_entry(plan, index)
    entry["integration_mode"] = _integration_mode(plan.condition, variant)
    entry["prompt_sha256"] = prompt_sha256(plan.prompt)
    return entry


def write_cursor_report(
    report: Dict[str, Any],
    results_dir: Path,
    *,
    stamp: Optional[str] = None,
    prefix: str = "layer4-cursor",
) -> Dict[str, str]:
    paths = allocate_cursor_result_paths(results_dir, stamp, prefix=prefix)
    payload = json.dumps(report, indent=2) + "\n"
    json_path = paths["json"]
    md_path = paths["md"]
    tmp_json = json_path.with_suffix(json_path.suffix + ".tmp")
    tmp_md = md_path.with_suffix(md_path.suffix + ".tmp")
    tmp_json.write_text(payload, encoding="utf-8")
    tmp_md.write_text(_markdown(report), encoding="utf-8")
    os.replace(tmp_json, json_path)
    os.replace(tmp_md, md_path)
    return {"json": str(json_path), "md": str(md_path), "stamp": str(paths["stamp"])}


def _select_cursor_tasks(task_ids: Optional[Sequence[str]]) -> List[BenchmarkTask]:
    """Frozen five by default. An opt-in id loads only when ``--task`` names it."""
    tasks = load_full_tasks()
    if not task_ids:
        return tasks
    try:
        return filter_tasks(tasks, task_ids)
    except ValueError as missing:
        try:
            optin = load_task_set("optin")
        except FileNotFoundError:
            raise missing
        known = {task.task_id for task in tasks}
        pool = list(tasks) + [task for task in optin if task.task_id not in known]
        return filter_tasks(pool, task_ids)


def run_cursor(config: Optional[CursorRunConfig] = None) -> Dict[str, Any]:
    """Execute a Cursor preset, or write its plan when `dry_run` is set."""
    config = config or CursorRunConfig()
    if config.preset not in {PILOT_NAME, FULL_NAME}:
        raise PreflightError(
            f"Unknown preset {config.preset!r}. Use {PILOT_NAME!r} or {FULL_NAME!r}."
        )
    if config.isolation not in ISOLATIONS:
        raise PreflightError(
            f"Unknown isolation {config.isolation!r}. "
            f"Use {ISOLATION_HOME!r} or {ISOLATION_MCP!r}."
        )
    model = config.model or CURSOR_DEFAULT_MODEL
    config.model = model
    try:
        require_variant(config.answer_format_instruction)
    except ValueError as exc:
        raise PreflightError(str(exc)) from exc
    name_prefix = result_prefix(config.answer_format_instruction)
    try:
        tasks = _select_cursor_tasks(config.task_ids)
    except ValueError as exc:
        raise PreflightError(str(exc)) from exc
    reps, reps_overridden = resolve_cursor_reps(config.preset, config.reps)
    try:
        selected = normalize_conditions(config.conditions)
    except ValueError as exc:
        raise PreflightError(str(exc)) from exc
    plans = plan_matrix(tasks, seed=config.seed, reps=reps, conditions=selected)
    gate_indices = (
        validate_gate_after(config.gate_after, len(plans))
        if config.gate_after is not None
        else []
    )
    by_id = {task.task_id: task for task in tasks}
    env = dict(config.env if config.env is not None else os.environ)
    repo_root = config.repo_root or Path(__file__).resolve().parents[2]
    results_dir = Path(config.results_dir or default_results_dir())
    state_home = config.state_home or Path.home()
    binary = config.cursor_bin or shutil.which("cursor-agent") or ""
    commit = overhaust_commit(repo_root)
    hook_command = cursor_hook_command(repo_root, config.python or sys.executable)

    builder = config.workspace_builder or (lambda task_list: build_fixture_workspace(task_list))
    workspace = builder(tasks)
    try:
        runner = config.command_runner or default_cursor_command_runner
        preflight: Optional[Dict[str, Any]] = None
        probe = config.probe
        sessions: List[Layer4SessionResult] = []
        state_restore: Optional[Dict[str, Any]] = None
        mcp_cleanup: Optional[Dict[str, Any]] = None
        stopped_at: Optional[str] = None
        stop_reason: Optional[str] = None
        reserved = allocate_cursor_result_paths(results_dir, config.stamp, prefix=name_prefix)
        used_stamp = str(reserved["stamp"])
        gate_path = gate_file_path(results_dir, used_stamp, prefix=name_prefix)
        gate_events: List[Dict[str, Any]] = []
        interrupted = False
        gate_set = set(gate_indices)

        def assemble(*, interim: bool = False, interim_after: Optional[int] = None) -> Dict[str, Any]:
            current = probe or CursorProbe(
                agent="cursor",
                version=None,
                version_source="unavailable",
                binary=binary or None,
                warning=None,
            )
            cache = cache_analysis(sessions)
            cache["note"] = CURSOR_CACHE_NOTE
            planned = [
                _planned_entry(plan, index, config.answer_format_instruction)
                for index, plan in enumerate(plans)
            ]
            actual = [_order_entry(session, index) for index, session in enumerate(sessions)]
            for entry, session in zip(actual, sessions):
                entry["integration_mode"] = session.integration_path
            built: Dict[str, Any] = {
                "schema_version": CURSOR_RUN_SCHEMA_VERSION,
                "protocol_version": CURSOR_PROTOCOL_VERSION,
                "session_schema_version": SCHEMA_VERSION,
                "benchmark_version": BENCHMARK_VERSION,
                "layer": 4,
                "preset": config.preset,
                "mode": _run_mode(config),
                "instrumentation_only": True,
                "claim_policy": CURSOR_CLAIM_POLICY,
                "cache_control_note": PROMPT_CACHE_POLICY,
                "methodology": (
                    _methodology() + "\n\n" + AFI_METHODOLOGY
                    if is_afi(config.answer_format_instruction)
                    else _methodology()
                ),
                "prompt_file_policy": PROMPT_FILE_POLICY,
                "means_policy": MEANS_POLICY,
                "telemetry_catalog": [dict(item) for item in TELEMETRY_CATALOG],
                "generated_at": _now(),
                "seed": config.seed,
                "execution_order_policy": _execution_order_policy(
                    config.preset, reps, reps_overridden
                ),
                "agent": "cursor",
                "agent_version": current.version,
                "agent_version_source": current.version_source,
                "agent_version_warning": current.warning,
                "model_requested": model,
                "model_pinned": True,
                "isolation": config.isolation,
                "integration_mode": "cursor_session_start_hook",
                "permissions": dict(CURSOR_PERMISSIONS),
                "snapshot_hash": workspace.snapshot_hash,
                "repo_size": workspace.repo_size,
                "project_id": workspace.project_id,
                "repository": str(workspace.root),
                "overhaust_commit": commit,
                "fixture_commit": None,
                "fixture_commit_kind": "unavailable",
                "task_ids": [task.task_id for task in tasks],
                "reps": reps,
                "conditions": list(selected),
                "planned_session_count": len(plans),
                "recorded_session_count": len(sessions),
                "dropped_session_count": 0 if config.dry_run else len(plans) - len(sessions),
                "planned_execution_order": planned,
                "actual_execution_order": actual,
                "plans": [plan.to_dict() for plan in plans],
                "sessions": [session.to_dict() for session in sessions],
                "cache_analysis": cache,
                "agent_behavior": agent_behavior(sessions),
                "files_inspected_analysis": _files_inspected_analysis(sessions),
                "correctness": _correctness_summary(sessions),
                "context_metrics": _context_metrics(sessions),
                "preflight": preflight,
                "state_restore": state_restore,
                "mcp_cleanup": mcp_cleanup,
                "stopped_early": True if interrupted else stopped_at is not None,
                "stopped_at_session": stopped_at,
                "stop_reason": (
                    "interrupted"
                    if interrupted
                    else (stop_reason if stopped_at is not None else None)
                ),
                "output_dir": str(results_dir),
                "token_accounting_note": CURSOR_TOKEN_ACCOUNTING,
                "comparability": (
                    "Do not compare Cursor token figures to Codex token figures. "
                    "cacheReadTokens is not included in inputTokens."
                ),
            }
            if is_afi(config.answer_format_instruction):
                built["variant"] = config.answer_format_instruction
                built["answer_format_instruction"] = INSTRUCTION
                built["answer_format_wrapper"] = wrapper_record()
                if config.dry_run:
                    preview_rows = preview_answer_format(plans, workspace.db_path)
                    for row in preview_rows:
                        text = row.pop("additional_context", None)
                        if text is None:
                            continue
                        dest = results_dir / (
                            f"{name_prefix}-{used_stamp}-{row['session_id']}"
                            ".additional-context.txt"
                        )
                        if dest.exists():
                            raise PreflightError(
                                f"Refusing to overwrite additional context {dest}"
                            )
                        dest.write_text(text, encoding="utf-8")
                        row["additional_context_path"] = str(dest)
                    built["answer_format_preview"] = preview_rows
            elif config.save_additional_context:
                built["save_additional_context"] = True
                built["methodology"] = _methodology() + "\n\n" + SAVE_CONTEXT_METHODOLOGY
                if config.dry_run:
                    preview_rows = preview_saved_context(plans, workspace.db_path)
                    for row in preview_rows:
                        text = row.pop("additional_context", None)
                        if not text:
                            continue
                        dest = results_dir / (
                            f"{name_prefix}-{used_stamp}-{row['session_id']}"
                            ".additional-context.txt"
                        )
                        if dest.exists():
                            raise PreflightError(
                                f"Refusing to overwrite additional context {dest}"
                            )
                        dest.write_text(text, encoding="utf-8")
                        row["additional_context_path"] = str(dest)
                    built["additional_context_preview"] = preview_rows
            if config.task_ids:
                built["task_filter"] = [task.task_id for task in tasks]
                built["execution_order_policy"] = (
                    str(built["execution_order_policy"])
                    + " Task filter kept: "
                    + ", ".join(task.task_id for task in tasks)
                    + "."
                )
            if len(selected) == 1:
                built["single_condition"] = selected[0]
            if reps_overridden:
                built["reps_overridden"] = True
                built["preset_reps"] = cursor_reps(config.preset)
            if config.gate_after is not None:
                built["gate_after"] = list(gate_indices)
                built["gate_events"] = [dict(item) for item in gate_events]
                if config.dry_run:
                    built["gate_note"] = _GATE_DRY_RUN_NOTE
            if interim:
                built["interim"] = True
                built["report_status"] = "INTERIM"
                built["interim_after_session"] = interim_after
            return built

        try:
            if not config.dry_run:
                if not binary:
                    raise PreflightError(
                        "cursor-agent is not on PATH. Install it or pass --cursor-bin. "
                        "The run does not start without it."
                    )
                preflight = run_cursor_preflight(
                    binary=binary,
                    env=env,
                    isolation=config.isolation,
                    model=model,
                    state_home=state_home,
                    runner=runner,
                    probe_timeout_s=config.probe_timeout_s,
                    security_runner=config.security_runner,
                    platform=config.platform,
                )
                if not preflight.get("selected_usable"):
                    plugin_names = list(
                        ((preflight.get("mcp_plugin_scan") or {}).get("names")) or []
                    )
                    if plugin_names:
                        stopped_at = "preflight"
                        stop_reason = (
                            plugin_invalid_reason(plugin_names)
                            + " Startup scan found an unexpected plugin, MCP server, "
                            "or MCP connection before session 0. No further sessions "
                            "were launched."
                        )
                    else:
                        raise PreflightError(
                            "Cursor preflight failed. No model session was started. "
                            + json.dumps(preflight)
                        )
                else:
                    if probe is None:
                        probe = CursorProbe(
                            agent="cursor",
                            version=preflight.get("version"),
                            version_source=str(preflight.get("version_source") or "unavailable"),
                            binary=binary,
                            warning=None,
                        )
                    guard = CursorStateGuard(state_home)
                    guard.snapshot()
                    run_dir = Path(tempfile.mkdtemp(prefix="layer4-cursor-"))
                    try:
                        for index, plan in enumerate(plans):
                            active_hook = hook_command
                            if is_afi(config.answer_format_instruction):
                                active_hook = cursor_afi_hook_command(
                                    repo_root,
                                    config.python or sys.executable,
                                    condition=plan.condition,
                                )
                            try:
                                session = _execute_session(
                                    plan,
                                    by_id[plan.task_id],
                                    workspace,
                                    config,
                                    probe=probe,
                                    binary=binary,
                                    env=env,
                                    run_dir=run_dir,
                                    runner=runner,
                                    hook_command=active_hook,
                                    state_home=state_home,
                                    commit=commit,
                                )
                            except Exception as exc:
                                session = error_session(
                                    plan,
                                    snapshot_hash=workspace.snapshot_hash,
                                    probe=probe,
                                    message=f"{type(exc).__name__}: {exc}",
                                    started_at=_now(),
                                    finished_at=_now(),
                                    model_requested=model,
                                    isolation=config.isolation,
                                )
                                home = run_dir / plan.session_id / "home"
                                if config.isolation == ISOLATION_HOME:
                                    _apply_plugin_scan(session, _scan_home_or_failed(home))
                                else:
                                    _apply_plugin_scan(session, {
                                        "names": [],
                                        "files_checked": [],
                                        "clean": True,
                                        "applicable": False,
                                        "detail": (
                                            "mcp-toggle inherits the real HOME. Plugin settings "
                                            "are not written there, and that HOME is not scanned."
                                        ),
                                    })
                            sessions.append(session)
                            reason = _stop_reason(session)
                            if reason:
                                stopped_at = session.session_id
                                stop_reason = reason
                                break
                            if index in gate_set:
                                interim_paths = write_cursor_report(
                                    assemble(interim=True, interim_after=index),
                                    results_dir,
                                    stamp=f"{used_stamp}-interim-after-{index}",
                                    prefix=name_prefix,
                                )
                                if config.gate_wait is not None:
                                    decision = str(config.gate_wait(gate_path)).strip().lower()
                                else:
                                    decision = poll_gate_file(gate_path, config.gate_sleeper)
                                if decision not in _GATE_DECISIONS:
                                    raise PreflightError(
                                        f"Gate decision {decision!r} is not continue or stop"
                                    )
                                gate_events.append({
                                    "index": index,
                                    "time": _now(),
                                    "decision": decision,
                                    "interim_json": interim_paths["json"],
                                    "interim_md": interim_paths["md"],
                                    "gate_file": str(gate_path),
                                })
                                if decision == "stop":
                                    stopped_at = session.session_id
                                    stop_reason = f"gate declined after session {index}"
                                    break
                        _persist_raw(sessions, results_dir, used_stamp, prefix=name_prefix)
                    finally:
                        shutil.rmtree(run_dir, ignore_errors=True)
                        state_restore = guard.restore()
                        mcp_cleanup = _mcp_cleanup_report(sessions, config.isolation)
            else:
                probe = probe or CursorProbe(
                    agent="cursor",
                    version=None,
                    version_source="unavailable",
                    binary=binary or None,
                    warning="dry run did not probe cursor-agent",
                )
        except KeyboardInterrupt:
            interrupted = True
            stop_reason = "interrupted"

        if probe is None:
            probe = CursorProbe(
                agent="cursor",
                version=None,
                version_source="unavailable",
                binary=binary or None,
                warning=None,
            )

        report = assemble()
        if config.dry_run:
            report["dry_run_note"] = "No cursor-agent process was started."
            report["dry_run_text"] = format_cursor_dry_run(report)
        paths = write_cursor_report(report, results_dir, stamp=used_stamp, prefix=name_prefix)
        report["_output_paths"] = paths
        report["output_dir"] = str(results_dir)
        if config.dry_run:
            report["dry_run_text"] = format_cursor_dry_run(report)
        if interrupted:
            raise KeyboardInterrupt()
        return report
    finally:
        workspace.close()
        try:
            release_sqlite_resources()
        except Exception:
            pass
