#!/usr/bin/env python3
"""
afi-v1 baseline sessionStart hook.

Prints the shared answer-format instruction as additional_context and nothing
else. It does not retrieve context and it does not read the task prompt.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmarks.layer4.cursor_afi import (  # noqa: E402
    append_hook_debug,
    baseline_additional_context,
    baseline_debug_record,
    format_additional_context_json,
    write_additional_context_file,
)


def main() -> int:
    try:
        sys.stdin.read()
    except Exception:
        pass
    try:
        text = baseline_additional_context()
        rendered = format_additional_context_json(text) + "\n"
    except Exception as exc:
        sys.stderr.write(f"afi baseline hook failed: {type(exc).__name__}\n")
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return 0
    try:
        write_additional_context_file(text)
        append_hook_debug(baseline_debug_record())
    except Exception as exc:
        sys.stderr.write(f"afi baseline hook record failed: {type(exc).__name__}\n")
    sys.stdout.write(rendered)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
