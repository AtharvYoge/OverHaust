#!/usr/bin/env python3
"""Acquire the pinned public checkouts for the open benchmark.

``--dry-run`` prints the planned directories and does not write.
``--acquire`` clones each repository from the frozen ``repos.json`` URL and
checks out that file's pinned commit. It does not index or answer questions.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from benchmarks.open.prepare import (
    _overlaps_protected,
    git_head,
    git_output,
    parse_freeze,
    sha256_file,
)
from packages.shared.project_id import _normalize_remote

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SHA = r"[0-9a-f]{40}"


class AcquireError(Exception):
    """The checkout root or the frozen repository list cannot be used."""


def load_repositories(dataset_root: Path) -> List[Dict[str, Any]]:
    """Read name, URL, and pinned commit from repos.json only."""
    path = dataset_root / "repos.json"
    if not path.is_file():
        raise AcquireError(f"repos.json is missing: {path}")
    try:
        repos = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AcquireError("repos.json is malformed") from exc
    if not isinstance(repos, list) or not repos:
        raise AcquireError("repos.json must be a non-empty list")
    freeze_path = dataset_root / "FREEZE_RECORD.md"
    if freeze_path.is_file():
        freeze = parse_freeze(freeze_path.read_text(encoding="utf-8"))
        actual = sha256_file(path)
        if actual != freeze["hashes"]["repos.json"]:
            raise AcquireError("repos.json does not match FREEZE_RECORD.md")
    found = []
    for repo in repos:
        if not isinstance(repo, dict):
            raise AcquireError("repos.json entries must be objects")
        name = str(repo.get("name") or "")
        url = str(repo.get("url") or "")
        pinned = str(repo.get("pinned_commit") or "")
        _validate_identity(name, url, pinned)
        if freeze_path.is_file() and freeze["commits"].get(name) not in (None, pinned):
            raise AcquireError(f"{name} pin does not match FREEZE_RECORD.md")
        found.append({"name": name, "url": url, "pinned_commit": pinned})
    return found


def _validate_identity(name: str, url: str, pinned: str) -> None:
    parts = name.split("/")
    if len(parts) != 2 or any(part in ("", ".", "..") for part in parts):
        raise AcquireError(f"Repository name must be owner/name, got {name or '(blank)'}")
    if not url.strip():
        raise AcquireError(f"{name} has no URL")
    import re
    if not re.fullmatch(_SHA, pinned):
        raise AcquireError(f"{name} pin must be a 40-character commit")


def assert_repos_root(path: Path) -> Path:
    """Require an absolute directory outside the OverHaust tree."""
    if not path.is_absolute():
        raise AcquireError("Checkout directory must be an absolute path")
    resolved = path.resolve()
    if _overlaps_protected(resolved, _REPO_ROOT / "benchmarks" / "open"):
        raise AcquireError("Checkout directory overlaps a protected path")
    return resolved


def checkout_destination(repos_root: Path, name: str) -> Path:
    owner, _, short = name.partition("/")
    return repos_root / owner / short


def acquire(
    *,
    repos_root: Path,
    dataset_root: Optional[Path] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Plan or clone the pinned repositories. Dry-run writes nothing."""
    root = assert_repos_root(Path(repos_root))
    dataset = (dataset_root or (_REPO_ROOT / "benchmarks" / "open")).resolve()
    repos = load_repositories(dataset)
    records = []
    for repo in repos:
        dest = checkout_destination(root, repo["name"])
        if dry_run:
            records.append(_record(repo, dest, status="planned"))
            continue
        records.append(_acquire_one(root, dest, repo))
    if not dry_run:
        _write_report(root, records)
    failed = [item for item in records if item["status"] not in ("planned", "ready")]
    report = {
        "kind": "overhaust-open-benchmark-checkouts",
        "mode": "dry-run" if dry_run else "acquire",
        "repos_root": str(root),
        "repositories": records,
    }
    if dry_run:
        exit_code = 0
    elif failed:
        exit_code = 2
    else:
        exit_code = 0
    return {"exit_code": exit_code, "report": report}


def _record(repo: Mapping[str, str], dest: Path, *, status: str, head: Optional[str] = None, origin: Optional[str] = None, detail: str = "") -> Dict[str, Any]:
    return {
        "name": repo["name"],
        "url": repo["url"],
        "pinned_commit": repo["pinned_commit"],
        "checkout": str(dest),
        "head": head,
        "origin": origin,
        "status": status,
        "detail": detail,
    }


def _contained(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _acquire_one(repos_root: Path, dest: Path, repo: Mapping[str, str]) -> Dict[str, Any]:
    if not _contained(dest, repos_root):
        return _record(repo, dest, status="outside_root", detail="Destination resolves outside the checkout directory")
    if dest.exists() or dest.is_symlink():
        return _inspect_existing(dest, repo)
    repos_root.mkdir(parents=True, exist_ok=True)
    staging_root = repos_root / ".acquire-staging"
    staging = staging_root / repo["name"].replace("/", "__")
    if not _contained(staging, staging_root):
        return _record(repo, dest, status="outside_root", detail="Staging path escapes the checkout directory")
    try:
        _fresh_staging(staging, staging_root)
        cloned = _run_git(["clone", "--quiet", repo["url"], str(staging)])
        if cloned.returncode != 0:
            _discard_staging(staging, staging_root)
            return _record(
                repo, dest, status=_resource_status(cloned.stderr, "source_unavailable"),
                detail=_detail(cloned.stderr),
            )
        if not _has_commit(staging, repo["pinned_commit"]):
            fetched = _run_git(["fetch", "--quiet", "origin", repo["pinned_commit"]], cwd=staging)
            if fetched.returncode != 0 or not _has_commit(staging, repo["pinned_commit"]):
                _discard_staging(staging, staging_root)
                detail = _detail(fetched.stderr) or "Pinned commit is not in the cloned repository"
                return _record(repo, dest, status=_resource_status(fetched.stderr, "missing_commit"), detail=detail)
        checked = _run_git(["checkout", "--detach", "--quiet", repo["pinned_commit"]], cwd=staging)
        if checked.returncode != 0:
            _discard_staging(staging, staging_root)
            return _record(repo, dest, status="missing_commit", detail=_detail(checked.stderr))
        verified = _verify(staging, repo)
        if verified["status"] != "ready":
            _discard_staging(staging, staging_root)
            verified["checkout"] = str(dest)
            return verified
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            _discard_staging(staging, staging_root)
            return _inspect_existing(dest, repo)
        os.rename(staging, dest)
    except OSError as exc:
        _discard_staging(staging, staging_root)
        return _record(repo, dest, status=_resource_status(str(exc), "source_unavailable"), detail=str(exc))
    finally:
        _remove_empty_dir(staging_root)
    final = _verify(dest, repo)
    if final["status"] != "ready":
        _discard_owned_checkout(dest, repos_root)
    return final


def _inspect_existing(dest: Path, repo: Mapping[str, str]) -> Dict[str, Any]:
    """Read an existing path. Do not reset, clean, or replace it."""
    if dest.is_symlink() or not dest.is_dir() or not (dest / ".git").exists():
        return _record(repo, dest, status="existing_destination", detail="Destination exists and is not a verified checkout")
    return _verify(dest, repo, existing=True)


def _verify(path: Path, repo: Mapping[str, str], *, existing: bool = False) -> Dict[str, Any]:
    head = git_head(path)
    origin = git_output(path, "remote", "get-url", "origin")
    remote_ok = bool(origin) and _normalize_remote(origin) == _normalize_remote(repo["url"])
    if head == repo["pinned_commit"] and remote_ok:
        return _record(repo, path, status="ready", head=head, origin=origin)
    if not remote_ok:
        status = "wrong_remote" if existing else "source_unavailable"
        detail = "Remote URL does not match repos.json" if existing else "Cloned remote does not match repos.json"
        return _record(repo, path, status=status, head=head, origin=origin, detail=detail)
    return _record(
        repo, path, status="wrong_commit", head=head, origin=origin,
        detail="HEAD is not the pinned commit",
    )


def _has_commit(path: Path, pin: str) -> bool:
    completed = _run_git(["cat-file", "-e", f"{pin}^{{commit}}"], cwd=path)
    return completed.returncode == 0


def _fresh_staging(staging: Path, staging_root: Path) -> None:
    if staging.exists() or staging.is_symlink():
        _discard_staging(staging, staging_root)
    staging.parent.mkdir(parents=True, exist_ok=True)


def _discard_staging(staging: Path, staging_root: Path) -> None:
    if not staging.exists() and not staging.is_symlink():
        return
    resolved = staging.resolve()
    root = staging_root.resolve()
    if resolved != root and root not in resolved.parents:
        raise AcquireError(f"Refusing to remove {staging}")
    if staging.is_symlink() or staging.is_file():
        staging.unlink()
    else:
        shutil.rmtree(staging)


def _discard_owned_checkout(dest: Path, repos_root: Path) -> None:
    """Remove a checkout this call just created after verification failed."""
    if not dest.exists():
        return
    resolved = dest.resolve()
    root = repos_root.resolve()
    if root not in resolved.parents:
        raise AcquireError(f"Refusing to remove {dest}")
    shutil.rmtree(dest)


def _remove_empty_dir(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        return


def _run_git(args: Sequence[str], cwd: Optional[Path] = None, timeout: int = 600) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR"):
        env.pop(key, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    command = ["git", *args] if cwd is None else ["git", "-C", str(cwd), *args]
    try:
        return subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(command, 124, "", f"git timed out: {exc}")
    except OSError as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def _resource_status(text: str, default: str) -> str:
    lowered = (text or "").lower()
    if "no space left" in lowered or "disk quota" in lowered or "no space" in lowered:
        return "disk_space"
    return default


def _detail(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1][:400] if lines else ""


def _write_report(repos_root: Path, records: Sequence[Mapping[str, Any]]) -> None:
    repos_root.mkdir(parents=True, exist_ok=True)
    target = repos_root / "checkout-report.json"
    temporary = repos_root / ".checkout-report.json.tmp"
    payload = {
        "kind": "overhaust-open-benchmark-checkouts",
        "repositories": list(records),
    }
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, target)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Acquire pinned open-benchmark checkouts. Does not index them.")
    parser.add_argument("--repos-root", type=Path, required=True, help="Absolute directory outside this repository")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan and write nothing")
    parser.add_argument("--acquire", action="store_true", help="Clone and check out the pinned commits")
    parser.add_argument("--dataset", type=Path, help="Directory containing repos.json")
    args = parser.parse_args(argv)
    if args.dry_run == args.acquire:
        parser.error("Choose exactly one of --dry-run or --acquire")
    try:
        result = acquire(
            repos_root=args.repos_root,
            dataset_root=args.dataset,
            dry_run=args.dry_run,
        )
    except AcquireError as exc:
        print(f"acquire: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result["report"], indent=2, sort_keys=True))
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
