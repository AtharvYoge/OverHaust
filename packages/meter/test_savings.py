"""Savings meter payload shape."""
import json
import os
import sys
import urllib.request

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from packages.meter.savings import (
    estimate_tokens_saved,
    meter_state,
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
    finally:
        server.shutdown()
        server.server_close()
