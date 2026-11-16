#!/usr/bin/env python3
"""Run frozen open-benchmark questions through a local competitor adapter.

This file loads questions and writes JSON. It does not ship an API key,
and it does not call the network. A competitor adapter, supplied with
--adapter, performs whatever call that product needs.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List


ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = ROOT / "benchmarks" / "open" / "questions.json"
RESULTS = Path(__file__).resolve().parent / "results"

RESULT_KEYS = ("files", "scores", "confidence", "abstained", "context_tokens")


def load_questions(path: Path) -> List[Dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise SystemExit(f"Expected a list of questions in {path}")
    questions = [item for item in payload if isinstance(item, dict) and item.get("id")]
    if len(questions) != len(payload):
        raise SystemExit(f"Every question in {path} needs an id")
    return questions


def resolve_adapter(value: str) -> Path:
    """Load ``supermemory`` from adapters/supermemory_adapter.py, or a .py path."""
    path = Path(value).expanduser()
    if path.suffix == ".py" or path.is_file():
        return path
    name = value[:-3] if value.endswith(".py") else value
    if name.endswith("_adapter"):
        name = name[: -len("_adapter")]
    return Path(__file__).resolve().parent / "adapters" / f"{name}_adapter.py"


def load_adapter(path: Path) -> Callable[[Dict[str, Any], str], Dict[str, Any]]:
    spec = importlib.util.spec_from_file_location("competitor_adapter", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"Cannot load adapter: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    answer = getattr(module, "answer", None)
    if not callable(answer):
        raise SystemExit(f"{path} must define answer(question, repo_path)")
    return answer


def checkout_for(repo: str, roots: Dict[str, str], repos_root: Path | None) -> str:
    """Prefer an explicit --root, then a directory under --repos-root."""
    if repo in roots:
        return roots[repo]
    if repos_root is None:
        return ""
    short = repo.split("/")[-1]
    candidates = [
        repos_root / repo,
        repos_root / short,
        repos_root / repo.replace("/", "__"),
        repos_root / repo.replace("/", "-"),
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return str(candidate)
    return ""


def parse_roots(pairs: List[str]) -> Dict[str, str]:
    roots: Dict[str, str] = {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"Use --root name=/absolute/path, not {pair!r}")
        name, raw = pair.split("=", 1)
        name = name.strip()
        path = Path(raw).expanduser()
        if not name:
            raise SystemExit(f"Missing repository name in {pair!r}")
        roots[name] = str(path)
    return roots


def normalize(question: Dict[str, Any], raw: Dict[str, Any]) -> Dict[str, Any]:
    files = raw.get("files") or []
    if not isinstance(files, list):
        files = []
    scores = raw.get("scores")
    if not isinstance(scores, list):
        scores = []
    confidence = raw.get("confidence")
    score = raw.get("score")
    if confidence is None and isinstance(score, (int, float)) and not isinstance(score, bool):
        confidence = score
    if not scores and confidence is not None and files:
        scores = [confidence]
    record = {
        "id": question["id"],
        "repo": question.get("repo"),
        "question": question.get("question"),
        "files": [str(item) for item in files],
        "scores": list(scores),
        "confidence": confidence,
        "abstained": bool(raw.get("abstained")),
        "context_tokens": raw.get("context_tokens"),
    }
    for key, value in raw.items():
        if key not in record and key not in RESULT_KEYS:
            record[key] = value
    return record


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run frozen questions through one competitor adapter.")
    parser.add_argument("--competitor", default="", help="Result folder name. Defaults to the adapter name.")
    parser.add_argument("--adapter", required=True, help="Adapter name, such as supermemory, or a Python file.")
    parser.add_argument("--questions", type=Path, default=QUESTIONS, help="Frozen questions.json.")
    parser.add_argument("--repos-root", type=Path, default=None, help="Directory of checkouts named by repo or short name.")
    parser.add_argument("--root", action="append", default=[], help="repo-name=/local/checkout. Repeat for each repo.")
    parser.add_argument("--limit", type=int, default=0, help="Stop after this many questions. 0 means all.")
    args = parser.parse_args(argv)

    adapter_path = resolve_adapter(args.adapter)
    if not adapter_path.is_file():
        print(f"Adapter file not found: {adapter_path}", file=sys.stderr)
        return 2
    competitor = args.competitor or adapter_path.stem.removesuffix("_adapter")
    roots = parse_roots(args.root)
    repos_root = args.repos_root.expanduser() if args.repos_root else None
    questions = load_questions(args.questions)
    if args.limit > 0:
        questions = questions[: args.limit]
    answer = load_adapter(adapter_path)

    out_dir = RESULTS / competitor
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for question in questions:
        repo = str(question.get("repo") or "")
        repo_path = checkout_for(repo, roots, repos_root)
        if not repo_path:
            raw = {
                "files": [],
                "score": None,
                "scores": [],
                "confidence": None,
                "abstained": True,
                "context_tokens": None,
                "error": f"No local checkout given for {repo}. Pass --repos-root or --root {repo}=/path.",
                "raw": {},
            }
        else:
            try:
                raw = answer(question, repo_path)
            except Exception as exc:
                raw = {
                    "files": [],
                    "score": None,
                    "scores": [],
                    "confidence": None,
                    "abstained": True,
                    "context_tokens": None,
                    "error": f"{type(exc).__name__}: {exc}",
                    "raw": {},
                }
            if not isinstance(raw, dict):
                raw = {
                    "files": [],
                    "score": None,
                    "scores": [],
                    "confidence": None,
                    "abstained": True,
                    "context_tokens": None,
                    "error": "Adapter did not return a dict.",
                    "raw": {},
                }
        record = normalize(question, raw)
        target = out_dir / f"{question['id']}.json"
        target.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        written += 1
    print(f"Wrote {written} result file(s) to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
