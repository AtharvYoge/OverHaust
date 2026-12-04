#!/usr/bin/env python3
"""
OverHaust unified CLI.

  overhaust doctor        host integration diagnostics (composed via the manager)
  overhaust status        core health + license + connected hosts
  overhaust activate      store a local Pro expiry (no payment details)
  overhaust projects      list known projects and their license state
  overhaust meter         print the session savings meter (--watch serves it)
  overhaust integrations  list adapters and their lifecycle state
  overhaust connect       install OverHaust into detected hosts (adapter.install)
  overhaust disconnect    remove OverHaust-owned host config (adapter.uninstall)

The CLI never touches host configuration itself; every host-specific
action is delegated to the adapter registry via IntegrationManager.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packages.shared.version import distribution_version
from packages.integrations.doctor import format_doctor_report, run_doctor  # noqa: E402
from packages.integrations.host import IntegrationState  # noqa: E402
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
    report = run_doctor(args.adapters, manager=mgr)
    _emit(report.to_dict(), args.json, format_doctor_report(report))
    return 1 if report.result in {"ACTION_REQUIRED", "UNSUPPORTED"} else 0


def _license_view(cwd: Optional[str] = None):
    from packages.licensing.entitlements import license_status
    return license_status(cwd or os.getcwd())


def cmd_status(args, mgr: IntegrationManager) -> int:
    report = mgr.status(args.adapters)
    license_info = _license_view()
    if args.json:
        body = report.to_dict()
        body["license"] = license_info
        print(json.dumps(body, indent=2))
        return 0
    from packages.licensing.entitlements import format_license
    print(format_status(report), end="")
    print(format_license(license_info), end="")
    return 0


def _parse_expiry(value: str) -> datetime:
    text = (value or "").strip()
    if text.lower().startswith("pro:"):
        text = text.split(":", 1)[1].strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def cmd_activate(args, mgr: IntegrationManager) -> int:
    """Write pro_until. The token itself is not stored."""
    from packages.licensing.entitlements import activate_pro

    raw = args.until or args.token or ""
    if not raw:
        if not sys.stdin.isatty():
            print("Pass --until or --token. No payment data is stored.", file=sys.stderr)
            return 2
        raw = input("License token or Pro expiry (ISO8601): ").strip()
    if not raw:
        print("No expiry provided.", file=sys.stderr)
        return 2
    try:
        until = _parse_expiry(raw)
    except ValueError:
        print("Could not read an expiry. Use --until with an ISO8601 time.", file=sys.stderr)
        return 2
    activate_pro(until)
    print(f"Pro active until {until.astimezone(timezone.utc).replace(microsecond=0).isoformat()}")
    return 0


def cmd_meter(args, _mgr: Optional[IntegrationManager]) -> int:
    from packages.meter.savings import meter_state, serve_meter

    if args.watch or args.open:
        try:
            serve_meter(open_page=args.open)
        except OSError as exc:
            print(f"meter: {exc}", file=sys.stderr)
            return 1
        return 0
    state = meter_state()
    if args.json:
        print(json.dumps(state))
        return 0
    coverage = state["gold_coverage"]
    if coverage is True:
        shown = "true"
    elif coverage is False:
        shown = "false"
    else:
        shown = "null"
    print(f"{state['tokens_saved']} est. tokens saved")
    print(f"gold_coverage: {shown}")
    print(f"session {state['session_id']}")
    return 0


def cmd_projects(args, mgr: IntegrationManager) -> int:
    from packages.licensing.entitlements import format_projects, load

    data = load()
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(format_projects(data), end="")
    return 0


def cmd_integrations(args, mgr: IntegrationManager) -> int:
    records = mgr.discover(args.adapters)
    _emit([r.to_dict() for r in records], args.json, format_integrations(records, verbose=args.verbose))
    return 0


def cmd_connect(args, mgr: IntegrationManager) -> int:
    records = mgr.discover()
    if not args.json:
        print(format_integrations(records), end="")

    if args.adapters:
        targets: Optional[List[str]] = list(args.adapters)
    else:
        detected = [r.adapter_id for r in records if r.detected]
        if not detected:
            if not args.json:
                print("\nNo AI environments detected. Nothing to connect.")
                print("Use --host <adapter-id> to force a specific host.")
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
        python=args.python,
        dry_run=args.dry_run,
        only_detected=False,
    )
    _emit([o.to_dict() for o in outcomes], args.json, format_connect(outcomes))
    bad = any(o.error for o in outcomes)
    return 1 if bad else 0


def cmd_disconnect(args, mgr: IntegrationManager) -> int:
    targets: Optional[Sequence[str]] = args.adapters or None
    if targets is None and not args.json and not _confirm(
        "Remove OverHaust configuration from all hosts?", assume_yes=args.yes
    ):
        print("Aborted.")
        return 2
    outcomes = mgr.disconnect(targets, dry_run=args.dry_run)
    _emit([o.to_dict() for o in outcomes], args.json, format_disconnect(outcomes))
    return 1 if any(o.error for o in outcomes) else 0


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--host", action="append", dest="adapters", metavar="ADAPTER_ID",
        help="limit to adapter id (repeatable), e.g. cursor, codex, claude, continue, cline",
    )
    parser.add_argument("--probe-emission", action="store_true",
                        help="run local hook emission probes (does not prove model consumption)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="overhaust", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version="%(prog)s " + distribution_version())
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_: str, fn):
        p = sub.add_parser(name, help=help_)
        _common(p)
        p.set_defaults(fn=fn)
        return p

    add("doctor", "integration diagnostics", cmd_doctor)
    add("status", "core + license + hosts", cmd_status)

    p_act = add("activate", "store a local Pro expiry", cmd_activate)
    p_act.add_argument("--until", help="Pro expiry as ISO8601")
    p_act.add_argument("--token", help="License token containing an expiry. The token is not stored.")

    add("projects", "list known projects and license state", cmd_projects)

    p_meter = add("meter", "print or serve the session savings meter", cmd_meter)
    p_meter.add_argument("--watch", action="store_true", help="serve the local meter page")
    p_meter.add_argument("--open", action="store_true", help="open the meter page in a browser")

    p_int = add("integrations", "list adapters and state", cmd_integrations)
    p_int.add_argument("-v", "--verbose", action="store_true")

    p_con = add("connect", "connect detected hosts", cmd_connect)
    p_con.add_argument("-y", "--yes", action="store_true", help="do not prompt")
    p_con.add_argument("--dry-run", action="store_true")
    p_con.add_argument("--python", default=sys.executable, help="Python interpreter used by the host integration")

    p_dis = add("disconnect", "remove OverHaust-owned host config", cmd_disconnect)
    p_dis.add_argument("-y", "--yes", action="store_true", help="do not prompt")
    p_dis.add_argument("--dry-run", action="store_true")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in {"activate", "projects", "meter"}:
        return args.fn(args, None)
    mgr = IntegrationManager(probe_emission=args.probe_emission)
    return args.fn(args, mgr)


if __name__ == "__main__":
    raise SystemExit(main())
