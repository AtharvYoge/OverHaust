"""Pytest fixtures — keep embeddings off unless test is marked @pytest.mark.embeddings."""
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# Set before test modules import OverHaust. Module-scoped fixtures run before
# the function fixture below and would otherwise write ~/.overhaust/entitlements.json.
_PYTEST_ENTITLEMENTS = Path(tempfile.mkdtemp(prefix="overhaust-pytest-entitlements-")) / "entitlements.json"
_PYTEST_METER = Path(tempfile.mkdtemp(prefix="overhaust-pytest-meter-")) / "meter.json"
_PYTEST_DB = Path(tempfile.mkdtemp(prefix="overhaust-pytest-db-")) / "overhaust.db"
os.environ["OVERHAUST_ENTITLEMENTS_PATH"] = str(_PYTEST_ENTITLEMENTS)
os.environ["OVERHAUST_PYTEST_ENTITLEMENTS_PATH"] = str(_PYTEST_ENTITLEMENTS)
os.environ["OVERHAUST_METER_PATH"] = str(_PYTEST_METER)
os.environ["OVERHAUST_DB_PATH"] = str(_PYTEST_DB)
os.environ["OVERHAUST_API_TOKEN"] = "overhaust-pytest-token"
os.environ["OVERHAUST_API_HOST"] = "127.0.0.1"
os.environ["OVERHAUST_API_TOKEN_PATH"] = str(
    Path(tempfile.mkdtemp(prefix="overhaust-pytest-token-")) / "api_token"
)

from packages.licensing.entitlements import activate_pro

activate_pro(datetime.now(timezone.utc) + timedelta(days=3650), _PYTEST_ENTITLEMENTS)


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


@pytest.fixture(autouse=True)
def isolated_entitlements(tmp_path_factory, monkeypatch):
    """Keep test retrieval off the user's ~/.overhaust/entitlements.json.

    The suite uses many temporary workspaces, so the test store is Pro.
    License tests point OVERHAUST_ENTITLEMENTS_PATH at their own file.
    """
    path = tmp_path_factory.mktemp("entitlements") / "entitlements.json"
    monkeypatch.setenv("OVERHAUST_ENTITLEMENTS_PATH", str(path))
    from packages.licensing.entitlements import activate_pro

    activate_pro(datetime.now(timezone.utc) + timedelta(days=3650))
    meter = tmp_path_factory.mktemp("meter") / "meter.json"
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(meter))
    yield path
