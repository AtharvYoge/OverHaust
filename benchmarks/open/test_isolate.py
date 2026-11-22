"""Isolation for one synthetic repository. Does not run the frozen benchmark."""

import hashlib
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from benchmarks.open.isolate import (
    IsolationError,
    bind_selected_entitlements,
    projects_blocked_without_pro,
    require_authorized_projects,
    run_isolated_index,
    validate_database_path,
    validate_entitlements_file,
)
from benchmarks.open.prepare import production_db_paths
from packages.shared.project_id import get_project_id


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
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


def _fixture_repo(path: Path) -> str:
    path.mkdir(parents=True)
    (path / "src").mkdir()
    (path / "src" / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
    _git(path, "init")
    _git(path, "add", "src/app.py")
    _git(path, "-c", "user.name=overhaust-test", "-c", "user.email=test@example.com", "commit", "-m", "fixture")
    _git(path, "remote", "add", "origin", "https://github.com/example/fixture-app.git")
    return get_project_id(str(path))


def _entitlements(path: Path, project_id: str, *, pro: bool = False, other_free: str = "") -> None:
    if pro:
        until = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        free = None
    else:
        until = None
        free = other_free or project_id
    path.write_text(json.dumps({
        "free_project_id": free,
        "pro_until": until,
        "projects": [{"id": free, "first_seen": "2026-01-01T00:00:00+00:00", "licensed": True}] if free else [],
    }), encoding="utf-8")


def _production_stat():
    found = {}
    for path in production_db_paths():
        if path.is_file() and path.stat().st_size < 50_000_000:
            found[str(path)] = (path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    home = Path.home() / ".overhaust" / "entitlements.json"
    if home.is_file():
        found[str(home)] = (home.stat().st_mtime_ns, hashlib.sha256(home.read_bytes()).hexdigest())
    return found


def test_smoke_indexes_and_retrieves_inside_the_isolated_directory(tmp_path):
    repo = tmp_path / "fixture"
    project_id = _fixture_repo(repo)
    db_dir = tmp_path / "dbs"
    db_dir.mkdir()
    database = db_dir / "fixture.db"
    entitlements = tmp_path / "entitlements.json"
    _entitlements(entitlements, project_id)
    inherited = Path(os.environ["OVERHAUST_ENTITLEMENTS_PATH"])
    inherited_before = inherited.read_bytes()
    before_bytes = entitlements.read_bytes()
    before = _production_stat()
    result = run_isolated_index(
        db_path=database,
        db_dir=db_dir,
        workspace=repo,
        entitlements=entitlements,
        query="Where is greet defined?",
    )
    assert result["ok"] is True
    assert result["database"] == str(database.resolve())
    assert result["global_database"] == str(database.resolve())
    assert result["entitlements"] == str(entitlements.resolve())
    assert Path(result["entitlements"]) != inherited.resolve()
    assert inherited.read_bytes() == inherited_before
    assert any(path == "src/app.py" or path.endswith("/src/app.py") for path in result["retrieved_files"])
    assert entitlements.read_bytes() == before_bytes
    created = [path.resolve() for path in db_dir.rglob("*") if path.is_file()]
    assert database.resolve() in created
    assert all(path.is_relative_to(db_dir.resolve()) for path in created)
    assert _production_stat() == before


def test_second_project_stops_with_a_licensing_error(tmp_path):
    repo = tmp_path / "fixture"
    _fixture_repo(repo)
    db_dir = tmp_path / "dbs"
    db_dir.mkdir()
    entitlements = tmp_path / "entitlements.json"
    _entitlements(entitlements, "git:https://github.com/example/other", other_free="git:https://github.com/example/other")
    before_bytes = entitlements.read_bytes()
    before = _production_stat()
    result = run_isolated_index(
        db_path=db_dir / "fixture.db",
        db_dir=db_dir,
        workspace=repo,
        entitlements=entitlements,
        query="greet",
    )
    assert result["ok"] is False
    assert result["error"] == "payment_required"
    assert result["entitlements"] == str(entitlements.resolve())
    assert "$5/month" in result["message"]
    assert not (db_dir / "fixture.db").exists()
    assert entitlements.read_bytes() == before_bytes
    assert _production_stat() == before
    eight = ["git:https://github.com/example/other"] + [f"git:https://example/{i}" for i in range(7)]
    blocked = projects_blocked_without_pro(entitlements, eight)
    assert blocked == eight[1:]
    with pytest.raises(IsolationError, match=r"7 of 8"):
        require_authorized_projects(entitlements, eight)


def test_refuses_unsafe_database_locations(tmp_path):
    db_dir = tmp_path / "dbs"
    db_dir.mkdir()
    entitlements = tmp_path / "entitlements.json"
    _entitlements(entitlements, "git:https://github.com/example/fixture-app")
    with pytest.raises(IsolationError, match="required"):
        validate_database_path(None, db_dir)
    with pytest.raises(IsolationError, match="absolute"):
        validate_database_path(Path("evals/repo.db"), db_dir)
    with pytest.raises(IsolationError, match="production"):
        validate_database_path(production_db_paths()[0], db_dir)
    with pytest.raises(IsolationError, match="protected"):
        validate_database_path(
            Path(__file__).resolve().parents[2] / "data" / "benchmark.db",
            Path(__file__).resolve().parents[2] / "data",
        )
    with pytest.raises(IsolationError, match="protected"):
        validate_database_path(Path.home() / ".overhaust" / "benchmark.db", Path.home() / ".overhaust")
    outside = tmp_path / "outside.db"
    with pytest.raises(IsolationError, match="outside"):
        validate_database_path(db_dir / "nested" / ".." / ".." / "outside.db", db_dir)
    assert not outside.exists()
    (db_dir / "a-dir").mkdir()
    with pytest.raises(IsolationError, match="directory"):
        validate_database_path(db_dir / "a-dir", db_dir)
    link = db_dir / "linked.db"
    link.symlink_to(tmp_path / "escaped.db")
    with pytest.raises(IsolationError, match="outside"):
        validate_database_path(link, db_dir)
    alias = tmp_path / "source-alias"
    alias.symlink_to(Path(__file__).resolve().parents[2])
    with pytest.raises(IsolationError, match="protected"):
        validate_database_path(alias / "benchmark.db", alias)
    production = next((path for path in production_db_paths() if path.exists()), None)
    if production is not None:
        disguised = db_dir / "disguised.db"
        disguised.symlink_to(production)
        before = production.stat().st_mtime_ns
        with pytest.raises(IsolationError, match="production"):
            validate_database_path(disguised, db_dir)
        assert production.stat().st_mtime_ns == before
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        with pytest.raises(IsolationError, match="not writable"):
            validate_database_path(locked / "repo.db", locked)
    finally:
        locked.chmod(0o700)


def test_selected_entitlements_replace_an_inherited_path(tmp_path, monkeypatch):
    selected = tmp_path / "selected.json"
    inherited = tmp_path / "inherited.json"
    _entitlements(selected, "git:https://github.com/example/selected")
    _entitlements(inherited, "git:https://github.com/example/other", pro=True)
    inherited_before = inherited.read_bytes()
    monkeypatch.setenv("OVERHAUST_ENTITLEMENTS_PATH", str(inherited))
    monkeypatch.setenv("OVERHAUST_PYTEST_ENTITLEMENTS_PATH", str(inherited))
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "leak")
    bound = bind_selected_entitlements(selected)
    from packages.licensing.entitlements import entitlements_path

    assert bound == selected.resolve()
    assert entitlements_path().resolve() == selected.resolve()
    assert "OVERHAUST_PYTEST_ENTITLEMENTS_PATH" not in os.environ
    assert inherited.read_bytes() == inherited_before


def test_refuses_missing_or_malformed_entitlements(tmp_path):
    with pytest.raises(IsolationError, match="does not exist"):
        validate_entitlements_file(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(IsolationError, match="malformed"):
        validate_entitlements_file(bad)
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"free_project_id": None, "pro_until": None, "projects": []}), encoding="utf-8")
    repo = tmp_path / "fixture"
    _fixture_repo(repo)
    decision = __import__("benchmarks.open.isolate", fromlist=["authorization_for"]).authorization_for(empty, repo)
    assert decision["allowed"] is False
    assert decision["reason"] == "open_free_slot"
    assert empty.read_text(encoding="utf-8").count("free_project_id") == 1
