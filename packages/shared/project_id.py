"""Stable local project identity. No network calls."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit, urlunsplit


def get_project_id(path: str) -> str:
    """Return a deterministic id for a workspace.

    A git checkout with an origin remote uses ``git:`` plus the normalized
    origin URL. Anything else uses ``path:`` plus the absolute path.
    """
    resolved = Path(path).expanduser().resolve()
    repo = _repo_dir(resolved)
    remote = _origin_url(repo) if repo else None
    if remote:
        return "git:" + _normalize_remote(remote)
    return "path:" + str(resolved)


def _git_env() -> dict:
    import os

    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _repo_dir(path: Path) -> Optional[Path]:
    """Local git root for a file or directory. None outside a checkout."""
    current = path if path.is_dir() else path.parent
    try:
        completed = subprocess.run(
            ["git", "-C", str(current), "rev-parse", "--show-toplevel"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
            env=_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    root = (completed.stdout or "").strip()
    return Path(root) if root else None


def _origin_url(path: Path) -> Optional[str]:
    """Read origin from local git config. Returns None when it is absent."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(path), "remote", "get-url", "origin"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
            env=_git_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    url = (completed.stdout or "").strip()
    return url or None


_SCP_REMOTE = re.compile(r"^(?:ssh://)?git@(?P<host>[^:/]+)[:/](?P<path>.+)$", re.IGNORECASE)


def _normalize_remote(url: str) -> str:
    """Drop credentials and a trailing .git. Map scp-style SSH URLs to https."""
    text = (url or "").strip().rstrip("/")
    scp = _SCP_REMOTE.match(text)
    if scp:
        text = f"https://{scp.group('host')}/{scp.group('path')}"
    parts = urlsplit(text)
    if parts.scheme and parts.netloc:
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        text = urlunsplit((parts.scheme.lower(), host.lower(), parts.path, "", ""))
    if text.endswith(".git"):
        text = text[:-4]
    return text.rstrip("/")
