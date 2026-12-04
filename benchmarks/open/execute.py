#!/usr/bin/env python3
"""Run one open-benchmark question in an isolated process.

The question text is the only retrieval input. Gold files and expected answers
are applied after ranked retrieval and context assembly. This command does not
grant Pro, create an entitlements file, or claim an empty free-project slot.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence

from benchmarks.open.isolate import (
    IsolationError,
    authorization_for,
    validate_database_path,
    validate_entitlements_file,
)
from benchmarks.open.prepare import (
    PrepareError,
    CODE_FLOW_TIMING_LIMITATION,
    MEASUREMENT_SCHEMA_VERSION,
    SCORING_METHOD,
    TOKEN_ACCOUNTING_METHOD,
    assert_output_dir,
    build_question_result,
    config_snapshot,
    inspect_repositories,
    load_dataset,
    resolve_checkout,
    retrieval_query,
    source_state,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
RESULT_KIND = "overhaust-open-benchmark-result"
RESULT_VERSION = 1


class ExecuteError(Exception):
    """The question could not be prepared for execution."""


def execute_question(
    *,
    question_id: str,
    output_dir: Path,
    db_dir: Path,
    db_path: Optional[os.PathLike],
    repos_root: Optional[Path] = None,
    entitlements: os.PathLike,
    dataset_root: Optional[Path] = None,
    repo_overrides: Optional[Mapping[str, Path]] = None,
    allow_reindex: bool = False,
) -> Dict[str, Any]:
    """Answer one question, reusing a verified index, then write a new result file."""
    try:
        dataset = load_dataset((dataset_root or (_REPO_ROOT / "benchmarks" / "open")).resolve())
    except PrepareError as exc:
        raise ExecuteError(str(exc)) from exc
    question, gold, repo = _question_parts(dataset, question_id)
    query = retrieval_query(question)
    if _answer_leaked(query, gold):
        raise ExecuteError("Retrieval query contains a gold answer")
    assert_output_dir(output_dir, dataset["root"])
    database = validate_database_path(db_path, db_dir)
    entitlement_file = validate_entitlements_file(entitlements)
    destination = _result_path(output_dir, question_id)
    if destination.exists():
        raise ExecuteError(f"Result already exists: {destination}")

    checkout = resolve_checkout(repo["name"], repos_root, repo_overrides or {})
    inspected = inspect_repositories([repo], repos_root, repo_overrides or {})[0]
    base = _base_record(question, repo, inspected, database, entitlement_file)
    if inspected["status"] != "ready" or checkout is None:
        status = inspected["status"] if inspected["status"] != "ready" else "missing"
        return _refuse(destination, question, repo, query, base, error=f"checkout_{status}")

    decision = authorization_for(entitlement_file, Path(checkout))
    if not decision["allowed"]:
        return _refuse(
            destination, question, repo, query, base,
            error="payment_required",
            evidence_note=decision.get("message") or "",
        )

    payload = _run_worker(
        database=database,
        db_dir=db_dir,
        workspace=Path(checkout),
        entitlements=entitlement_file,
        query=query,
        question_id=question_id,
        pinned_commit=str(repo.get("pinned_commit") or ""),
        allow_reindex=allow_reindex,
    )
    if payload.get("question_id") not in (None, question_id):
        raise ExecuteError("Worker returned a different question id")
    if payload.get("query") not in (None, query):
        raise ExecuteError("Worker query differed from the frozen question text")
    indexing = dict(payload.get("indexing") or {})
    dropped = indexing.get("files_dropped") or 0
    if dropped:
        indexing["complete"] = False
        indexing.setdefault(
            "limitation",
            f"{dropped} eligible files were not indexed.",
        )
    record = build_question_result(
        question_id=question_id,
        repo=str(question.get("repo") or repo["name"]),
        query=query,
        ranked_files=payload.get("ranked_files") or [],
        context_files=payload.get("context_files") or [],
        gold_files=gold.get("primary_files") or [],
        confidence=payload.get("confidence"),
        insufficient_evidence=bool(payload.get("insufficient_evidence")),
        evidence_note=payload.get("evidence_note") or "",
        context_text=payload.get("context_text") or "",
        latency_ms=payload.get("latency_ms"),
        error=None if payload.get("ok") else str(payload.get("error") or "execution_failed"),
        intent=str(question.get("intent") or "") or None,
    )
    record.update(base)
    record["indexing"] = indexing
    record["database"] = payload.get("database") or str(database)
    record["global_database"] = payload.get("global_database")
    record["entitlements"] = payload.get("entitlements") or str(entitlement_file)
    record["phases_ms"] = _phases(payload.get("phases_ms"))
    record["code_flow_included"] = payload.get("code_flow_included")
    record["code_flow_timing_limitation"] = CODE_FLOW_TIMING_LIMITATION
    saved = _write_new(destination, _envelope(record))
    return {"exit_code": 0 if payload.get("ok") else 2, "path": str(saved), "result": record}


def _question_parts(dataset: Mapping[str, Any], question_id: str):
    questions = [item for item in dataset["questions"] if str(item.get("id")) == question_id]
    if len(questions) != 1:
        raise ExecuteError(f"Unknown question id: {question_id}")
    question = questions[0]
    gold = next((item for item in dataset["gold"] if str(item.get("id")) == question_id), None)
    if gold is None:
        raise ExecuteError(f"Question {question_id} has no gold record")
    repo_name = str(question.get("repo") or "")
    repos = [item for item in dataset["repos"] if str(item.get("name")) == repo_name]
    if len(repos) != 1:
        raise ExecuteError(f"Question {question_id} has no frozen repository")
    return question, gold, repos[0]


def _answer_leaked(query: str, gold: Mapping[str, Any]) -> bool:
    answer = str(gold.get("expected_answer") or "").strip()
    return bool(answer) and answer in query


def _result_path(output_dir: Path, question_id: str) -> Path:
    safe = question_id.replace("/", "_")
    return output_dir / "results" / f"{safe}.json"


def _base_record(question, repo, inspected, database: Path, entitlements: Path) -> Dict[str, Any]:
    settings = config_snapshot()
    return {
        "pinned_commit": repo.get("pinned_commit"),
        "head": inspected.get("head"),
        "origin": inspected.get("origin"),
        "checkout": inspected.get("checkout"),
        "scoring_method": SCORING_METHOD,
        "measurement_schema_version": MEASUREMENT_SCHEMA_VERSION,
        "token_savings_are_meter_estimate": True,
        "token_accounting_method": TOKEN_ACCOUNTING_METHOD,
        "overhaust_revision": source_state(),
        "retrieval": {
            "entry": "packages.context.agent_context.assemble_agent_context",
            "ranked_entry": "packages.context.retrieval.search_project_knowledge_scored",
            "max_files": settings["context_max_files"],
            "max_symbols": settings["context_max_symbols"],
            "max_evidence": settings["context_max_evidence"],
            "search_limit": settings["context_search_limit"],
            "include_code_flow": settings["include_code_flow"],
            "gold_files_affect_retrieval": False,
        },
        "database": str(database),
        "entitlements": str(entitlements),
    }


def _refuse(destination, question, repo, query, base, *, error: str, evidence_note: str = "") -> Dict[str, Any]:
    """Record a refusal without indexing or retrieval."""
    record = build_question_result(
        question_id=str(question.get("id")),
        repo=str(question.get("repo") or repo.get("name")),
        query=query,
        ranked_files=[],
        context_files=[],
        error=error,
        evidence_note=evidence_note,
        intent=str(question.get("intent") or "") or None,
    )
    record.update(base)
    record["indexing"] = {"complete": False, "limitation": error, "files_dropped": None}
    record["phases_ms"] = _phases(None)
    record["code_flow_included"] = None
    record["code_flow_timing_limitation"] = CODE_FLOW_TIMING_LIMITATION
    saved = _write_new(destination, _envelope(record))
    return {"exit_code": 2, "path": str(saved), "result": record}


def _phases(raw: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    source = raw or {}
    return {
        "index": source.get("index"),
        "retrieval": source.get("retrieval"),
        "context_assembly": source.get("context_assembly"),
        "code_flow": None,
        "serialization": source.get("serialization"),
    }


def _envelope(record: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "kind": RESULT_KIND,
        "result_version": RESULT_VERSION,
        "measurement_schema_version": MEASUREMENT_SCHEMA_VERSION,
        "scoring_method": SCORING_METHOD,
        "results": [dict(record)],
    }


def _write_new(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    results = payload.get("results")
    if isinstance(results, list) and results and isinstance(results[0], dict):
        phases = results[0].get("phases_ms")
        if isinstance(phases, dict):
            started = time.perf_counter()
            json.dumps(payload, indent=2, sort_keys=True)
            phases["code_flow"] = None
            phases["serialization"] = int((time.perf_counter() - started) * 1000)
    data = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as exc:
        raise ExecuteError(f"Result already exists: {path}") from exc
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(data)
    return path


def _run_worker(
    *,
    database: Path,
    db_dir: Path,
    workspace: Path,
    entitlements: Path,
    query: str,
    question_id: str,
    pinned_commit: str,
    allow_reindex: bool,
) -> Dict[str, Any]:
    env = os.environ.copy()
    env["OVERHAUST_DB_PATH"] = str(database)
    env["OVERHAUST_BENCH_ENTITLEMENTS"] = str(entitlements)
    env["OVERHAUST_ENTITLEMENTS_PATH"] = str(entitlements)
    env["OVERHAUST_EMBEDDINGS"] = "0"
    env["OVERHAUST_BENCH_PINNED_COMMIT"] = pinned_commit
    if allow_reindex:
        env["OVERHAUST_BENCH_REINDEX"] = "1"
    else:
        env.pop("OVERHAUST_BENCH_REINDEX", None)
    env["OVERHAUST_METER_PATH"] = str(Path(db_dir).resolve() / "meter.json")
    env.pop("OVERHAUST_PYTEST_ENTITLEMENTS_PATH", None)
    env["OVERHAUST_BENCH_WORKSPACE"] = str(workspace)
    env["OVERHAUST_BENCH_QUERY"] = query
    env["OVERHAUST_BENCH_QUESTION_ID"] = question_id
    env["PYTHONPATH"] = str(_REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, "-m", "benchmarks.open.execute_worker"],
        cwd=str(_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    payload = _parse_worker_output(completed.stdout)
    if not payload:
        return {
            "ok": False,
            "error": "worker_failed",
            "message": (completed.stderr or completed.stdout or "worker returned no result").strip(),
            "ranked_files": [],
            "context_files": [],
            "indexing": {"complete": False, "limitation": "worker returned no result"},
            "database": str(database),
            "entitlements": str(entitlements),
            "question_id": question_id,
            "query": query,
        }
    return payload


def _parse_worker_output(text: str) -> Optional[Dict[str, Any]]:
    for line in reversed(text.splitlines()):
        candidate = line.strip()
        if candidate.startswith("{") and candidate.endswith("}"):
            try:
                loaded = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(loaded, dict):
                return loaded
    return None


def _parse_overrides(values: Sequence[str]) -> Dict[str, Path]:
    overrides = {}
    for item in values:
        if "=" not in item:
            raise ExecuteError(f"--repo must be name=path, got {item}")
        name, raw_path = item.split("=", 1)
        overrides[name] = Path(raw_path)
    return overrides


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Execute one open-benchmark question. Does not run the full set.")
    parser.add_argument("--question", required=True, help="Frozen question id")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--db-dir", type=Path, required=True)
    parser.add_argument("--db-path", type=Path, required=True, help="Explicit SQLite file inside --db-dir")
    parser.add_argument("--repos-root", type=Path)
    parser.add_argument("--entitlements", type=Path, required=True, help="Existing entitlements file")
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--repo", action="append", default=[], help="Override one checkout as name=path")
    parser.add_argument(
        "--reindex",
        action="store_true",
        help="Rebuild when the persisted index is incomplete or incompatible",
    )
    args = parser.parse_args(argv)
    try:
        result = execute_question(
            question_id=args.question,
            output_dir=args.output_dir,
            db_dir=args.db_dir,
            db_path=args.db_path,
            repos_root=args.repos_root,
            entitlements=args.entitlements,
            dataset_root=args.dataset,
            repo_overrides=_parse_overrides(args.repo),
            allow_reindex=args.reindex,
        )
    except (ExecuteError, IsolationError, PrepareError) as exc:
        print(f"execute: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"exit_code": result["exit_code"], "path": result["path"], "error": result["result"].get("error")}, indent=2))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
