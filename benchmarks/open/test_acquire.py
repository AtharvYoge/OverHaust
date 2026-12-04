"""Checkout acquisition against local git repositories. No GitHub and no indexing."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from benchmarks.open.acquire import AcquireError, acquire, load_repositories
from benchmarks.open.prepare import git_head


_REPO_ROOT = Path(__file__).resolve().parents[2]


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


def _source(path: Path) -> tuple:
    path.mkdir(parents=True)
    _git(path, "init")
    (path / "README").write_text("pinned\n", encoding="utf-8")
    _git(path, "add", "README")
    _git(path, "-c", "user.name=overhaust-test", "-c", "user.email=test@example.com", "commit", "-m", "pin")
    pinned = _git(path, "rev-parse", "HEAD")
    (path / "README").write_text("later\n", encoding="utf-8")
    _git(path, "add", "README")
    _git(path, "-c", "user.name=overhaust-test", "-c", "user.email=test@example.com", "commit", "-m", "later")
    later = _git(path, "rev-parse", "HEAD")
    return pinned, later


def _dataset(root: Path, repos: list) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "repos.json").write_text(json.dumps(repos), encoding="utf-8")
    return root


def _repo(name: str, url: str, pinned: str) -> dict:
    return {"name": name, "url": url, "pinned_commit": pinned}


def test_acquires_the_pinned_commit_not_the_branch_tip(tmp_path):
    source = tmp_path / "source"
    pinned, later = _source(source)
    dataset = _dataset(tmp_path / "dataset", [_repo("example/app", str(source), pinned)])
    root = tmp_path / "checkouts"
    result = acquire(repos_root=root, dataset_root=dataset, dry_run=False)
    checkout = root / "example" / "app"
    assert result["exit_code"] == 0
    record = result["report"]["repositories"][0]
    assert record["status"] == "ready"
    assert record["head"] == pinned
    assert git_head(checkout) == pinned
    assert git_head(checkout) != later
    assert (root / "checkout-report.json").is_file()
    again = acquire(repos_root=root, dataset_root=dataset, dry_run=False)
    assert again["report"]["repositories"][0]["status"] == "ready"
    assert git_head(checkout) == pinned


def test_dry_run_writes_nothing(tmp_path):
    source = tmp_path / "source"
    pinned, _later = _source(source)
    dataset = _dataset(tmp_path / "dataset", [_repo("example/app", str(source), pinned)])
    root = tmp_path / "checkouts"
    result = acquire(repos_root=root, dataset_root=dataset, dry_run=True)
    assert result["exit_code"] == 0
    assert result["report"]["repositories"][0]["status"] == "planned"
    assert result["report"]["repositories"][0]["pinned_commit"] == pinned
    assert not root.exists()


def test_missing_source_and_missing_commit_leave_no_checkout(tmp_path):
    source = tmp_path / "source"
    pinned, _later = _source(source)
    missing_url = str(tmp_path / "no-such-repo")
    dataset = _dataset(tmp_path / "dataset", [
        _repo("example/missing", missing_url, pinned),
        _repo("example/absent", str(source), "0" * 40),
    ])
    root = tmp_path / "checkouts"
    result = acquire(repos_root=root, dataset_root=dataset, dry_run=False)
    by_name = {item["name"]: item for item in result["report"]["repositories"]}
    assert result["exit_code"] == 2
    assert by_name["example/missing"]["status"] == "source_unavailable"
    assert by_name["example/absent"]["status"] == "missing_commit"
    assert not (root / "example" / "missing").exists()
    assert not (root / "example" / "absent").exists()
    assert not (root / ".acquire-staging").exists()


def test_existing_destination_wrong_remote_and_wrong_commit_are_left_unchanged(tmp_path):
    source = tmp_path / "source"
    pinned, later = _source(source)
    dataset = _dataset(tmp_path / "dataset", [_repo("example/app", str(source), pinned)])
    root = tmp_path / "checkouts"
    acquire(repos_root=root, dataset_root=dataset, dry_run=False)
    checkout = root / "example" / "app"
    marker = checkout / "local-note.txt"
    marker.write_text("keep\n", encoding="utf-8")

    _git(checkout, "remote", "set-url", "origin", "https://github.com/example/other.git")
    remote_before = _git(checkout, "remote", "get-url", "origin")
    wrong_remote = acquire(repos_root=root, dataset_root=dataset, dry_run=False)
    assert wrong_remote["report"]["repositories"][0]["status"] == "wrong_remote"
    assert _git(checkout, "remote", "get-url", "origin") == remote_before
    assert git_head(checkout) == pinned
    assert marker.read_text(encoding="utf-8") == "keep\n"

    _git(checkout, "remote", "set-url", "origin", str(source))
    _git(checkout, "checkout", "--detach", later)
    wrong_commit = acquire(repos_root=root, dataset_root=dataset, dry_run=False)
    assert wrong_commit["report"]["repositories"][0]["status"] == "wrong_commit"
    assert git_head(checkout) == later
    assert marker.read_text(encoding="utf-8") == "keep\n"

    blocked = root / "example" / "occupied"
    blocked.mkdir(parents=True)
    (blocked / "README").write_text("occupied\n", encoding="utf-8")
    occupied = _dataset(tmp_path / "occupied-dataset", [_repo("example/occupied", str(source), pinned)])
    occupied_result = acquire(repos_root=root, dataset_root=occupied, dry_run=False)
    assert occupied_result["report"]["repositories"][0]["status"] == "existing_destination"
    assert (blocked / "README").read_text(encoding="utf-8") == "occupied\n"
    assert not (blocked / ".git").exists()


def test_partial_failure_keeps_the_successful_checkout(tmp_path):
    source = tmp_path / "source"
    pinned, _later = _source(source)
    dataset = _dataset(tmp_path / "dataset", [
        _repo("example/good", str(source), pinned),
        _repo("example/bad", str(tmp_path / "down"), pinned),
    ])
    root = tmp_path / "checkouts"
    result = acquire(repos_root=root, dataset_root=dataset, dry_run=False)
    by_name = {item["name"]: item for item in result["report"]["repositories"]}
    assert result["exit_code"] == 2
    assert by_name["example/good"]["status"] == "ready"
    assert by_name["example/good"]["head"] == pinned
    assert git_head(root / "example" / "good") == pinned
    assert by_name["example/bad"]["status"] == "source_unavailable"
    assert not (root / "example" / "bad").exists()


def test_refuses_protected_checkout_directories(tmp_path):
    source = tmp_path / "source"
    pinned, _later = _source(source)
    dataset = _dataset(tmp_path / "dataset", [_repo("example/app", str(source), pinned)])
    protected = [
        Path("relative/checkouts"),
        _REPO_ROOT / "outside-checkouts",
        _REPO_ROOT / "benchmarks" / "open" / "checkouts",
        _REPO_ROOT / "benchmarks" / "competitors" / "results",
        Path.home() / ".overhaust" / "checkouts",
    ]
    for path in protected:
        before = path.exists()
        with pytest.raises(AcquireError):
            acquire(repos_root=path, dataset_root=dataset, dry_run=False)
        assert path.exists() is before
    alias = tmp_path / "alias"
    alias.symlink_to(_REPO_ROOT)
    with pytest.raises(AcquireError):
        acquire(repos_root=alias, dataset_root=dataset, dry_run=True)
    frozen = _REPO_ROOT / "benchmarks" / "open" / "repos.json"
    frozen_before = frozen.read_bytes()
    listed = load_repositories(_REPO_ROOT / "benchmarks" / "open")
    assert len(listed) == 8
    assert frozen.read_bytes() == frozen_before
