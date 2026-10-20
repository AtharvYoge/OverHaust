#!/usr/bin/env python3
"""
OverHaust unified CLI.

  overhaust init          register the current repository and index it
  overhaust index         re-index the current repository
  overhaust doctor        host integration diagnostics (composed via the manager)
  overhaust status        core health + projects + connected hosts
  overhaust integrations  list adapters and their lifecycle state
  overhaust connect       install OverHaust into a host (overhaust connect cursor)
  overhaust disconnect    remove OverHaust-owned host config (adapter.uninstall)

The CLI never touches host configuration itself; every host-specific
action is delegated to the adapter registry via IntegrationManager.
``init`` and ``index`` delegate indexing to project_lifecycle and do not
reimplement it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

# Checkout: this file lives at <repo>/overhaust/cli.py, so parents[1] is the
# repo root (same directory the old scripts/overhaust_cli.py used).
# Wheel: parents[1] is site-packages. Connect uses this directory as the
# package root (templates, hook scripts, PYTHONPATH). Cursor project files
# are written to the user's project (--project, or the git root / cwd).
# That resolution happens only for Cursor, so another host is not blocked
# when the working directory or --project cannot be a Cursor project.
# The SQLite database is resolved separately by packages.shared.config.get_db_path.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.integrations.doctor import format_doctor_report, run_doctor  # noqa: E402
from packages.integrations.install import resolve_python  # noqa: E402
from packages.integrations.manager import (  # noqa: E402
    IntegrationManager,
    format_connect,
    format_disconnect,
    format_integrations,
    format_status,
)


def _emit(obj, as_json: bool, text: str) -> None:
    if as_json:
        print(json.dumps(obj, indent=2))
    else:
        print(text, end="")


def _confirm(question: str, *, assume_yes: bool, stdin=None) -> bool:
    if assume_yes:
        return True
    stream = stdin or sys.stdin
    if not stream.isatty():
        return False
    answer = input(f"{question} [Y/n] ").strip().lower()
    return answer in {"", "y", "yes"}


def cmd_doctor(args, mgr: IntegrationManager) -> int:
    report = run_doctor(args.adapters, manager=mgr, project=args.project_path)
    _emit(report.to_dict(), args.json, format_doctor_report(report))
    return 1 if report.result in {"ACTION_REQUIRED", "UNSUPPORTED"} else 0


def cmd_status(args, mgr: IntegrationManager) -> int:
    report = mgr.status(args.adapters, project=args.project_path)
    _emit(report.to_dict(), args.json, format_status(report))
    return 0


def cmd_integrations(args, mgr: IntegrationManager) -> int:
    records = mgr.discover(args.adapters, project=args.project_path)
    _emit([r.to_dict() for r in records], args.json, format_integrations(records, verbose=args.verbose))
    return 0


def _cursor_project_argument(args) -> Optional[str]:
    """Raw ``--project`` string, and only when Cursor is in scope.

    Non-Cursor commands do not resolve a project, so a missing path or the
    home directory does not stop ``overhaust connect codex``.
    """
    selected = _selected_hosts(args)
    if selected is not None and "cursor" not in selected:
        return None
    raw = getattr(args, "project", None)
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


def _selected_hosts(args) -> Optional[List[str]]:
    """Merge repeatable ``--host`` with positional host names.

    ``overhaust connect cursor`` and ``overhaust connect --host cursor``
    select the same adapter. Both may be combined.
    """
    selected: List[str] = []
    for host in list(getattr(args, "adapters", None) or []):
        if host not in selected:
            selected.append(host)
    for host in list(getattr(args, "hosts", None) or []):
        if host not in selected:
            selected.append(host)
    return selected or None


def cmd_connect(args, mgr: IntegrationManager) -> int:
    records = mgr.discover(project=args.project_path)
    if not args.json:
        print(format_integrations(records), end="")

    targets = _selected_hosts(args)
    if targets is None:
        detected = [r.adapter_id for r in records if r.detected]
        if not detected:
            if not args.json:
                print("\nNo AI environments detected. Nothing to connect.")
                print("Pass a host, for example: overhaust connect cursor")
            else:
                print(json.dumps({"connected": [], "reason": "no hosts detected"}))
            return 0
        if not args.json and not _confirm("\nConnect all detected environments?", assume_yes=args.yes):
            print("Aborted.")
            return 2
        targets = detected

    outcomes = mgr.connect(
        targets,
        root=ROOT,
        python=resolve_python(args.python),
        dry_run=args.dry_run,
        only_detected=False,
        project=args.project_path,
    )
    _emit(
        [o.to_dict() for o in outcomes],
        args.json,
        format_connect(outcomes, dry_run=args.dry_run),
    )
    bad = any(o.error for o in outcomes)
    return 1 if bad else 0


def cmd_disconnect(args, mgr: IntegrationManager) -> int:
    targets: Optional[Sequence[str]] = _selected_hosts(args)
    if targets is None and not args.json and not _confirm(
        "Remove OverHaust configuration from all hosts?", assume_yes=args.yes
    ):
        print("Aborted.")
        return 2
    outcomes = mgr.disconnect(targets, dry_run=args.dry_run, project=args.project_path)
    _emit(
        [o.to_dict() for o in outcomes],
        args.json,
        format_disconnect(outcomes, dry_run=args.dry_run),
    )
    return 1 if any(o.error for o in outcomes) else 0


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--host", action="append", dest="adapters", metavar="ADAPTER_ID",
        help="limit to adapter id (repeatable), e.g. cursor, codex, claude, continue, cline",
    )
    parser.add_argument("--probe-emission", action="store_true",
                        help="run local hook emission probes (does not prove model consumption)")
    parser.add_argument(
        "--project",
        default=None,
        help=(
            "Cursor project root for rules and hooks "
            "(default: git root from the working directory, else the working directory). "
            "Ignored for other hosts. Refuses the home directory and paths inside ~/.cursor."
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="overhaust", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_: str, fn):
        p = sub.add_parser(name, help=help_)
        _common(p)
        p.set_defaults(fn=fn)
        return p

    add("doctor", "integration diagnostics", cmd_doctor)
    add("status", "core + projects + hosts", cmd_status)

    p_int = add("integrations", "list adapters and state", cmd_integrations)
    p_int.add_argument("-v", "--verbose", action="store_true")

    p_con = add("connect", "connect a host (overhaust connect cursor)", cmd_connect)
    p_con.add_argument(
        "hosts",
        nargs="*",
        metavar="HOST",
        help="host to connect (e.g. cursor, codex); same as --host",
    )
    p_con.add_argument("-y", "--yes", action="store_true", help="do not prompt")
    p_con.add_argument("--dry-run", action="store_true", help="print paths only; do not write")
    p_con.add_argument(
        "--python",
        default=None,
        help="interpreter written into host config (default: this Python)",
    )

    p_dis = add("disconnect", "remove OverHaust-owned host config", cmd_disconnect)
    p_dis.add_argument(
        "hosts",
        nargs="*",
        metavar="HOST",
        help="host to disconnect (e.g. cursor, codex); same as --host",
    )
    p_dis.add_argument("-y", "--yes", action="store_true", help="do not prompt")
    p_dis.add_argument("--dry-run", action="store_true", help="print paths only; do not write")

    _add_project_command(
        sub,
        "init",
        help_="register this repository and index it",
        description=(
            "Detect the git repository root (or use the working directory), "
            "register it, and index it. Re-running refreshes the index."
        ),
        fn=cmd_init,
    )
    _add_project_command(
        sub,
        "index",
        help_="re-index the current repository",
        description=(
            "Re-index the project for the working directory, or for "
            "--root / --project-id. Uses the same indexing path as init."
        ),
        fn=cmd_index,
    )

    return parser


def _add_project_command(sub, name: str, *, help_: str, description: str, fn) -> None:
    parser = sub.add_parser(name, help=help_, description=description)
    parser.add_argument(
        "--project-id",
        default=None,
        help="stable project id (default: folder name, or the id already registered at this root)",
    )
    parser.add_argument(
        "--root",
        default=None,
        help="project root (default: walk up from the working directory for .git, else cwd)",
    )
    parser.add_argument("--name", default="", help="human-readable project name")
    parser.add_argument("--description", default="", help="optional description")
    parser.add_argument(
        "--force-full",
        action="store_true",
        help="force a full reindex instead of an incremental sync",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.set_defaults(fn=fn, needs_manager=False)


def cmd_init(args) -> int:
    from overhaust.project_commands import execute

    return execute(args, kind="init")


def cmd_index(args) -> int:
    from overhaust.project_commands import execute

    return execute(args, kind="index")


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if not getattr(args, "needs_manager", True):
        return args.fn(args)
    # Cursor resolves this itself. Other hosts never see it.
    args.project_path = _cursor_project_argument(args)
    mgr = IntegrationManager(probe_emission=args.probe_emission)
    return args.fn(args, mgr)


if __name__ == "__main__":
    raise SystemExit(main())
