"""Security regressions for the local API. Uses fictional files and a temp database."""

import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from packages.memory.memory_store import MemoryStore
from packages.shared.api_security import ensure_listen_is_allowed, load_api_token
from packages.shared.config import get_api_host
from services.api.main import app, get_memory_store_dep


def _auth(token: str | None = None) -> dict:
    value = token if token is not None else os.environ["OVERHAUST_API_TOKEN"]
    return {"Authorization": f"Bearer {value}"}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_API_HOST", "127.0.0.1")
    monkeypatch.delenv("OVERHAUST_API_ALLOW_REMOTE", raising=False)
    db = tmp_path / "memory.db"
    store = MemoryStore(str(db))
    app.dependency_overrides[get_memory_store_dep] = lambda: store
    with TestClient(app) as raw:
        yield raw, store
    app.dependency_overrides.clear()


def test_default_bind_is_loopback(monkeypatch):
    monkeypatch.delenv("OVERHAUST_API_HOST", raising=False)
    assert get_api_host() == "127.0.0.1"


def test_external_bind_without_explicit_auth_fails(monkeypatch):
    monkeypatch.setenv("OVERHAUST_API_HOST", "0.0.0.0")
    monkeypatch.delenv("OVERHAUST_API_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("OVERHAUST_TRUSTED_HOSTS", raising=False)
    with pytest.raises(RuntimeError, match="beyond loopback"):
        ensure_listen_is_allowed()
    with pytest.raises(RuntimeError, match="beyond loopback"):
        with TestClient(app):
            pass


def test_remote_http_is_refused_even_with_a_bearer_token(monkeypatch):
    monkeypatch.setenv("OVERHAUST_API_HOST", "0.0.0.0")
    monkeypatch.setenv("OVERHAUST_API_ALLOW_REMOTE", "1")
    monkeypatch.setenv("OVERHAUST_API_TOKEN", "remote-test-token")
    monkeypatch.setenv("OVERHAUST_TRUSTED_HOSTS", "overhaust.local")
    with pytest.raises(RuntimeError, match="Remote HTTP is not supported"):
        ensure_listen_is_allowed()


def test_health_is_minimal_and_unauthenticated(client):
    raw, _store = client
    response = raw.get("/health")
    assert response.status_code == 200
    assert set(response.json()) == {"status", "timestamp"}
    assert response.headers["cache-control"] == "no-store"


def test_unexpected_host_is_rejected(client):
    raw, _store = client
    response = raw.get("/health", headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert "evil.example" not in response.text


def test_unauthorized_requests_cannot_index_or_read_source(client, tmp_path):
    raw, _store = client
    root = tmp_path / "proj"
    root.mkdir()
    (root / "app.py").write_text("SECRET_SOURCE_MARKER = 'fictional'\n", encoding="utf-8")
    created = raw.post("/api/v1/projects", json={
        "project_id": "p", "name": "P", "root_path": str(root),
    })
    indexed = raw.post("/api/v1/index-project", json={
        "project_id": "p", "root_path": str(root),
    })
    read = raw.post("/api/v1/get-context", json={
        "project_id": "p", "task": "Where is SECRET_SOURCE_MARKER?",
    })
    assert created.status_code == 401
    assert indexed.status_code == 401
    assert read.status_code == 401
    assert "SECRET_SOURCE_MARKER" not in created.text
    assert "SECRET_SOURCE_MARKER" not in indexed.text
    assert "SECRET_SOURCE_MARKER" not in read.text


def test_browser_origin_allowlist_does_not_replace_authentication(client):
    http, _ = client
    allowed = "http://localhost:5173"
    preflight = {"Access-Control-Request-Method": "GET",
                 "Access-Control-Request-Headers": "authorization"}
    local = http.options("/api/v1/connections", headers={**preflight, "Origin": allowed})
    assert local.status_code == 200
    assert local.headers["access-control-allow-origin"] == allowed
    foreign = http.options("/api/v1/connections", headers={**preflight, "Origin": "https://other.invalid"})
    assert foreign.status_code == 400
    assert "access-control-allow-origin" not in foreign.headers
    denied = http.get("/api/v1/connections", headers={"Origin": allowed})
    assert denied.status_code == 401
    permitted = http.get("/api/v1/connections", headers={**_auth(), "Origin": allowed})
    assert permitted.status_code == 200
    assert permitted.headers["cache-control"] == "no-store"


def test_invalid_credential_is_rejected(client):
    raw, _store = client
    response = raw.get("/api/v1/meter", headers=_auth("not-the-token"))
    assert response.status_code == 401
    assert response.json()["detail"] == "Unauthorized"
    assert "not-the-token" not in response.text


def test_missing_configuration_is_explicit(client, monkeypatch, tmp_path):
    raw, _store = client
    monkeypatch.delenv("OVERHAUST_API_TOKEN", raising=False)
    monkeypatch.setenv("OVERHAUST_API_TOKEN_PATH", str(tmp_path / "missing-token"))
    response = raw.get("/api/v1/meter")
    assert response.status_code == 503
    assert response.json()["detail"] == "API authentication is not configured"


def test_authorized_local_request_works(client, tmp_path):
    raw, _store = client
    root = tmp_path / "proj"
    root.mkdir()
    (root / "app.py").write_text("def kept_entry():\n    return 1\n", encoding="utf-8")
    created = raw.post("/api/v1/projects", headers=_auth(), json={
        "project_id": "p", "name": "P", "root_path": str(root),
    })
    indexed = raw.post("/api/v1/index-project", headers=_auth(), json={
        "project_id": "p", "root_path": str(root),
    })
    assert created.status_code == 200
    assert indexed.status_code == 200
    assert indexed.json()["file_count"] == 1


def test_project_root_cannot_be_replaced(client, tmp_path):
    raw, _store = client
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "a.py").write_text("def from_first():\n    return 1\n", encoding="utf-8")
    (second / "b.py").write_text("def from_second():\n    return 2\n", encoding="utf-8")
    assert raw.post("/api/v1/projects", headers=_auth(), json={
        "project_id": "p", "name": "P", "root_path": str(first),
    }).status_code == 200
    replaced = raw.post("/api/v1/index-project", headers=_auth(), json={
        "project_id": "p", "root_path": str(second),
    })
    assert replaced.status_code == 409
    assert replaced.json()["detail"] == "Project root cannot be replaced"
    traversal = raw.post("/api/v1/index-project", headers=_auth(), json={
        "project_id": "p", "root_path": str(first / ".." / "second"),
    })
    assert traversal.status_code == 409


def test_symlink_escape_is_not_indexed(client, tmp_path):
    raw, _store = client
    root = tmp_path / "proj"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "app.py").write_text("def inside_only():\n    return 1\n", encoding="utf-8")
    (outside / "secret.py").write_text("OUTSIDE_SECRET_MARKER = 'hidden'\n", encoding="utf-8")
    (root / "leak.py").symlink_to(outside / "secret.py")
    created = raw.post("/api/v1/projects", headers=_auth(), json={
        "project_id": "p", "name": "P", "root_path": str(root),
    })
    indexed = raw.post("/api/v1/index-project", headers=_auth(), json={
        "project_id": "p", "root_path": str(root),
    })
    read = raw.post("/api/v1/get-context", headers=_auth(), json={
        "project_id": "p", "task": "Where is OUTSIDE_SECRET_MARKER?",
    })
    assert created.status_code == 200
    assert indexed.status_code == 200
    assert indexed.json()["file_count"] == 1
    assert "OUTSIDE_SECRET_MARKER" not in indexed.text
    assert "OUTSIDE_SECRET_MARKER" not in read.text


def test_cross_project_root_is_rejected(client, tmp_path):
    raw, _store = client
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    alpha.mkdir()
    beta.mkdir()
    (alpha / "a.py").write_text("ALPHA_ONLY_MARKER = 1\n", encoding="utf-8")
    (beta / "b.py").write_text("BETA_ONLY_MARKER = 2\n", encoding="utf-8")
    for name, path in (("alpha", alpha), ("beta", beta)):
        assert raw.post("/api/v1/projects", headers=_auth(), json={
            "project_id": name, "name": name, "root_path": str(path),
        }).status_code == 200
        assert raw.post("/api/v1/index-project", headers=_auth(), json={
            "project_id": name, "root_path": str(path),
        }).status_code == 200
    crossed = raw.post("/api/v1/index-project", headers=_auth(), json={
        "project_id": "alpha", "root_path": str(beta),
    })
    assert crossed.status_code == 409
    read = raw.post("/api/v1/get-context", headers=_auth(), json={
        "project_id": "alpha", "task": "Where is BETA_ONLY_MARKER?",
    })
    assert "BETA_ONLY_MARKER" not in read.text


def test_credentials_are_not_logged(client, caplog):
    raw, _store = client
    token = "log-check-token-9f3a"
    caplog.set_level(logging.DEBUG)
    response = raw.get("/api/v1/meter", headers=_auth(token))
    assert response.status_code == 401
    assert token not in caplog.text
    assert token not in response.text


def test_unsafe_token_file_is_rejected(tmp_path, monkeypatch):
    from packages.shared.api_security import TokenFileError

    monkeypatch.delenv("OVERHAUST_API_TOKEN", raising=False)
    path = tmp_path / "api_token"
    path.write_text("existing-token\n", encoding="utf-8")
    path.chmod(0o644)
    monkeypatch.setenv("OVERHAUST_API_TOKEN_PATH", str(path))
    with pytest.raises(TokenFileError, match="0600"):
        load_api_token(create=False)


def test_concurrent_token_creation_agrees(tmp_path, monkeypatch):
    import threading

    monkeypatch.delenv("OVERHAUST_API_TOKEN", raising=False)
    path = tmp_path / "api_token"
    monkeypatch.setenv("OVERHAUST_API_TOKEN_PATH", str(path))
    results = []

    def create():
        results.append(load_api_token(create=True))

    threads = [threading.Thread(target=create) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(set(results)) == 1
    assert path.read_text(encoding="utf-8").strip() == results[0]
    assert path.stat().st_mode & 0o777 == 0o600


def test_generated_token_file_is_private(tmp_path, monkeypatch):
    monkeypatch.delenv("OVERHAUST_API_TOKEN", raising=False)
    path = tmp_path / "api_token"
    monkeypatch.setenv("OVERHAUST_API_TOKEN_PATH", str(path))
    token = load_api_token(create=True)
    assert token
    assert path.read_text(encoding="utf-8").strip() == token
    assert path.stat().st_mode & 0o777 == 0o600
    assert token not in repr(path)


def test_cli_still_starts(tmp_path):
    env = os.environ.copy()
    env["OVERHAUST_DB_PATH"] = str(tmp_path / "memory.db")
    env["OVERHAUST_ENTITLEMENTS_PATH"] = str(tmp_path / "entitlements.json")
    env["OVERHAUST_METER_PATH"] = str(tmp_path / "meter.json")
    env["OVERHAUST_EMBEDDINGS"] = "0"
    root = Path(__file__).resolve().parents[2]
    completed = subprocess.run(
        [sys.executable, "scripts/overhaust_cli.py", "status"],
        cwd=root,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0
    assert "OverHaust status" in completed.stdout
