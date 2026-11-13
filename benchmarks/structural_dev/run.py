"""Run the synthetic structural benchmark.

Ranking and confidence are scored separately. This script does not change
retrieval weights. The database is a disposable file under /tmp.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["OVERHAUST_DB_PATH"] = "/tmp/overhaust-structural-dev.db"
os.environ["OVERHAUST_EMBEDDINGS"] = "0"

from packages.context.agent_context import _confidence_label
from packages.knowledge.abstention import assess_evidence
from packages.memory.memory_store import MemoryStore
from packages.retrieval.index_ranking import classify_structural_intent
from packages.retrieval.index_retrieval import search_index_keyword
from services.ingestion.index_store import ProjectIndexStore
from services.ingestion.project_indexer import INDEX_EXTRACTOR_VERSION

from benchmarks.structural_dev.fixtures import INTENTS, build_catalog

FILE_CUTOFF = 5
SEARCH_LIMIT = 20
REPORT_PATH = ROOT / "benchmarks" / "structural_dev" / "results" / "report.json"


def _materialize(repo, root: Path) -> None:
    for rel, text in repo["files"].items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _unique_paths(hits, cutoff: int) -> list:
    paths = []
    seen = set()
    for hit in hits:
        meta = hit.memory.get("metadata") or {}
        path = meta.get("file_path") or meta.get("source_ref") or ""
        if not path or path in seen:
            continue
        seen.add(path)
        paths.append(path)
        if len(paths) >= cutoff:
            break
    return paths


def _confidence(hits, query):
    trusted = []
    for hit in hits:
        hit.trust_score = 0.9
        trusted.append(hit)
    assessment = assess_evidence(trusted, query)
    label = _confidence_label(
        assessment["insufficient_evidence"],
        assessment["evidence_note"],
    )
    return label, assessment["insufficient_evidence"], assessment["evidence_note"]


def _score_case(case, paths, label):
    essential = case["essential"]
    polarity = case["polarity"]
    recalls = {}
    if polarity == "positive":
        for cutoff in (1, 3, 5):
            window = paths[:cutoff]
            recalls[str(cutoff)] = len(set(window) & set(essential)) / len(essential)
        best = next((index + 1 for index, path in enumerate(paths) if path in essential), None)
        mrr = 0.0 if best is None else 1.0 / best
        wrong_top = paths[0] not in essential if paths else True
        high_conf_miss = label == "high" and recalls["5"] < 1.0
    else:
        mrr = None
        wrong_top = None
        high_conf_miss = False
    expected = case["expected_confidence"]
    if expected == "high":
        accurate = label == "high" and polarity == "positive" and recalls.get("5") == 1.0
    elif expected == "low":
        accurate = label in {"low", "insufficient"}
    else:
        accurate = label != "high"
    return {
        "recall": recalls,
        "mrr": mrr,
        "wrong_top": wrong_top,
        "high_conf_miss": high_conf_miss,
        "confidence_accurate": accurate,
        "negative_fp": polarity == "negative" and label == "high",
    }


def _mean(values):
    values = list(values)
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def _group_metrics(rows):
    positives = [row for row in rows if row["polarity"] == "positive"]
    negatives = [row for row in rows if row["polarity"] == "negative"]
    return {
        "queries": len(rows),
        "positive_queries": len(positives),
        "negative_queries": len(negatives),
        "recall_at_1": _mean(row["recall"]["1"] for row in positives),
        "recall_at_3": _mean(row["recall"]["3"] for row in positives),
        "recall_at_5": _mean(row["recall"]["5"] for row in positives),
        "mrr": _mean(row["mrr"] for row in positives),
        "wrong_top_rate": _mean(1.0 if row["wrong_top"] else 0.0 for row in positives),
        "high_confidence_misses": sum(1 for row in positives if row["high_conf_miss"]),
        "confidence_accuracy": _mean(1.0 if row["confidence_accurate"] else 0.0 for row in rows),
        "negative_false_positive_rate": _mean(
            1.0 if row["negative_fp"] else 0.0 for row in negatives
        ),
        "intent_agreement": _mean(
            1.0 if row["predicted_intent"] == row["intent"] else 0.0 for row in rows
        ),
    }


def _index_repo(store, repo, root: Path):
    _materialize(repo, root)
    store.add_project(repo["id"], repo["id"], "", str(root))
    index, _report = ProjectIndexStore(store).sync_project(repo["id"], str(root))
    return index


def _evaluate_repo(store, repo, root: Path):
    index = _index_repo(store, repo, root)
    rows = []
    for case in repo["cases"]:
        hits = search_index_keyword(repo["id"], case["query"], index, limit=SEARCH_LIMIT)
        paths = _unique_paths(hits, FILE_CUTOFF)
        label, insufficient, note = _confidence(hits, case["query"])
        scored = _score_case(case, paths, label)
        rows.append({
            "repo": repo["id"],
            "language": repo["language"],
            "case": case["id"],
            "intent": case["intent"],
            "predicted_intent": classify_structural_intent(case["query"]),
            "query": case["query"],
            "essential": case["essential"],
            "expected_confidence": case["expected_confidence"],
            "polarity": case["polarity"],
            "returned": paths,
            "confidence": label,
            "insufficient": insufficient,
            "evidence_note": note,
            **scored,
        })
    return rows


def _compatibility_rows(store, root: Path):
    """Read a stale snapshot. Do not sync it back to the current extractor."""
    repo = {
        "id": "compat_stale_index",
        "language": "compatibility",
        "files": {
            "src/main.rs": "fn main() {}\n",
            "src/entry_helper.rs": "fn helper() {}\n",
            "README.md": "# Compat\n\nA binary named main.rs and a decoy entry_helper.rs.\n",
        },
    }
    fresh = _index_repo(store, repo, root)
    fresh_hits = search_index_keyword(
        repo["id"], "Where is the application's entry point?", fresh, limit=SEARCH_LIMIT,
    )
    with store._connect() as conn:
        conn.execute(
            "UPDATE project_index_files SET entry_role = NULL, entry_name = '' "
            "WHERE project_id = ?",
            (repo["id"],),
        )
        conn.execute(
            "UPDATE project_index_meta SET extractor_version = ? WHERE project_id = ?",
            ("4:stalebenchmark", repo["id"]),
        )
    stale = ProjectIndexStore(store).load_index(repo["id"])
    current = ProjectIndexStore(store).extractor_version_is_current(repo["id"])
    query = "Where is the application's entry point?"
    hits = search_index_keyword(repo["id"], query, stale, limit=SEARCH_LIMIT)
    paths = _unique_paths(hits, FILE_CUTOFF)
    label, insufficient, note = _confidence(hits, query)
    case = {
        "essential": ["src/main.rs"],
        "expected_confidence": "not_high",
        "polarity": "positive",
    }
    scored = _score_case(case, paths, label)
    row = {
        "repo": repo["id"],
        "language": "compatibility",
        "case": "compat_null_role",
        "intent": "application_entry",
        "predicted_intent": classify_structural_intent(query),
        "query": query,
        "essential": ["src/main.rs"],
        "expected_confidence": "not_high",
        "polarity": "positive",
        "returned": paths,
        "confidence": label,
        "insufficient": insufficient,
        "evidence_note": note,
        "fresh_returned": _unique_paths(fresh_hits, FILE_CUTOFF),
        "extractor_version_current_after_stamp": current,
        "stamped_extractor_version": "4:stalebenchmark",
        "live_extractor_version": INDEX_EXTRACTOR_VERSION,
        **scored,
    }
    return [row]


def _failure_examples(rows, limit=12):
    def rank(row):
        if row["negative_fp"]:
            return 0
        if row["high_conf_miss"]:
            return 1
        if row["wrong_top"]:
            return 2
        if row["polarity"] == "positive" and row["recall"]["5"] < 1:
            return 3
        if not row["confidence_accurate"]:
            return 4
        return 9

    chosen = [row for row in rows if rank(row) < 9]
    chosen.sort(key=rank)
    examples = []
    for row in chosen[:limit]:
        examples.append({
            "repo": row["repo"],
            "language": row["language"],
            "case": row["case"],
            "intent": row["intent"],
            "predicted_intent": row["predicted_intent"],
            "query": row["query"],
            "essential": row["essential"],
            "returned": row["returned"],
            "confidence": row["confidence"],
            "expected_confidence": row["expected_confidence"],
            "evidence_note": row["evidence_note"],
            "recall_at_5": row["recall"].get("5"),
            "wrong_top": row["wrong_top"],
            "high_conf_miss": row["high_conf_miss"],
            "negative_fp": row["negative_fp"],
        })
    return examples


def run(report_path=None, catalog=None, include_compatibility=True):
    db_path = os.environ["OVERHAUST_DB_PATH"]
    if os.path.exists(db_path):
        os.remove(db_path)
    store = MemoryStore(db_path)
    work = Path(tempfile.mkdtemp(prefix="overhaust-structural-dev-"))
    repos = list(catalog) if catalog is not None else build_catalog()
    rows = []
    try:
        for repo in repos:
            repo_root = work / repo["id"]
            rows.extend(_evaluate_repo(store, repo, repo_root))
        if include_compatibility:
            rows.extend(_compatibility_rows(store, work / "compat_stale_index"))
    finally:
        shutil.rmtree(work, ignore_errors=True)

    by_language = defaultdict(list)
    by_intent = defaultdict(list)
    by_repo = defaultdict(list)
    for row in rows:
        by_language[row["language"]].append(row)
        by_intent[row["intent"]].append(row)
        by_repo[row["repo"]].append(row)

    languages = sorted(
        {repo["language"] for repo in repos}
        | ({"compatibility"} if include_compatibility else set())
    )
    report = {
        "disclaimer": (
            "Synthetic development benchmark. These numbers are not external "
            "generalization evidence and were not fitted to the frozen held-out set."
        ),
        "method": {
            "search_limit": SEARCH_LIMIT,
            "file_cutoff": FILE_CUTOFF,
            "confidence": "assess_evidence on the same hits, trust fixed at 0.9",
            "ranking": "unique file paths from keyword search, independent of the confidence label",
            "extractor_version": INDEX_EXTRACTOR_VERSION,
            "database": db_path,
        },
        "counts": {
            "repositories": len({row["repo"] for row in rows}),
            "queries": len(rows),
            "languages": {
                language: len({row["repo"] for row in by_language[language]})
                for language in languages
            },
            "intents": {intent: len(by_intent[intent]) for intent in INTENTS},
        },
        "overall": _group_metrics(rows),
        "by_language": {language: _group_metrics(by_language[language]) for language in languages},
        "by_intent": {intent: _group_metrics(by_intent[intent]) for intent in INTENTS if by_intent[intent]},
        "by_repository": {repo: _group_metrics(items) for repo, items in sorted(by_repo.items())},
        "failure_examples": _failure_examples(rows),
        "cases": rows,
    }
    destination = Path(report_path) if report_path else REPORT_PATH
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2) + "\n")
    report["report_path"] = str(destination)
    return report


if __name__ == "__main__":
    chosen = Path(sys.argv[1]) if len(sys.argv) > 1 else REPORT_PATH
    if len(sys.argv) > 2 and sys.argv[2] == "--calibration":
        from benchmarks.structural_dev.calibration_fixtures import build_catalog as build_calibration

        summary = run(chosen, catalog=build_calibration(), include_compatibility=False)
    else:
        summary = run(chosen)
    overall = summary["overall"]
    print(json.dumps({
        "repositories": summary["counts"]["repositories"],
        "queries": summary["counts"]["queries"],
        "recall_at_1": overall["recall_at_1"],
        "recall_at_3": overall["recall_at_3"],
        "recall_at_5": overall["recall_at_5"],
        "mrr": overall["mrr"],
        "wrong_top_rate": overall["wrong_top_rate"],
        "high_confidence_misses": overall["high_confidence_misses"],
        "confidence_accuracy": overall["confidence_accuracy"],
        "negative_false_positive_rate": overall["negative_false_positive_rate"],
        "intent_agreement": overall["intent_agreement"],
        "report": str(chosen),
    }, indent=2))
