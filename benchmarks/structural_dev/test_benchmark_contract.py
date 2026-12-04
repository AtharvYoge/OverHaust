"""The development benchmark is well-formed. It does not assert retrieval scores."""

import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from benchmarks.structural_dev.fixtures import INTENTS, build_catalog, iter_cases


REQUIRED_LANGUAGES = {
    "python",
    "dart",
    "go",
    "rust",
    "typescript",
    "negative",
}


def test_catalog_covers_languages_and_intents():
    repos = build_catalog()
    assert len(repos) >= 28
    languages = {repo["language"] for repo in repos}
    assert REQUIRED_LANGUAGES <= languages
    intents = {case["intent"] for _repo, case in iter_cases(repos)}
    assert set(INTENTS) <= intents
    for intent in INTENTS:
        count = sum(1 for _repo, case in iter_cases(repos) if case["intent"] == intent)
        assert count >= 3, intent


def test_gold_files_exist_and_queries_are_unique():
    seen = set()
    for repo, case in iter_cases():
        assert case["query"] not in seen, case["query"]
        seen.add(case["query"])
        assert case["intent"] in INTENTS
        assert case["polarity"] in {"positive", "negative"}
        assert case["expected_confidence"] in {"high", "low", "not_high"}
        if case["polarity"] == "negative":
            assert case["essential"] == []
        else:
            assert case["essential"]
        for path in case["essential"]:
            assert path in repo["files"], (repo["id"], case["id"], path)
        assert len(repo["cases"]) >= 3
