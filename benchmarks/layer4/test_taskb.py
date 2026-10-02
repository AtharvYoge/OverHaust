"""Opt-in definition-aware impact task. The frozen impact task stays put."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from benchmarks.evaluate import evaluate_answer
from benchmarks.layer4.cursor_adapter import prompt_sha256, session_from_capture
from benchmarks.layer4.cursor_runner import _select_cursor_tasks, run_cursor
from benchmarks.layer4.matrix import FULL_TASK_IDS, load_full_tasks
from benchmarks.layer4.runner import PreflightError
from benchmarks.layer4.taskb_coverage import taskb_coverage
from benchmarks.layer4.test_cursor_layer4 import FakeCursor, _capture, _config
from benchmarks.schemas import BenchmarkTask
from benchmarks.tasks_loader import load_task_set

ROOT = Path(__file__).resolve().parents[2]
FROZEN_PATH = ROOT / "benchmarks" / "tasks" / "initial" / "impact_change_generate_kot.json"
OPTIN_PATH = ROOT / "benchmarks" / "tasks" / "optin" / "impact_change_generate_kot_defaware.json"
FROZEN_ID = "impact_change_generate_kot"
OPTIN_ID = "impact_change_generate_kot_defaware"
FROZEN_PROMPT = "If we change the generateKOT function signature, which components are likely affected?"
OPTIN_PROMPT = (
    "If we change the `generateKOT` function signature, identify the defining "
    "file and symbol, then list the components that call it and are likely affected."
)
FROZEN_PROMPT_SHA256 = "821d06ce1e8af5eb91e7322266eee0b3a7faf6c37ab747264d9a39d9537634d6"
FROZEN_FILE_SHA256 = "f9ab47c99562a75ffb5554b7f5ee30550e03f64bd15152dab7a72a3c5042189c"
DEFINITION = "src/kitchen/kot_generator.ts"
STREAM_ANSWER = "generateKOT is defined in src/kitchen/kot_generator.ts and returns orderId."


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tasks():
    frozen = next(task for task in load_full_tasks() if task.task_id == FROZEN_ID)
    optin = next(task for task in load_task_set("optin") if task.task_id == OPTIN_ID)
    return frozen, optin


def test_frozen_impact_prompt_and_file_are_unchanged():
    frozen, _optin = _tasks()
    assert frozen.prompt == FROZEN_PROMPT
    assert prompt_sha256(frozen.prompt) == FROZEN_PROMPT_SHA256
    assert _sha256_file(FROZEN_PATH) == FROZEN_FILE_SHA256
    raw = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
    assert "definition_file" not in raw.get("rubric", {})
    assert OPTIN_ID not in FROZEN_PATH.read_text(encoding="utf-8")


def test_optin_task_is_outside_default_sets_and_uses_the_exact_prompt():
    _frozen, optin = _tasks()
    assert optin.prompt == OPTIN_PROMPT
    assert prompt_sha256(optin.prompt) != FROZEN_PROMPT_SHA256
    initial = load_task_set("initial")
    assert len(initial) == 5
    assert OPTIN_ID not in {task.task_id for task in initial}
    assert OPTIN_ID not in FULL_TASK_IDS
    assert [task.task_id for task in load_full_tasks()] == list(FULL_TASK_IDS)
    assert [task.task_id for task in _select_cursor_tasks(None)] == list(FULL_TASK_IDS)
    named = _select_cursor_tasks([OPTIN_ID])
    assert [task.task_id for task in named] == [OPTIN_ID]
    kept = _select_cursor_tasks([FROZEN_ID])
    assert [task.task_id for task in kept] == [FROZEN_ID]
    assert kept[0].prompt == FROZEN_PROMPT
    with pytest.raises(ValueError, match="Unknown task_id"):
        _select_cursor_tasks(["not-a-task"])


def test_optin_rubric_matches_the_frozen_task_and_coverage_is_separate():
    frozen, optin = _tasks()
    assert frozen.get_rubric().to_dict() == optin.get_rubric().to_dict()
    assert optin.rubric["definition_file"] == DEFINITION
    answer = (
        "generateKOT is defined in src/kitchen/kot_generator.ts and createOrder calls it."
    )
    frozen_score = evaluate_answer(frozen, answer)
    optin_score = evaluate_answer(optin, answer)
    assert frozen_score.to_dict() == optin_score.to_dict()
    assert optin_score.evidence_score == round(5 / 7, 4)
    before = optin_score.evidence_score
    coverage = taskb_coverage(optin, answer)
    assert evaluate_answer(optin, answer).evidence_score == before
    assert coverage["caller_coverage"] == 0.5
    assert coverage["definition_coverage"] is True
    assert coverage["taskb_coverage"]["caller_items"] == [
        "generateKOT",
        "createOrder",
        "order_service",
        "src/kitchen/order_service.ts",
    ]
    assert coverage["taskb_coverage"]["caller_found"] == ["generateKOT", "createOrder"]
    assert taskb_coverage(frozen, answer) is None
    source = (ROOT / "benchmarks" / "layer4" / "taskb_coverage.py").read_text(encoding="utf-8")
    assert "evaluate_answer(" not in source
    assert "evaluate_rubric(" not in source
    assert "import benchmarks.evaluate" not in source
    assert "from benchmarks.evaluate" not in source


def test_session_coverage_does_not_change_evidence_score():
    frozen, optin = _tasks()
    scored = evaluate_answer(optin, STREAM_ANSWER)
    session = session_from_capture(_capture(
        prompt=optin.prompt,
        task_id=optin.task_id,
        command=["cursor-agent", "-p", optin.prompt],
    ), optin)
    frozen_session = session_from_capture(_capture(
        prompt=frozen.prompt,
        task_id=frozen.task_id,
        command=["cursor-agent", "-p", frozen.prompt],
    ), frozen)
    assert session.evidence_score == scored.evidence_score
    assert session.correctness_detail["evidence_score"] == scored.evidence_score
    assert session.evidence_score == frozen_session.evidence_score
    assert session.correctness_detail == frozen_session.correctness_detail
    assert session.supplemental_telemetry["caller_coverage"] == 0.25
    assert session.supplemental_telemetry["definition_coverage"] is True
    assert session.supplemental_telemetry["caller_coverage"] != session.evidence_score
    frozen_blob = json.dumps(frozen_session.to_dict())
    assert "caller_coverage" not in frozen_blob
    assert "definition_coverage" not in frozen_blob
    assert "taskb_coverage" not in frozen_blob
    assert "defaware" not in frozen_blob


def test_empty_caller_list_leaves_caller_coverage_unset():
    task = BenchmarkTask(
        task_id="only-definition",
        title="only",
        prompt="p",
        project_id="bench-labkot",
        expected_answer_requirements=[DEFINITION],
        difficulty="medium",
        category="change_impact",
        rubric={
            "required_facts": [DEFINITION],
            "definition_file": DEFINITION,
        },
    )
    coverage = taskb_coverage(task, DEFINITION)
    assert coverage["caller_coverage"] is None
    assert coverage["definition_coverage"] is True
    assert evaluate_answer(task, DEFINITION).evidence_score == 1.0


def test_flag_off_dry_run_keeps_the_default_matrix_and_selects_the_optin_task(tmp_path: Path):
    explode = lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("launched"))
    default = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        dry_run=True,
        command_runner=explode,
        stamp="taskb-default",
        results_dir=tmp_path / "default",
    ))
    assert default["planned_session_count"] == 10
    assert "task_filter" not in default
    assert "answer_format_instruction" not in default
    assert "answer_format_preview" not in default
    assert "variant" not in default
    planned_ids = {row["task_id"] for row in default["planned_execution_order"]}
    assert planned_ids == set(FULL_TASK_IDS)
    assert OPTIN_ID not in planned_ids
    impact = [row for row in default["planned_execution_order"] if row["task_id"] == FROZEN_ID]
    assert impact
    assert {row["prompt_sha256"] for row in impact} == {FROZEN_PROMPT_SHA256}
    assert {row["integration_mode"] for row in default["planned_execution_order"] if row["condition"] == "baseline"} == {"none"}

    selected = run_cursor(_config(
        tmp_path,
        FakeCursor(),
        dry_run=True,
        command_runner=explode,
        stamp="taskb-optin",
        results_dir=tmp_path / "optin",
        task_ids=[OPTIN_ID],
        reps=3,
        gate_after=[0],
        preset="pilot",
    ))
    assert selected["planned_session_count"] == 6
    assert selected["task_filter"] == [OPTIN_ID]
    assert "answer_format_instruction" not in selected
    assert "answer_format_preview" not in selected
    assert "variant" not in selected
    assert selected["gate_after"] == [0]
    rows = selected["planned_execution_order"]
    assert {row["task_id"] for row in rows} == {OPTIN_ID}
    assert {row["prompt_sha256"] for row in rows} == {prompt_sha256(OPTIN_PROMPT)}
    baseline = [row for row in rows if row["condition"] == "baseline"]
    assert len(baseline) == 3
    assert {row["integration_mode"] for row in baseline} == {"none"}
    body = Path(selected["_output_paths"]["json"]).read_text(encoding="utf-8")
    assert FROZEN_PROMPT not in body
    assert "afi-v1" not in body
    assert [row["task_id"] for row in rows] == [OPTIN_ID] * 6

    with pytest.raises(PreflightError, match="Unknown task_id"):
        run_cursor(_config(
            tmp_path,
            FakeCursor(),
            dry_run=True,
            command_runner=explode,
            stamp="taskb-missing",
            results_dir=tmp_path / "missing",
            task_ids=["not-a-task"],
        ))
