#!/usr/bin/env python3
"""
afi-v1 OverHaust sessionStart hook.

Calls the existing sessionStart runner, then prints the instruction block,
the separator, and that runner's payload unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.layer4.cursor_afi import (  # noqa: E402
    append_hook_debug,
    format_additional_context_json,
    overhaust_debug_record,
    wrap_overhaust_payload,
    write_additional_context_file,
)
from packages.integrations.cursor_session_start import (  # noqa: E402
    run_cursor_session_start,
)


def _release_before_exit() -> None:
    """Close sqlite before interpreter teardown. Same shutdown as the original hook."""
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


def main() -> int:
    raw = sys.stdin.read()
    try:
        result = run_cursor_session_start(raw)
        payload = result.additional_context or ""
        full = wrap_overhaust_payload(payload)
        rendered = format_additional_context_json(full) + "\n"
        debug = overhaust_debug_record(result.debug, full, payload)
    except Exception as exc:
        sys.stderr.write(f"afi overhaust hook failed: {type(exc).__name__}\n")
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return 0
    finally:
        _release_before_exit()
    try:
        write_additional_context_file(full)
        append_hook_debug(debug)
    except Exception as exc:
        sys.stderr.write(f"afi overhaust hook record failed: {type(exc).__name__}\n")
    sys.stdout.write(rendered)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
