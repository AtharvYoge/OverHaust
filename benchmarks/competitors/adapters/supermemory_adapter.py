"""Ask supermemory.ai one frozen benchmark question.

The call is the public search API, ``POST /ns/{namespace}/search`` on
``https://api.supermemory.ai``. The API key is read from
``SUPERMEMORY_API_KEY``. ``SUPERMEMORY_NAMESPACE`` overrides the namespace;
otherwise the namespace is the repository name with characters outside the
API's allowed set replaced. ``SUPERMEMORY_BASE_URL`` overrides the host.

Supermemory searches a namespace, not the bytes of the checkout. ``repo_path``
must be the local checkout: the adapter refuses a missing directory, and it
rewrites absolute paths from the response into paths relative to that
checkout. It does not upload the repository.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_PATH_KEYS = ("filepath", "file_path", "filePath", "path", "file", "source", "filename")
_PATH_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")
_NAMESPACE_SAFE = re.compile(r"[^A-Za-z0-9_:-]+")


def answer(question: Dict[str, Any], repo_path: str) -> Dict[str, Any]:
    """Return the normalized competitor result. Errors abstain instead of raising."""
    try:
        return _answer(question, repo_path)
    except Exception as exc:
        return _abstain(f"{type(exc).__name__}: {exc}", {})


def _answer(question: Dict[str, Any], repo_path: str) -> Dict[str, Any]:
    key = os.environ.get("SUPERMEMORY_API_KEY", "").strip()
    if not key:
        return _abstain("SUPERMEMORY_API_KEY is not set.", {})

    checkout = Path(repo_path).expanduser()
    if not repo_path or not checkout.is_dir():
        return _abstain(f"Local checkout is not a directory: {repo_path}", {})

    query = str(question.get("question") or "").strip()
    if not query:
        return _abstain("Question text is empty.", {})

    namespace = _namespace(question)
    payload = {
        "query": query,
        "searchMode": "chunks",
        "limit": _limit(),
        "include": {"documents": True},
    }
    url = f"{_base_url()}/ns/{namespace}/search"
    status, body = _post_json(url, payload, key)
    if status != 200 or not isinstance(body, dict):
        message = _error_message(body) or f"Supermemory search returned HTTP {status}."
        return _abstain(message, body if isinstance(body, dict) else {"body": body, "status": status})

    files, scores, top = _files_from_results(body.get("results") or [], checkout)
    if not body.get("results"):
        return {
            "files": [],
            "score": None,
            "scores": [],
            "confidence": None,
            "abstained": True,
            "context_tokens": None,
            "raw": body,
        }
    return {
        "files": files,
        "score": top,
        "scores": scores,
        "confidence": top,
        "abstained": False,
        "context_tokens": None,
        "raw": body,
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


def _namespace(question: Dict[str, Any]) -> str:
    override = os.environ.get("SUPERMEMORY_NAMESPACE", "").strip()
    source = override or str(question.get("repo") or question.get("id") or "overhaust")
    cleaned = _NAMESPACE_SAFE.sub("_", source).strip("_")
    return (cleaned or "overhaust")[:100]


def _base_url() -> str:
    return os.environ.get("SUPERMEMORY_BASE_URL", "https://api.supermemory.ai").rstrip("/")


def _limit() -> int:
    raw = os.environ.get("SUPERMEMORY_SEARCH_LIMIT", "8")
    try:
        value = int(raw)
    except ValueError:
        return 8
    return min(100, max(1, value))


def _post_json(url: str, payload: Dict[str, Any], key: str) -> Tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read().decode("utf-8")
            return response.status, _loads(text)
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        return exc.code, _loads(text)
    except urllib.error.URLError as exc:
        return 0, {"error": f"Supermemory request failed: {exc.reason}"}


def _loads(text: str) -> Any:
    try:
        return json.loads(text) if text else {}
    except json.JSONDecodeError:
        return {"body": text}


def _error_message(body: Any) -> str:
    if isinstance(body, dict):
        for key in ("error", "message", "detail"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _files_from_results(
    results: Any, checkout: Path
) -> Tuple[List[str], List[Optional[float]], Optional[float]]:
    files: List[str] = []
    scores: List[Optional[float]] = []
    seen = set()
    top: Optional[float] = None
    if not isinstance(results, list):
        return files, scores, top
    for item in results:
        if not isinstance(item, dict):
            continue
        score = _score(item.get("similarity", item.get("score")))
        if top is None and score is not None:
            top = score
        path = _path_from_hit(item, checkout)
        if not path or path in seen:
            continue
        seen.add(path)
        files.append(path)
        scores.append(score)
    return files, scores, top


def _score(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _path_from_hit(item: Dict[str, Any], checkout: Path) -> Optional[str]:
    candidates: List[Any] = [item.get("filepath"), item.get("filePath")]
    candidates.extend(_metadata_paths(item.get("metadata")))
    included = item.get("included") if isinstance(item.get("included"), dict) else {}
    document = included.get("document") if isinstance(included.get("document"), dict) else {}
    candidates.extend(_metadata_paths(document.get("metadata")))
    title = document.get("title")
    if isinstance(title, str):
        candidates.append(title)
    for candidate in candidates:
        relative = _relative_file(candidate, checkout)
        if relative:
            return relative
    return None


def _metadata_paths(metadata: Any) -> List[Any]:
    if not isinstance(metadata, dict):
        return []
    return [metadata.get(key) for key in _PATH_KEYS]


def _relative_file(value: Any, checkout: Path) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip().replace("\\", "/")
    if not text or text.startswith(("http://", "https://")) or not _looks_like_path(text):
        return None
    path = Path(text)
    if path.is_absolute():
        try:
            relative = path.resolve().relative_to(checkout.resolve())
        except ValueError:
            return None
        return relative.as_posix()
    if ".." in path.parts:
        return None
    return text[2:] if text.startswith("./") else text


def _looks_like_path(text: str) -> bool:
    if "/" in text:
        return True
    name = text.rsplit("/", 1)[-1]
    return " " not in name and bool(_PATH_EXT.search(name))
