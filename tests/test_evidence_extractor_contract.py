"""Contract tests for the deterministic, source-grounded evidence extractor."""

from types import SimpleNamespace

from app.services.evidence_extractor import EvidenceExtractor


def _authority(*, role="union_supporting", quote="Employees receive notice.", chunk_text=None):
    return {
        "source_id": "contract",
        "source_document_id": 12,
        "source_chunk_id": 34,
        "article_or_section": "Section 4",
        "document_name": "Agreement",
        "document_type": "CONTRACT",
        "page": 3,
        "chunk_index": 7,
        "role": role,
        "direct_quote": quote,
        "legal_issue": "Notice requirement",
        "why_it_matters": "Supports grievance claim",
        "chunk": SimpleNamespace(text=quote if chunk_text is None else chunk_text),
    }


def test_extract_evidence_uses_existing_authority_without_model_call():
    authority = _authority()
    assert EvidenceExtractor.extract_evidence(
        question="What are the notice requirements?",
        ranked_authorities=[authority],
        issue_analysis={"primary_issue": "Notice"},
    ) == [
        {
            "source_id": "contract",
            "source_document_id": 12,
            "source_chunk_id": 34,
            "article_or_section": "Section 4",
            "document_name": "Agreement",
            "document_type": "CONTRACT",
            "page": 3,
            "chunk": 7,
            "authority_role": "union_supporting",
            "direct_quote": "Employees receive notice.",
            "what_it_supports": "Notice requirement",
            "how_to_use": "Supports grievance claim",
        }
    ]


def test_extract_evidence_skips_invalid_or_non_supporting_and_duplicate_authorities():
    valid = _authority()
    assert EvidenceExtractor.extract_evidence(
        question="Notice",
        ranked_authorities=[
            valid,
            dict(valid),
            _authority(role="management_limiting"),
            _authority(quote="Different text.", chunk_text="Employees receive notice."),
        ],
    ) == EvidenceExtractor.extract_evidence("Notice", [valid])


def test_extract_evidence_rejects_long_quote_with_only_matching_prefix():
    source = "Employees must receive written notice before scheduling changes."
    forged = source[:44] + " but management may ignore the deadline."
    assert forged[:40] == source[:40]
    assert EvidenceExtractor.extract_evidence(
        question="Notice",
        ranked_authorities=[_authority(quote=forged, chunk_text=source)],
    ) == []
