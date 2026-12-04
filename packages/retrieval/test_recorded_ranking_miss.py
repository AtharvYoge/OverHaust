"""Validate the shape of a synthetic ranking-miss record."""
import json
from pathlib import Path


CASE = Path(__file__).resolve().parents[2] / "benchmarks" / "realworld" / "synthetic-ranking-miss.json"


def test_recorded_ranking_miss():
    case = json.loads(CASE.read_text(encoding="utf-8"))
    observed = {item["path"] for item in case["codex_observed"]["files"]}
    gold = set(case["gold"]["primary"]) | set(case["gold"]["supporting"])
    assert case["phase"] == "R3"
    assert case["confidence_phase"] == "R4"
    assert case["overhaust_loaded_by_codex"]["includes_r1"] is False
    assert observed.isdisjoint(gold)
    assert case["isolated_reproduction"]["gold_keyword_hits"] == 0
