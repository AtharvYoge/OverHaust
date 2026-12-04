"""Savings meter payload shape."""
import json
import os
import sys
import urllib.request

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.meter.savings import (
    estimate_tokens_saved,
    meter_state,
    record_context_savings,
    record_savings,
    serve_meter,
)


def test_meter_payload_shape(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    state = record_savings(480, gold_coverage=True)
    again = record_savings(20)
    assert again["tokens_saved"] == 500
    assert again["gold_coverage"] is True
    assert isinstance(again["session_id"], str) and again["session_id"]
    assert set(meter_state()) == {"tokens_saved", "gold_coverage", "session_id"}
    assert state["session_id"] == again["session_id"]


def test_meter_coverage_stays_null_until_set(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    state = meter_state()
    assert state["tokens_saved"] == 0
    assert state["gold_coverage"] is None
    assert isinstance(state["session_id"], str) and state["session_id"]


def test_concurrent_updates_keep_the_total(tmp_path, monkeypatch):
    from concurrent.futures import ProcessPoolExecutor

    from packages.meter.savings import meter_state, record_many

    path = tmp_path / "meter.json"
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(path))
    workers, each = 8, 100
    with ProcessPoolExecutor(max_workers=workers) as pool:
        list(pool.map(record_many, [str(path)] * workers, [each] * workers))
    assert meter_state()["tokens_saved"] == workers * each


def test_context_savings_coverage(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    plain = record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        selected_paths=["src/app.py"],
    )
    assert plain["tokens_saved"] == 1190
    assert plain["gold_coverage"] is None

    present = record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        gold_files=["./src/app.py"],
        selected_paths=["src\\app.py"],
    )
    assert present["tokens_saved"] == 2380
    assert present["gold_coverage"] is True

    absent = record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        gold_files=["src/missing.py"],
        selected_paths=["src/app.py"],
    )
    assert absent["tokens_saved"] == 3570
    assert absent["gold_coverage"] is False


def test_abstention_adds_no_tokens_and_does_not_mark_gold_covered(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        gold_files=["src/app.py"],
        selected_paths=["src/app.py"],
    )
    before = meter_state()
    withheld = record_context_savings(
        context_text="snippet " * 400,
        files_count=2,
        insufficient=True,
        gold_files=["src/app.py"],
        selected_paths=["src/app.py"],
    )
    assert withheld["tokens_saved"] == before["tokens_saved"]
    assert withheld["gold_coverage"] is False

    fresh = tmp_path / "other.json"
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(fresh))
    record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        selected_paths=["src/app.py"],
    )
    abstained = record_context_savings(
        context_text="snippet " * 400,
        files_count=2,
        insufficient=True,
    )
    assert abstained["tokens_saved"] == meter_state()["tokens_saved"]
    assert abstained["gold_coverage"] is None


def test_empty_gold_list_is_omitted_and_basename_does_not_match(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    from packages.meter.savings import gold_coverage_for

    assert gold_coverage_for([], ["src/app.py"]) is None
    assert gold_coverage_for(None, ["src/app.py"]) is None
    assert gold_coverage_for(["src/app.py"], ["lib/app.py"]) is False
    assert gold_coverage_for(["src/app.py"], ["pkg/src/app.py"]) is False
    assert gold_coverage_for(["pkg/src/app.py"], ["src/app.py"]) is False
    assert gold_coverage_for(["./src/app.py"], ["src\\app.py"]) is True
    state = record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        gold_files=[],
        selected_paths=["src/app.py"],
    )
    assert state["gold_coverage"] is None
    assert state["tokens_saved"] == 1190


def test_later_request_without_gold_clears_stale_coverage(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        gold_files=["src/app.py"],
        selected_paths=["src/app.py"],
    )
    assert meter_state()["gold_coverage"] is True
    follow = record_context_savings(
        context_text="abcd" * 10,
        files_count=1,
        insufficient=False,
        selected_paths=["src/app.py"],
    )
    assert follow["tokens_saved"] == 2380
    assert follow["gold_coverage"] is None


def test_mcp_meter_returns_the_session_payload(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    from packages.memory.memory_store import MemoryStore
    from services.mcp_server.server import TOOL_DEFS, OverhaustMCPServer

    context_tool = next(tool for tool in TOOL_DEFS if tool.name == "get_relevant_context")
    assert "gold_files" in context_tool.input_schema["properties"]

    record_savings(4)
    server = OverhaustMCPServer(memory_store=MemoryStore(str(tmp_path / "mem.db")))
    result = server._tool_overhaust_meter({})
    payload = json.loads(result.content[0].text)
    assert payload["tokens_saved"] == 4
    assert payload["gold_coverage"] is None


def test_cli_prints_gold_coverage_value(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    record_savings(12, gold_coverage=True)
    from argparse import Namespace

    from scripts.overhaust_cli import cmd_meter

    assert cmd_meter(Namespace(watch=False, open=False, json=False), None) == 0
    out = capsys.readouterr().out
    assert "12 est. tokens saved" in out
    assert "gold_coverage: true" in out


def test_estimate_is_zero_when_abstaining():
    assert estimate_tokens_saved("some context", 3, True) == 0
    assert estimate_tokens_saved("abcd" * 10, 1, False) == 1190


def test_meter_page_and_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    record_savings(42, gold_coverage=False)
    server = serve_meter(port=0, block=False)
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meter") as response:
            payload = json.loads(response.read().decode("utf-8"))
        assert payload["tokens_saved"] == 42
        assert payload["gold_coverage"] is False
        assert isinstance(payload["session_id"], str) and payload["session_id"]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as page:
            html = page.read().decode("utf-8")
        assert "est. tokens saved" in html
        assert "stiffness: 170" in html
        assert "gold file included" in html
        assert "gold file missing" in html
        assert "—" in html
    finally:
        server.shutdown()
        server.server_close()
