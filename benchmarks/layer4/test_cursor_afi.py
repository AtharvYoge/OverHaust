"""afi-v1 is opt-in. Flag-off Cursor output stays on the default harness path."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.layer4.cli import main
from benchmarks.layer4.cursor_adapter import CursorSessionCapture, session_from_capture
from benchmarks.layer4.cursor_afi import (
    AFI_VARIANT,
    INSTRUCTION,
    INSTRUCTION_BLOCK,
    RESULT_PREFIX,
    SEPARATOR,
    WRAPPER_PREFIX,
    instruction_byte_count,
    overhaust_payload_for_prompt,
    sha256_text,
    wrap_overhaust_payload,
)
from benchmarks.layer4.cursor_condition import (
    INTEGRATION_HOOK,
    INTEGRATION_NONE,
    prepare_session_workspace,
)
from benchmarks.layer4.cursor_runner import (
    CursorRunConfig,
    _methodology,
    run_cursor,
)
from benchmarks.layer4.cursor_store import StoreInspection
from benchmarks.layer4.matrix import load_full_tasks, plan_matrix
from benchmarks.layer4.runner import PreflightError, build_fixture_workspace
from benchmarks.layer4.test_cursor_layer4 import FakeCursor, _config
from benchmarks.repro import capture_repository_snapshot
from benchmarks.schemas import BenchmarkTask
from benchmarks.tasks_loader import filter_tasks

ROOT = Path(__file__).resolve().parents[2]
BASELINE_HOOK = ROOT / "scripts" / "integrations" / "cursor_afi_baseline_hook.py"
OVERHAUST_AFI_HOOK = ROOT / "scripts" / "integrations" / "cursor_afi_overhaust_hook.py"
ORIGINAL_HOOK = ROOT / "scripts" / "integrations" / "overhaust_cursor_session_start_hook.py"
EXPERIMENT_PATHS = (
    ROOT / "benchmarks" / "layer4" / "cursor_afi.py",
    BASELINE_HOOK,
    OVERHAUST_AFI_HOOK,
)
FORBIDDEN_EXPERIMENT_STRINGS = (
    "generateKOT",
    "kot_generator",
    "LabKOT",
    "arch_kitchen_hardware",
    "cross_order_to_printer",
    "flow_order_to_kitchen",
    "impact_change_generate_kot",
    "sym_generate_kot",
)
FLAG_OFF_DESCRIPTION = (
    "Layer 4 OverHaust condition. sessionStart calls "
    "invoke_context_request. No MCP server is configured here."
)


def _task() -> BenchmarkTask:
    return BenchmarkTask(
        task_id="plain-task",
        title="Plain",
        prompt="Where is the relevant code?",
        project_id="bench",
        expected_answer_requirements=["a file"],
        difficulty="easy",
        category="symbol",
    )


def _capture(**overrides) -> CursorSessionCapture:
    prompt = "Where is the relevant code?"
    values = dict(
        session_id="plain-overhaust-r0",
        condition="overhaust",
        task_id="plain-task",
        rep=0,
        seed=1,
        execution_order=0,
        pair_id="plain-r0",
        order_in_pair=1,
        condition_order="baseline->overhaust",
        snapshot_hash="abc",
        prompt=prompt,
        model_requested="gpt-5.5-medium",
        agent_version="2026.09.26-dd393fe",
        agent_version_source="cursor_agent_cli_version",
        agent_version_warning=None,
        stdout="",
        stderr="",
        exit_code=0,
        timed_out=False,
        elapsed_ms=10,
        hook_debug="",
        command=["cursor-agent", "-p", "--model", "gpt-5.5-medium", prompt],
        hook_command="python3 hook.py",
        integration_path=INTEGRATION_HOOK,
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


def _hook_debug(**extra) -> str:
    payload = {
        "fired": True,
        "error": None,
        "context_bytes": 40,
        "context_bytes_kind": "exact",
        "estimated_context_tokens": 12,
        "estimated_context_tokens_kind": "estimated",
        "latency_ms": 5,
        "latency_ms_kind": "exact",
        "injection_mode": "cursor_session_start_additional_context",
    }
    payload.update(extra)
    return json.dumps(payload) + "\n"


def _tree(tmp_path: Path) -> tuple[Path, dict]:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    snapshot = capture_repository_snapshot(str(root))
    return root, snapshot


def _run_hook(script: Path, stdin: str, env: dict) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged.pop("OVERHAUST_CURSOR_PROMPT_FILE", None)
    merged.pop("OVERHAUST_CURSOR_SESSION_ID", None)
    merged.pop("OVERHAUST_AFI_CONTEXT_FILE", None)
    merged.pop("OVERHAUST_INTEGRATION_DEBUG_FILE", None)
    merged.update(env)
    return subprocess.run(
        [sys.executable, str(script)],
        input=stdin,
        text=True,
        capture_output=True,
        env=merged,
        check=False,
        cwd=str(ROOT),
    )


def test_instruction_wrapper_bytes_are_exact():
    assert INSTRUCTION == (
        "Answer using precise repository-relative file paths and symbol names "
        "when identifying relevant code."
    )
    assert INSTRUCTION_BLOCK == INSTRUCTION + "\n"
    assert SEPARATOR == "---\n"
    assert WRAPPER_PREFIX == INSTRUCTION + "\n---\n"
    assert instruction_byte_count() == len(INSTRUCTION.encode("utf-8"))
    assert "\n" not in INSTRUCTION


def test_experiment_sources_have_no_task_specific_strings():
    for path in EXPERIMENT_PATHS:
        text = path.read_text(encoding="utf-8")
        for banned in FORBIDDEN_EXPERIMENT_STRINGS:
            assert banned not in text, f"{path.name} contains {banned}"


def test_flag_off_hooks_json_matches_the_default_harness(tmp_path: Path):
    root, snapshot = _tree(tmp_path)
    command = f'{sys.executable} "{ORIGINAL_HOOK}"'
    dest = tmp_path / "overhaust"
    prepared = prepare_session_workspace(
        root,
        snapshot,
        dest,
        condition="overhaust",
        hook_command=command,
    )
    assert prepared.integration_path == INTEGRATION_HOOK
    text = (dest / ".cursor" / "hooks.json").read_text(encoding="utf-8")
    expected = {
        "version": 1,
        "description": FLAG_OFF_DESCRIPTION,
        "hooks": {"sessionStart": [{"command": command}]},
    }
    assert text == json.dumps(expected, indent=2) + "\n"
    assert "afi-v1" not in text
    assert "cursor_afi_" not in text

    baseline = prepare_session_workspace(
        root,
        snapshot,
        tmp_path / "baseline",
        condition="baseline",
        hook_command=command,
    )
    assert baseline.integration_path == INTEGRATION_NONE
    assert baseline.layout.hooks_present is False
    assert not (tmp_path / "baseline" / ".cursor" / "hooks.json").exists()


def test_flag_off_original_hook_stdout_is_unchanged_fail_open():
    result = _run_hook(ORIGINAL_HOOK, "", {})
    assert result.returncode == 0
    assert result.stdout == "{}\n"


def test_flag_off_dry_run_schema_and_names_stay_default(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "benchmarks.layer4.cursor_runner.preview_answer_format",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("preview ran")),
    )
    report = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        dry_run=True,
        stamp="flag-off",
        results_dir=tmp_path / "results",
        command_runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched")),
    ))
    assert "variant" not in report
    assert "answer_format_instruction" not in report
    assert "answer_format_wrapper" not in report
    assert "answer_format_preview" not in report
    assert "task_filter" not in report
    assert report["schema_version"] == "layer4-cursor-run-v1"
    assert report["methodology"] == _methodology()
    json_path = Path(report["_output_paths"]["json"])
    md_path = Path(report["_output_paths"]["md"])
    assert json_path.name == "layer4-cursor-flag-off.json"
    assert md_path.name == "layer4-cursor-flag-off.md"
    assert RESULT_PREFIX not in json_path.name
    body = json_path.read_text(encoding="utf-8")
    markdown = md_path.read_text(encoding="utf-8")
    assert INSTRUCTION not in body
    assert INSTRUCTION not in markdown
    assert "afi-v1" not in body
    parsed = json.loads(body)
    assert set(parsed) == set(report) - {"_output_paths"}
    assert "variant" not in parsed


def test_both_conditions_receive_the_same_instruction_text(tmp_path: Path):
    context_dir = tmp_path / "contexts"
    context_dir.mkdir()
    baseline_file = context_dir / "baseline.txt"
    over_file = context_dir / "over.txt"
    baseline_debug = context_dir / "baseline.jsonl"
    over_debug = context_dir / "over.jsonl"
    stdin = json.dumps({
        "hook_event_name": "sessionStart",
        "session_id": "cursor-session",
        "workspace_roots": [str(tmp_path)],
    })
    baseline = _run_hook(BASELINE_HOOK, stdin, {
        "OVERHAUST_AFI_CONTEXT_FILE": str(baseline_file),
        "OVERHAUST_INTEGRATION_DEBUG": "1",
        "OVERHAUST_INTEGRATION_DEBUG_FILE": str(baseline_debug),
    })
    over = _run_hook(OVERHAUST_AFI_HOOK, stdin, {
        "OVERHAUST_AFI_CONTEXT_FILE": str(over_file),
        "OVERHAUST_INTEGRATION_DEBUG": "1",
        "OVERHAUST_INTEGRATION_DEBUG_FILE": str(over_debug),
    })
    assert baseline.returncode == 0
    assert over.returncode == 0
    baseline_text = json.loads(baseline.stdout)["additional_context"]
    over_text = json.loads(over.stdout)["additional_context"]
    assert baseline.stdout.endswith("\n")
    assert over.stdout.endswith("\n")
    assert baseline_text == INSTRUCTION
    assert baseline_file.read_text(encoding="utf-8") == INSTRUCTION
    assert "<!-- overhaust-context -->" not in baseline_text
    assert over_text.startswith(WRAPPER_PREFIX)
    assert over_text[len(WRAPPER_PREFIX):] == ""
    assert over_file.read_text(encoding="utf-8") == over_text
    assert over_text.startswith(INSTRUCTION)
    baseline_record = json.loads(baseline_debug.read_text(encoding="utf-8"))
    assert baseline_record["instruction_hook_fired"] is True
    assert "context_bytes" not in baseline_record
    assert baseline_record["instruction_bytes"] == instruction_byte_count()


def test_overhaust_payload_bytes_match_flag_off_for_the_impact_prompt(tmp_path: Path):
    tasks = filter_tasks(load_full_tasks(), ["impact_change_generate_kot"])
    workspace = build_fixture_workspace(tasks)
    try:
        prompt = tasks[0].prompt
        payload = overhaust_payload_for_prompt(workspace.db_path, workspace.project_id, prompt)
        payload_bytes = len(payload.encode("utf-8"))
        payload_sha = sha256_text(payload)
        wrapped = wrap_overhaust_payload(payload)
        assert wrapped[len(WRAPPER_PREFIX):] == payload
        assert payload_bytes == 1909
        assert payload_sha.startswith("9fae61a5")

        prompt_file = tmp_path / "prompt.json"
        prompt_file.write_text(json.dumps({
            "harness_session_id": "impact-r0",
            "workspace_root": str(workspace.root),
            "prompt": prompt,
        }), encoding="utf-8")
        debug_off = tmp_path / "off.jsonl"
        debug_on = tmp_path / "on.jsonl"
        context_on = tmp_path / "on.txt"
        stdin = json.dumps({
            "hook_event_name": "sessionStart",
            "session_id": "cursor-session",
            "workspace_roots": [str(workspace.root)],
        })
        shared = {
            "OVERHAUST_DB_PATH": workspace.db_path,
            "OVERHAUST_PROJECT_ID": workspace.project_id,
            "OVERHAUST_CURSOR_PROMPT_FILE": str(prompt_file),
            "OVERHAUST_CURSOR_SESSION_ID": "impact-r0",
            "OVERHAUST_INTEGRATION_DEBUG": "1",
        }
        off = _run_hook(ORIGINAL_HOOK, stdin, {
            **shared,
            "OVERHAUST_INTEGRATION_DEBUG_FILE": str(debug_off),
        })
        on = _run_hook(OVERHAUST_AFI_HOOK, stdin, {
            **shared,
            "OVERHAUST_INTEGRATION_DEBUG_FILE": str(debug_on),
            "OVERHAUST_AFI_CONTEXT_FILE": str(context_on),
        })
        assert off.returncode == 0
        assert on.returncode == 0
        off_text = json.loads(off.stdout)["additional_context"]
        on_text = json.loads(on.stdout)["additional_context"]
        assert off_text == payload
        assert on_text == WRAPPER_PREFIX + off_text
        assert on_text[len(WRAPPER_PREFIX):] == off_text
        assert context_on.read_text(encoding="utf-8") == on_text
        off_debug = json.loads(debug_off.read_text(encoding="utf-8").splitlines()[-1])
        on_lines = [json.loads(line) for line in debug_on.read_text(encoding="utf-8").splitlines()]
        assert on_lines[-1]["instruction_hook_fired"] is True
        assert on_lines[-1]["context_bytes"] == off_debug["context_bytes"] == payload_bytes
        assert on_lines[-1]["estimated_context_tokens"] == off_debug["estimated_context_tokens"]
        assert on_lines[-1]["additional_context_total_bytes"] == len(on_text.encode("utf-8"))
        assert on_lines[-1]["overhaust_context_sha256"] == payload_sha
        assert on_lines[-1]["additional_context_sha256"] == sha256_text(on_text)
        assert on_lines[-1]["instruction_bytes"] == instruction_byte_count()
    finally:
        workspace.close()


def test_variant_baseline_hook_layout_and_fixture_cursor_still_refused(tmp_path: Path):
    root, snapshot = _tree(tmp_path)
    baseline_command = f'{sys.executable} "{BASELINE_HOOK}"'
    over_command = f'{sys.executable} "{OVERHAUST_AFI_HOOK}"'
    baseline = prepare_session_workspace(
        root,
        snapshot,
        tmp_path / "base",
        condition="baseline",
        hook_command=baseline_command,
        variant=AFI_VARIANT,
    )
    over = prepare_session_workspace(
        root,
        snapshot,
        tmp_path / "over",
        condition="overhaust",
        hook_command=over_command,
        variant=AFI_VARIANT,
    )
    assert baseline.layout.ok is True
    assert baseline.integration_path == "cursor_afi_instruction_hook"
    assert baseline.layout.events == ["sessionStart"]
    assert "cursor_afi_baseline_hook.py" in (baseline.layout.command or "")
    assert over.layout.ok is True
    assert over.integration_path == INTEGRATION_HOOK
    assert "cursor_afi_overhaust_hook.py" in (over.layout.command or "")
    assert not (tmp_path / "base" / ".cursor" / "rules").exists()
    assert not (tmp_path / "base" / ".cursor" / "mcp.json").exists()
    assert not (tmp_path / "over" / ".cursor" / "mcp.json").exists()

    dirty = tmp_path / "dirty-src" / "repo"
    dirty.mkdir(parents=True)
    (dirty / "README.md").write_text("fixture\n", encoding="utf-8")
    (dirty / ".cursor").mkdir(parents=True)
    (dirty / ".cursor" / "hooks.json").write_text("{}\n", encoding="utf-8")
    dirty_snapshot = capture_repository_snapshot(str(dirty))
    refused = prepare_session_workspace(
        dirty,
        dirty_snapshot,
        tmp_path / "refused",
        condition="baseline",
        hook_command=baseline_command,
        variant=AFI_VARIANT,
    )
    assert refused.layout.ok is False
    assert any("fixture contains .cursor" in item for item in refused.layout.problems)
    assert not (tmp_path / "refused" / ".cursor" / "hooks.json").exists()


def test_validity_fails_closed_for_the_variant_and_stays_default_when_off():
    task = _task()
    payload = "<!-- overhaust-context -->\n\ncode\n"
    full = wrap_overhaust_payload(payload)
    clean = session_from_capture(_capture(
        variant=AFI_VARIANT,
        afi_additional_context=full,
        hook_debug=_hook_debug(
            instruction_hook_fired=True,
            instruction_bytes=instruction_byte_count(),
            context_bytes=len(payload.encode("utf-8")),
            additional_context_sha256=sha256_text(full),
            overhaust_context_sha256=sha256_text(payload),
            variant=AFI_VARIANT,
        ),
    ), task)
    assert "instruction_hook_did_not_fire" not in clean.invalid_reasons
    assert clean.supplemental_telemetry["variant"] == AFI_VARIANT
    assert clean.supplemental_telemetry["answer_format_instruction"] == INSTRUCTION
    assert clean.supplemental_telemetry["overhaust_context_bytes"] == len(payload.encode("utf-8"))
    assert clean.supplemental_telemetry["instruction_hook_fired"] is True

    missing_hook = session_from_capture(_capture(
        variant=AFI_VARIANT,
        condition="baseline",
        integration_path="cursor_afi_instruction_hook",
        prompt_file_written=False,
        afi_additional_context=INSTRUCTION,
        hook_debug="",
    ), task)
    assert missing_hook.valid is False
    assert "instruction_hook_did_not_fire" in missing_hook.invalid_reasons

    leaked = session_from_capture(_capture(
        variant=AFI_VARIANT,
        condition="baseline",
        integration_path="cursor_afi_instruction_hook",
        prompt_file_written=False,
        afi_additional_context=full,
        hook_debug=_hook_debug(instruction_hook_fired=True, instruction_bytes=instruction_byte_count()),
    ), task)
    assert leaked.valid is False
    assert "baseline_overhaust_context_present" in leaked.invalid_reasons
    assert "baseline_additional_context_is_not_the_instruction" in leaked.invalid_reasons

    baseline_ok = session_from_capture(_capture(
        variant=AFI_VARIANT,
        condition="baseline",
        integration_path="cursor_afi_instruction_hook",
        prompt_file_written=False,
        afi_additional_context=INSTRUCTION,
        hook_debug=json.dumps({
            "fired": True,
            "instruction_hook_fired": True,
            "instruction_bytes": instruction_byte_count(),
            "error": None,
            "additional_context_sha256": sha256_text(INSTRUCTION),
        }) + "\n",
    ), task)
    assert "baseline_hook_contamination" not in baseline_ok.invalid_reasons
    assert "instruction_hook_did_not_fire" not in baseline_ok.invalid_reasons
    assert baseline_ok.supplemental_telemetry["overhaust_context_bytes"] is None
    assert baseline_ok.supplemental_telemetry["estimated_context_tokens"] is None
    assert baseline_ok.supplemental_telemetry["instruction_bytes"] == instruction_byte_count()

    no_instruction = session_from_capture(_capture(
        variant=AFI_VARIANT,
        afi_additional_context=payload,
        hook_debug=_hook_debug(
            instruction_hook_fired=True,
            instruction_bytes=instruction_byte_count(),
            context_bytes=len(payload.encode("utf-8")),
        ),
    ), task)
    assert no_instruction.valid is False
    assert "overhaust_instruction_missing" in no_instruction.invalid_reasons

    flag_off_baseline = session_from_capture(_capture(
        condition="baseline",
        integration_path=INTEGRATION_NONE,
        prompt_file_written=False,
        hook_debug=_hook_debug(),
    ), task)
    assert flag_off_baseline.valid is False
    assert flag_off_baseline.invalid_reasons == ["baseline_hook_contamination"]
    assert "variant" not in (flag_off_baseline.supplemental_telemetry or {})

    flag_off_over = session_from_capture(_capture(hook_debug=_hook_debug()), task)
    assert "instruction_hook_did_not_fire" not in flag_off_over.invalid_reasons
    assert "answer_format_instruction" not in flag_off_over.supplemental_telemetry


def test_variant_result_prefix_and_task_filter(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        "benchmarks.layer4.cursor_runner.preview_answer_format",
        lambda plans, _db: [
            {
                "session_id": plan.session_id,
                "condition": plan.condition,
                "rep": plan.rep,
                "instruction_bytes": instruction_byte_count(),
                "overhaust_context_bytes": None,
                "estimated_context_tokens": None,
                "additional_context_total_bytes": instruction_byte_count(),
                "overhaust_context_sha256": None,
                "additional_context_sha256": "abc",
                "additional_context": INSTRUCTION if plan.condition == "baseline" else WRAPPER_PREFIX + "payload",
            }
            for plan in plans
        ],
    )
    report = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        dry_run=True,
        stamp="afi",
        results_dir=tmp_path / "results",
        answer_format_instruction=AFI_VARIANT,
        task_ids=["impact_change_generate_kot"],
        reps=3,
        seed=1,
        command_runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched")),
    ))
    json_path = Path(report["_output_paths"]["json"])
    md_path = Path(report["_output_paths"]["md"])
    assert json_path.name == "layer4-cursor-afi-v1-afi.json"
    assert md_path.name == "layer4-cursor-afi-v1-afi.md"
    assert report["variant"] == AFI_VARIANT
    assert report["answer_format_instruction"] == INSTRUCTION
    assert report["answer_format_wrapper"]["overhaust_prefix"] == WRAPPER_PREFIX
    assert report["planned_session_count"] == 6
    expected = plan_matrix(
        filter_tasks(load_full_tasks(), ["impact_change_generate_kot"]),
        seed=1,
        reps=3,
    )
    assert [row["session_id"] for row in report["planned_execution_order"]] == [
        plan.session_id for plan in expected
    ]
    assert [row["condition"] for row in report["planned_execution_order"]] == [
        plan.condition for plan in expected
    ]
    for row in report["answer_format_preview"]:
        assert "additional_context" not in row
        saved = Path(row["additional_context_path"]).read_text(encoding="utf-8")
        if row["condition"] == "baseline":
            assert saved == INSTRUCTION
        else:
            assert saved == WRAPPER_PREFIX + "payload"
    markdown = md_path.read_text(encoding="utf-8")
    assert INSTRUCTION in markdown
    assert "afi-v1" in markdown
    assert "No cursor-agent process was started." in markdown
    text = report["dry_run_text"]
    assert "answer_format_instruction: " + INSTRUCTION in text
    preview_lines = [line for line in text.splitlines() if line.startswith("  session=")]
    assert len(preview_lines) == 6
    assert sum("condition=baseline" in line for line in preview_lines) == 3
    assert sum("condition=overhaust" in line for line in preview_lines) == 3

    with pytest.raises(PreflightError):
        run_cursor(_config(
            tmp_path,
            FakeCursor(),
            dry_run=True,
            stamp="missing-task",
            results_dir=tmp_path / "missing",
            task_ids=["not-a-task"],
        ))


def test_codex_rejects_the_cursor_experiment_flags(capsys):
    assert main(["--answer-format-instruction", "afi-v1"]) == 2
    assert main(["--task", "impact_change_generate_kot"]) == 2
    err = capsys.readouterr().err
    assert "only valid with --agent cursor" in err


def test_flag_off_child_env_has_no_afi_file_and_variant_baseline_does(tmp_path: Path):
    fake = FakeCursor()
    flag_off = run_cursor(_config(
        tmp_path,
        fake,
        conditions=["baseline"],
        stamp="env-off",
        results_dir=tmp_path / "off",
    ))
    launch = [env for env in fake.envs if env.get("OVERHAUST_INTEGRATION_DEBUG") == "1"]
    assert launch
    assert "OVERHAUST_AFI_CONTEXT_FILE" not in launch[-1]
    assert flag_off["sessions"][0]["integration_path"] == INTEGRATION_NONE
    assert "variant" not in flag_off["sessions"][0]["supplemental_telemetry"]

    variant_fake = FakeCursor()
    variant = run_cursor(_config(
        tmp_path,
        variant_fake,
        conditions=["baseline"],
        stamp="env-on",
        results_dir=tmp_path / "on",
        answer_format_instruction=AFI_VARIANT,
    ))
    variant_launch = [
        env for env in variant_fake.envs if env.get("OVERHAUST_INTEGRATION_DEBUG") == "1"
    ]
    assert "OVERHAUST_AFI_CONTEXT_FILE" in variant_launch[-1]
    assert "OVERHAUST_CURSOR_PROMPT_FILE" not in variant_launch[-1]
    assert variant_fake.launches[0]["hooks"] is True
    assert "cursor_afi_baseline_hook.py" in variant_fake.launches[0]["hooks_text"]
    assert variant["sessions"][0]["valid"] is False
    assert "instruction_hook_did_not_fire" in variant["sessions"][0]["invalid_reasons"]
    assert variant["_output_paths"]["json"].endswith("layer4-cursor-afi-v1-env-on.json")
