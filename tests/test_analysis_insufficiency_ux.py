"""Steward-facing Analysis insufficiency copy and leakage guards."""

from app.services.analysis_insufficiency import (
    INTERNAL_DIAGNOSTIC_IDS,
    already_known,
    build_steward_insufficiency,
    contains_internal_diagnostic_id,
    steward_visible_text,
)
from app.services.narrative_generator import NarrativeGenerator
from app.services.report_builder import ReportBuilder


def test_missing_facts_are_human_readable_and_dynamic():
    payload = build_steward_insufficiency(
        issue_analysis={
            "facts_needed": [
                "Why management said the employee was being walked out",
                "Whether a suspension was issued",
            ],
            "information_sought": ["Discipline notice"],
        },
        initial_question="The employee was walked out of the building.",
        case_title="Walkout concern",
        known_facts={},
        messages=[],
        assets=[],
        retrieval_gaps={},
    )
    text = steward_visible_text(payload)
    assert payload["information_still_needed"]
    assert "Discipline notice" in payload["evidence_that_would_help"]
    joined = " ".join(payload["information_still_needed"]).lower()
    assert "reason" in joined or "walked out" in joined or "suspension" in joined
    assert contains_internal_diagnostic_id(text) is False


def test_known_case_memory_fact_is_not_requested_again():
    payload = build_steward_insufficiency(
        issue_analysis={"facts_needed": ["The incident date", "Management's stated reason"]},
        known_facts={"incident_date": "March 12, 2026"},
        case_memory={
            "facts": {"incident_date": "March 12, 2026"},
            "identity_and_facts": {"date": "March 12, 2026"},
        },
        initial_question="Employee was walked out on March 12, 2026.",
        messages=[],
        assets=[],
        retrieval_gaps={},
    )
    joined = " ".join(payload["information_still_needed"]).lower()
    assert "march 12" not in joined
    assert already_known("The incident date", "incident_date: March 12, 2026")


def test_durable_conversation_fact_is_not_requested_again():
    payload = build_steward_insufficiency(
        issue_analysis={"facts_needed": ["What reason did management give?"]},
        messages=[
            {
                "role": "user",
                "content": "Management's stated reason was an alleged safety argument.",
            }
        ],
        initial_question="Walkout from the workroom.",
        known_facts={},
        assets=[],
        retrieval_gaps={},
    )
    joined = " ".join(payload["information_still_needed"]).lower()
    assert "what reason did management give" not in joined
    assert "stated reason" not in joined


def test_existing_evidence_is_not_requested_generically_again():
    payload = build_steward_insufficiency(
        issue_analysis={"facts_needed": ["discipline notice"]},
        assets=[{"original_filename": "discipline_notice.pdf", "category": "uploaded_document"}],
        initial_question="Discipline was issued.",
        known_facts={},
        messages=[],
        retrieval_gaps={},
    )
    assert payload["evidence_that_would_help"] == []


def test_authority_gap_only_does_not_invent_case_fact_questions():
    payload = build_steward_insufficiency(
        issue_analysis={"facts_needed": []},
        known_facts={
            "employee": "Alex Rivera",
            "action": "overtime bypass on Tour 2",
            "date": "April 3, 2026",
            "location": "Main plant",
            "reason": "supervisor said the junior employee was already trained",
        },
        initial_question="Overtime was given to a junior employee on April 3, 2026 at the Main plant.",
        messages=[
            {
                "role": "user",
                "content": "Alex Rivera was skipped for overtime. Management said the junior employee was already trained.",
            }
        ],
        assets=[],
        retrieval_gaps={
            "missing_source_types": ["LMOU"],
            "unindexed_sources_requested": ["LMOU"],
            "issues_without_supporting_authority": [],
        },
    )
    assert payload["information_still_needed"] == []
    assert payload["authority_status"]
    assert "missing_source_types" not in payload["authority_status"]
    assert "indexed" not in payload["authority_status"].lower()
    assert payload["summary"].startswith("The case facts are available")
    assert payload["next_steps"] == ""
    assert contains_internal_diagnostic_id(steward_visible_text(payload)) is False


def test_case_gap_and_authority_gap_are_separated():
    payload = build_steward_insufficiency(
        issue_analysis={"facts_needed": ["What occurred before the walkout?"]},
        initial_question="The employee was walked out.",
        known_facts={},
        messages=[],
        assets=[],
        retrieval_gaps={
            "missing_source_types": ["ELM"],
            "authority_topics_unavailable_in_index": ["investigatory_union_representation"],
        },
    )
    assert payload["information_still_needed"]
    assert payload["authority_status"]
    assert payload["authority_status"].startswith("GrievanceHub also has not identified")
    text = steward_visible_text(payload)
    assert payload["summary"].startswith("There isn't enough information")
    for identifier in INTERNAL_DIAGNOSTIC_IDS:
        assert identifier not in text


def test_successful_reports_adapt_to_different_case_facts():
    overtime = ReportBuilder.build_report(
        question="Was overtime equitably assigned on Tour 2?",
        legal_issues={
            "primary_issue": "Overtime rotation",
            "grievability": "Possibly Grievable",
            "missing_facts": ["Overtime desired list"],
            "secondary_issues": [],
            "likely_violations": [
                {"article_or_section": "Article 8", "issue": "Overtime distribution"}
            ],
        },
        evidence_items=[
            {
                "article_or_section": "Article 8",
                "document_name": "National Agreement",
                "document_type": "CONTRACT",
                "direct_quote": "Overtime shall be distributed equitably.",
                "what_it_supports": "Equitable overtime duty",
            }
        ],
        ranked_authorities=[
            {
                "role": "union_supporting",
                "relevance_score": 90,
                "article_or_section": "Article 8",
                "document_name": "National Agreement",
                "document_type": "CONTRACT",
                "page": 12,
                "chunk_index": 1,
                "direct_quote": "Overtime shall be distributed equitably.",
                "why_it_matters": "Addresses overtime distribution.",
                "legal_issue": "Overtime distribution",
                "authority_type": "union-supporting",
            }
        ],
        case_context={"case_title": "Tour 2 overtime"},
        known_facts=["Tour 2 overtime bypass"],
        retrieval_gaps={},
    )
    placement = ReportBuilder.build_report(
        question="Was the emergency placement supported by just cause?",
        legal_issues={
            "primary_issue": "Emergency placement",
            "grievability": "Not Enough Information",
            "missing_facts": ["Emergency placement notice"],
            "secondary_issues": [],
            "likely_violations": [
                {"article_or_section": "Article 16", "issue": "Just cause discipline"}
            ],
        },
        evidence_items=[],
        ranked_authorities=[],
        case_context={"case_title": "Emergency placement"},
        known_facts=["Employee was walked out"],
        retrieval_gaps={"missing_source_types": ["ELM"]},
    )

    assert "Tour 2" in overtime["your_question"]
    assert "emergency placement" in placement["your_question"].lower()
    overtime_text = overtime["your_question"] + overtime["quick_assessment"]["summary"]
    placement_text = placement["your_question"] + placement["quick_assessment"]["summary"]
    assert overtime["your_question"] != placement["your_question"]
    assert "Article 16" not in overtime_text
    assert "Article 8" not in placement_text
    assert contains_internal_diagnostic_id(
        overtime["quick_assessment"]["why"] + " ".join(overtime["limitations"]["caveats"])
    ) is False
    assert contains_internal_diagnostic_id(
        placement["quick_assessment"]["why"] + " ".join(placement["limitations"]["caveats"])
    ) is False


def test_limitations_do_not_embed_internal_identifiers():
    limitations = NarrativeGenerator.build_limitations(
        legal_issues={"missing_facts": ["Whether leave was paid"]},
        issue_analysis={"facts_needed": ["Approval letter"]},
        retrieval_gaps={
            "missing_source_types": ["ELM"],
            "facts_still_needed": ["x"],
            "source_coverage_audit": [{"source_type": "ELM", "final_disposition": "not_searched"}],
            "unindexed_sources_requested": ["LMOU"],
        },
        known_facts=["Leave was requested"],
    )
    blob = " ".join(limitations["caveats"]) + " ".join(limitations["missing_facts"])
    for identifier in INTERNAL_DIAGNOSTIC_IDS:
        assert identifier not in blob
    assert "Approval letter" in limitations["evidence_needed"]
    assert "Whether leave was paid" in limitations["missing_facts"]
