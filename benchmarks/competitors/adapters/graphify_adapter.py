"""Ask a local Graphify graph one frozen benchmark question.

The interface is the open-source Graphify CLI (PyPI package ``graphifyy``,
command ``graphify``). Code questions use ``graphify query``, which reads
``graphify-out/graph.json`` and does not call an LLM. If that graph is
missing, the adapter runs ``graphify extract <repo> --code-only`` once.
``GRAPHIFY_BIN`` overrides the executable. ``GRAPHIFY_QUERY_BUDGET`` overrides
the token cap (default 800). No API key is required for this path.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

_SRC = re.compile(r"\[src=([^\s\]]+)")
_TOKEN_BUDGET = re.compile(r"~(\d+)-token budget")
_BARE_PATH = re.compile(r"^\s+([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)\s*$")


def answer(question: Dict[str, Any], repo_path: str) -> Dict[str, Any]:
    """Return the normalized competitor result. Errors abstain instead of raising."""
    try:
        return _answer(question, repo_path)
    except Exception as exc:
        return _abstain(f"{type(exc).__name__}: {exc}", {})


def _answer(question: Dict[str, Any], repo_path: str) -> Dict[str, Any]:
    checkout = Path(repo_path).expanduser()
    if not repo_path or not checkout.is_dir():
        return _abstain(f"Local checkout is not a directory: {repo_path}", {})

    query = str(question.get("question") or "").strip()
    if not query:
        return _abstain("Question text is empty.", {})

    binary = os.environ.get("GRAPHIFY_BIN", "graphify").strip() or "graphify"
    if shutil.which(binary) is None and not Path(binary).is_file():
        return _abstain(f"Graphify CLI is not installed ({binary}).", {})

    graph = checkout / "graphify-out" / "graph.json"
    built: Dict[str, Any] = {}
    if not graph.is_file():
        built = _run(binary, ["extract", str(checkout), "--code-only"], checkout, timeout=600)
        if built["returncode"] != 0 or not graph.is_file():
            detail = (built.get("stderr") or built.get("stdout") or "graphify extract failed").strip()
            return _abstain(detail.splitlines()[-1][:500], {"extract": built})

    budget = _budget()
    queried = _run(
        binary,
        ["query", query, "--budget", str(budget), "--graph", str(graph)],
        checkout,
        timeout=90,
    )
    files = _files_from_output(queried.get("stdout") or "")
    tokens = _tokens(queried.get("stdout") or "")
    raw = {"query": queried, "extract": built}
    if queried["returncode"] == 4 or not files:
        message = "Graphify found no matching node." if queried["returncode"] == 4 else (
            (queried.get("stderr") or "Graphify query returned no files.").strip().splitlines()[-1][:500]
        )
        result = _abstain(message, raw)
        result["context_tokens"] = tokens
        return result
    return {
        "files": files,
        "score": None,
        "scores": [None] * len(files),
        "confidence": None,
        "abstained": False,
        "context_tokens": tokens,
        "raw": raw,
    }


def _abstain(message: str, raw: Dict[str, Any]) -> Dict[str, Any]:
    payload = dict(raw)
    payload.setdefault("error", message)
    return {
        "files": [],
        "score": None,
        "scores": [],
        "confidence": None,
        "abstained": True,
        "context_tokens": None,
        "error": message,
        "raw": payload,
    }


def _budget() -> int:
    raw = os.environ.get("GRAPHIFY_QUERY_BUDGET", "800")
    try:
        value = int(raw)
    except ValueError:
        return 800
    return max(1, value)


def _run(binary: str, args: List[str], cwd: Path, timeout: int) -> Dict[str, Any]:
    try:
        completed = subprocess.run(
            [binary, *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "returncode": None,
            "stdout": exc.stdout or "",
            "stderr": f"Timed out after {timeout}s",
        }
    except OSError as exc:
        return {"returncode": None, "stdout": "", "stderr": str(exc)}
    return {
        "returncode": completed.returncode,
        "stdout": completed.stdout or "",
        "stderr": completed.stderr or "",
    }


def _files_from_output(stdout: str) -> List[str]:
    files: List[str] = []
    seen = set()
    for line in stdout.splitlines():
        match = _SRC.search(line)
        candidate = match.group(1) if match else None
        if candidate is None:
            bare = _BARE_PATH.match(line)
            candidate = bare.group(1) if bare else None
        if not candidate:
            continue
        path = candidate.replace("\\", "/").lstrip("./")
        if path in seen or ".." in Path(path).parts:
            continue
        seen.add(path)
        files.append(path)
    return files


def _tokens(stdout: str) -> Optional[int]:
    match = _TOKEN_BUDGET.search(stdout)
    if not match:
        return None
    return int(match.group(1))
