"""The suite must not open the repository or home database."""

from pathlib import Path

from packages.shared.config import get_db_path, project_root


def test_pytest_database_is_not_a_persistent_database():
    path = Path(get_db_path()).resolve()
    persistent = {
        (project_root() / "data" / "overhaust_memory.db").resolve(),
        (Path.home() / ".overhaust" / "overhaust_memory.db").resolve(),
    }
    assert path not in persistent
    assert "overhaust-pytest-db-" in str(path)
