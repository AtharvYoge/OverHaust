"""Tests for evidence abstention."""
import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "..", ".."))

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from packages.knowledge.abstention import assess_evidence


@dataclass
class FakeScored:
    score: float
    trust_score: Optional[float] = None
    trust_reasons: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    memory: Dict[str, Any] = field(default_factory=dict)


def _hit(score, reasons, *, path, symbol="", kind="function", trust=0.8, entry_role=None):
    metadata = {
        "file_path": path,
        "symbol_name": symbol,
        "symbol_kind": kind,
        "record_type": "indexed_symbol" if symbol else "indexed_file",
    }
    if entry_role is not None:
        metadata["entry_role"] = entry_role
    return FakeScored(
        score=score,
        trust_score=trust,
        reasons=list(reasons),
        memory={"metadata": metadata},
    )


def _label(assessment):
    from packages.context.agent_context import _confidence_label

    return _confidence_label(
        assessment["insufficient_evidence"],
        assessment["evidence_note"],
    )


def test_insufficient_when_empty():
    r = assess_evidence([], "anything")
    assert r["insufficient_evidence"] is True
    assert "Needs more information" in r["evidence_note"]


def test_connected_semantic_operations_can_support_different_domain_vocabulary():
    query = "where are transactions created and saved"
    parent = _hit(1.6, ["index semantic similarity: 0.67 (writeDraft)"],
                  path="app/workflow.py", symbol="writeDraft", trust=0.36)
    callee = _hit(1.1, ["index semantic similarity: 0.62 (insertRow)",
                        "verified call from app/workflow.py:writeDraft"],
                  path="app/storage.py", symbol="insertRow", trust=0.26)
    assert _label(assess_evidence([parent, callee], query)) == "low"
    assert assess_evidence([parent], query)["insufficient_evidence"]
    unconnected = _hit(1.1, ["index semantic similarity: 0.80 (insertRow)"],
                       path="app/storage.py", symbol="insertRow", trust=0.26)
    assert assess_evidence([parent, unconnected], query)["insufficient_evidence"]
    misleading = _hit(1.1, ["comment: creates and saves transactions"],
                      path="app/storage.py", symbol="insertRow", trust=0.26)
    assert assess_evidence([parent, misleading], query)["insufficient_evidence"]


def test_connected_evidence_does_not_establish_nonexistent_feature():
    parent = _hit(1.6, ["index semantic similarity: 0.80 (writeDraft)"],
                  path="app/workflow.py", symbol="writeDraft", trust=0.36)
    callee = _hit(1.1, ["index semantic similarity: 0.80 (insertRow)",
                        "verified call from app/workflow.py:writeDraft"],
                  path="app/storage.py", symbol="insertRow", trust=0.26)
    assert assess_evidence([parent, callee], "does this project implement warp travel")["insufficient_evidence"]


def test_plausible_unrelated_semantic_hits_do_not_establish_a_workflow():
    query = "where are transactions created and saved"
    hits = [
        _hit(1.7, ["index semantic similarity: 0.85 (writeDraft)"],
             path="app/editor.py", symbol="writeDraft", trust=0.36),
        _hit(1.6, ["index semantic similarity: 0.83 (insertRow)"],
             path="app/storage.py", symbol="insertRow", trust=0.26),
        _hit(1.5, ["index semantic similarity: 0.81 (createPreview)"],
             path="app/preview.py", symbol="createPreview", trust=0.26),
    ]
    assert assess_evidence(hits, query)["insufficient_evidence"]


def test_verified_call_without_semantic_parent_is_not_complementary_evidence():
    query = "where are transactions created and saved"
    parent = _hit(1.6, ["keyword 'saved'"],
                  path="app/workflow.py", symbol="writeDraft", trust=0.36)
    callee = _hit(1.1, ["verified call from app/workflow.py:writeDraft"],
                  path="app/storage.py", symbol="insertRow", trust=0.26)
    assert assess_evidence([parent, callee], query)["insufficient_evidence"]


def test_below_threshold_stays_insufficient():
    r = assess_evidence(
        [_hit(0.1, ["keyword 'point'"], path="src/geometry/shapes.ts", symbol="Point", kind="class")],
        "Where is the application's entry point?",
    )
    assert r["insufficient_evidence"] is True
    assert "nothing relevant" in r["evidence_note"]


def test_sufficient_with_good_evidence():
    r = assess_evidence([FakeScored(score=0.8, trust_score=0.7)], "websocket")
    assert r["insufficient_evidence"] is False
    assert r["evidence_note"] == ""
    assert _label(r) == "high"


def test_entry_point_without_anchor_is_low_confidence():
    """Keyword hits, however many, do not answer an entry-point question."""
    hits = [
        _hit(3.5, ["keyword 'application'"], path="src/service.ts", symbol="load"),
        _hit(3.5, ["keyword 'application'"], path="src/service.ts", symbol="save"),
        _hit(3.3, ["keyword 'point'"], path="src/service.ts", symbol="audit"),
    ]
    assessment = assess_evidence(hits, "Where is the application's entry point?")
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"].startswith("Low confidence —")
    assert _label(assessment) == "low"


def test_entry_anchor_without_role_is_not_high_confidence():
    """A Rust or TypeScript filename anchor does not establish high confidence."""
    assessment = assess_evidence(
        [_hit(5.5, ["anchor: entry symbol"], path="src/main.rs", symbol="main")],
        "Where is the application's entry point?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"].startswith("Low confidence —")
    assert "was not established" in assessment["evidence_note"]
    assert "do not include" not in assessment["evidence_note"]
    assert _label(assessment) == "low"


def test_structural_root_is_high_confidence_without_filename_anchor():
    hit = _hit(8.0, ["anchor: root entry role"], path="app/cli.py", symbol="")
    hit.memory["metadata"]["entry_role"] = "root"
    hit.memory["metadata"]["entry_name"] = "desk"
    assessment = assess_evidence([hit], "Where is the application's entry point?")
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"] == ""
    assert _label(assessment) == "high"


def test_ambiguous_entries_stay_low_until_the_query_names_one():
    billing = _hit(5.0, ["anchor: ambiguous entry"], path="cmd/billing/main.go", symbol="")
    kitchen = _hit(5.0, ["anchor: ambiguous entry"], path="cmd/kitchen/main.go", symbol="")
    billing.memory["metadata"]["entry_role"] = "ambiguous"
    billing.memory["metadata"]["entry_name"] = "billing"
    kitchen.memory["metadata"]["entry_role"] = "ambiguous"
    kitchen.memory["metadata"]["entry_name"] = "kitchen"
    unnamed = assess_evidence([billing, kitchen], "Where is the application's entry point?")
    assert unnamed["insufficient_evidence"] is False
    assert "more than one" in unnamed["evidence_note"]
    assert _label(unnamed) == "low"
    named = assess_evidence([billing, kitchen], "Where is the billing entry point?")
    assert named["evidence_note"] == ""
    assert _label(named) == "high"


def test_computed_empty_role_with_basename_anchor_is_low():
    hit = _hit(4.0, ["anchor: application entry file"], path="src/main.rs", symbol="")
    hit.memory["metadata"]["entry_role"] = ""
    hit.memory["metadata"]["entry_name"] = ""
    assessment = assess_evidence([hit], "Where is the application's entry point?")
    assert assessment["insufficient_evidence"] is False
    assert "declared application entry point" in assessment["evidence_note"]
    assert _label(assessment) == "low"


def test_point_symbol_alone_does_not_answer_entry_point():
    assessment = assess_evidence(
        [
            _hit(
                2.8,
                ["keyword 'point'", "symbol name 'point'", "domain boost +0.8"],
                path="src/geometry/shapes.ts",
                symbol="Point",
                kind="class",
            )
        ],
        "Where is the application's entry point?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"].startswith("Low confidence —")
    assert "entry point" in assessment["evidence_note"]
    assert _label(assessment) == "low"


def test_repository_symbols_alone_are_low_confidence():
    assessment = assess_evidence(
        [
            _hit(
                3.8,
                ["keyword 'repository'", "symbol name 'repository'", "path match"],
                path="src/data/company-repository.ts",
                symbol="CompanyRepository",
                kind="interface",
            )
        ],
        "What does this repository do?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"].startswith("Low confidence —")
    assert _label(assessment) == "low"


def test_documentation_file_is_not_high_confidence_for_code_question():
    assessment = assess_evidence(
        [_hit(6.0, ["keyword 'server'", "path match"], path="README.md", symbol="")],
        "Where is the Server class defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert "low confidence" in assessment["evidence_note"].lower()
    assert _label(assessment) == "low"

    changelog = assess_evidence(
        [_hit(6.0, ["keyword 'retry'"], path="CHANGELOG.md", symbol="")],
        "How does retry choose the next delay?",
    )
    assert changelog["insufficient_evidence"] is False
    assert _label(changelog) == "low"

    asked = assess_evidence(
        [_hit(6.0, ["keyword 'readme'"], path="README.md", symbol="")],
        "What does the README say about installation?",
    )
    assert asked["insufficient_evidence"] is False
    assert _label(asked) == "high"


def test_short_symbol_in_index_is_not_abstained_on_borderline_trust():
    query = "Where is the Ky class defined?"
    assessment = assess_evidence(
        [
            _hit(
                2.2,
                ["symbol name 'Ky'", "keyword 'ky'"],
                path="lib/ky.rb",
                symbol="Ky",
                kind="class",
                trust=0.40,
            )
        ],
        query,
    )
    assert assessment["insufficient_evidence"] is False
    from packages.retrieval.index_ranking import classify_structural_intent

    assert classify_structural_intent(query) == "symbol_definition"


def test_repository_overview_anchor_permits_high_confidence():
    assessment = assess_evidence(
        [_hit(6.0, ["anchor: repository overview"], path="README.md", symbol="")],
        "What does this repository do?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"] == ""
    assert _label(assessment) == "high"


def test_model_definition_question_is_high_without_migration():
    assessment = assess_evidence(
        [
            _hit(
                6.2,
                ["keyword 'document'", "symbol name 'document'", "symbol name 'commercial'"],
                path="src/documents/model.ts",
                symbol="CommercialDocument",
                kind="interface",
            )
        ],
        "Where is the CommercialDocument model defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"] == ""
    assert _label(assessment) == "high"


def test_model_question_without_definition_is_low_confidence():
    assessment = assess_evidence(
        [
            _hit(
                4.0,
                ["keyword 'document'", "path match"],
                path="src/documents/service.ts",
                symbol="loadDocument",
                kind="function",
            )
        ],
        "Where is the document model defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"].startswith("Low confidence —")
    assert "model definition" in assessment["evidence_note"]
    assert _label(assessment) == "low"


def test_database_schema_question_with_migration_anchor_is_high():
    assessment = assess_evidence(
        [
            _hit(
                6.0,
                ["keyword 'document'", "symbol name 'document'", "anchor: schema migration"],
                path="migrations/0001_documents.sql",
                symbol="documents",
                kind="function",
            )
        ],
        "Where is the documents database schema defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"] == ""
    assert _label(assessment) == "high"


def test_object_schema_question_does_not_require_a_migration():
    assessment = assess_evidence(
        [
            _hit(
                6.2,
                ["keyword 'document'", "symbol name 'document'"],
                path="src/documents/model.ts",
                symbol="CommercialDocument",
                kind="interface",
            )
        ],
        "Where is the primary commercial-document object/schema defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"] == ""
    assert _label(assessment) == "high"


def test_model_and_migration_question_is_partial_without_both():
    model = _hit(
        6.2,
        ["keyword 'document'", "symbol name 'document'"],
        path="src/documents/model.ts",
        symbol="CommercialDocument",
        kind="interface",
    )
    assessment = assess_evidence(
        [model],
        "Where is the document model and the database migration defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"].startswith("Low confidence —")
    assert "migration" in assessment["evidence_note"]
    assert _label(assessment) == "low"

    complete = assess_evidence(
        [
            model,
            _hit(
                6.0,
                ["keyword 'document'", "anchor: schema migration"],
                path="migrations/0001_documents.sql",
                symbol="documents",
            ),
        ],
        "Where is the document model and the database migration defined?",
    )
    assert complete["insufficient_evidence"] is False
    assert complete["evidence_note"] == ""
    assert _label(complete) == "high"


def test_database_schema_question_with_only_a_model_is_partial():
    assessment = assess_evidence(
        [
            _hit(
                6.2,
                ["keyword 'document'", "symbol name 'document'"],
                path="src/documents/model.ts",
                symbol="CommercialDocument",
                kind="interface",
            )
        ],
        "Where is the documents database schema defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"].startswith("Low confidence —")
    assert "migration" in assessment["evidence_note"]
    assert _label(assessment) == "low"


def test_low_trust_only_source():
    r = assess_evidence(
        [FakeScored(score=0.5, trust_score=0.48, trust_reasons=["Low confidence — only available source"])],
        "auth",
    )
    assert r["insufficient_evidence"] is False
    assert "Low confidence" in r["evidence_note"]


def test_trust_below_abstention_threshold_abstains():
    r = assess_evidence(
        [FakeScored(score=0.5, trust_score=0.2, reasons=["keyword 'auth'"])],
        "auth",
    )
    assert r["insufficient_evidence"] is True
    assert "evidence threshold" in r["evidence_note"]


def test_negative_query_abstains_without_strong_evidence():
    r = assess_evidence(
        [FakeScored(score=2.0, trust_score=0.825, reasons=["keyword 'key'"])],
        "Where is the API key stored?",
    )
    assert r["insufficient_evidence"] is True
    assert "does not match" in r["evidence_note"]


def test_strong_positive_does_not_abstain():
    r = assess_evidence(
        [
            _hit(
                6.0,
                ["keyword 'websocket'", "symbol name 'websocket'"],
                path="src/net/websocket.ts",
                symbol="websocket",
                trust=0.7,
            )
        ],
        "websocket",
    )
    assert r["insufficient_evidence"] is False
    assert r["evidence_note"] == ""


def test_absence_query_abstains_and_drops_the_file_list():
    hits = [
        _hit(4.2, ["keyword 'include'"], path="src/theme.ts", symbol="Theme"),
        _hit(4.0, ["keyword 'operator'"], path="docs/deploy.md", symbol="notes"),
    ]
    query = "Does Nextra include a Kubernetes operator?"
    assessment = assess_evidence(hits, query)
    assert assessment["insufficient_evidence"] is True
    assert "does not match" in assessment["evidence_note"]
    from packages.context.retrieval import answered_hits

    assert answered_hits(hits, query) == []


def test_flat_unrecognized_list_abstains():
    hits = [
        _hit(2.0, ["keyword 'billing'"], path="src/theme.ts", symbol="Theme"),
        _hit(1.9, ["keyword 'webhook'"], path="docs/readme.md", symbol="notes"),
    ]
    assessment = assess_evidence(hits, "Where is the billing webhook?")
    assert assessment["insufficient_evidence"] is True


def test_exact_agreement_boundary_abstains_without_savings(tmp_path, monkeypatch):
    """Path-only agreement is exactly 0.55. That boundary abstains and records nothing."""
    monkeypatch.setenv("OVERHAUST_METER_PATH", str(tmp_path / "meter.json"))
    hits = [
        _hit(3.4, ["keyword 'billing'"], path="src/billing/client.ts", symbol="load"),
        _hit(3.1, ["keyword 'retry'"], path="src/billing/client.ts", symbol="save"),
    ]
    query = "Does the billing client include a retry?"
    assessment = assess_evidence(hits, query)
    assert assessment["insufficient_evidence"] is True
    assert "does not match" in assessment["evidence_note"]
    from packages.context.retrieval import answered_hits
    from packages.meter.savings import meter_state, record_context_savings

    assert answered_hits(hits, query) == []
    before = meter_state()["tokens_saved"]
    record_context_savings(context_text="snippet " * 400, files_count=2, insufficient=True)
    assert meter_state()["tokens_saved"] == before


def test_trust_at_exact_threshold_abstains():
    r = assess_evidence(
        [FakeScored(score=0.5, trust_score=0.40, reasons=["keyword 'auth'"])],
        "auth",
    )
    assert r["insufficient_evidence"] is True
    assert "evidence threshold" in r["evidence_note"]


def test_verified_ambiguous_entries_pass_the_trust_floor():
    """Several real launchers are ambiguous evidence, not missing evidence."""
    hits = [
        _hit(
            5.5,
            ["anchor: entry supporting file"],
            path="desk.py",
            symbol="open_desk",
            trust=0.39,
            entry_role="ambiguous",
        ),
        _hit(
            5.5,
            ["anchor: entry supporting file"],
            path="harbor.py",
            symbol="open_harbor",
            trust=0.39,
            entry_role="ambiguous",
        ),
    ]
    assessment = assess_evidence(hits, "Where does this application start?")
    assert assessment["insufficient_evidence"] is False
    assert "more than one application entry" in assessment["evidence_note"]
    assert _label(assessment) == "low"


def test_existence_delivers_when_one_file_covers_two_terms():
    hits = [
        _hit(2.8, ["keyword 'message'"], path="src/courier.py", symbol="MessageCourier", kind="class"),
        FakeScored(
            score=1.5,
            trust_score=0.3,
            reasons=["keyword 'message'"],
            memory={
                "content": "File src/courier.py defines MessageCourier, deliver",
                "metadata": {"file_path": "src/courier.py", "symbol_name": ""},
            },
        ),
    ]
    assessment = assess_evidence(hits, "Does this project include a message delivery service?")
    assert assessment["insufficient_evidence"] is False


def test_existence_abstains_when_generic_words_are_split_across_files():
    hits = [
        _hit(3.8, ["keyword 'delivery'"], path="src/delivery_terms.py", symbol="describe_delivery"),
        _hit(3.8, ["keyword 'message'"], path="src/message_notes.py", symbol="describe_message"),
        _hit(3.8, ["keyword 'service'"], path="src/service_glossary.py", symbol="describe_service"),
    ]
    assessment = assess_evidence(hits, "Does this project include a message delivery service?")
    assert assessment["insufficient_evidence"] is True
    assert "does not match" in assessment["evidence_note"]


def test_existence_delivers_a_single_word_component():
    assessment = assess_evidence(
        [_hit(3.8, ["keyword 'ledger'"], path="src/ledger.py", symbol="Ledger", kind="class")],
        "Does this project include a Ledger?",
    )
    assert assessment["insufficient_evidence"] is False


def test_existence_delivers_an_exact_symbol_with_extra_wording():
    assessment = assess_evidence(
        [_hit(2.5, ["keyword 'parcel'"], path="src/parcels.py", symbol="ParcelHandover", kind="class")],
        "Does this project include the ParcelHandover component?",
    )
    assert assessment["insufficient_evidence"] is False


def test_existence_abstains_when_one_symbol_only_contains_the_words():
    assessment = assess_evidence(
        [_hit(5.0, ["keyword 'message'", "keyword 'delivery'"], path="src/notes.py", symbol="message_delivery_glossary")],
        "Does this project include a message delivery service?",
    )
    assert assessment["insufficient_evidence"] is True


def test_existence_delivers_when_the_operation_is_imported():
    hits = [
        _hit(2.8, ["keyword 'message'"], path="src/courier.py", symbol="MessageCourier", kind="class"),
    ]
    hits[0].memory["metadata"]["imported_symbols"] = ["deliver"]
    assessment = assess_evidence(hits, "Does this project include a message delivery service?")
    assert assessment["insufficient_evidence"] is False


def test_unique_launcher_passes_the_trust_floor():
    assessment = assess_evidence(
        [_hit(5.5, ["anchor: entry supporting file"], path="desk.py", symbol="open_desk", trust=0.39, entry_role="root")],
        "Where does this application start?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"] == ""
    assert _label(assessment) == "high"


def test_generated_subject_token_is_not_a_partial_match():
    assessment = assess_evidence(
        [_hit(8.0, ["keyword 'manifest'"], path="src/manifest.ts", symbol="generateManifest", kind="function")],
        "Where is the manifest generated?",
    )
    assert assessment["insufficient_evidence"] is False
    assert assessment["evidence_note"] == ""
    assert _label(assessment) == "high"


def test_short_token_inside_a_longer_word_stays_low():
    assessment = assess_evidence(
        [_hit(4.0, ["keyword 'cat'"], path="src/decoy.ts", symbol="categoryHelper", kind="function")],
        "Where is the cat generated?",
    )
    assert _label(assessment) != "high"


def test_entry_role_does_not_answer_a_missing_symbol():
    assessment = assess_evidence(
        [_hit(5.5, ["anchor: entry supporting file"], path="desk.py", symbol="open_desk", trust=0.39, entry_role="root")],
        "Where is PhantomRouter defined?",
    )
    assert assessment["insufficient_evidence"] is True


def test_entry_role_does_not_prove_an_absent_feature():
    assessment = assess_evidence(
        [_hit(5.5, ["anchor: entry supporting file"], path="desk.py", symbol="open_desk", trust=0.9, entry_role="root")],
        "Does this project include a message delivery service?",
    )
    assert assessment["insufficient_evidence"] is True


def test_substring_is_not_an_exact_definition():
    assessment = assess_evidence(
        [_hit(10.0, ["keyword 'harbor'"], path="src/harbor_ledger.py", symbol="HarborLedger", kind="class")],
        "Where is Harbor defined?",
    )
    assert assessment["insufficient_evidence"] is False
    assert "matching definition" in assessment["evidence_note"]
    assert _label(assessment) == "low"


def test_trust_at_exact_sufficient_boundary_abstains():
    r = assess_evidence(
        [FakeScored(score=0.8, trust_score=0.55, reasons=["keyword 'auth'"])],
        "auth",
    )
    assert r["insufficient_evidence"] is True
