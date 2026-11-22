"""Repository-relative path identity.

Safe normalization strips surrounding whitespace, turns backslashes into
slashes, and drops leading ``./`` components. A component that is exactly
``.`` is dropped only at the start, so ``.env`` and ``.github`` stay.
A path that is absolute, empty, or contains a ``..`` component normalizes
to nothing and matches no repository-relative path.

``exact-v2`` is file identity and the default for new scoring.
``suffix-v1`` is the historical directory-suffix rule on those safe paths.
``suffix-v1-legacy`` reproduces the earlier ``str.lstrip("./")`` scorer,
which could turn ``../src/app.py`` into ``src/app.py``. Use it only to
reproduce that old behavior. It is not a file-identity check.
"""

from __future__ import annotations

MATCH_EXACT_V2 = "exact-v2"
MATCH_SUFFIX_V1 = "suffix-v1"
MATCH_SUFFIX_V1_LEGACY = "suffix-v1-legacy"
MATCH_METHODS = (MATCH_EXACT_V2, MATCH_SUFFIX_V1, MATCH_SUFFIX_V1_LEGACY)


def _is_absolute(path: str) -> bool:
    if path.startswith("/"):
        return True
    return len(path) >= 2 and path[0].isalpha() and path[1] == ":"


def normalize_repo_path(path: str) -> str:
    """Return a repository-relative path, or ``""`` when the path is unsafe."""
    text = (path or "").strip().replace("\\", "/")
    if not text or _is_absolute(text):
        return ""
    parts = text.split("/")
    while parts and parts[0] == ".":
        parts.pop(0)
    if not parts or any(part in {"", ".."} for part in parts):
        return ""
    return "/".join(parts)


def _legacy_lstrip(path: str) -> str:
    """Earlier scorer normalizer. Identifiable only as ``suffix-v1-legacy``."""
    return (path or "").replace("\\", "/").lstrip("./").strip()


def same_repo_path(left: str, right: str) -> bool:
    """True when both strings are the same repository-relative path."""
    a = normalize_repo_path(left)
    b = normalize_repo_path(right)
    return bool(a) and a == b


def suffix_repo_path(left: str, right: str) -> bool:
    """Historical suffix rule after safe normalization."""
    a = normalize_repo_path(left)
    b = normalize_repo_path(right)
    if not a or not b:
        return False
    return a == b or b.endswith("/" + a) or a.endswith("/" + b)


def legacy_suffix_repo_path(left: str, right: str) -> bool:
    """Pre-safety suffix rule. Can equate a parent traversal with a real path."""
    a = _legacy_lstrip(left)
    b = _legacy_lstrip(right)
    if not a or not b:
        return False
    return a == b or b.endswith("/" + a) or a.endswith("/" + b)


def paths_match(left: str, right: str, method: str = MATCH_EXACT_V2) -> bool:
    if method == MATCH_EXACT_V2:
        return same_repo_path(left, right)
    if method == MATCH_SUFFIX_V1:
        return suffix_repo_path(left, right)
    if method == MATCH_SUFFIX_V1_LEGACY:
        return legacy_suffix_repo_path(left, right)
    raise ValueError(f"Unknown path match method: {method}")
