"""One-question execution against a temporary repository. Does not run the frozen set."""

import hashlib
import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

from benchmarks.open.execute import ExecuteError, execute_question
from benchmarks.open.isolate import IsolationError
from benchmarks.open.prepare import production_db_paths
from benchmarks.open.score import load_gold, load_results, score
from packages.shared.project_id import get_project_id


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "overhaust-test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "overhaust-test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        },
    )
    return completed.stdout.strip()


def _commit(repo: Path, relative: str, text: str, message: str) -> str:
    target = repo / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    if not (repo / ".git").exists():
        _git(repo, "init")
    _git(repo, "add", relative)
    _git(repo, "-c", "user.name=overhaust-test", "-c", "user.email=test@example.com", "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _freeze(hashes, commit: str) -> str:
    lines = ["# fixture freeze", ""]
    for name, digest in hashes.items():
        lines.append(f"- SHA-256 of `{name}`: `{digest}`")
    lines += [
        "",
        "| Repository | Pinned commit |",
        "| --- | --- |",
        f"| example/app | {commit} |",
        "",
        "1 questions. Each repository has its listed count.",
        "",
        "| Repository | Questions |",
        "| --- | --- |",
        "| example/app | 1 |",
        "",
    ]
    return "\n".join(lines)


def _dataset(root: Path, *, commit: str, question: str, answer: str, primary: str, url: str) -> None:
    questions = [{"id": "FIXTURE-001", "repo": "example/app", "question": question, "intent": "symbol_definition"}]
    gold = [{
        "id": "FIXTURE-001",
        "repo": "example/app",
        "question": question,
        "primary_files": [primary],
        "expected_answer": answer,
        "intent": "symbol_definition",
    }]
    repos = [{"name": "example/app", "url": url, "pinned_commit": commit, "approximate_file_count": 1}]
    root.mkdir(parents=True, exist_ok=True)
    (root / "questions.json").write_text(json.dumps(questions), encoding="utf-8")
    (root / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    (root / "repos.json").write_text(json.dumps(repos), encoding="utf-8")
    hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in ("questions.json", "gold.json", "repos.json")}
    (root / "FREEZE_RECORD.md").write_text(_freeze(hashes, commit), encoding="utf-8")


def _entitlements(path: Path, project_id: str) -> None:
    path.write_text(json.dumps({
        "free_project_id": project_id,
        "pro_until": None,
        "projects": [{"id": project_id, "first_seen": "2026-01-01T00:00:00+00:00", "licensed": True}],
    }), encoding="utf-8")


def _production():
    found = {}
    for path in production_db_paths():
        if path.is_file() and path.stat().st_size < 50_000_000:
            found[str(path)] = (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    home = Path.home() / ".overhaust" / "entitlements.json"
    if home.is_file():
        found[str(home)] = (home.stat().st_mtime_ns, hashlib.sha256(home.read_bytes()).hexdigest())
    return found


def _index_signature(database: Path):
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        meta = connection.execute(
            "SELECT indexed_at, stats, extractor_version, root_path FROM project_index_meta"
        ).fetchall()
        files = connection.execute(
            "SELECT path, sha256 FROM project_index_files ORDER BY path"
        ).fetchall()
    finally:
        connection.close()
    return meta, files


def _run(tmp_path, checkout, *, question, answer, primary, commit, entitlements_id, db_name="fixture.db", output_name="out", allow_reindex=False):
    dataset = tmp_path / "dataset"
    url = "https://github.com/example/app.git"
    _dataset(dataset, commit=commit, question=question, answer=answer, primary=primary, url=url)
    db_dir = tmp_path / "dbs"
    db_dir.mkdir(exist_ok=True)
    entitlements = tmp_path / "entitlements.json"
    _entitlements(entitlements, entitlements_id)
    return execute_question(
        question_id="FIXTURE-001",
        output_dir=tmp_path / output_name,
        db_dir=db_dir,
        db_path=db_dir / db_name,
        repos_root=tmp_path / "checkouts",
        entitlements=entitlements,
        dataset_root=dataset,
        allow_reindex=allow_reindex,
    )


def test_indexes_retrieves_assembles_and_scores(tmp_path):
    checkout = tmp_path / "checkouts" / "example" / "app"
    commit = _commit(checkout, "src/app.py", "def greet():\n    return 'hello'\n", "pin")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    project_id = get_project_id(str(checkout))
    inherited = Path(os.environ["OVERHAUST_ENTITLEMENTS_PATH"])
    inherited_before = inherited.read_bytes()
    before = _production()
    result = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=commit,
        entitlements_id=project_id,
    )
    record = result["result"]
    assert result["exit_code"] == 0
    assert record["scoring_method"] == "exact-v2"
    assert record["token_savings_are_meter_estimate"] is True
    assert record["overhaust_tokens"] is None
    assert record["provider_tokens"] is None
    assert "src/app.py" in record["ranked_files"]
    assert "src/app.py" in record["context_files"]
    assert record["gold_coverage"] is True
    assert record["scoring_method"] == "exact-v2"
    assert record["measurement_schema_version"] == 1
    assert record["all_primary_ranked"] is True
    assert record["all_primary_delivered"] is True
    assert record["primary_delivery_fraction"] == 1.0
    assert isinstance(record["latency_ms"], int)
    phases = record["phases_ms"]
    assert isinstance(phases["index"], int)
    assert isinstance(phases["retrieval"], int)
    assert isinstance(phases["context_assembly"], int)
    assert isinstance(phases["serialization"], int)
    assert phases["code_flow"] is None
    assert record["code_flow_included"] in (True, False)
    assert "do not expose code-flow elapsed time" in record["code_flow_timing_limitation"]
    saved = json.loads(Path(result["path"]).read_text(encoding="utf-8"))
    assert saved["scoring_method"] == "exact-v2"
    assert saved["measurement_schema_version"] == 1
    assert record["indexing"]["complete"] is True
    assert record["indexing"]["files_dropped"] == 0
    assert record["global_database"] == record["database"]
    assert Path(record["database"]).is_relative_to((tmp_path / "dbs").resolve())
    assert "SECRET-GOLD-ANSWER" not in Path(result["path"]).read_text(encoding="utf-8")
    assert record["retrieval"]["gold_files_affect_retrieval"] is False
    report = score(load_gold(tmp_path / "dataset" / "gold.json"), load_results(Path(result["path"])))
    assert report["match_method"] == "exact-v2"
    assert report["recall"]["at_1"] == 1.0
    created = [path.resolve() for path in (tmp_path / "dbs").rglob("*") if path.is_file()]
    assert all(path.is_relative_to((tmp_path / "dbs").resolve()) for path in created)
    assert inherited.read_bytes() == inherited_before
    assert _production() == before
    with pytest.raises(ExecuteError, match="already exists"):
        _run(
            tmp_path, checkout,
            question="Where is greet defined?",
            answer="SECRET-GOLD-ANSWER",
            primary="src/app.py",
            commit=commit,
            entitlements_id=project_id,
        )


def test_ranked_and_context_stay_separate_and_gold_does_not_steer_retrieval(tmp_path, monkeypatch):
    checkout = tmp_path / "checkouts" / "example" / "app"
    _commit(checkout, "src/decoy.py", "def other():\n    return 'unrelated'\n", "decoy")
    _commit(checkout, "src/f0.py", "def FixtureGreet():\n    return 0\n", "f0")
    commit = _commit(checkout, "src/f1.py", "def FixtureGreet():\n    return 1\n", "f1")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    monkeypatch.setenv("OVERHAUST_CONTEXT_MAX_FILES", "1")
    result = _run(
        tmp_path, checkout,
        question="Where is FixtureGreet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/decoy.py",
        commit=commit,
        entitlements_id=get_project_id(str(checkout)),
    )
    record = result["result"]
    assert record["ranked_files"] != record["context_files"]
    assert len(record["context_files"]) <= 1
    assert any(path.endswith("f0.py") or path.endswith("f1.py") for path in record["ranked_files"])
    assert record["gold_coverage"] is False
    assert "SECRET-GOLD-ANSWER" not in Path(result["path"]).read_text(encoding="utf-8")
    assert record["question"] == "Where is FixtureGreet defined?"


def test_missing_authorization_wrong_commit_and_missing_checkout(tmp_path):
    checkout = tmp_path / "checkouts" / "example" / "app"
    first = _commit(checkout, "src/app.py", "def greet():\n    return 'hello'\n", "pin")
    later = _commit(checkout, "src/app.py", "def greet():\n    return 'changed'\n", "later")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    denied = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=later,
        entitlements_id="git:https://github.com/example/other",
        db_name="denied.db",
    )
    assert denied["result"]["error"] == "payment_required"
    assert "$5/month" in denied["result"]["evidence_note"]
    assert not (tmp_path / "dbs" / "denied.db").exists()
    assert _git(checkout, "rev-parse", "HEAD") == later

    wrong = tmp_path / "wrong-out"
    dataset = tmp_path / "dataset"
    _dataset(
        dataset, commit=first, question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER", primary="src/app.py", url="https://github.com/example/app.git",
    )
    db_dir = tmp_path / "dbs"
    entitlements = tmp_path / "entitlements.json"
    _entitlements(entitlements, get_project_id(str(checkout)))
    wrong_result = execute_question(
        question_id="FIXTURE-001",
        output_dir=wrong,
        db_dir=db_dir,
        db_path=db_dir / "wrong.db",
        repos_root=tmp_path / "checkouts",
        entitlements=entitlements,
        dataset_root=dataset,
    )
    assert wrong_result["result"]["error"] == "checkout_wrong_commit"
    assert _git(checkout, "rev-parse", "HEAD") == later
    assert not (db_dir / "wrong.db").exists()

    missing = execute_question(
        question_id="FIXTURE-001",
        output_dir=tmp_path / "missing-out",
        db_dir=db_dir,
        db_path=db_dir / "missing.db",
        repos_root=tmp_path / "empty-checkouts",
        entitlements=entitlements,
        dataset_root=dataset,
    )
    assert missing["result"]["error"] == "checkout_missing"
    assert not (db_dir / "missing.db").exists()


def test_missing_database_path_does_not_write_a_result(tmp_path):
    checkout = tmp_path / "checkouts" / "example" / "app"
    commit = _commit(checkout, "src/app.py", "def greet():\n    return 'hello'\n", "pin")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    dataset = tmp_path / "dataset"
    _dataset(
        dataset, commit=commit, question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER", primary="src/app.py", url="https://github.com/example/app.git",
    )
    entitlements = tmp_path / "entitlements.json"
    _entitlements(entitlements, get_project_id(str(checkout)))
    output = tmp_path / "out"
    with pytest.raises(IsolationError, match="required"):
        execute_question(
            question_id="FIXTURE-001",
            output_dir=output,
            db_dir=tmp_path / "dbs",
            db_path=None,
            repos_root=tmp_path / "checkouts",
            entitlements=entitlements,
            dataset_root=dataset,
        )
    assert not output.exists()


def test_failed_index_is_recorded_once_and_a_truncated_index_is_not_complete(tmp_path, monkeypatch):
    checkout = tmp_path / "checkouts" / "example" / "app"
    _commit(checkout, "src/a.py", "def greet():\n    return 'a'\n", "a")
    commit = _commit(checkout, "src/b.py", "def greet():\n    return 'b'\n", "b")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    project_id = get_project_id(str(checkout))
    monkeypatch.setenv("OVERHAUST_MAX_INDEX_FILES", "1")
    monkeypatch.setenv("OVERHAUST_INDEX_FILE_LIMIT", "error")
    failed = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/a.py",
        commit=commit,
        entitlements_id=project_id,
        db_name="failed.db",
    )
    assert failed["exit_code"] == 2
    assert failed["result"]["error"] == "index_failed"
    assert failed["result"]["indexing"]["complete"] is False
    assert "Index file limit" in failed["result"]["evidence_note"]
    original = Path(failed["path"]).read_text(encoding="utf-8")
    with pytest.raises(ExecuteError, match="already exists"):
        _run(
            tmp_path, checkout,
            question="Where is greet defined?",
            answer="SECRET-GOLD-ANSWER",
            primary="src/a.py",
            commit=commit,
            entitlements_id=project_id,
            db_name="failed.db",
        )
    assert Path(failed["path"]).read_text(encoding="utf-8") == original

    monkeypatch.setenv("OVERHAUST_INDEX_FILE_LIMIT", "warn")
    limited = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/a.py",
        commit=commit,
        entitlements_id=project_id,
        db_name="limited.db",
        output_name="limited-out",
    )
    assert limited["result"]["indexing"]["complete"] is False
    assert limited["result"]["indexing"]["files_dropped"] >= 1
    assert limited["result"]["indexing"]["limitation"]


def test_second_question_reuses_a_complete_index(tmp_path):
    checkout = tmp_path / "checkouts" / "example" / "app"
    commit = _commit(checkout, "src/app.py", "def greet():\n    return 'hello'\n", "pin")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    project_id = get_project_id(str(checkout))
    first = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=commit,
        entitlements_id=project_id,
    )
    assert first["exit_code"] == 0
    assert first["result"]["indexing"]["mode"] == "full"
    signature = _index_signature(Path(first["result"]["database"]))
    second = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=commit,
        entitlements_id=project_id,
        output_name="reused-out",
    )
    assert second["exit_code"] == 0
    assert second["result"]["indexing"]["mode"] == "reused"
    assert second["result"]["indexing"]["reused"] is True
    assert second["result"]["indexing"]["complete"] is True
    assert _index_signature(Path(first["result"]["database"])) == signature


def test_source_drift_and_stale_extractor_do_not_reindex(tmp_path):
    checkout = tmp_path / "checkouts" / "example" / "app"
    commit = _commit(checkout, "src/app.py", "def greet():\n    return 'hello'\n", "pin")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    project_id = get_project_id(str(checkout))
    first = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=commit,
        entitlements_id=project_id,
    )
    database = Path(first["result"]["database"])
    signature = _index_signature(database)
    (checkout / "src" / "app.py").write_text("def greet():\n    return 'edited'\n", encoding="utf-8")
    drifted = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=commit,
        entitlements_id=project_id,
        output_name="drift-out",
    )
    assert drifted["exit_code"] == 2
    assert drifted["result"]["error"] == "index_rejected"
    assert "source_drift" in drifted["result"]["evidence_note"]
    assert _index_signature(database) == signature
    (checkout / "src" / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")

    connection = sqlite3.connect(database)
    connection.execute("UPDATE project_index_meta SET extractor_version = 'stale'")
    connection.commit()
    connection.close()
    rejected = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=commit,
        entitlements_id=project_id,
        output_name="stale-out",
    )
    assert rejected["result"]["error"] == "index_rejected"
    assert "extractor_mismatch" in rejected["result"]["evidence_note"]
    assert _index_signature(database)[0][0][2] == "stale"
    rebuilt = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/app.py",
        commit=commit,
        entitlements_id=project_id,
        output_name="reindex-out",
        allow_reindex=True,
    )
    assert rebuilt["exit_code"] == 0
    assert rebuilt["result"]["indexing"]["mode"] == "full"
    assert _index_signature(database)[0][0][2] != "stale"


def test_incomplete_index_is_rejected_without_extension(tmp_path, monkeypatch):
    checkout = tmp_path / "checkouts" / "example" / "app"
    _commit(checkout, "src/a.py", "def greet():\n    return 'a'\n", "a")
    commit = _commit(checkout, "src/b.py", "def greet():\n    return 'b'\n", "b")
    _git(checkout, "remote", "add", "origin", "https://github.com/example/app.git")
    project_id = get_project_id(str(checkout))
    monkeypatch.setenv("OVERHAUST_MAX_INDEX_FILES", "1")
    monkeypatch.setenv("OVERHAUST_INDEX_FILE_LIMIT", "warn")
    first = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/a.py",
        commit=commit,
        entitlements_id=project_id,
        db_name="partial.db",
        output_name="partial-out",
    )
    assert first["result"]["indexing"]["files_dropped"] >= 1
    database = Path(first["result"]["database"])
    signature = _index_signature(database)
    second = _run(
        tmp_path, checkout,
        question="Where is greet defined?",
        answer="SECRET-GOLD-ANSWER",
        primary="src/a.py",
        commit=commit,
        entitlements_id=project_id,
        db_name="partial.db",
        output_name="partial-next",
    )
    assert second["exit_code"] == 2
    assert second["result"]["error"] == "index_rejected"
    assert "incomplete" in second["result"]["evidence_note"]
    assert _index_signature(database) == signature


def test_frozen_benchmark_files_are_unchanged():
    root = Path(__file__).resolve().parents[2]
    expected = {
        "benchmarks/open/questions.json": "347935d91136701aba44d3c74de6c001f4ff49f262229c427e556018e1c13ca1",
        "benchmarks/open/gold.json": "85290ce348ad8fb11b02325d0fda70baf4bae06abf52e5395d79b9c75a0f1183",
        "benchmarks/open/repos.json": "cd8be5d1c49ae5063c718dbac060a5faff3b2fabeaabf7af0e19d93647fb5b8f",
    }
    for relative, digest in expected.items():
        assert hashlib.sha256((root / relative).read_bytes()).hexdigest() == digest
