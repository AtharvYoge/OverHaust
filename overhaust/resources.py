"""Locate templates and hook scripts shipped as package data.

A source checkout keeps the canonical files under ``integrations/templates``
and ``scripts/integrations``. Those paths are preferred by
``packages.integrations.install``. This module is the fallback used once the
project is installed into site-packages and the checkout tree is gone.
"""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Optional


def _as_path(resource) -> Optional[Path]:
    try:
        if not resource.is_file():
            return None
    except (FileNotFoundError, OSError, TypeError, ValueError):
        return None
    try:
        path = Path(str(resource))
    except (TypeError, ValueError):
        return None
    return path if path.is_file() else None


def packaged_template_text(rel_path: str) -> Optional[str]:
    """Return a shipped template, or None when it is not in the package."""
    resource = _template_resource(rel_path)
    if resource is None:
        return None
    try:
        if not resource.is_file():
            return None
        return resource.read_text(encoding="utf-8")
    except (FileNotFoundError, OSError, TypeError, UnicodeError, ValueError):
        return None


def packaged_template_path(rel_path: str) -> Optional[Path]:
    """Filesystem path of a shipped template, when the install is unpacked."""
    resource = _template_resource(rel_path)
    if resource is None:
        return None
    return _as_path(resource)


def _template_resource(rel_path: str):
    parts = Path(rel_path).parts
    try:
        return files("overhaust").joinpath("templates", *parts)
    except (ModuleNotFoundError, TypeError, ValueError):
        return None


def packaged_hook_path(filename: str) -> Optional[Path]:
    """Filesystem path of a hook script shipped under ``overhaust.hooks``."""
    try:
        resource = files("overhaust.hooks").joinpath(filename)
    except (ModuleNotFoundError, TypeError, ValueError):
        return None
    return _as_path(resource)
