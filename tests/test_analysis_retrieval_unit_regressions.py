"""Unit-level analysis and retrieval regressions.

These use fakes and MagicMock sessions only; they make no database, network
or model calls.
"""

from app.services import retrieval_acquisition

from app.services import authority_ranking_policy, retrieval_pool

from app.services import case_repository
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.authority_ranker import AuthorityRanker
from app.services.case_service import CaseService
from app.services.knowledge_retrieval_service import KnowledgeRetrievalService
from app.services.named_authority import NamedAuthorityHit, NamedAuthorityResult
from app.services.relevance_utils import RetrievedChunk
from app.services.report_builder import ReportBuilder


def _chunk(
    *,
    chunk_id: int,
    document_id: int,
    source_type: str,
    text: str,
    page: int = 1,
):
    document = SimpleNamespace(
        id=document_id,
        source_id=f"source-{document_id}",
        name=f"{source_type} source",
        source_type=source_type,
    )
    return SimpleNamespace(
        id=chunk_id,
        source_document_id=document_id,
        source_document=document,
        page_number=page,
        chunk_index=chunk_id,
        text=text,
        section_label=None,
        chunk_metadata={},
    )


def test_structured_report_has_issue_sections_and_deduplicated_citations():
    authority = {
        "role": "union_supporting",
        "relevance_score": 90,
        "keyword_overlap": 0.8,
        "legal_issue": "Overtime assignment",
        "article_or_section": "Overtime distribution",
        "authority_type": "Union-Supporting",
        "direct_quote": "Overtime opportunities shall be distributed equitably.",
        "why_it_matters": "Controls distribution of overtime opportunities.",
        "document_name": "National Agreement",
        "document_type": "CONTRACT",
        "page": 22,
        "chunk_index": 4,
        "source_document_id": 10,
        "source_chunk_id": 104,
    }
    report = ReportBuilder.build_report(
        question="Management skipped a senior employee for overtime.",
        legal_issues={
            "primary_issue": "Overtime assignment",
            "missing_facts": ["Exact overtime hours"],
            "issue_analyses": [
                {
                    "issue": "Overtime assignment",
                    "known_facts": ["A senior employee was skipped."],
                    "applicable_authority": "Overtime distribution",
                    "effect": "The assignment must be compared with the governing rule.",
                    "union_support": "The employee was skipped despite being available.",
                    "management_limiting": "",
                    "unresolved_questions": ["Exact overtime hours"],
                    "practical_consequence": (
                        "Analyze this issue on its own authority. "
                        "A finding elsewhere does not resolve it."
                    ),
                    "research_disposition": "authority_found",
                }
            ],
        },
        evidence_items=[],
        ranked_authorities=[authority, dict(authority)],
        issue_analysis={"primary_issue": "Overtime assignment"},
        known_facts=["A senior employee was skipped."],
    )

    detailed = report["detailed_analysis"]
    assert len(detailed["issues"]) == 1
    assert detailed["issues"][0]["heading"] == "Overtime assignment"
    assert "analyze this issue" not in str(detailed).casefold()
    assert len(report["supporting_authority_citations"]) == 1
    assert "mandatory retrieval obligation" not in str(report).casefold()


def test_just_cause_protection_is_not_management_limiting():
    assert authority_ranking_policy.is_just_cause_protection(
        "No employee may be disciplined or discharged except for just cause."
    )
    assert not authority_ranking_policy.is_just_cause_protection(
        "Management retains the right to direct employees."
    )


def test_grounded_contract_cim_cross_reference_is_bounded_and_tagged():
    origin_chunk = _chunk(
        chunk_id=1,
        document_id=1,
        source_type="CIM",
        text="This interpretation applies Article 8.5 to overtime distribution.",
    )
    origin = RetrievedChunk(
        chunk=origin_chunk,
        combined_score=0.9,
        retrieval_metadata={"matched_issue_ids": ["issue-overtime"]},
    )
    contract_chunk = _chunk(
        chunk_id=2,
        document_id=2,
        source_type="CONTRACT",
        text="Article 8.5 Overtime opportunities shall be distributed equitably.",
    )

    def fake_retrieve(_db, provisions, _authorization, **kwargs):
        assert kwargs["source_types"] == ("CONTRACT",)
        provision = provisions[0]
        retrieved = RetrievedChunk(
            chunk=contract_chunk,
            combined_score=0.55,
            retrieval_metadata={},
        )
        return NamedAuthorityResult(
            hits=[
                NamedAuthorityHit(
                    provision=provision,
                    retrieved=retrieved,
                    source_type="CONTRACT",
                )
            ],
            gaps=[],
        )

    pools = {"issue-overtime": [origin]}
    with patch(
        "app.services.named_authority.retrieve_named_provisions",
        side_effect=fake_retrieve,
    ) as retrieve:
        result = retrieval_acquisition.merge_grounded_cross_references(
            MagicMock(),
            pools,
            [],
            MagicMock(),
            max_follow_ups=2,
        )

    assert retrieve.call_count == 1
    assert len(result["obligations"]) == 1
    followed = pools["grounded_cross_references"][0]
    assert followed.retrieval_metadata["retrieval_relationship"] == (
        "grounded_cross_reference"
    )
    assert followed.retrieval_metadata["matched_issue_ids"] == ["issue-overtime"]


def test_embedding_cache_primes_unique_queries_once():
    cache: dict[str, list[float]] = {}
    budget = {"embedding_calls": 0, "provider_calls": 0, "candidate_chunks": 0}

    with patch(
        "app.services.embedding_service.EmbeddingService.create_embedding",
        side_effect=lambda text: [float(len(text))],
    ) as create:
        retrieval_acquisition.prime_embedding_cache(
            ["overtime", "records", "overtime", "safety"],
            cache,
            budget,
            max_workers=2,
        )

    assert create.call_count == 3
    assert budget["embedding_calls"] == 3
    assert set(cache) == {"overtime", "records", "safety"}


def test_provider_result_cache_reuses_identical_query_without_dropping_issue():
    chunk = _chunk(
        chunk_id=91,
        document_id=19,
        source_type="CONTRACT",
        text=(
            "Management must provide the union requested records that are "
            "relevant to investigating and processing a grievance."
        ),
    )
    provider = MagicMock(source_type="CONTRACT")
    provider.search.return_value = [(chunk, 0.1)]
    cache: dict[str, list[float]] = {}
    budget = {"embedding_calls": 0, "provider_calls": 0, "candidate_chunks": 0}

    with (
        patch.object(retrieval_acquisition, 'PROVIDERS', [provider]),
        patch.object(
            retrieval_pool,
            "score_chunk_match",
            return_value=0.9,
        ),
        patch(
            "app.services.embedding_service.EmbeddingService.create_embedding",
            return_value=[0.5],
        ),
    ):
        first = retrieval_acquisition.retrieve_queries_into_pool(
            MagicMock(),
            ["requested records"],
            4,
            issue={"issue_id": "information-one"},
            embedding_cache=cache,
            budget=budget,
        )
        second = retrieval_acquisition.retrieve_queries_into_pool(
            MagicMock(),
            ["requested records"],
            4,
            issue={"issue_id": "information-two"},
            embedding_cache=cache,
            budget=budget,
        )

    assert provider.search.call_count == 1
    assert budget["embedding_calls"] == 1
    assert budget["provider_calls"] == 1
    assert budget["_provider_cache_hits"] == 1
    assert next(iter(first.values())).retrieval_metadata["matched_issue_ids"] == [
        "information-one"
    ]
    assert next(iter(second.values())).retrieval_metadata["matched_issue_ids"] == [
        "information-two"
    ]


def test_case_number_update_preserves_internal_uuid():
    case = SimpleNamespace(
        case_uuid="00000000-0000-4000-8000-000000000919",
        case_number=None,
        status="open",
        updated_at=None,
    )
    db = MagicMock()
    with patch.object(case_repository, "_get_case_row", return_value=case):
        updated = CaseService.update_case_number(
            db,
            case.case_uuid,
            " LOCAL-2026-44 ",
        )

    assert updated.case_number == "LOCAL-2026-44"
    assert updated.case_uuid == "00000000-0000-4000-8000-000000000919"
    db.commit.assert_called_once()
