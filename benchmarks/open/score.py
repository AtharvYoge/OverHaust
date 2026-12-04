#!/usr/bin/env python3
"""Score one open-benchmark run against frozen gold.

The script reads local JSON only. It does not clone, index, or call the network.

Gold is a JSON list, or an object with a "questions" list, using the fields in
gold_template.json.

Results are a JSON file or a directory of JSON files. Each file may be a list,
a single record, or an object with a "results" or "queries" list. A record is:

    {
      "id": "REPO-001",
      "ranked_files": ["relative/path"],
      "intent": "application_entry",
      "insufficient_evidence": false,
      "context_files": ["relative/path"],
      "overhaust_tokens": 100,
      "naive_tokens": 400
    }

ranked_files may also be given as "paths", or as "results": [{"path": "..."}].
context_files marks the token-savings arm. Token reduction is computed only
for positive questions whose first primary file appears in context_files.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from packages.shared.repo_paths import (  # noqa: E402
    MATCH_EXACT_V2,
    MATCH_METHODS,
    normalize_repo_path,
    paths_match as _paths_match,
)


def norm_path(path: str) -> str:
    return normalize_repo_path(path)


def paths_match(gold: str, selected: str, method: str = MATCH_EXACT_V2) -> bool:
    """Compare two paths. ``exact-v2`` is identity. ``suffix-v1`` is historical."""
    return _paths_match(gold, selected, method)


def path_in(gold: str, selected: Sequence[str], method: str = MATCH_EXACT_V2) -> bool:
    return any(paths_match(gold, item, method) for item in selected)


def first_rank(
    primary_files: Sequence[str],
    ranked: Sequence[str],
    method: str = MATCH_EXACT_V2,
) -> Optional[int]:
    for index, selected in enumerate(ranked, start=1):
        if any(paths_match(gold, selected, method) for gold in primary_files):
            return index
    return None


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def as_question_list(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("questions", "gold", "results", "queries"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        if "id" in payload:
            return [payload]
    raise SystemExit(f"Unrecognized JSON shape in gold or results: {type(payload).__name__}")


def load_gold(path: Path) -> List[Dict[str, Any]]:
    questions = as_question_list(load_json(path))
    questions.sort(key=lambda item: str(item.get("id", "")))
    return questions


def load_results(path: Path) -> Dict[str, Dict[str, Any]]:
    files: Iterable[Path]
    if path.is_file():
        files = [path]
    elif path.is_dir():
        files = sorted(item for item in path.rglob("*.json") if item.is_file())
    else:
        raise SystemExit(f"Results path does not exist: {path}")
    by_id: Dict[str, Dict[str, Any]] = {}
    for item in files:
        if item.name == "gold.json":
            continue
        for record in as_question_list(load_json(item)):
            identifier = str(record.get("id", "")).strip()
            if identifier:
                by_id[identifier] = record
    return by_id


def ranked_files(record: Optional[Dict[str, Any]]) -> List[str]:
    if not record:
        return []
    raw = record.get("ranked_files")
    if raw is None:
        raw = record.get("paths")
    if isinstance(raw, list):
        return [str(item) for item in raw if isinstance(item, str)]
    nested = record.get("results")
    if isinstance(nested, list):
        paths = []
        for item in nested:
            if isinstance(item, str):
                paths.append(item)
            elif isinstance(item, dict):
                path = item.get("path") or item.get("file") or item.get("file_path")
                if isinstance(path, str):
                    paths.append(path)
        return paths
    return []


def context_files(record: Optional[Dict[str, Any]]) -> Optional[List[str]]:
    if not record or "context_files" not in record:
        return None
    raw = record.get("context_files")
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if isinstance(item, str)]


def abstained(record: Optional[Dict[str, Any]]) -> bool:
    if not record:
        return False
    return bool(record.get("insufficient_evidence"))


def is_negative(question: Dict[str, Any]) -> bool:
    return bool(question.get("unavailable"))


def primary_files(question: Dict[str, Any]) -> List[str]:
    raw = question.get("primary_files") or []
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if isinstance(item, str) and str(item).strip()]


def mean(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def rate(numerator: int, denominator: int) -> Optional[float]:
    if denominator == 0:
        return None
    return round(numerator / denominator, 4)


def number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def score(
    gold: Sequence[Dict[str, Any]],
    results: Dict[str, Dict[str, Any]],
    match_method: str = MATCH_EXACT_V2,
) -> Dict[str, Any]:
    positives = [item for item in gold if not is_negative(item)]
    negatives = [item for item in gold if is_negative(item)]

    recall = {1: [], 3: [], 5: []}
    hits = {1: 0, 3: 0, 5: 0}
    reciprocal_ranks: List[float] = []
    for question in positives:
        record = results.get(str(question.get("id", "")))
        ranked = ranked_files(record)
        wanted = primary_files(question)
        for k in (1, 3, 5):
            if not wanted:
                recall[k].append(0.0)
                continue
            found = sum(1 for path in wanted if path_in(path, ranked[:k], match_method))
            recall[k].append(found / len(wanted))
            if found:
                hits[k] += 1
        rank = first_rank(wanted, ranked, match_method) if wanted else None
        reciprocal_ranks.append(0.0 if rank is None else 1.0 / rank)

    correct_abstention = sum(
        1 for question in negatives if abstained(results.get(str(question.get("id", ""))))
    )
    false_abstention = sum(
        1 for question in positives if abstained(results.get(str(question.get("id", ""))))
    )

    intent_matches = 0
    for question in gold:
        record = results.get(str(question.get("id", "")))
        predicted = ""
        if record and isinstance(record.get("intent"), str):
            predicted = record["intent"].strip()
        if predicted == str(question.get("intent", "")).strip():
            intent_matches += 1

    coverage_hits = 0
    coverage_total = 0
    token_reductions: List[float] = []
    token_arm_present = False
    for question in positives:
        record = results.get(str(question.get("id", "")))
        selected = context_files(record)
        if selected is None:
            continue
        token_arm_present = True
        coverage_total += 1
        wanted = primary_files(question)
        primary = wanted[0] if wanted else ""
        present = bool(primary) and path_in(primary, selected, match_method)
        if present:
            coverage_hits += 1
            naive = number(record.get("naive_tokens") if record else None)
            overhaust = number(record.get("overhaust_tokens") if record else None)
            if naive is not None and overhaust is not None and naive > 0:
                token_reductions.append((naive - overhaust) / naive)

    positive_count = len(positives)
    return {
        "match_method": match_method,
        "questions": len(gold),
        "positives": positive_count,
        "negatives": len(negatives),
        "results": len(results),
        "recall": {
            "at_1": mean(recall[1]),
            "at_3": mean(recall[3]),
            "at_5": mean(recall[5]),
        },
        "hit": {
            "at_1": rate(hits[1], positive_count),
            "at_3": rate(hits[3], positive_count),
            "at_5": rate(hits[5], positive_count),
        },
        "mrr": mean(reciprocal_ranks),
        "correct_abstention": {
            "rate": rate(correct_abstention, len(negatives)),
            "count": correct_abstention,
            "negatives": len(negatives),
        },
        "false_abstention": {
            "rate": rate(false_abstention, positive_count),
            "count": false_abstention,
            "positives": positive_count,
        },
        "intent_agreement": {
            "rate": rate(intent_matches, len(gold)),
            "count": intent_matches,
            "questions": len(gold),
        },
        "gold_file_coverage": None if not token_arm_present else {
            "rate": rate(coverage_hits, coverage_total),
            "count": coverage_hits,
            "positives_with_context": coverage_total,
        },
        "token_reduction": None if not token_arm_present else {
            "mean_fraction": mean(token_reductions),
            "queries": len(token_reductions),
            "note": "Mean (naive - overhaust) / naive, only where the first primary gold file is in context_files and naive_tokens > 0.",
        },
    }


def print_report(report: Dict[str, Any]) -> None:
    recall = report["recall"]
    hit = report["hit"]
    print(
        f"match {report.get('match_method', MATCH_EXACT_V2)}  "
        f"questions {report['questions']}  positives {report['positives']}  negatives {report['negatives']}"
    )
    print(f"Recall@1 {recall['at_1']}  Recall@3 {recall['at_3']}  Recall@5 {recall['at_5']}")
    print(f"Hit@1 {hit['at_1']}  Hit@3 {hit['at_3']}  Hit@5 {hit['at_5']}  MRR {report['mrr']}")
    correct = report["correct_abstention"]
    false = report["false_abstention"]
    intent = report["intent_agreement"]
    print(
        f"correct abstention {correct['count']}/{correct['negatives']} ({correct['rate']})"
    )
    print(
        f"false abstention {false['count']}/{false['positives']} ({false['rate']})"
    )
    print(
        f"intent agreement {intent['count']}/{intent['questions']} ({intent['rate']})"
    )
    coverage = report["gold_file_coverage"]
    if coverage is None:
        print("gold-file coverage not present")
    else:
        print(
            f"gold-file coverage {coverage['count']}/{coverage['positives_with_context']} ({coverage['rate']})"
        )
    reduction = report["token_reduction"]
    if reduction is None:
        print("token reduction not present")
    else:
        print(
            f"token reduction mean {reduction['mean_fraction']} over {reduction['queries']} queries with the primary gold file in context"
        )
    print(json.dumps(report, indent=2, sort_keys=True))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Score open-benchmark retrieval results against frozen gold.")
    parser.add_argument("--gold", required=True, type=Path, help="Path to gold.json")
    parser.add_argument("--results", required=True, type=Path, help="Results JSON file or directory")
    parser.add_argument(
        "--match",
        choices=MATCH_METHODS,
        default=MATCH_EXACT_V2,
        help=(
            "exact-v2 is repository-relative identity. "
            "suffix-v1 is the historical directory-suffix rule on safe paths. "
            "suffix-v1-legacy reproduces the old lstrip scorer, including parent-traversal matches."
        ),
    )
    args = parser.parse_args(argv)
    if not args.gold.is_file():
        raise SystemExit(f"Gold file does not exist: {args.gold}")
    report = score(load_gold(args.gold), load_results(args.results), match_method=args.match)
    print_report(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
