"""Local session savings meter.

The stored payload is::

    {"tokens_saved": int, "gold_coverage": bool | None, "session_id": str}

``OVERHAUST_METER_PATH`` overrides the default ``~/.overhaust/meter.json``.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

_BASELINE_TOKENS_PER_FILE = 1200
_HTML = Path(__file__).with_name("meter.html")


def meter_path() -> Path:
    override = os.getenv("OVERHAUST_METER_PATH")
    if override:
        return Path(override)
    return Path.home() / ".overhaust" / "meter.json"


def estimate_tokens_saved(context_text: str, files_count: int, insufficient: bool) -> int:
    """Estimated tokens avoided by returning compact context instead of whole files.

    Abstention records nothing: no files were substituted. Each returned file
    stands in for a 1,200-token read, minus the compact context actually sent.
    """
    if insufficient or files_count <= 0:
        return 0
    compact = max(1, len(context_text or "") // 4)
    return max(0, files_count * _BASELINE_TOKENS_PER_FILE - compact)


def _blank() -> Dict[str, Any]:
    return {
        "tokens_saved": 0,
        "gold_coverage": None,
        "session_id": uuid.uuid4().hex,
    }


def _normalize(data: Dict[str, Any]) -> Dict[str, Any]:
    coverage = data.get("gold_coverage")
    try:
        saved = int(data.get("tokens_saved") or 0)
    except (TypeError, ValueError):
        saved = 0
    session = str(data.get("session_id") or "").strip() or uuid.uuid4().hex
    return {
        "tokens_saved": max(0, saved),
        "gold_coverage": coverage if isinstance(coverage, bool) else None,
        "session_id": session,
    }


def _read() -> Dict[str, Any]:
    path = meter_path()
    if not path.is_file():
        return _blank()
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _blank()
    if not isinstance(loaded, dict):
        return _blank()
    return _normalize(loaded)


def _write(state: Dict[str, Any]) -> None:
    path = meter_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_normalize(state)), encoding="utf-8")


def meter_state() -> Dict[str, Any]:
    """Return the session payload, creating it on first read."""
    path = meter_path()
    if path.is_file():
        return _read()
    state = _blank()
    _write(state)
    return state


def record_savings(tokens: int, gold_coverage: Optional[bool] = None) -> Dict[str, Any]:
    """Add ``tokens`` to this session. ``gold_coverage`` replaces the last flag."""
    state = meter_state()
    try:
        delta = int(tokens)
    except (TypeError, ValueError):
        delta = 0
    state["tokens_saved"] = max(0, int(state["tokens_saved"]) + max(0, delta))
    if gold_coverage is not None:
        state["gold_coverage"] = bool(gold_coverage)
    _write(state)
    return _normalize(state)


def record_context_savings(*, context_text: str, files_count: int, insufficient: bool) -> Dict[str, Any]:
    """Record the estimate for one assembled context. A zero delta is a no-op."""
    saved = estimate_tokens_saved(context_text, files_count, insufficient)
    if saved <= 0:
        return meter_state() if meter_path().is_file() else _blank()
    return record_savings(saved)


def _handler() -> type:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/api/meter":
                body = json.dumps(meter_state()).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path in {"/", "/meter", "/index.html"}:
                body = _HTML.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(404)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    return Handler


def meter_port() -> int:
    raw = os.getenv("OVERHAUST_METER_PORT", "8765")
    try:
        port = int(raw)
    except ValueError:
        return 8765
    return port if 0 <= port <= 65535 else 8765


def serve_meter(port: Optional[int] = None, *, block: bool = True, open_page: bool = False):
    """Serve the meter page and ``/api/meter`` on localhost.

    ``port`` 0 asks the OS for a free port. ``block`` False returns the
    server after a background thread starts it.
    """
    chosen = meter_port() if port is None else port
    server = ThreadingHTTPServer(("127.0.0.1", chosen), _handler())
    if not block:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"meter {url}")
    if open_page:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return server
