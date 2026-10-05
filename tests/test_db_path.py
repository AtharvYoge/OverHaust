"""Default SQLite location: user data dir, env override, legacy checkout file.

These tests do not exercise retrieval, ranking, indexing, or context assembly.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import packages.shared.config as config

ROOT = Path(__file__).resolve().parents[1]
_DB_NAME = "overhaust_memory.db"


def _linux_home(monkeypatch, home: Path) -> None:
    monkeypatch.delenv("OVERHAUST_DB_PATH", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(config.sys, "platform", "linux")


def _fake_checkout(root: Path, *, with_db: bool) -> Path:
    (root / "packages" / "shared").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname = 'overhaust'\n", encoding="utf-8")
    (root / "packages" / "shared" / "config.py").write_text("# checkout marker\n", encoding="utf-8")
    if with_db:
        db = root / "data" / _DB_NAME
        db.parent.mkdir(parents=True)
        db.write_bytes(b"SQLite format 3\x00")
    return root


def test_linux_default_is_xdg_data_home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "project_root", lambda: tmp_path / "no-checkout")
    _linux_home(monkeypatch, tmp_path / "home")
    expected = tmp_path / "home" / ".local" / "share" / "overhaust" / _DB_NAME
    assert Path(config.get_db_path()) == expected
    assert not expected.exists()


def test_linux_honors_absolute_xdg_data_home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "project_root", lambda: tmp_path / "no-checkout")
    monkeypatch.delenv("OVERHAUST_DB_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(config.sys, "platform", "linux")
    assert Path(config.get_db_path()) == tmp_path / "xdg" / "overhaust" / _DB_NAME


def test_linux_expands_tilde_in_xdg_data_home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "project_root", lambda: tmp_path / "no-checkout")
    monkeypatch.delenv("OVERHAUST_DB_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", "~/xdgdata")
    monkeypatch.setattr(config.sys, "platform", "linux")
    assert Path(config.get_db_path()) == tmp_path / "home" / "xdgdata" / "overhaust" / _DB_NAME


def test_relative_xdg_data_home_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "project_root", lambda: tmp_path / "no-checkout")
    monkeypatch.delenv("OVERHAUST_DB_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", "relative/data")
    monkeypatch.setattr(config.sys, "platform", "linux")
    expected = tmp_path / "home" / ".local" / "share" / "overhaust" / _DB_NAME
    assert Path(config.get_db_path()) == expected


def test_macos_uses_home_dot_overhaust_and_ignores_xdg(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "project_root", lambda: tmp_path / "no-checkout")
    monkeypatch.delenv("OVERHAUST_DB_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(config.sys, "platform", "darwin")
    assert Path(config.get_db_path()) == tmp_path / "home" / ".overhaust" / _DB_NAME


def test_env_override_beats_default_and_legacy_file(monkeypatch, tmp_path):
    root = _fake_checkout(tmp_path / "checkout", with_db=True)
    monkeypatch.setattr(config, "project_root", lambda: root)
    custom = tmp_path / "custom" / "memory.db"
    monkeypatch.setenv("OVERHAUST_DB_PATH", str(custom))
    assert config.get_db_path() == str(custom)


def test_empty_env_override_falls_through(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "project_root", lambda: tmp_path / "no-checkout")
    _linux_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("OVERHAUST_DB_PATH", "")
    expected = tmp_path / "home" / ".local" / "share" / "overhaust" / _DB_NAME
    assert Path(config.get_db_path()) == expected


def test_legacy_checkout_file_is_used_in_place(monkeypatch, tmp_path):
    root = _fake_checkout(tmp_path / "checkout", with_db=True)
    monkeypatch.setattr(config, "project_root", lambda: root)
    _linux_home(monkeypatch, tmp_path / "home")
    legacy = root / "data" / _DB_NAME
    assert config.get_db_path() == str(legacy)
    user_db = tmp_path / "home" / ".local" / "share" / "overhaust" / _DB_NAME
    assert not user_db.exists()


def test_checkout_without_legacy_file_uses_user_data_dir(monkeypatch, tmp_path):
    root = _fake_checkout(tmp_path / "checkout", with_db=False)
    monkeypatch.setattr(config, "project_root", lambda: root)
    _linux_home(monkeypatch, tmp_path / "home")
    expected = tmp_path / "home" / ".local" / "share" / "overhaust" / _DB_NAME
    assert Path(config.get_db_path()) == expected
    assert not (root / "data" / _DB_NAME).exists()
    assert not expected.exists()


def test_this_checkout_exposes_legacy_path():
    legacy = config.legacy_checkout_db_path()
    assert legacy == config.project_root() / "data" / _DB_NAME
    assert "site-packages" not in config.project_root().parts


@pytest.mark.parametrize("dirname", ["site-packages", "dist-packages"])
def test_install_tree_database_is_ignored(monkeypatch, tmp_path, dirname):
    root = tmp_path / "lib" / "python3.12" / dirname
    _fake_checkout(root, with_db=True)
    monkeypatch.setattr(config, "project_root", lambda: root)
    _linux_home(monkeypatch, tmp_path / "home")
    path = Path(config.get_db_path())
    assert path == tmp_path / "home" / ".local" / "share" / "overhaust" / _DB_NAME
    assert dirname not in path.parts
    assert config.legacy_checkout_db_path() is None


def test_memory_store_creates_user_data_db(monkeypatch, tmp_path):
    root = _fake_checkout(tmp_path / "checkout", with_db=False)
    monkeypatch.setattr(config, "project_root", lambda: root)
    _linux_home(monkeypatch, tmp_path / "home")
    from packages.memory.memory_store import MemoryStore

    store = MemoryStore()
    expected = tmp_path / "home" / ".local" / "share" / "overhaust" / _DB_NAME
    assert Path(store.db_path) == expected
    assert expected.is_file()


def test_clean_install_status_creates_user_data_db(tmp_path):
    """pip install . then `overhaust status` writes only under the user data dir."""
    venv = tmp_path / "venv"
    home = tmp_path / "home"
    workdir = tmp_path / "run"
    home.mkdir()
    workdir.mkdir()
    subprocess.check_call([sys.executable, "-m", "venv", str(venv)])
    pip = venv / "bin" / "pip"
    py = venv / "bin" / "python"
    subprocess.check_call(
        [str(pip), "install", str(ROOT)],
        cwd=str(workdir),
    )

    env = os.environ.copy()
    env["HOME"] = str(home)
    env.pop("OVERHAUST_DB_PATH", None)
    env.pop("XDG_DATA_HOME", None)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONSAFEPATH", None)

    probe = subprocess.run(
        [
            str(py),
            "-c",
            "import packages.shared.config as c\n"
            "print(c.__file__)\n"
            "print(c.project_root())\n"
            "print(c.get_db_path())\n",
        ],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    config_file, installed_root, db_path = probe.stdout.strip().splitlines()
    assert "site-packages" in Path(config_file).parts
    assert Path(config_file).resolve() != (ROOT / "packages" / "shared" / "config.py").resolve()
    assert Path(installed_root).name == "site-packages"
    expected = home / ".local" / "share" / "overhaust" / _DB_NAME
    assert Path(db_path) == expected
    assert not expected.exists()

    legacy = ROOT / "data" / _DB_NAME
    legacy_before = legacy.exists()

    status = subprocess.run(
        [str(venv / "bin" / "overhaust"), "status"],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert status.returncode == 0, status.stdout + "\n" + status.stderr
    assert str(expected) in status.stdout
    assert expected.is_file()
    assert legacy.exists() == legacy_before

    venv_dbs = [p for p in venv.rglob(_DB_NAME) if p.is_file()]
    assert venv_dbs == []
    work_dbs = [p for p in workdir.rglob(_DB_NAME) if p.is_file()]
    assert work_dbs == []
