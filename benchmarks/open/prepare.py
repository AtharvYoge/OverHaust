#!/usr/bin/env python3
"""Prepare a reproducible open-benchmark run. This does not run the 64 questions.

``--prepare`` writes a manifest after checking the frozen dataset, checkout
pins, and an isolated database directory. ``--dry-run`` performs the same
checks and prints the manifest without writing it. Neither command indexes a
repository or calls retrieval.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from packages.shared.project_id import _normalize_remote  # noqa: E402
from packages.shared.repo_paths import MATCH_EXACT_V2, paths_match  # noqa: E402

DATASET_FILES = ("questions.json", "gold.json", "repos.json", "FREEZE_RECORD.md")
MANIFEST_VERSION = 1
MANIFEST_KIND = "overhaust-open-benchmark-manifest"
SCORING_METHOD = "exact-v2"
MEASUREMENT_SCHEMA_VERSION = 1
CODE_FLOW_TIMING_LIMITATION = (
    "trace_code_flow and AgentContextMetrics do not expose code-flow elapsed "
    "time. context_assembly includes that work when tracing runs."
)
TOKEN_ACCOUNTING_METHOD = (
    "packages.meter.savings.estimate_tokens_saved: 0 when the answer abstains "
    "or no file is delivered; otherwise delivered_file_count * 1200 - "
    "max(1, len(context_text) // 4). This is the existing savings-meter "
    "estimate, not a provider bill. naive_tokens and provider_tokens stay null "
    "until a run measures them with an existing estimator."
)
RESULT_FIELDS = (
    "id",
    "repo",
    "question",
    "ranked_files",
    "context_files",
    "gold_coverage",
    "confidence",
    "insufficient_evidence",
    "evidence_note",
    "tokens_saved",
    "token_accounting_method",
    "overhaust_tokens",
    "naive_tokens",
    "provider_tokens",
    "error",
    "latency_ms",
)


class PrepareError(Exception):
    """The dataset or the requested paths cannot be used."""


def dataset_dir() -> Path:
    return Path(__file__).resolve().parent


def production_db_paths() -> List[Path]:
    return [
        (Path.home() / ".overhaust" / "overhaust_memory.db").resolve(),
        (_REPO_ROOT / "data" / "overhaust_memory.db").resolve(),
    ]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_freeze(text: str) -> Dict[str, Any]:
    hashes = {}
    for name in ("questions.json", "gold.json", "repos.json"):
        match = re.search(rf"SHA-256 of `{name}`: `([0-9a-f]{{64}})`", text)
        if not match:
            raise PrepareError(f"FREEZE_RECORD.md has no SHA-256 for {name}")
        hashes[name] = match.group(1)
    commits: Dict[str, str] = {}
    counts: Dict[str, int] = {}
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 2 or "/" not in cells[0]:
            continue
        if re.fullmatch(r"[0-9a-f]{40}", cells[1]):
            commits[cells[0]] = cells[1]
        elif re.fullmatch(r"\d+", cells[1]):
            counts[cells[0]] = int(cells[1])
    total = re.search(r"(\d+) questions", text)
    return {
        "hashes": hashes,
        "commits": commits,
        "counts": counts,
        "question_total": int(total.group(1)) if total else None,
    }


def load_dataset(root: Path) -> Dict[str, Any]:
    missing = [name for name in DATASET_FILES if not (root / name).is_file()]
    if missing:
        raise PrepareError(f"Dataset is missing {', '.join(missing)}")
    freeze = parse_freeze((root / "FREEZE_RECORD.md").read_text(encoding="utf-8"))
    actual = {name: sha256_file(root / name) for name in freeze["hashes"]}
    mismatched = [name for name, digest in actual.items() if digest != freeze["hashes"][name]]
    if mismatched:
        raise PrepareError("Frozen file hash mismatch: " + ", ".join(mismatched))
    questions = json.loads((root / "questions.json").read_text(encoding="utf-8"))
    gold = json.loads((root / "gold.json").read_text(encoding="utf-8"))
    repos = json.loads((root / "repos.json").read_text(encoding="utf-8"))
    if not isinstance(questions, list) or not isinstance(gold, list) or not isinstance(repos, list):
        raise PrepareError("questions.json, gold.json, and repos.json must be JSON lists")
    _align_dataset(questions, gold, repos, freeze)
    return {
        "root": root,
        "hashes": actual,
        "freeze": freeze,
        "questions": questions,
        "gold": gold,
        "repos": repos,
    }


def _align_dataset(questions: Sequence[Mapping[str, Any]], gold: Sequence[Mapping[str, Any]], repos: Sequence[Mapping[str, Any]], freeze: Mapping[str, Any]) -> None:
    names = [str(item.get("name", "")) for item in repos]
    if len(names) != len(set(names)) or any(not name for name in names):
        raise PrepareError("repos.json names must be unique and non-empty")
    if any(not str(item.get("url", "")).strip() for item in repos):
        raise PrepareError("repos.json entries need a url")
    pinned = {str(item.get("name")): str(item.get("pinned_commit", "")) for item in repos}
    if pinned != freeze["commits"]:
        raise PrepareError("repos.json pins do not match FREEZE_RECORD.md")
    if freeze["question_total"] is not None and len(questions) != freeze["question_total"]:
        raise PrepareError("questions.json count does not match FREEZE_RECORD.md")
    by_repo: Dict[str, int] = {}
    question_key = {}
    for item in questions:
        identifier = str(item.get("id", "")).strip()
        repo = str(item.get("repo", "")).strip()
        text = str(item.get("question", ""))
        if not identifier or repo not in pinned:
            raise PrepareError(f"Question {identifier or '(blank)'} has no pinned repository")
        question_key[identifier] = (repo, text)
        by_repo[repo] = by_repo.get(repo, 0) + 1
    gold_key = {}
    for item in gold:
        identifier = str(item.get("id", "")).strip()
        gold_key[identifier] = (str(item.get("repo", "")).strip(), str(item.get("question", "")))
    if question_key != gold_key:
        raise PrepareError("questions.json and gold.json disagree on id, repo, or question text")
    for repo, expected in freeze["counts"].items():
        if by_repo.get(repo, 0) != expected:
            raise PrepareError(f"{repo} has {by_repo.get(repo, 0)} questions, freeze record says {expected}")


def retrieval_query(question: Mapping[str, Any]) -> str:
    """The text sent to retrieval. Gold answers are not part of it."""
    return str(question.get("question", ""))


def checkout_candidates(repos_root: Path, name: str) -> List[Path]:
    owner, _, short = name.partition("/")
    return [
        repos_root / owner / short,
        repos_root / short,
        repos_root / name.replace("/", "__"),
        repos_root / name.replace("/", "-"),
    ]


def resolve_checkout(name: str, repos_root: Optional[Path], overrides: Mapping[str, Path]) -> Optional[Path]:
    if name in overrides:
        path = overrides[name]
        return path if path.is_dir() else None
    if repos_root is None:
        return None
    for candidate in checkout_candidates(repos_root, name):
        if candidate.is_dir():
            return candidate
    return None


def git_output(path: Path, *args: str) -> Optional[str]:
    try:
        completed = subprocess.run(
            ["git", "-C", str(path), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    return (completed.stdout or "").strip() or None


def git_head(path: Path) -> Optional[str]:
    sha = git_output(path, "rev-parse", "HEAD")
    return sha if sha and re.fullmatch(r"[0-9a-f]{40}", sha) else None


def inspect_repositories(repos: Sequence[Mapping[str, Any]], repos_root: Optional[Path], overrides: Mapping[str, Path]) -> List[Dict[str, Any]]:
    found = []
    for repo in repos:
        name = str(repo["name"])
        pinned = str(repo["pinned_commit"])
        url = str(repo.get("url") or "")
        checkout = resolve_checkout(name, repos_root, overrides)
        record = {
            "name": name,
            "url": url,
            "pinned_commit": pinned,
            "checkout": None if checkout is None else str(checkout),
            "head": None,
            "origin": None,
            "status": "missing",
        }
        if checkout is None:
            found.append(record)
            continue
        head = git_head(checkout)
        origin = git_output(checkout, "remote", "get-url", "origin")
        record["head"] = head
        record["origin"] = origin
        if head is None:
            record["status"] = "not_a_checkout"
        elif head != pinned:
            record["status"] = "wrong_commit"
        elif not origin:
            record["status"] = "missing_remote"
        elif _normalize_remote(origin) != _normalize_remote(url):
            record["status"] = "wrong_remote"
        else:
            record["status"] = "ready"
        found.append(record)
    return found


def _protected_dirs(dataset: Path) -> set:
    protected = {item.parent.resolve() for item in production_db_paths()}
    protected.update({
        dataset.resolve(),
        (_REPO_ROOT / "benchmarks" / "open").resolve(),
        (_REPO_ROOT / "benchmarks" / "competitors" / "results").resolve(),
        _REPO_ROOT.resolve(),
    })
    return protected


def _overlaps_protected(path: Path, dataset: Path) -> bool:
    resolved = path.resolve()
    protected = _protected_dirs(dataset)
    if resolved in protected or resolved in {item.resolve() for item in production_db_paths()}:
        return True
    return any(
        _is_relative_to(resolved, item) or _is_relative_to(item, resolved)
        for item in protected
    )


def assert_output_dir(path: Path, dataset: Path) -> None:
    if _overlaps_protected(path, dataset):
        raise PrepareError(f"Output directory is not a safe run directory: {path}")


def assert_db_dir(path: Path, dataset: Path) -> None:
    if _overlaps_protected(path, dataset):
        raise PrepareError("Database directory must be a new isolated directory, not a production database")


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def database_plan(db_dir: Path, repos: Sequence[Mapping[str, Any]]) -> Dict[str, str]:
    plan = {}
    for repo in repos:
        name = str(repo["name"])
        plan[name] = str(db_dir / f"{name.replace('/', '__')}.db")
    return plan


def source_state() -> Dict[str, Any]:
    def run(args: Sequence[str]) -> str:
        completed = subprocess.run(
            ["git", "-C", str(_REPO_ROOT), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        return completed.stdout.strip() if completed.returncode == 0 else ""

    head = run(["rev-parse", "HEAD"])
    branch = run(["branch", "--show-current"])
    tracked = run(["status", "--porcelain", "--untracked-files=no"])
    return {
        "commit": head or None,
        "branch": branch or None,
        "tracked_changes": bool(tracked),
    }


def dependency_report() -> Dict[str, Optional[str]]:
    versions: Dict[str, Optional[str]] = {}
    for dist in ("pytest", "pydantic", "tiktoken"):
        try:
            versions[dist] = importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            versions[dist] = None
    return versions


def check_interfaces() -> List[str]:
    """Import the Stage B entry points. This does not call them."""
    errors = []
    checks = (
        ("packages.context.agent_context", "assemble_agent_context"),
        ("packages.context.retrieval", "search_project_knowledge_scored"),
        ("services.ingestion.project_lifecycle", "ensure_project_indexed"),
        ("packages.meter.savings", "estimate_tokens_saved"),
        ("packages.meter.savings", "gold_coverage_for"),
    )
    for module_name, attribute in checks:
        try:
            module = __import__(module_name, fromlist=[attribute])
            if not callable(getattr(module, attribute)):
                errors.append(f"{module_name}.{attribute} is not callable")
        except Exception as exc:
            errors.append(f"{module_name}.{attribute}: {exc.__class__.__name__}")
    return errors


def config_snapshot() -> Dict[str, Any]:
    from packages.shared.config import (
        embeddings_enabled,
        get_abstention_gap,
        get_abstention_strong_quality,
        get_abstention_threshold,
        get_context_max_evidence,
        get_context_max_files,
        get_context_max_symbols,
        get_context_search_limit,
        get_index_file_limit_mode,
        get_max_index_files,
        get_non_core_penalty,
    )

    return {
        "embeddings_enabled": embeddings_enabled(),
        "index_max_files": get_max_index_files(),
        "index_file_limit_mode": get_index_file_limit_mode(),
        "context_max_files": get_context_max_files(),
        "context_max_symbols": get_context_max_symbols(),
        "context_max_evidence": get_context_max_evidence(),
        "context_search_limit": get_context_search_limit(),
        "abstention_threshold": get_abstention_threshold(),
        "abstention_strong_quality": get_abstention_strong_quality(),
        "abstention_gap": get_abstention_gap(),
        "non_core_penalty": get_non_core_penalty(),
        "include_code_flow": "auto",
    }


def _primary_paths(gold_files: Optional[Sequence[str]]) -> List[str]:
    if not gold_files:
        return []
    return [str(path) for path in gold_files if isinstance(path, str) and str(path).strip()]


def _matched_count(wanted: Sequence[str], selected: Sequence[str]) -> int:
    return sum(
        1 for gold in wanted
        if any(paths_match(gold, item, MATCH_EXACT_V2) for item in selected)
    )


def primary_file_diagnostics(
    gold_files: Optional[Sequence[str]],
    ranked_files: Sequence[str],
    context_files: Sequence[str],
) -> Dict[str, Any]:
    """Multi-file gold diagnostics. These are not Recall, MRR, or gold coverage.

    A negative question has no required primary files, so every value is null.
    ``primary_delivery_fraction`` is delivered required files divided by the
    number of required primary files.
    """
    wanted = _primary_paths(gold_files)
    if not wanted:
        return {
            "all_primary_ranked": None,
            "all_primary_delivered": None,
            "primary_delivery_fraction": None,
        }
    delivered = _matched_count(wanted, context_files)
    return {
        "all_primary_ranked": _matched_count(wanted, ranked_files) == len(wanted),
        "all_primary_delivered": delivered == len(wanted),
        "primary_delivery_fraction": round(delivered / len(wanted), 4),
    }


def build_question_result(
    *,
    question_id: str,
    repo: str,
    query: str,
    ranked_files: Sequence[str],
    context_files: Sequence[str],
    gold_files: Optional[Sequence[str]] = None,
    confidence: Optional[str] = None,
    insufficient_evidence: bool = False,
    evidence_note: str = "",
    context_text: str = "",
    latency_ms: Optional[int] = None,
    error: Optional[str] = None,
    intent: Optional[str] = None,
) -> Dict[str, Any]:
    """Build one score.py-compatible record without calling retrieval.

    ``ranked_files`` and ``context_files`` stay distinct. Gold paths are
    compared with the delivered list only, and only after the caller has
    already finished retrieval.
    """
    from packages.meter.savings import estimate_tokens_saved, gold_coverage_for

    ranked = [str(path) for path in ranked_files]
    delivered = [str(path) for path in context_files]
    if error:
        coverage = None
        saved = 0
        abstained = False
        diagnostics = {
            "all_primary_ranked": None,
            "all_primary_delivered": None,
            "primary_delivery_fraction": None,
        }
    else:
        coverage = gold_coverage_for(gold_files, delivered)
        saved = estimate_tokens_saved(context_text, len(delivered), insufficient_evidence)
        abstained = bool(insufficient_evidence)
        diagnostics = primary_file_diagnostics(gold_files, ranked, delivered)
    record: Dict[str, Any] = {
        "id": question_id,
        "repo": repo,
        "question": query,
        "ranked_files": ranked,
        "context_files": delivered,
        "gold_coverage": coverage,
        "measurement_schema_version": MEASUREMENT_SCHEMA_VERSION,
        "scoring_method": SCORING_METHOD,
        **diagnostics,
        "confidence": confidence,
        "insufficient_evidence": abstained,
        "evidence_note": evidence_note or "",
        "tokens_saved": saved,
        "token_accounting_method": TOKEN_ACCOUNTING_METHOD,
        "overhaust_tokens": None,
        "naive_tokens": None,
        "provider_tokens": None,
        "error": error,
        "latency_ms": latency_ms,
    }
    if intent:
        record["intent"] = intent
    return record


def build_manifest(
    dataset: Mapping[str, Any],
    *,
    repos_state: Sequence[Mapping[str, Any]],
    output_dir: Path,
    db_dir: Path,
    blockers: Sequence[str],
    now: datetime,
) -> Dict[str, Any]:
    settings = config_snapshot()
    ready = not blockers and all(item["status"] == "ready" for item in repos_state)
    if settings["embeddings_enabled"]:
        ready = False
    file_total = sum(int(item.get("approximate_file_count") or 0) for item in dataset["repos"])
    return {
        "kind": MANIFEST_KIND,
        "manifest_version": MANIFEST_VERSION,
        "stage": "A",
        "execution": "not_run",
        "ready": ready,
        "run_timestamp": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "critical": {
            "dataset_hashes": dataset["hashes"],
            "repositories": list(repos_state),
            "question_count": len(dataset["questions"]),
            "overhaust_source": source_state(),
            "scoring_method": SCORING_METHOD,
            "embeddings_enabled": False,
            "indexing": {
                "entry": "services.ingestion.project_lifecycle.ensure_project_indexed",
                "max_files": settings["index_max_files"],
                "file_limit_mode": settings["index_file_limit_mode"],
            },
            "retrieval": {
                "entry": "packages.context.agent_context.assemble_agent_context",
                "ranked_entry": "packages.context.retrieval.search_project_knowledge_scored",
                "max_files": settings["context_max_files"],
                "max_symbols": settings["context_max_symbols"],
                "max_evidence": settings["context_max_evidence"],
                "search_limit": settings["context_search_limit"],
                "include_code_flow": settings["include_code_flow"],
                "gold_files_affect_retrieval": False,
            },
            "token_savings": {
                "method": TOKEN_ACCOUNTING_METHOD,
                "baseline_tokens_per_file": 1200,
                "provider_usage_collected": False,
            },
            "databases": {
                "directory": str(db_dir),
                "per_repository": database_plan(db_dir, dataset["repos"]),
                "production_fallback": False,
            },
            "output_directory": str(output_dir),
            "results_directory": str(output_dir / "results"),
            "scorer": {
                "path": "benchmarks/open/score.py",
                "match_method": SCORING_METHOD,
                "ranked_field": "ranked_files",
                "delivered_field": "context_files",
                "reads_competitor_files_field": False,
            },
        },
        "informational": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "dependencies": dependency_report(),
            "environment_embeddings": os.getenv("OVERHAUST_EMBEDDINGS"),
            "environment_database_set": bool(os.getenv("OVERHAUST_DB_PATH")),
            "abstention": {
                "threshold": settings["abstention_threshold"],
                "strong_quality": settings["abstention_strong_quality"],
                "gap": settings["abstention_gap"],
                "non_core_penalty": settings["non_core_penalty"],
            },
            "approximate_index_files": file_total,
            "storage_bytes": None,
            "storage_note": (
                "Checkout bytes are not measured when a repository is missing. "
                "Stage B creates one new SQLite file per repository under the isolated directory."
            ),
        },
        "blockers": list(blockers),
    }


def prepare(
    *,
    output_dir: Path,
    db_dir: Path,
    dataset_root: Optional[Path] = None,
    repos_root: Optional[Path] = None,
    repo_overrides: Optional[Mapping[str, Path]] = None,
    dry_run: bool = False,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    root = (dataset_root or dataset_dir()).resolve()
    assert_output_dir(output_dir, root)
    assert_db_dir(db_dir, root)
    dataset = load_dataset(root)
    repos_state = inspect_repositories(dataset["repos"], repos_root, repo_overrides or {})
    blockers = [f"{item['name']}: {item['status']}" for item in repos_state if item["status"] != "ready"]
    blockers.extend(check_interfaces())
    if config_snapshot()["embeddings_enabled"]:
        blockers.append("OVERHAUST_EMBEDDINGS is enabled; this protocol requires it off")
    manifest = build_manifest(
        dataset,
        repos_state=repos_state,
        output_dir=output_dir,
        db_dir=db_dir,
        blockers=blockers,
        now=now or datetime.now(timezone.utc),
    )
    if not dry_run:
        _write_manifest(output_dir, manifest)
    exit_code = 0 if manifest["ready"] else 2
    return {"exit_code": exit_code, "manifest": manifest}


def _write_manifest(output_dir: Path, manifest: Mapping[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    results = output_dir / "results"
    results.mkdir(parents=True, exist_ok=True)
    target = output_dir / "manifest.json"
    temporary = output_dir / ".manifest.json.tmp"
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, target)


def _parse_overrides(values: Sequence[str]) -> Dict[str, Path]:
    overrides = {}
    for item in values:
        if "=" not in item:
            raise PrepareError(f"--repo must be name=path, got {item}")
        name, raw_path = item.split("=", 1)
        overrides[name] = Path(raw_path)
    return overrides


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare an isolated open-benchmark run. Does not execute it.")
    parser.add_argument("--prepare", action="store_true", help="Write manifest.json after validation")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print the manifest without writing")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--db-dir", type=Path, required=True, help="Isolated directory for per-repository SQLite files")
    parser.add_argument("--dataset", type=Path, help="Frozen dataset directory (defaults to benchmarks/open)")
    parser.add_argument("--repos-root", type=Path, help="Parent of pinned checkouts. Missing checkouts are reported.")
    parser.add_argument("--repo", action="append", default=[], help="Override one checkout as name=path")
    args = parser.parse_args(argv)
    if not args.prepare and not args.dry_run:
        parser.error("Choose --prepare, --dry-run, or both")
    try:
        result = prepare(
            output_dir=args.output_dir,
            db_dir=args.db_dir,
            dataset_root=args.dataset,
            repos_root=args.repos_root,
            repo_overrides=_parse_overrides(args.repo),
            dry_run=args.dry_run or not args.prepare,
        )
    except PrepareError as exc:
        print(f"prepare: {exc}", file=sys.stderr)
        return 1
    if args.dry_run or not args.prepare:
        print(json.dumps(result["manifest"], indent=2, sort_keys=True))
    else:
        print(f"ready {str(result['manifest']['ready']).lower()}")
        print(f"manifest {args.output_dir / 'manifest.json'}")
        for blocker in result["manifest"]["blockers"]:
            print(f"blocker {blocker}")
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
