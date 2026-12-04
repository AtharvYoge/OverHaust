import copy
import json
import pytest
from packages.context.compact_context import compact_context


def test_overlapping_spans_are_merged_without_changing_source():
    p = {"relevant_files": [{"path": "a.py", "snippet": "// lines 1-2 of a.py\ndef save():\n    write()"}],
         "evidence": [{"path": "a.py", "snippet": "// lines 2-3 of a.py\n    write()\n    return True"}],
         "confidence": "low", "context": "duplicate", "relationships": [{"verified": True}]}
    original = copy.deepcopy(p)
    c = compact_context(p, token_budget=1)
    assert p == original
    assert c["source_spans"] == [{"path": "a.py", "start_line": 1, "end_line": 3,
                                  "text": "def save():\n    write()\n    return True"}]
    assert c["confidence"] == "low" and c["relationships"] == p["relationships"]
    assert c["delivery"]["budget_exceeded"] and not c["delivery"]["truncated"]
    assert c["delivery"]["serialized_bytes"] == len(json.dumps(c, separators=(",", ":")).encode())


def test_memories_and_abstention_are_preserved():
    p = {"evidence": [{"content": "Use transactions", "snippet": "unstructured memory"}],
         "insufficient_evidence": True, "confidence": "insufficient", "code_flow": {"limitation": "ambiguous"}}
    c = compact_context(p)
    for key in p:
        assert c[key] == p[key]


def test_legacy_format_is_unchanged():
    from packages.context.agent_context import AgentContextResponse
    r = AgentContextResponse(project_id="p", prompt="q")
    assert r.to_mcp_payload() == r.to_dict()
    with pytest.raises(ValueError):
        r.to_mcp_payload(detail="unknown")


def test_selected_symbol_gets_its_own_span(tmp_path):
    lines = [f"line {i}" for i in range(1, 101)]
    (tmp_path / "a.py").write_text("\n".join(lines))
    p = {"relevant_files": [{"path": "a.py"}], "relevant_symbols": [{"file": "a.py", "line": 20}]}
    c = compact_context(p, root_path=str(tmp_path))
    assert c["source_spans"][0]["start_line"] == 20
    assert "line 60" in c["source_spans"][0]["text"]
