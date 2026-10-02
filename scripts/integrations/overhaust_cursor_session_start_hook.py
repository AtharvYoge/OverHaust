#!/usr/bin/env python3
"""
Cursor sessionStart hook for headless cursor-agent.

Reads sessionStart stdin, loads the per-session task prompt written by the
Layer 4 harness, calls invoke_context_request, and prints
{"additional_context": "..."} . On any error it prints {} and logs the error.

The task prompt is not in the environment. See
packages.integrations.cursor_session_start for the file-binding rules.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

# Set only when the caller wants a copy of the emitted additional_context.
# Unset, this script does not write that file and does not change stdout.
_CONTEXT_FILE_ENV = "OVERHAUST_ADDITIONAL_CONTEXT_FILE"

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.integrations.cursor_session_start import (  # noqa: E402
    run_cursor_session_start,
)


def _release_before_exit() -> None:
    """Close sqlite and drop cyclic native objects before C++ shutdown.

    On macOS, leaving those finalizers until interpreter teardown can abort
    with `recursive_mutex lock failed` once another native library is loaded.
    """
    import gc
    import sqlite3

    def _close_open_connections() -> None:
        for obj in gc.get_objects():
            if isinstance(obj, sqlite3.Connection):
                try:
                    obj.close()
                except sqlite3.Error:
                    pass

    _close_open_connections()
    gc.collect()
    _close_open_connections()


def _save_emitted_additional_context(result) -> None:
    """Write the additional_context value, and only when the env var is set.

    Stdout is the caller's responsibility and is not changed here. The debug
    line already written by the sessionStart runner stays in place. A second
    line copies it and adds the byte count and sha256 of the saved text.
    """
    path = os.environ.get(_CONTEXT_FILE_ENV, "").strip()
    if not path:
        return
    text = result.additional_context or ""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    encoded = text.encode("utf-8")
    record = dict(result.debug)
    record["additional_context_bytes"] = len(encoded)
    record["additional_context_sha256"] = hashlib.sha256(encoded).hexdigest()
    debug_file = os.environ.get("OVERHAUST_INTEGRATION_DEBUG_FILE", "").strip()
    if not debug_file:
        return
    debug_parent = os.path.dirname(debug_file)
    if debug_parent:
        os.makedirs(debug_parent, exist_ok=True)
    line = json.dumps(record, separators=(",", ":"))
    with open(debug_file, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def main() -> int:
    raw = sys.stdin.read()
    try:
        result = run_cursor_session_start(raw)
        try:
            _save_emitted_additional_context(result)
        except Exception as exc:
            sys.stderr.write(
                "cursor sessionStart hook save failed: "
                f"{type(exc).__name__}\n"
            )
        sys.stdout.write(result.stdout)
        sys.stdout.write("\n")
        sys.stdout.flush()
        return 0
    except Exception as exc:
        # The runner already fail-opens. This catches import-time surprises
        # after that call. Still return no context.
        sys.stderr.write(f"cursor sessionStart hook failed: {type(exc).__name__}\n")
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return 0
    finally:
        _release_before_exit()


if __name__ == "__main__":
    raise SystemExit(main())
