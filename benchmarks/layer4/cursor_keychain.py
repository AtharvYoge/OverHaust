"""
macOS login-keychain metadata guard for Cursor isolation.

`cursor-agent` writes the per-user login keychain (account `cursor-user`,
services `cursor-access-token`, `cursor-refresh-token`, `cursor-api-key`).
That keychain does not follow HOME. With `CURSOR_API_KEY` set, a probe can
block in `/usr/bin/security add-generic-password` and change those items.

This module reads presence and creation/modification dates only. It never
passes `-w` or `-g`, and it never stores the command output.
"""

from __future__ import annotations

import re
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence

from benchmarks.layer4.runner import ProcessResult


KEYCHAIN_ACCOUNT = "cursor-user"
KEYCHAIN_SERVICES = (
    "cursor-access-token",
    "cursor-refresh-token",
    "cursor-api-key",
)
SECRET_FLAGS = frozenset({"-w", "-g", "--password"})
ISOLATED_HOME_PROBE_TIMEOUT_S = 120

_DATE = re.compile(r'"(cdat|mdat)"<timedate>=\S+\s+"([^"]*)"')
_NOT_FOUND = "could not be found"


def keychain_argv(service: str) -> List[str]:
    """Metadata-only `security` argv. No password flags."""
    argv = [
        "security",
        "find-generic-password",
        "-a",
        KEYCHAIN_ACCOUNT,
        "-s",
        service,
    ]
    reject_secret_flags(argv)
    return argv


def reject_secret_flags(argv: Sequence[str]) -> None:
    if any(flag in SECRET_FLAGS for flag in argv):
        raise ValueError(
            "Refusing to read a keychain secret. "
            "find-generic-password must not be passed -w or -g."
        )


def _clean_date(value: str) -> str:
    text = value.replace("\\000", "").replace("\x00", "").strip()
    return text


def _parse_item(result: ProcessResult) -> Dict[str, Any]:
    """Presence and dates only. stdout is not retained."""
    if result.timed_out:
        return {"present": None, "created": None, "modified": None, "read_error": True}
    text = f"{result.stdout or ''}\n{result.stderr or ''}"
    if result.returncode not in (0,):
        if result.returncode == 44 or _NOT_FOUND in text.lower():
            return {"present": False, "created": None, "modified": None, "read_error": False}
        return {"present": None, "created": None, "modified": None, "read_error": True}
    created = None
    modified = None
    for kind, raw in _DATE.findall(result.stdout or ""):
        cleaned = _clean_date(raw)
        if kind == "cdat":
            created = cleaned
        elif kind == "mdat":
            modified = cleaned
    if created is None or modified is None:
        return {"present": True, "created": created, "modified": modified, "read_error": True}
    return {"present": True, "created": created, "modified": modified, "read_error": False}


def _unavailable(detail: str) -> Dict[str, Any]:
    return {
        "kind": "unavailable",
        "checked": False,
        "unchanged": None,
        "secret_read": False,
        "account": KEYCHAIN_ACCOUNT,
        "services": list(KEYCHAIN_SERVICES),
        "items": None,
        "changed_items": None,
        "detail": detail,
    }


def read_keychain_items(
    runner: Callable[[Sequence[str]], ProcessResult],
    *,
    platform: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Read metadata for the Cursor keychain items.

    On non-macOS the result is UNAVAILABLE. It is not a pass.
    """
    plat = sys.platform if platform is None else platform
    if plat != "darwin":
        return _unavailable(
            "macOS login keychain check is unavailable on this platform. "
            "It is not recorded as passed."
        )
    items: Dict[str, Any] = {}
    for service in KEYCHAIN_SERVICES:
        argv = keychain_argv(service)
        try:
            result = runner(argv)
        except ValueError:
            raise
        except Exception:
            items[service] = {
                "present": None,
                "created": None,
                "modified": None,
                "read_error": True,
            }
            continue
        items[service] = _parse_item(result)
    return {
        "kind": "exact",
        "checked": True,
        "secret_read": False,
        "account": KEYCHAIN_ACCOUNT,
        "services": list(KEYCHAIN_SERVICES),
        "items": items,
        "detail": "Read presence, creation date, and modification date only.",
    }


def _view(item: Optional[Dict[str, Any]]) -> tuple:
    item = item or {}
    return (
        item.get("present"),
        item.get("created"),
        item.get("modified"),
        bool(item.get("read_error")),
    )


def compare_keychain(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """Added, removed, or modified metadata is a change. Secrets are not copied."""
    if before.get("kind") != "exact" or after.get("kind") != "exact":
        return _unavailable(
            "macOS login keychain check is unavailable on this platform. "
            "It is not recorded as passed."
        )
    changed: List[str] = []
    items_before = before.get("items") or {}
    items_after = after.get("items") or {}
    for service in KEYCHAIN_SERVICES:
        earlier = items_before.get(service) or {}
        later = items_after.get(service) or {}
        if earlier.get("read_error") or later.get("read_error"):
            changed.append(service)
        elif _view(earlier) != _view(later):
            changed.append(service)
    unchanged = not changed
    if unchanged:
        detail = (
            "cursor-user keychain items were present or absent as before, "
            "and their creation and modification dates were unchanged."
        )
    else:
        detail = (
            "macOS login keychain metadata for cursor-user changed "
            f"({', '.join(changed)}). The login keychain does not follow HOME."
        )
    return {
        "kind": "exact",
        "checked": True,
        "unchanged": unchanged,
        "secret_read": False,
        "account": KEYCHAIN_ACCOUNT,
        "services": list(KEYCHAIN_SERVICES),
        "items_before": {
            service: {
                "present": (items_before.get(service) or {}).get("present"),
                "created": (items_before.get(service) or {}).get("created"),
                "modified": (items_before.get(service) or {}).get("modified"),
            }
            for service in KEYCHAIN_SERVICES
        },
        "items_after": {
            service: {
                "present": (items_after.get(service) or {}).get("present"),
                "created": (items_after.get(service) or {}).get("created"),
                "modified": (items_after.get(service) or {}).get("modified"),
            }
            for service in KEYCHAIN_SERVICES
        },
        "changed_items": changed,
        "detail": detail,
    }


class KeychainGuard:
    """Snapshot keychain metadata before a probe or session and compare after."""

    def __init__(
        self,
        runner: Optional[Callable[[Sequence[str]], ProcessResult]] = None,
        platform: Optional[str] = None,
    ) -> None:
        self.runner = runner or default_security_runner
        self.platform = sys.platform if platform is None else platform
        self.before: Optional[Dict[str, Any]] = None

    def snapshot(self) -> Dict[str, Any]:
        self.before = read_keychain_items(self.runner, platform=self.platform)
        return self.before

    def finish(self) -> Dict[str, Any]:
        after = read_keychain_items(self.runner, platform=self.platform)
        if self.before is None:
            if self.platform != "darwin":
                return _unavailable(
                    "macOS login keychain check is unavailable on this platform. "
                    "It is not recorded as passed."
                )
            return {
                "kind": "exact",
                "checked": True,
                "unchanged": False,
                "secret_read": False,
                "account": KEYCHAIN_ACCOUNT,
                "services": list(KEYCHAIN_SERVICES),
                "changed_items": list(KEYCHAIN_SERVICES),
                "detail": "Keychain metadata was not snapshotted before the command.",
            }
        return compare_keychain(self.before, after)


def default_security_runner(argv: Sequence[str]) -> ProcessResult:
    """Run `security` and return its output to the parser. Do not log it."""
    reject_secret_flags(argv)
    try:
        completed = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ProcessResult(None, "", "security timed out", 30000, True)
    except OSError as exc:
        return ProcessResult(127, "", f"{type(exc).__name__}", 0, False)
    return ProcessResult(
        completed.returncode,
        completed.stdout or "",
        completed.stderr or "",
        0,
        False,
    )
