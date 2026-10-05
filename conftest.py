"""Pytest fixtures — keep embeddings off unless test is marked @pytest.mark.embeddings."""
import os
import tempfile
from pathlib import Path

import pytest


def pytest_configure(config):
    """Keep the import-time MemoryStore off the developer home and checkout DB.

    ``packages.memory.memory_store`` builds a global ``MemoryStore`` at import,
    which calls ``get_db_path()``. Tests that need the real resolution clear
    ``OVERHAUST_DB_PATH`` themselves.
    """
    if os.environ.get("OVERHAUST_DB_PATH"):
        return
    db_dir = Path(tempfile.mkdtemp(prefix="overhaust-pytest-db-"))
    os.environ["OVERHAUST_DB_PATH"] = str(db_dir / "overhaust_memory.db")


@pytest.fixture(autouse=True)
def embeddings_default_off(request):
    if "embeddings" in request.keywords:
        yield
        return
    prev = os.environ.get("OVERHAUST_EMBEDDINGS")
    os.environ["OVERHAUST_EMBEDDINGS"] = "0"
    yield
    if prev is None:
        os.environ.pop("OVERHAUST_EMBEDDINGS", None)
    else:
        os.environ["OVERHAUST_EMBEDDINGS"] = prev
