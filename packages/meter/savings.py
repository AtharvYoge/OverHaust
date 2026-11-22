"""Local session savings meter.

The stored payload is::

    {"tokens_saved": int, "gold_coverage": bool | None, "session_id": str}

``OVERHAUST_METER_PATH`` overrides the default ``~/.overhaust/meter.json``.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence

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


def _atomic_write(state: Dict[str, Any]) -> None:
    """Write the meter via a temp file in the same directory, then rename."""
    path = meter_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(_normalize(state))
    fd, tmp_name = tempfile.mkstemp(prefix=".meter-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _mutate(update: Callable[[Dict[str, Any]], Dict[str, Any]]) -> Dict[str, Any]:
    """Read-modify-write under an exclusive lock so processes cannot drop counts."""
    path = meter_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            state = _read()
            state = update(state)
            _atomic_write(state)
            return _normalize(state)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def meter_state() -> Dict[str, Any]:
    """Return the session payload, creating it on first read."""
    if meter_path().is_file():
        return _read()
    return _mutate(lambda state: state)


def record_savings(
    tokens: int,
    gold_coverage: Optional[bool] = None,
    *,
    replace_coverage: bool = False,
) -> Dict[str, Any]:
    """Add ``tokens`` to this session.

    ``gold_coverage`` replaces the last flag when it is true or false.
    ``replace_coverage`` also writes null, so a later context call that did
    not receive gold files does not keep the previous request's flag.
    """
    try:
        delta = int(tokens)
    except (TypeError, ValueError):
        delta = 0

    def update(state: Dict[str, Any]) -> Dict[str, Any]:
        state["tokens_saved"] = max(0, int(state["tokens_saved"]) + max(0, delta))
        if replace_coverage:
            state["gold_coverage"] = gold_coverage if isinstance(gold_coverage, bool) else None
        elif gold_coverage is not None:
            state["gold_coverage"] = bool(gold_coverage)
        return state

    return _mutate(update)


def record_many(path: str, times: int, amount: int = 1) -> None:
    """Add ``amount`` ``times`` times. Used by the concurrent-process test."""
    os.environ["OVERHAUST_METER_PATH"] = path
    for _ in range(int(times)):
        record_savings(amount)


def _norm_path(path: str) -> str:
    return (path or "").replace("\\", "/").lstrip("./").strip()


def _path_covered(gold: str, selected: str) -> bool:
    """True when both paths are the same repository-relative path.

    Canonicalization matches the rest of the project: backslashes become
    slashes, a leading ``./`` is removed, and surrounding space is stripped.
    A longer path that merely ends with the gold path is a different file.
    """
    left = _norm_path(gold)
    right = _norm_path(selected)
    if not left or not right:
        return False
    return left == right


def gold_coverage_for(
    gold_files: Optional[Sequence[str]],
    selected_paths: Optional[Sequence[str]],
) -> Optional[bool]:
    """True when any supplied gold file is in the returned context.

    ``None`` when the caller did not supply gold files. An empty list is the
    same as omitting them.
    """
    if not gold_files:
        return None
    wanted = [path for path in gold_files if isinstance(path, str) and path.strip()]
    if not wanted:
        return None
    chosen = [path for path in (selected_paths or []) if isinstance(path, str)]
    return any(_path_covered(gold, selected) for gold in wanted for selected in chosen)


def record_context_savings(
    *,
    context_text: str,
    files_count: int,
    insufficient: bool,
    gold_files: Optional[Sequence[str]] = None,
    selected_paths: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Record the estimate for one assembled context.

    Abstention adds no tokens. Gold coverage is recorded only when gold files
    were supplied, and it is judged against the files actually returned.
    Withheld files do not count as covered.
    """
    saved = estimate_tokens_saved(context_text, files_count, insufficient)
    returned = [] if insufficient else list(selected_paths or [])
    coverage = gold_coverage_for(gold_files, returned)
    if saved <= 0 and coverage is None and not meter_path().is_file():
        return _blank()
    return record_savings(saved, gold_coverage=coverage, replace_coverage=True)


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
