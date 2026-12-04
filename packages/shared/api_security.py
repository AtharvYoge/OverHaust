"""Local API authentication, bind policy, and project-root checks.

The HTTP API is a local developer service. A credential proves the caller is
this installation. Binding beyond loopback also requires an explicit opt-in.
CORS is not authentication.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from pathlib import Path


class RootReplacementError(Exception):
    """An existing project root cannot be swapped for another directory."""


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_TOKEN_ENV = "OVERHAUST_API_TOKEN"
_TOKEN_PATH_ENV = "OVERHAUST_API_TOKEN_PATH"


def listen_host_is_loopback(host: str | None = None) -> bool:
    from packages.shared.config import get_api_host

    value = (host if host is not None else get_api_host()).strip().lower()
    return value in _LOOPBACK_HOSTS


def token_path() -> Path:
    raw = os.getenv(_TOKEN_PATH_ENV, "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".overhaust" / "api_token"


def api_token_from_env() -> str:
    return os.getenv(_TOKEN_ENV, "").strip()


class TokenFileError(Exception):
    """The token file cannot be used. The message does not include the secret."""


def _read_private_token(path: Path) -> str:
    if path.is_symlink():
        raise TokenFileError("API token path must be a regular file, not a symlink")
    mode = path.stat().st_mode & 0o777
    if mode != 0o600:
        raise TokenFileError("API token file permissions must be 0600")
    return path.read_text(encoding="utf-8").strip()


def load_api_token(*, create: bool = True) -> str:
    """Return the installation token.

    ``OVERHAUST_API_TOKEN`` wins and is never written to disk. Otherwise the
    token file is read, or created with mode 0600 from the first byte.
    """
    env_token = api_token_from_env()
    if env_token:
        return env_token
    path = token_path()
    if path.exists() or path.is_symlink():
        return _read_private_token(path)
    if not create:
        return ""
    token = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(str(path), flags, 0o600)
    except FileExistsError:
        return _read_private_token(path)
    try:
        os.write(descriptor, (token + "\n").encode("utf-8"))
    finally:
        os.close(descriptor)
    if path.stat().st_mode & 0o777 != 0o600 or path.is_symlink():
        path.unlink(missing_ok=True)
        raise TokenFileError("API token file was not created with mode 0600")
    return token


def token_matches(presented: str, expected: str) -> bool:
    """Compare credentials without raising on length and without logging them."""
    if not presented or not expected:
        return False
    actual = hashlib.sha256(presented.encode("utf-8")).digest()
    wanted = hashlib.sha256(expected.encode("utf-8")).digest()
    return secrets.compare_digest(actual, wanted)


def authorization_matches(header_value: str) -> bool:
    """True when ``header_value`` is ``Bearer`` plus the installation token."""
    expected = load_api_token(create=False)
    if not expected:
        return False
    scheme, _, presented = (header_value or "").partition(" ")
    if scheme.lower() != "bearer":
        return False
    return token_matches(presented.strip(), expected)


def ensure_listen_is_allowed(host: str | None = None) -> None:
    """Refuse every non-loopback bind.

    A bearer token on plain HTTP is not a secure remote deployment. TLS is
    not implemented, so the process will not listen beyond loopback.
    """
    from packages.shared.config import get_api_host

    chosen = (host if host is not None else get_api_host()).strip()
    if listen_host_is_loopback(chosen):
        return
    raise RuntimeError(
        "Refusing to bind the API beyond loopback. Remote HTTP is not supported. "
        "Use 127.0.0.1 until TLS is available."
    )


def allowed_host_names() -> set[str]:
    """Host header names this process will accept."""
    names = set(_LOOPBACK_HOSTS)
    if os.getenv("PYTEST_CURRENT_TEST"):
        names.add("testserver")
    return names


def host_header_allowed(host_header: str) -> bool:
    hostname = (host_header or "").strip().lower()
    if hostname.startswith("["):
        hostname = hostname.split("]", 1)[0].strip("[]")
    else:
        hostname = hostname.split(":", 1)[0]
    return hostname in allowed_host_names()


def resolve_requested_root(existing: str, requested: str) -> str:
    """Return the authorized root, or reject a silent replacement.

    An empty request keeps the stored root. The first non-empty root is
    stored in resolved form. A later request must resolve to that same path.
    """
    requested_text = (requested or "").strip()
    existing_text = (existing or "").strip()
    if not requested_text:
        return existing_text
    requested_path = Path(requested_text).expanduser().resolve()
    if not existing_text:
        return str(requested_path)
    existing_path = Path(existing_text).expanduser().resolve()
    if requested_path != existing_path:
        raise RootReplacementError("Project root cannot be replaced")
    return str(existing_path)
