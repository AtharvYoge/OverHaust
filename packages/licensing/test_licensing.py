"""Local paywall: one free project, then Pro."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.licensing.access import access_decision
from packages.licensing.entitlements import (
    activate_pro,
    is_project_allowed,
    load,
    register_project,
)
from packages.shared.project_id import get_project_id
from scripts.overhaust_cli import main


def _use_store(monkeypatch, path: Path) -> None:
    monkeypatch.setenv("OVERHAUST_ENTITLEMENTS_PATH", str(path))


def test_pytest_does_not_resolve_the_home_entitlements_file(monkeypatch):
    monkeypatch.delenv("OVERHAUST_ENTITLEMENTS_PATH", raising=False)
    from packages.licensing.entitlements import entitlements_path

    home = Path.home() / ".overhaust" / "entitlements.json"
    resolved = entitlements_path()
    assert resolved != home
    assert resolved == Path(os.environ["OVERHAUST_PYTEST_ENTITLEMENTS_PATH"])


def test_first_project_is_free(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    project = tmp_path / "first"
    project.mkdir()

    assert access_decision(str(project)) is None

    data = load()
    project_id = get_project_id(str(project))
    assert data["free_project_id"] == project_id
    assert data["projects"][0]["id"] == project_id
    assert data["projects"][0]["licensed"] is True
    assert is_project_allowed(project_id)


def test_second_project_is_blocked(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    register_project(get_project_id(str(first)))

    payload = access_decision(str(second))

    assert payload["error"] == "payment_required"
    assert payload["message"] == (
        "OverHaust free plan covers 1 project. This is a new project.\n\n"
        "Upgrade to Pro ($5/month):\n"
        f"{payload['checkout_url']}"
    )
    assert payload["checkout_url"].startswith("https://overhaust.dev/checkout?project=")
    assert unquote(payload["checkout_url"].split("project=", 1)[1]) == get_project_id(str(second))
    assert load()["free_project_id"] == get_project_id(str(first))
    blocked = [item for item in load()["projects"] if item["id"] == get_project_id(str(second))]
    assert len(blocked) == 1
    assert blocked[0]["licensed"] is False
    from packages.licensing.entitlements import format_projects
    assert "[blocked]" in format_projects()


def test_pro_allows_second_project(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    register_project(get_project_id(str(first)))
    assert access_decision(str(second))["error"] == "payment_required"

    activate_pro(datetime.now(timezone.utc) + timedelta(days=30))

    assert access_decision(str(second)) is None
    assert is_project_allowed(get_project_id(str(second)))
    saved = json.loads((tmp_path / "entitlements.json").read_text(encoding="utf-8"))
    assert "card" not in json.dumps(saved).lower()
    assert saved["pro_until"]


def test_git_remote_id_is_preferred(tmp_path):
    repo = tmp_path / "widget"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True, text=True)
    subprocess.run(
        ["git", "remote", "add", "origin", "git@github.com:Example/Widget.git"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    nested = repo / "src" / "main.py"
    nested.parent.mkdir()
    nested.write_text("x = 1\n", encoding="utf-8")

    assert get_project_id(str(nested)) == "git:https://github.com/Example/Widget"

    loose = tmp_path / "loose"
    loose.mkdir()
    path_id = get_project_id(str(loose))
    assert path_id.startswith("path:")
    assert not path_id.startswith("git:")


def test_expired_pro_uses_expiry_message(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    register_project(get_project_id(str(first)))
    activate_pro(datetime.now(timezone.utc) + timedelta(days=30))
    assert access_decision(str(second)) is None
    activate_pro(datetime.now(timezone.utc) - timedelta(days=1))

    payload = access_decision(str(second))

    assert payload["error"] == "payment_required"
    assert payload["message"].startswith("Your OverHaust Pro subscription has expired.")
    assert "This is a new project" not in payload["message"]
    assert payload["checkout_url"] in payload["message"]
    assert "Upgrade to Pro ($5/month):" in payload["message"]
    from packages.licensing.entitlements import format_projects
    text = format_projects()
    assert f"[free] {get_project_id(str(first))}" in text
    assert f"[expired] {get_project_id(str(second))}" in text


def test_active_pro_keeps_free_label(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    register_project(get_project_id(str(first)))
    activate_pro(datetime.now(timezone.utc) + timedelta(days=30))
    assert access_decision(str(second)) is None
    from packages.licensing.entitlements import format_projects
    text = format_projects()
    assert f"[free] {get_project_id(str(first))}" in text
    assert f"[pro] {get_project_id(str(second))}" in text


def test_unlicensed_project_is_not_indexed(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    from packages.licensing.access import PaymentRequiredError
    from packages.memory.memory_store import MemoryStore
    from services.ingestion.index_store import ProjectIndexStore

    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "a.py").write_text("x = 1\n", encoding="utf-8")
    (second / "b.py").write_text("y = 2\n", encoding="utf-8")
    store = MemoryStore(str(tmp_path / "memory.db"))
    index_store = ProjectIndexStore(store)
    index_store.sync_project("one", str(first))

    with pytest.raises(PaymentRequiredError):
        index_store.sync_project("two", str(second))

    assert index_store.load_index_or_none("two") is None
    assert index_store.load_index_or_none("one") is not None


def test_status_without_path_does_not_use_cwd(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    from packages.memory.memory_store import MemoryStore
    from services.mcp_server.server import OverhaustMCPServer

    server = OverhaustMCPServer(memory_store=MemoryStore(str(tmp_path / "memory.db")))
    raw = server._tool_overhaust_status({}).content[0].text
    body = json.loads(raw)
    assert body["project_context"] == "no project context"
    assert body["current_project_id"] is None
    assert body["current_project_allowed"] is False


def test_status_tool_reports_license_fields(tmp_path, monkeypatch):
    _use_store(monkeypatch, tmp_path / "entitlements.json")
    from packages.memory.memory_store import MemoryStore
    from services.mcp_server.server import OverhaustMCPServer

    db = tmp_path / "memory.db"
    server = OverhaustMCPServer(memory_store=MemoryStore(str(db)))
    raw = server._tool_overhaust_status({"root_path": str(tmp_path)}).content[0].text
    body = json.loads(raw)
    assert body["free_project_used"] is False
    assert body["pro_active"] is False
    assert body["current_project_allowed"] is True


def test_activate_writes_expiry_without_the_token(tmp_path, monkeypatch, capsys):
    store = tmp_path / "entitlements.json"
    _use_store(monkeypatch, store)
    token = "pro:2027-01-01T00:00:00Z"
    code = main(["activate", "--token", token])
    assert code == 0
    saved = store.read_text(encoding="utf-8")
    assert token not in saved
    assert "2027-01-01T00:00:00+00:00" in saved
    assert "Pro active until" in capsys.readouterr().out
