"""CLI tests for `overhaust init` and `overhaust index`.

These exercise root detection, project ids, and the lifecycle wrapper.
They do not change retrieval, ranking, or context assembly.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _git_init(path: Path) -> None:
    subprocess.check_call(
        ["git", "init"],
        cwd=str(path),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _write_sources(path: Path) -> None:
    (path / "app.py").write_text("def app():\n    return 1\n", encoding="utf-8")
    (path / "util.py").write_text("def util():\n    return 2\n", encoding="utf-8")


def test_detect_repository_root_walks_to_git(tmp_path):
    from overhaust.project_commands import detect_repository_root

    repo = tmp_path / "detect-root-app"
    nested = repo / "pkg" / "inner"
    nested.mkdir(parents=True)
    _git_init(repo)
    assert detect_repository_root(nested.resolve()) == repo.resolve()


def test_detect_repository_root_uses_start_without_git(monkeypatch, tmp_path):
    from overhaust import project_commands as cmds

    start = tmp_path / "plain-app"
    start.mkdir()
    monkeypatch.setattr(cmds, "_is_git_root", lambda path: False)
    assert cmds.detect_repository_root(start.resolve()) == start.resolve()


def test_default_project_id_keeps_valid_name_and_sanitizes():
    from overhaust.project_commands import default_project_id, sanitize_project_id

    assert default_project_id(Path("/work/detect-root-app")) == "detect-root-app"
    assert default_project_id(Path("/work/Foo_Bar")) == "Foo_Bar"
    assert default_project_id(Path("/work/My App")) == "my-app"
    assert sanitize_project_id("!!!") == ""


def test_init_detects_git_root_and_default_project_id(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "detect-root-app"
    nested = repo / "pkg"
    nested.mkdir(parents=True)
    _write_sources(repo)
    _git_init(repo)
    monkeypatch.chdir(nested)

    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "Initialized detect-root-app" in out
    assert "project id: detect-root-app" in out
    assert "files indexed: 2" in out
    assert f"root: {repo.resolve()}" in out
    assert "db: " in out
    assert "Next: overhaust connect --host cursor" in out
    assert "site-packages" not in out


def test_init_project_id_and_root_overrides(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "override-root-app"
    repo.mkdir()
    _write_sources(repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    assert main([
        "init",
        "--project-id",
        "custom-override-id",
        "--root",
        str(repo),
    ]) == 0
    out = capsys.readouterr().out
    assert "project id: custom-override-id" in out
    assert f"root: {repo.resolve()}" in out
    assert "files indexed: 2" in out


def test_init_root_override_does_not_walk_to_parent_git(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "parent-git-app"
    child = repo / "child-pkg"
    child.mkdir(parents=True)
    _write_sources(child)
    _git_init(repo)
    monkeypatch.chdir(tmp_path)

    assert main(["init", "--root", str(child), "--project-id", "child-pkg-id"]) == 0
    out = capsys.readouterr().out
    assert "project id: child-pkg-id" in out
    assert f"root: {child.resolve()}" in out


def test_init_rerun_refreshes_registered_project(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "refresh-registered-app"
    repo.mkdir()
    _write_sources(repo)
    _git_init(repo)
    monkeypatch.chdir(repo)

    assert main(["init", "--project-id", "refresh-custom-id"]) == 0
    capsys.readouterr()
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "Refreshed refresh-custom-id" in out
    assert "project id: refresh-custom-id" in out
    assert "mode: unchanged" in out
    assert "Next: overhaust connect --host cursor" in out


def test_index_refreshes_new_file(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "index-sync-app"
    repo.mkdir()
    (repo / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    _git_init(repo)
    monkeypatch.chdir(repo)

    assert main(["init"]) == 0
    capsys.readouterr()
    (repo / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
    assert main(["index"]) == 0
    out = capsys.readouterr().out
    assert "Indexed index-sync-app" in out
    assert "project id: index-sync-app" in out
    assert "files indexed: 2" in out
    assert "mode: incremental" in out
    assert "Next:" not in out


def test_index_honors_root_and_project_id(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "index-override-app"
    repo.mkdir()
    _write_sources(repo)
    monkeypatch.chdir(tmp_path)

    assert main(["init", "--root", str(repo)]) == 0
    capsys.readouterr()
    assert main(["index", "--root", str(repo), "--project-id", "index-override-app"]) == 0
    out = capsys.readouterr().out
    assert "Indexed index-override-app" in out
    assert "mode: unchanged" in out
    assert f"root: {repo.resolve()}" in out


def test_init_and_index_call_ensure_project_indexed(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "wrapped-lifecycle-app"
    repo.mkdir()
    calls = []

    def fake(project_id, root_path, **kwargs):
        calls.append((project_id, str(Path(root_path).resolve()), kwargs.get("force_full")))
        return {
            "project_id": project_id,
            "root_path": str(Path(root_path).resolve()),
            "newly_registered": len(calls) == 1,
            "resolved_project_id": project_id,
            "indexed": True,
            "mode": "full",
            "file_count": 1,
            "sync": {},
            "health": {},
        }

    monkeypatch.setattr(
        "services.ingestion.project_lifecycle.ensure_project_indexed",
        fake,
    )
    monkeypatch.chdir(repo)

    assert main(["init"]) == 0
    assert main(["index", "--project-id", "wrapped-lifecycle-app"]) == 0
    capsys.readouterr()
    assert len(calls) == 2
    assert calls[0][0] == "wrapped-lifecycle-app"
    assert calls[1][0] == "wrapped-lifecycle-app"
    assert calls[0][1] == str(repo.resolve())
    assert calls[1][1] == str(repo.resolve())


def test_conflicting_project_id_is_a_clean_error(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "conflict-root-app"
    repo.mkdir()
    _write_sources(repo)
    monkeypatch.chdir(repo)

    assert main(["init", "--project-id", "conflict-first-id"]) == 0
    capsys.readouterr()
    code = main(["init", "--project-id", "conflict-second-id"])
    captured = capsys.readouterr()
    assert code == 2
    assert "Traceback" not in captured.err
    assert "Traceback" not in captured.out
    assert "already registered" in captured.err
    assert "conflict-first-id" in captured.err


def test_init_not_a_directory(tmp_path, capsys):
    from overhaust.cli import main

    missing = tmp_path / "no-such-dir"
    code = main(["init", "--root", str(missing), "--project-id", "missing-root-id"])
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert "does not exist" in captured.err

    a_file = tmp_path / "not-dir.txt"
    a_file.write_text("x", encoding="utf-8")
    code = main(["init", "--root", str(a_file), "--project-id", "file-root-id"])
    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.err
    assert "not a directory" in captured.err


def test_invalid_project_id_is_a_clean_error(tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "bad-id-app"
    repo.mkdir()
    code = main(["init", "--root", str(repo), "--project-id", "has space"])
    captured = capsys.readouterr()
    assert code == 2
    assert "Traceback" not in captured.err
    assert "invalid project id" in captured.err


def test_unsanitizable_folder_name_asks_for_project_id(monkeypatch, tmp_path, capsys):
    from overhaust.cli import main

    repo = tmp_path / "!!!"
    repo.mkdir()
    monkeypatch.chdir(repo)
    code = main(["init"])
    captured = capsys.readouterr()
    assert code == 2
    assert "Traceback" not in captured.err
    assert "--project-id" in captured.err


def test_init_json_includes_db_path(monkeypatch, tmp_path, capsys):
    from packages.shared.config import get_db_path
    from overhaust.cli import main

    repo = tmp_path / "json-summary-app"
    repo.mkdir()
    _write_sources(repo)
    monkeypatch.chdir(repo)
    assert main(["init", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["project_id"] == "json-summary-app"
    assert payload["file_count"] == 2
    assert payload["db_path"] == get_db_path()
    assert payload["next"] == "overhaust connect --host cursor"
    assert Path(payload["db_path"]).name == "overhaust_memory.db"


@pytest.mark.parametrize("argv", [["init", "--help"], ["index", "--help"], ["--help"]])
def test_init_and_index_help_exit_zero(argv):
    from overhaust.cli import main

    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 0


def test_help_text_documents_root_and_project_id():
    proc = subprocess.run(
        [sys.executable, "-m", "overhaust", "init", "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--project-id" in proc.stdout
    assert "--root" in proc.stdout
    index_help = subprocess.run(
        [sys.executable, "-m", "overhaust", "index", "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert index_help.returncode == 0, index_help.stderr
    assert "--project-id" in index_help.stdout
    assert "--root" in index_help.stdout


def test_database_parent_not_a_directory_is_clean(tmp_path):
    repo = tmp_path / "db-parent-app"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    db = blocker / "overhaust_memory.db"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["OVERHAUST_DB_PATH"] = str(db)
    proc = subprocess.run(
        [sys.executable, "-m", "overhaust", "init", "--root", str(repo)],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    combined = proc.stdout + proc.stderr
    assert "Traceback" not in combined
    assert "not a directory" in combined


def test_database_directory_without_write_access_is_clean(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permission bits")
    repo = tmp_path / "ro-db-app"
    repo.mkdir()
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    db = locked / "nested" / "overhaust_memory.db"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["OVERHAUST_DB_PATH"] = str(db)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "overhaust", "init", "--root", str(repo), "--project-id", "ro-db-app"],
            cwd=str(repo),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        locked.chmod(stat.S_IRWXU)
    assert proc.returncode == 1
    combined = proc.stdout + proc.stderr
    assert "Traceback" not in combined
    assert "write access" in combined or "Permission" in combined
