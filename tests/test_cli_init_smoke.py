"""Clean-venv smoke: pip install, init a tiny git repo, status shows the index.

The database must land in the user data directory, not under site-packages.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_DB_NAME = "overhaust_memory.db"


def test_clean_install_init_indexes_into_user_data_dir(tmp_path):
    venv = tmp_path / "venv"
    home = tmp_path / "home"
    workdir = tmp_path / "run"
    home.mkdir()
    workdir.mkdir()
    subprocess.check_call([sys.executable, "-m", "venv", str(venv)])
    pip = venv / "bin" / "pip"
    overhaust = venv / "bin" / "overhaust"
    subprocess.check_call([str(pip), "install", str(ROOT)], cwd=str(workdir))

    repo = tmp_path / "tiny-alpha"
    nested = repo / "src"
    nested.mkdir(parents=True)
    (repo / "README.md").write_text("# tiny\n", encoding="utf-8")
    (nested / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    (repo / "notes.txt").write_text("alpha\n", encoding="utf-8")
    subprocess.check_call(
        ["git", "init"],
        cwd=str(repo),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    env = os.environ.copy()
    env["HOME"] = str(home)
    env.pop("OVERHAUST_DB_PATH", None)
    env.pop("XDG_DATA_HOME", None)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONSAFEPATH", None)
    env["OVERHAUST_EMBEDDINGS"] = "0"

    expected = home / ".local" / "share" / "overhaust" / _DB_NAME
    legacy = ROOT / "data" / _DB_NAME
    legacy_before = legacy.exists()

    init = subprocess.run(
        [str(overhaust), "init"],
        cwd=str(nested),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert init.returncode == 0, init.stdout + "\n" + init.stderr
    assert "Traceback" not in init.stderr
    assert "Initialized tiny-alpha" in init.stdout
    assert "project id: tiny-alpha" in init.stdout
    assert "files indexed: 3" in init.stdout
    assert f"root: {repo.resolve()}" in init.stdout
    assert str(expected) in init.stdout
    assert "Next: overhaust connect --host cursor" in init.stdout
    assert "site-packages" not in init.stdout
    assert expected.is_file()
    assert legacy.exists() == legacy_before

    status = subprocess.run(
        [str(overhaust), "status"],
        cwd=str(nested),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert status.returncode == 0, status.stdout + "\n" + status.stderr
    assert "tiny-alpha" in status.stdout
    assert "indexed=True" in status.stdout
    assert str(expected) in status.stdout
    assert "site-packages" not in status.stdout

    again = subprocess.run(
        [str(overhaust), "index"],
        cwd=str(nested),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert again.returncode == 0, again.stdout + "\n" + again.stderr
    assert "Indexed tiny-alpha" in again.stdout
    assert "mode: unchanged" in again.stdout

    venv_dbs = [p for p in venv.rglob(_DB_NAME) if p.is_file()]
    assert venv_dbs == []
    work_dbs = [p for p in workdir.rglob(_DB_NAME) if p.is_file()]
    assert work_dbs == []
