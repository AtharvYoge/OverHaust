"""--save-additional-context is opt-in. Flag-off output stays the default harness."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.evaluate import evaluate_answer
from benchmarks.layer4.cli import main
from benchmarks.layer4.cursor_adapter import session_from_capture
from benchmarks.layer4.cursor_afi import AFI_VARIANT, is_afi
from benchmarks.layer4.cursor_condition import INTEGRATION_NONE, write_prompt_file
from benchmarks.layer4.cursor_runner import run_cursor
from benchmarks.layer4.cursor_saved_context import CONTEXT_FILE_ENV, sha256_text
from benchmarks.layer4.cursor_store import StoreInspection
from benchmarks.layer4.matrix import load_full_tasks, plan_matrix
from benchmarks.layer4.runner import PreflightError, build_fixture_workspace
from benchmarks.layer4.test_cursor_layer4 import FakeCursor, _capture, _config, _hook_line
from benchmarks.tasks_loader import filter_tasks, load_task_set

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "scripts" / "integrations" / "overhaust_cursor_session_start_hook.py"
PRODUCT = ROOT / "packages" / "integrations" / "cursor_session_start.py"
FROZEN_ID = "impact_change_generate_kot"
OPTIN_ID = "impact_change_generate_kot_defaware"
FROZEN_BYTES = 1909
FROZEN_SHA = "9fae61a58b8cb772bba778c2bd1247ae25b0652c6bc2a40b3fae034c3ce615e7"
OPTIN_BYTES = 1975
OPTIN_SHA = "5aec7538c902a8ee3c964f62f9933df8a16f2d7656a2e6870d3dacf3bac71d11"


def _run_hook(stdin: str, env: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=stdin,
        text=True,
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )


def _stdin(root: Path) -> str:
    return json.dumps({
        "hook_event_name": "sessionStart",
        "session_id": "cursor-session",
        "workspace_roots": [str(root)],
    })


def test_product_session_start_does_not_know_the_save_flag():
    source = PRODUCT.read_text(encoding="utf-8")
    assert CONTEXT_FILE_ENV not in source
    assert "save-additional-context" not in source
    assert "save_additional_context" not in source


def test_flag_off_hook_stdout_is_unchanged_and_flag_on_saves_the_emitted_text(tmp_path: Path):
    frozen = filter_tasks(load_full_tasks(), [FROZEN_ID])[0]
    optin = next(task for task in load_task_set("optin") if task.task_id == OPTIN_ID)
    expected = {
        FROZEN_ID: (FROZEN_BYTES, FROZEN_SHA),
        OPTIN_ID: (OPTIN_BYTES, OPTIN_SHA),
    }
    workspace = build_fixture_workspace([frozen, optin])
    try:
        for task in (frozen, optin):
            prompt_path = tmp_path / f"{task.task_id}.json"
            write_prompt_file(
                prompt_path,
                harness_session_id=task.task_id,
                workspace_root=workspace.root,
                prompt=task.prompt,
            )
            debug_off = tmp_path / f"{task.task_id}-off.jsonl"
            debug_on = tmp_path / f"{task.task_id}-on.jsonl"
            saved = tmp_path / f"{task.task_id}.txt"
            shared = {
                "OVERHAUST_DB_PATH": workspace.db_path,
                "OVERHAUST_PROJECT_ID": workspace.project_id,
                "OVERHAUST_CURSOR_PROMPT_FILE": str(prompt_path),
                "OVERHAUST_CURSOR_SESSION_ID": task.task_id,
                "OVERHAUST_INTEGRATION_DEBUG": "1",
            }
            off = _run_hook(_stdin(workspace.root), {
                **shared,
                "OVERHAUST_INTEGRATION_DEBUG_FILE": str(debug_off),
            })
            on = _run_hook(_stdin(workspace.root), {
                **shared,
                "OVERHAUST_INTEGRATION_DEBUG_FILE": str(debug_on),
                CONTEXT_FILE_ENV: str(saved),
            })
            assert off.returncode == 0
            assert on.returncode == 0
            assert on.stdout == off.stdout
            assert off.stdout.endswith("\n")
            payload = json.loads(off.stdout)["additional_context"]
            assert saved.read_text(encoding="utf-8") == payload
            nbytes, digest = expected[task.task_id]
            assert len(payload.encode("utf-8")) == nbytes
            assert sha256_text(payload) == digest
            off_lines = [json.loads(line) for line in debug_off.read_text(encoding="utf-8").splitlines()]
            on_lines = [json.loads(line) for line in debug_on.read_text(encoding="utf-8").splitlines()]
            assert len(off_lines) == 1
            assert "additional_context_sha256" not in off_lines[0]
            assert len(on_lines) == 2
            assert "additional_context_sha256" not in on_lines[0]
            assert on_lines[1]["context_bytes"] == off_lines[0]["context_bytes"] == nbytes
            assert on_lines[1]["additional_context_sha256"] == digest
            assert on_lines[1]["additional_context_bytes"] == nbytes
    finally:
        workspace.close()


def test_saved_context_does_not_change_evidence_score_and_fails_closed():
    task = filter_tasks(load_full_tasks(), [FROZEN_ID])[0]
    text = "<!-- overhaust-context -->\n\ngenerateKOT lives in src/kitchen/kot_generator.ts"
    digest = sha256_text(text)
    record = json.loads(_hook_line())
    record["context_bytes"] = len(text.encode("utf-8"))
    record["additional_context_bytes"] = len(text.encode("utf-8"))
    record["additional_context_sha256"] = digest
    scored = evaluate_answer(task, "generateKOT is defined in src/kitchen/kot_generator.ts and returns orderId.")
    session = session_from_capture(_capture(
        prompt=task.prompt,
        task_id=task.task_id,
        command=["cursor-agent", "-p", task.prompt],
        hook_debug=json.dumps(record) + "\n",
        save_additional_context=True,
        saved_additional_context=text,
        saved_additional_context_path="/tmp/saved.txt",
    ), task)
    assert session.evidence_score == scored.evidence_score
    assert "additional_context_file_missing" not in session.invalid_reasons
    assert session.supplemental_telemetry["additional_context_bytes"] == len(text.encode("utf-8"))
    assert session.supplemental_telemetry["additional_context_sha256"] == digest
    assert session.supplemental_telemetry["additional_context_injected"] is True

    missing = session_from_capture(_capture(
        prompt=task.prompt,
        task_id=task.task_id,
        command=["cursor-agent", "-p", task.prompt],
        hook_debug=json.dumps(record) + "\n",
        save_additional_context=True,
        saved_additional_context=None,
        saved_additional_context_path="/tmp/missing.txt",
    ), task)
    assert "additional_context_file_missing" in missing.invalid_reasons
    assert missing.evidence_score == scored.evidence_score

    mismatched = dict(record)
    mismatched["additional_context_sha256"] = "0" * 64
    mismatched["context_bytes"] = 1
    bad = session_from_capture(_capture(
        prompt=task.prompt,
        task_id=task.task_id,
        command=["cursor-agent", "-p", task.prompt],
        hook_debug=json.dumps(mismatched) + "\n",
        save_additional_context=True,
        saved_additional_context=text,
        saved_additional_context_path="/tmp/saved.txt",
    ), task)
    assert "additional_context_bytes_mismatch" in bad.invalid_reasons
    assert "additional_context_sha256_mismatch" in bad.invalid_reasons

    stored = session_from_capture(_capture(
        prompt=task.prompt,
        task_id=task.task_id,
        command=["cursor-agent", "-p", task.prompt],
        hook_debug=json.dumps(record) + "\n",
        save_additional_context=True,
        saved_additional_context=text,
        saved_additional_context_path="/tmp/saved.txt",
        store=StoreInspection(True, "store+hook", marker_present=False),
    ), task)
    assert "additional_context_store_mismatch" in stored.invalid_reasons
    assert "overhaust_marker_missing_from_store" in stored.invalid_reasons

    untouched = session_from_capture(_capture(
        prompt=task.prompt,
        task_id=task.task_id,
        command=["cursor-agent", "-p", task.prompt],
    ), task)
    assert "additional_context_bytes" not in untouched.supplemental_telemetry
    assert "additional_context_injected" not in untouched.supplemental_telemetry
    assert "additional_context_sha256" not in untouched.supplemental_telemetry


def test_baseline_records_no_injection_and_keeps_contamination_checks():
    task = filter_tasks(load_full_tasks(), [FROZEN_ID])[0]
    clean = session_from_capture(_capture(
        condition="baseline",
        integration_path=INTEGRATION_NONE,
        hook_debug="",
        prompt=task.prompt,
        task_id=task.task_id,
        command=["cursor-agent", "-p", task.prompt],
        save_additional_context=True,
    ), task)
    assert clean.supplemental_telemetry["additional_context_bytes"] == 0
    assert clean.supplemental_telemetry["additional_context_injected"] is False
    assert "baseline_hook_contamination" not in clean.invalid_reasons
    assert "additional_context_path" not in clean.supplemental_telemetry

    contaminated = session_from_capture(_capture(
        condition="baseline",
        integration_path=INTEGRATION_NONE,
        hook_debug=_hook_line() + "\n",
        prompt=task.prompt,
        task_id=task.task_id,
        command=["cursor-agent", "-p", task.prompt],
        save_additional_context=True,
    ), task)
    assert "baseline_hook_contamination" in contaminated.invalid_reasons
    assert contaminated.supplemental_telemetry["additional_context_injected"] is False


def test_flag_off_dry_run_schema_and_hooks_stay_default(tmp_path: Path):
    off_fake = FakeCursor()
    off = run_cursor(_config(
        tmp_path,
        off_fake,
        dry_run=False,
        conditions=["overhaust"],
        task_ids=["sym_generate_kot"],
        stamp="save-off-hooks",
        results_dir=tmp_path / "off",
    ))
    on_fake = FakeCursor()
    on = run_cursor(_config(
        tmp_path,
        on_fake,
        dry_run=False,
        conditions=["overhaust"],
        task_ids=["sym_generate_kot"],
        stamp="save-on-hooks",
        results_dir=tmp_path / "on",
        save_additional_context=True,
    ))
    assert off_fake.launches[0]["hooks_text"] == on_fake.launches[0]["hooks_text"]
    assert "overhaust_cursor_session_start_hook.py" in on_fake.launches[0]["hooks_text"]
    assert CONTEXT_FILE_ENV not in off_fake.launches[0]["command"] and CONTEXT_FILE_ENV not in off_fake.envs[-1]
    assert CONTEXT_FILE_ENV in on_fake.envs[-1]
    assert "save_additional_context" not in off
    assert "additional_context_bytes" not in off["sessions"][0]["supplemental_telemetry"]
    assert Path(off["_output_paths"]["json"]).name.startswith("layer4-cursor-")
    assert "afi-v1" not in Path(off["_output_paths"]["json"]).name
    assert Path(on["_output_paths"]["json"]).name.startswith("layer4-cursor-save-on-hooks")
    assert "additional_context_file_missing" in on["sessions"][0]["invalid_reasons"]

    base_fake = FakeCursor()
    base = run_cursor(_config(
        tmp_path,
        base_fake,
        conditions=["baseline"],
        task_ids=["sym_generate_kot"],
        stamp="save-baseline",
        results_dir=tmp_path / "base",
        save_additional_context=True,
    ))
    assert base_fake.launches[0]["hooks"] is False
    assert base_fake.launches[0]["hooks_text"] == ""
    assert CONTEXT_FILE_ENV not in base_fake.envs[-1]
    assert base["sessions"][0]["integration_path"] == INTEGRATION_NONE
    assert base["sessions"][0]["supplemental_telemetry"]["additional_context_bytes"] == 0
    assert base["sessions"][0]["supplemental_telemetry"]["additional_context_injected"] is False
    assert "baseline_hook_contamination" not in base["sessions"][0]["invalid_reasons"]

    dry = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        dry_run=True,
        stamp="save-dry-off",
        results_dir=tmp_path / "dry-off",
        command_runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched")),
    ))
    assert "save_additional_context" not in dry
    assert "additional_context_preview" not in dry
    assert "answer_format_preview" not in dry
    assert dry["methodology"] == off["methodology"]
    assert "save-additional-context" not in dry["methodology"]
    body = Path(dry["_output_paths"]["json"]).read_text(encoding="utf-8")
    assert "save_additional_context" not in body
    assert CONTEXT_FILE_ENV not in body


def test_dry_run_saves_overhaust_text_and_refuses_to_overwrite(tmp_path: Path):
    report = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        dry_run=True,
        stamp="save-dry",
        results_dir=tmp_path / "dry",
        task_ids=[FROZEN_ID, OPTIN_ID],
        reps=1,
        save_additional_context=True,
        workspace_builder=build_fixture_workspace,
        command_runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched")),
    ))
    assert report["save_additional_context"] is True
    assert Path(report["_output_paths"]["json"]).name == "layer4-cursor-save-dry.json"
    assert "afi-v1" not in Path(report["_output_paths"]["json"]).name
    rows = report["additional_context_preview"]
    by_key = {(row["task_id"], row["condition"]): row for row in rows}
    assert by_key[(FROZEN_ID, "overhaust")]["additional_context_bytes"] == FROZEN_BYTES
    assert by_key[(FROZEN_ID, "overhaust")]["additional_context_sha256"] == FROZEN_SHA
    assert by_key[(OPTIN_ID, "overhaust")]["additional_context_bytes"] == OPTIN_BYTES
    assert by_key[(OPTIN_ID, "overhaust")]["additional_context_sha256"] == OPTIN_SHA
    assert by_key[(FROZEN_ID, "baseline")]["additional_context_bytes"] == 0
    assert by_key[(FROZEN_ID, "baseline")]["additional_context_injected"] is False
    saved = list((tmp_path / "dry").glob("*.additional-context.txt"))
    assert len(saved) == 2
    for path in saved:
        text = path.read_text(encoding="utf-8")
        assert text.startswith("<!-- overhaust-context -->")
    plans = plan_matrix(filter_tasks(load_full_tasks(), [FROZEN_ID]), seed=1, reps=1)
    over = next(plan for plan in plans if plan.condition == "overhaust")
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    dest = blocked / f"layer4-cursor-save-block-{over.session_id}.additional-context.txt"
    dest.write_text("already", encoding="utf-8")
    with pytest.raises(PreflightError, match="Refusing to overwrite additional context"):
        run_cursor(_config(
            tmp_path,
            FakeCursor(),
            dry_run=True,
            stamp="save-block",
            results_dir=blocked,
            task_ids=[FROZEN_ID],
            reps=1,
            save_additional_context=True,
            workspace_builder=build_fixture_workspace,
            command_runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched")),
        ))


def test_afi_flag_makes_save_a_noop(tmp_path: Path):
    assert is_afi(AFI_VARIANT)
    fake = FakeCursor()
    live = run_cursor(_config(
        tmp_path,
        fake,
        conditions=["overhaust"],
        task_ids=["sym_generate_kot"],
        stamp="afi-save",
        results_dir=tmp_path / "live",
        answer_format_instruction=AFI_VARIANT,
        save_additional_context=True,
    ))
    assert CONTEXT_FILE_ENV not in fake.envs[-1]
    assert "OVERHAUST_AFI_CONTEXT_FILE" in fake.envs[-1]
    assert "save_additional_context" not in live
    assert live["variant"] == AFI_VARIANT

    dry = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        dry_run=True,
        stamp="afi-save-dry",
        results_dir=tmp_path / "dry",
        task_ids=["sym_generate_kot"],
        reps=1,
        answer_format_instruction=AFI_VARIANT,
        save_additional_context=True,
        workspace_builder=build_fixture_workspace,
        command_runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched")),
    ))
    assert "save_additional_context" not in dry
    assert "additional_context_preview" not in dry
    assert "answer_format_preview" in dry
    copies = list((tmp_path / "dry").glob("*.additional-context.txt"))
    assert len(copies) == len(dry["answer_format_preview"])
    assert len(copies) == 2


def test_codex_rejects_save_additional_context(capsys):
    assert main(["--save-additional-context"]) == 2
    assert "only valid with --agent cursor" in capsys.readouterr().err
