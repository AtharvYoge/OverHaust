"""Open-benchmark scorer path identity."""

import importlib.util
from pathlib import Path

_PATH = Path(__file__).with_name("score.py")
_SPEC = importlib.util.spec_from_file_location("overhaust_open_score", _PATH)
score_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(score_mod)


def _gold():
    return [{
        "id": "Q-1",
        "intent": "general_retrieval",
        "unavailable": False,
        "primary_files": ["src/app.py"],
    }]


def test_exact_v2_does_not_count_a_longer_path():
    results = {"Q-1": {"id": "Q-1", "ranked_files": ["pkg/src/app.py"], "context_files": ["pkg/src/app.py"]}}
    exact = score_mod.score(_gold(), results, match_method="exact-v2")
    historical = score_mod.score(_gold(), results, match_method="suffix-v1")
    assert exact["match_method"] == "exact-v2"
    assert exact["recall"]["at_1"] == 0.0
    assert exact["mrr"] == 0.0
    assert exact["gold_file_coverage"]["count"] == 0
    assert historical["match_method"] == "suffix-v1"
    assert historical["recall"]["at_1"] == 1.0
    assert historical["mrr"] == 1.0
    assert historical["gold_file_coverage"]["count"] == 1


def test_suffix_v1_does_not_accept_parent_traversal():
    results = {"Q-1": {"id": "Q-1", "ranked_files": ["../src/app.py", "a/../src/app.py", "/repo/src/app.py"]}}
    safe = score_mod.score(_gold(), results, match_method="suffix-v1")
    legacy = score_mod.score(_gold(), results, match_method="suffix-v1-legacy")
    assert safe["recall"]["at_1"] == 0.0
    assert safe["mrr"] == 0.0
    assert legacy["match_method"] == "suffix-v1-legacy"
    assert legacy["recall"]["at_1"] == 1.0


def test_exact_v2_accepts_normalized_same_path_and_rejects_lookalikes():
    results = {"Q-1": {"id": "Q-1", "ranked_files": ["./src/app.py", "src/app.py.bak", "lib/app.py"]}}
    report = score_mod.score(_gold(), results)
    assert report["match_method"] == "exact-v2"
    assert report["recall"]["at_1"] == 1.0
    assert report["mrr"] == 1.0
    assert score_mod.paths_match("src\\app.py", "src/app.py") is True
    assert score_mod.paths_match("src/app.py.bak", "src/app.py") is False
    assert score_mod.paths_match("lib/app.py", "src/app.py") is False
