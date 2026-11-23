"""Stage A preparation. Uses temporary datasets and does not run the 64 questions."""

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from benchmarks.open import prepare as prep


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


def _commit(repo: Path, message: str) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        _git(repo, "init")
    (repo / "README").write_text(message + "\n", encoding="utf-8")
    _git(repo, "add", "README")
    _git(repo, "-c", "user.name=overhaust-test", "-c", "user.email=test@example.com", "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _freeze(hashes, commits, counts, total) -> str:
    lines = ["# fixture freeze", ""]
    for name, digest in hashes.items():
        lines.append(f"- SHA-256 of `{name}`: `{digest}`")
    lines.append("")
    lines.append("| Repository | Pinned commit |")
    lines.append("| --- | --- |")
    for name, sha in commits.items():
        lines.append(f"| {name} | {sha} |")
    lines.append("")
    lines.append(f"{total} questions. Each repository has its listed count.")
    lines.append("")
    lines.append("| Repository | Questions |")
    lines.append("| --- | --- |")
    for name, count in counts.items():
        lines.append(f"| {name} | {count} |")
    lines.append("")
    return "\n".join(lines)


def _remote(repo: Path, url: str = "https://github.com/example/app.git") -> None:
    _git(repo, "remote", "add", "origin", url)


def _write_dataset(root: Path, *, commit: str, question: str = "Where is the app?", answer: str = "SECRET-ANSWER", url: str = "https://github.com/example/app") -> None:
    questions = [{"id": "FIXTURE-001", "repo": "example/app", "question": question, "intent": "general_retrieval"}]
    gold = [{
        "id": "FIXTURE-001",
        "repo": "example/app",
        "question": question,
        "primary_files": ["src/app.py"],
        "expected_answer": answer,
    }]
    repos = [{
        "name": "example/app",
        "url": url,
        "pinned_commit": commit,
        "approximate_file_count": 1,
    }]
    root.mkdir(parents=True, exist_ok=True)
    (root / "questions.json").write_text(json.dumps(questions), encoding="utf-8")
    (root / "gold.json").write_text(json.dumps(gold), encoding="utf-8")
    (root / "repos.json").write_text(json.dumps(repos), encoding="utf-8")
    hashes = {
        "questions.json": hashlib.sha256((root / "questions.json").read_bytes()).hexdigest(),
        "gold.json": hashlib.sha256((root / "gold.json").read_bytes()).hexdigest(),
        "repos.json": hashlib.sha256((root / "repos.json").read_bytes()).hexdigest(),
    }
    (root / "FREEZE_RECORD.md").write_text(
        _freeze(hashes, {"example/app": commit}, {"example/app": 1}, 1),
        encoding="utf-8",
    )


def _production_mtimes():
    found = {}
    for path in prep.production_db_paths():
        if path.is_file():
            found[path] = path.stat().st_mtime_ns
    return found


def test_prepare_writes_manifest_for_a_pinned_checkout(tmp_path):
    checkout = tmp_path / "example" / "app"
    sha = _commit(checkout, "pin")
    _remote(checkout)
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit=sha)
    before = _production_mtimes()
    result = prep.prepare(
        output_dir=tmp_path / "out",
        db_dir=tmp_path / "dbs",
        dataset_root=dataset,
        repo_overrides={"example/app": checkout},
        dry_run=False,
    )
    assert result["exit_code"] == 0
    manifest = json.loads((tmp_path / "out" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == prep.MANIFEST_KIND
    assert manifest["ready"] is True
    assert manifest["execution"] == "not_run"
    assert manifest["critical"]["scoring_method"] == "exact-v2"
    assert manifest["critical"]["embeddings_enabled"] is False
    assert manifest["critical"]["databases"]["per_repository"]["example/app"].endswith("example__app.db")
    assert not (tmp_path / "dbs" / "example__app.db").exists()
    text = json.dumps(manifest)
    assert "SECRET-ANSWER" not in text
    assert "primary_files" not in text
    assert list((tmp_path / "out" / "results").glob("*.json")) == []
    assert _production_mtimes() == before


def test_dry_run_does_not_write(tmp_path):
    checkout = tmp_path / "app"
    sha = _commit(checkout, "pin")
    _remote(checkout)
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit=sha)
    output = tmp_path / "out"
    result = prep.prepare(
        output_dir=output,
        db_dir=tmp_path / "dbs",
        dataset_root=dataset,
        repo_overrides={"example/app": checkout},
        dry_run=True,
    )
    assert result["exit_code"] == 0
    assert not output.exists()


def test_missing_repository_is_reported(tmp_path):
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit="a" * 40)
    result = prep.prepare(
        output_dir=tmp_path / "out",
        db_dir=tmp_path / "dbs",
        dataset_root=dataset,
        repos_root=tmp_path / "empty",
    )
    assert result["exit_code"] == 2
    assert result["manifest"]["critical"]["repositories"][0]["status"] == "missing"
    assert result["manifest"]["ready"] is False


def test_wrong_remote_is_reported(tmp_path):
    checkout = tmp_path / "app"
    sha = _commit(checkout, "pin")
    _remote(checkout, "git@github.com:example/other.git")
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit=sha, url="https://github.com/example/app.git")
    result = prep.prepare(
        output_dir=tmp_path / "out",
        db_dir=tmp_path / "dbs",
        dataset_root=dataset,
        repo_overrides={"example/app": checkout},
    )
    assert result["exit_code"] == 2
    assert result["manifest"]["critical"]["repositories"][0]["status"] == "wrong_remote"
    assert result["manifest"]["critical"]["repositories"][0]["url"] == "https://github.com/example/app.git"


def test_output_directory_inside_the_source_tree_is_rejected(tmp_path):
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit="e" * 40)
    with pytest.raises(prep.PrepareError, match="safe run"):
        prep.prepare(
            output_dir=prep._REPO_ROOT / "benchmark-runs" / "stage-a",
            db_dir=tmp_path / "dbs",
            dataset_root=dataset,
        )


def test_wrong_pinned_commit_is_reported(tmp_path):
    checkout = tmp_path / "app"
    _commit(checkout, "other")
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit="b" * 40)
    result = prep.prepare(
        output_dir=tmp_path / "out",
        db_dir=tmp_path / "dbs",
        dataset_root=dataset,
        repo_overrides={"example/app": checkout},
    )
    assert result["exit_code"] == 2
    assert result["manifest"]["critical"]["repositories"][0]["status"] == "wrong_commit"


def test_modified_frozen_file_writes_nothing(tmp_path):
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit="c" * 40)
    gold = dataset / "gold.json"
    gold.write_text(gold.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    output = tmp_path / "out"
    with pytest.raises(prep.PrepareError, match="hash mismatch"):
        prep.prepare(output_dir=output, db_dir=tmp_path / "dbs", dataset_root=dataset)
    assert not output.exists()


def test_production_database_directory_is_rejected(tmp_path):
    dataset = tmp_path / "dataset"
    _write_dataset(dataset, commit="d" * 40)
    output = tmp_path / "out"
    with pytest.raises(prep.PrepareError, match="production"):
        prep.prepare(
            output_dir=output,
            db_dir=Path.home() / ".overhaust",
            dataset_root=dataset,
        )
    assert not output.exists()


def test_result_keeps_ranked_and_delivered_files_apart():
    record = prep.build_question_result(
        question_id="FIXTURE-001",
        repo="example/app",
        query="Where is the app?",
        ranked_files=["src/app.py", "lib/app.py"],
        context_files=["lib/app.py"],
        gold_files=["src/app.py"],
        confidence="low",
        insufficient_evidence=False,
        context_text="abcd",
        latency_ms=3,
    )
    assert record["ranked_files"] == ["src/app.py", "lib/app.py"]
    assert record["context_files"] == ["lib/app.py"]
    assert record["gold_coverage"] is False
    assert record["tokens_saved"] == 1200 - max(1, len("abcd") // 4)
    assert record["overhaust_tokens"] is None
    assert record["naive_tokens"] is None
    assert record["provider_tokens"] is None
    omitted = prep.build_question_result(
        question_id="FIXTURE-001",
        repo="example/app",
        query="Where is the app?",
        ranked_files=["src/app.py"],
        context_files=["src/app.py"],
        gold_files=None,
        context_text="abcd",
    )
    assert omitted["gold_coverage"] is None
    empty = prep.build_question_result(
        question_id="FIXTURE-001",
        repo="example/app",
        query="Where is the app?",
        ranked_files=["src/app.py"],
        context_files=["src/app.py"],
        gold_files=[],
        context_text="abcd",
    )
    assert empty["gold_coverage"] is None
    abstained = prep.build_question_result(
        question_id="FIXTURE-001",
        repo="example/app",
        query="Where is the app?",
        ranked_files=["src/app.py"],
        context_files=[],
        gold_files=["src/app.py"],
        insufficient_evidence=True,
        context_text="unused",
    )
    assert abstained["gold_coverage"] is False
    assert abstained["tokens_saved"] == 0


def test_primary_diagnostics_cover_single_multi_partial_and_negative_questions():
    from benchmarks.open.score import score

    single = prep.build_question_result(
        question_id="SINGLE",
        repo="example/app",
        query="Where is the app?",
        ranked_files=["src/app.py", "src/other.py"],
        context_files=["src/app.py"],
        gold_files=["./src/app.py"],
        context_text="abcd",
    )
    assert single["scoring_method"] == "exact-v2"
    assert single["measurement_schema_version"] == 1
    assert single["gold_coverage"] is True
    assert single["all_primary_ranked"] is True
    assert single["all_primary_delivered"] is True
    assert single["primary_delivery_fraction"] == 1.0

    multi = prep.build_question_result(
        question_id="MULTI",
        repo="example/app",
        query="How does it reach the parser?",
        ranked_files=["a.rs", "b.rs", "c.rs"],
        context_files=["b.rs", "a.rs"],
        gold_files=["a.rs", "b.rs"],
        context_text="abcd",
    )
    assert multi["all_primary_ranked"] is True
    assert multi["all_primary_delivered"] is True
    assert multi["primary_delivery_fraction"] == 1.0
    assert multi["gold_coverage"] is True

    partial = prep.build_question_result(
        question_id="PARTIAL",
        repo="example/app",
        query="How does it reach the parser?",
        ranked_files=["a.rs", "c.rs"],
        context_files=["a.rs"],
        gold_files=["a.rs", "b.rs"],
        context_text="abcd",
    )
    assert partial["all_primary_ranked"] is False
    assert partial["all_primary_delivered"] is False
    assert partial["primary_delivery_fraction"] == 0.5
    assert partial["gold_coverage"] is True

    ranked_only = prep.build_question_result(
        question_id="RANKED",
        repo="example/app",
        query="How does it reach the parser?",
        ranked_files=["a.rs", "b.rs"],
        context_files=["a.rs"],
        gold_files=["a.rs", "b.rs"],
        context_text="abcd",
    )
    assert ranked_only["all_primary_ranked"] is True
    assert ranked_only["all_primary_delivered"] is False
    assert ranked_only["primary_delivery_fraction"] == 0.5

    negative = prep.build_question_result(
        question_id="NEGATIVE",
        repo="example/app",
        query="Does it include a server?",
        ranked_files=["a.rs"],
        context_files=["a.rs"],
        gold_files=[],
        context_text="abcd",
    )
    assert negative["gold_coverage"] is None
    assert negative["all_primary_ranked"] is None
    assert negative["all_primary_delivered"] is None
    assert negative["primary_delivery_fraction"] is None

    failed = prep.build_question_result(
        question_id="FAILED",
        repo="example/app",
        query="Where is the app?",
        ranked_files=[],
        context_files=[],
        gold_files=["a.rs", "b.rs"],
        error="retrieval_failed",
    )
    assert failed["gold_coverage"] is None
    assert failed["all_primary_ranked"] is None
    assert failed["primary_delivery_fraction"] is None

    gold = [{"id": "PARTIAL", "unavailable": False, "primary_files": ["a.rs", "b.rs"], "intent": "execution_flow"}]
    bare = {"id": "PARTIAL", "ranked_files": partial["ranked_files"], "context_files": partial["context_files"], "insufficient_evidence": False}
    augmented = dict(bare)
    augmented.update({
        "all_primary_ranked": partial["all_primary_ranked"],
        "all_primary_delivered": partial["all_primary_delivered"],
        "primary_delivery_fraction": partial["primary_delivery_fraction"],
        "measurement_schema_version": 1,
    })
    official = score(gold, {"PARTIAL": bare}, match_method="exact-v2")
    with_diagnostics = score(gold, {"PARTIAL": augmented}, match_method="exact-v2")
    assert official["recall"] == with_diagnostics["recall"]
    assert official["mrr"] == with_diagnostics["mrr"]
    assert official["hit"] == with_diagnostics["hit"]
    assert official["false_abstention"] == with_diagnostics["false_abstention"]
    assert official["gold_file_coverage"] == with_diagnostics["gold_file_coverage"]
    assert official["recall"]["at_1"] == 0.5
    assert official["mrr"] == 1.0


def test_result_record_is_readable_by_the_scorer(tmp_path):
    import importlib.util

    record = prep.build_question_result(
        question_id="FIXTURE-001",
        repo="example/app",
        query="Where is the app?",
        ranked_files=["pkg/src/app.py"],
        context_files=["src/app.py"],
        gold_files=["./src/app.py"],
        intent="general_retrieval",
        context_text="abcd",
    )
    assert record["gold_coverage"] is True
    path = tmp_path / "FIXTURE-001.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("open_score", Path(__file__).with_name("score.py"))
    score_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(score_mod)
    loaded = score_mod.load_results(tmp_path)
    assert score_mod.ranked_files(loaded["FIXTURE-001"]) == ["pkg/src/app.py"]
    assert score_mod.context_files(loaded["FIXTURE-001"]) == ["src/app.py"]
    gold = [{"id": "FIXTURE-001", "unavailable": False, "primary_files": ["src/app.py"], "intent": "general_retrieval"}]
    report = score_mod.score(gold, loaded, match_method="exact-v2")
    assert report["recall"]["at_1"] == 0.0
    assert report["gold_file_coverage"]["count"] == 1


def test_retrieval_query_excludes_gold_answers():
    query = prep.retrieval_query({"question": "Where is the app?", "expected_answer": "SECRET-ANSWER"})
    assert query == "Where is the app?"
    assert "SECRET-ANSWER" not in query


def test_real_dataset_hashes_and_missing_checkouts_do_not_mutate_freeze(tmp_path):
    root = prep.dataset_dir()
    before = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in prep.DATASET_FILES}
    db_mtimes = _production_mtimes()
    result = prep.prepare(
        output_dir=tmp_path / "out",
        db_dir=tmp_path / "dbs",
        dataset_root=root,
        repos_root=tmp_path / "absent",
    )
    after = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in prep.DATASET_FILES}
    assert before == after
    assert _production_mtimes() == db_mtimes
    assert result["exit_code"] == 2
    assert result["manifest"]["critical"]["question_count"] == 64
    assert len(result["manifest"]["critical"]["repositories"]) == 8
    assert {item["status"] for item in result["manifest"]["critical"]["repositories"]} == {"missing"}
    assert result["manifest"]["informational"]["approximate_index_files"] == 6339
    assert not (tmp_path / "dbs").joinpath("shuding__nextra.db").exists()
