"""Budget and N+1 regression tests for legacy/migrated retrieval paths."""

from __future__ import annotations

import pytest

from app.services import retrieval_acquisition

from app.services import retrieval_pool

from app.services import chat_source_retrieval

from app.services import case_context_values, case_repository
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.retrieval_config import (
    LEGACY_MAX_DECOMPOSED_ISSUES,
    LEGACY_MAX_PROVIDER_CALLS,
    LEGACY_MAX_QUERIES_PER_ISSUE,
    LEGACY_MAX_TOTAL_EMBEDDING_CALLS,
)
from app.services.ai_model_gateway import AIProviderError
from app.services.embedding_service import EmbeddingService
from app.services.knowledge_retrieval_service import KnowledgeRetrievalService
from app.services.retrieval.base_agent import SqlVectorRetrievalAgent
from app.services.retrieval.models import AgentRetrievalResult, RetrievalAuthorizationContext
from tests.test_chat_source_retrieval import _orchestration
from app.services.follow_up_chat_service import FollowUpChatService


AUTH = RetrievalAuthorizationContext.global_corpus(principal_id="budget-test")
EMBEDDING = [0.0] * 1536


class CountingProvider:
    def __init__(self, source_type: str):
        self.source_type = source_type
        self.calls = 0

    def search(self, db, query_embedding, limit=5, *, authorization=None):
        self.calls += 1
        return []


def test_identical_expanded_queries_reuse_one_embedding_per_request():
    provider = CountingProvider("CONTRACT")
    create_calls = {"n": 0}

    def fake_embed(text):
        create_calls["n"] += 1
        return EMBEDDING

    with (
        patch.object(
            retrieval_acquisition,
            'PROVIDERS',
            [provider],
        ),
        patch.object(EmbeddingService, "create_embedding", side_effect=fake_embed),
    ):
        retrieval_acquisition.retrieve_queries_into_pool(
            MagicMock(),
            queries=["same query", "same query", "same query"],
            limit_per_source=2,
            authorization=AUTH,
        )

    assert create_calls["n"] == 1
    assert provider.calls == 1


def test_per_issue_query_and_provider_budgets_are_enforced():
    provider = CountingProvider("CONTRACT")
    create_calls = {"n": 0}

    def fake_embed(text):
        create_calls["n"] += 1
        return EMBEDDING

    oversized = [f"query-{index}" for index in range(LEGACY_MAX_QUERIES_PER_ISSUE + 10)]
    budget = {
        "embedding_calls": 0,
        "provider_calls": 0,
        "candidate_chunks": 0,
    }
    with (
        patch.object(retrieval_acquisition, 'PROVIDERS', [provider]),
        patch.object(EmbeddingService, "create_embedding", side_effect=fake_embed),
    ):
        retrieval_acquisition.retrieve_queries_into_pool(
            MagicMock(),
            queries=oversized,
            limit_per_source=2,
            authorization=AUTH,
            budget=budget,
        )

    assert create_calls["n"] == LEGACY_MAX_QUERIES_PER_ISSUE
    assert budget["embedding_calls"] == LEGACY_MAX_QUERIES_PER_ISSUE
    assert budget["provider_calls"] == LEGACY_MAX_QUERIES_PER_ISSUE
    assert budget["provider_calls"] <= LEGACY_MAX_PROVIDER_CALLS
    assert budget["embedding_calls"] <= LEGACY_MAX_TOTAL_EMBEDDING_CALLS


def test_search_all_caps_decomposed_issues_and_returns_budget():
    issues = [
        {
            "issue_id": f"issue-{index}",
            "issue_type": "legal",
            "issue": f"Issue {index}",
        }
        for index in range(LEGACY_MAX_DECOMPOSED_ISSUES + 5)
    ]
    analysis = {
        "dispute_frame": {},
        "decomposed_issues": issues,
    }

    with (
        patch(
            "app.services.legal_issue_analyzer.LegalIssueAnalyzer.analyze",
            return_value=analysis,
        ),
        patch(
            "app.services.knowledge_retrieval_service.build_search_queries",
            return_value=["expanded"],
        ),
        patch(
            "app.services.knowledge_retrieval_service.collect_decomposed_issues",
            return_value=issues,
        ),
        patch(
            "app.services.knowledge_retrieval_service.extract_issue_keywords",
            return_value=["leave"],
        ),
        patch(
            "app.services.knowledge_retrieval_service.build_queries_for_issue",
            return_value=["leave query"],
        ),
        patch.object(
            retrieval_acquisition,
            'retrieve_queries_into_pool',
            return_value={},
        ) as mock_pool,
        patch.object(
            retrieval_acquisition,
            'get_indexed_source_types',
            return_value={"CONTRACT"},
        ),
        patch.object(
            KnowledgeRetrievalService,
            "_backfill_empty_issue_pools",
        ),
        patch.object(
            KnowledgeRetrievalService,
            "_backfill_missing_source_types",
            return_value=[],
        ),
        patch.object(
            KnowledgeRetrievalService,
            "_supplement_contract_leave_commitment_pool",
        ),
        patch(
            "app.services.retrieval_pool.merge_issue_retrieval_pools",
            return_value=([], {}),
        ),
    ):
        payload = KnowledgeRetrievalService.search_all(
            MagicMock(),
            "annual leave cancellation",
            AUTH,
            limit_per_source=3,
        )

    assert len(payload["decomposed_issues"]) == LEGACY_MAX_DECOMPOSED_ISSUES
    assert mock_pool.call_count >= 1
    assert payload["retrieval_budget"]["max_embedding_calls"] == (
        LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    )


def test_provider_defaults_to_global_organization_filter():
    from app.services.providers.contract_provider import ContractProvider

    sql = str(ContractProvider()._eligible_chunk_ids_selectable(authorization=None))
    assert "organization_id" in sql.lower() or "IS NULL" in sql


def test_follow_up_chat_uses_internal_orchestrator_helper():
    with patch.object(
        KnowledgeRetrievalService,
        "retrieve_global_corpus_internal",
        return_value=_orchestration(text="supervisor guidance text"),
    ) as mock_retrieve:
        result = chat_source_retrieval.retrieve_indexed_source_passages(
            MagicMock(),
            "How should a supervisor conduct a Step 1 meeting?",
        )
    assert mock_retrieve.call_args.kwargs["principal_id"] == "follow-up-chat-internal"
    assert result["retrieval_status"] == "ok"
    assert result["retrieved_source_passages"][0]["content_trust"] == (
        "untrusted_evidence"
    )


def test_case_preview_uses_explicit_internal_search_helper():
    from app.services.case_service import CaseService

    case = SimpleNamespace(
        known_facts={"fact": "value"},
        initial_question="leave",
        title="Case",
        user_name="A",
        local_number="300",
        messages=[],
        report_versions=[],
    )
    with (
        patch.object(case_repository, "get_case", return_value=case),
        patch.object(case_context_values, "build_analysis_question", return_value="leave"),
        patch.object(case_context_values, "build_case_context", return_value={}),
        patch.object(
            KnowledgeRetrievalService,
            "search_global_corpus_internal",
            return_value={
                "all_chunks": [],
                "issue_analysis": {},
                "issue_keywords": [],
                "retrieval_gaps": [],
                "indexed_source_types": [],
                "source_coverage_audit": [],
            },
        ) as mock_search,
        patch(
            "app.services.case_analysis_preview.AnalysisService.generate_report",
            return_value={"report": {}},
        ),
    ):
        CaseService.build_analysis_report_preview(MagicMock(), "case-uuid")

    assert mock_search.call_args.kwargs["principal_id"] == (
        "case-report-preview-internal"
    )


class FailingEmbedding:
    def __init__(self, error=lambda: AIProviderError("timeout")):
        self.calls = []
        self.error = error

    def __call__(self, text, **_kwargs):
        self.calls.append(text)
        raise self.error()


def test_failed_priming_embeddings_count_toward_total_limit():
    stub = FailingEmbedding()
    budget = {"embedding_calls": 0, "provider_calls": 0, "candidate_chunks": 0}
    cache = {}
    queries = [f"query-{index}" for index in range(LEGACY_MAX_TOTAL_EMBEDDING_CALLS + 3)]
    with patch.object(EmbeddingService, "create_embedding", side_effect=stub):
        retrieval_acquisition.prime_embedding_cache(queries, cache, budget)
        retrieval_acquisition.prime_embedding_cache(queries, cache, budget)

    assert len(stub.calls) == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert budget["embedding_calls"] == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert cache == {}


@pytest.mark.parametrize("query_count", [1, 2])
def test_priming_defers_provider_failures_for_one_or_many_queries(query_count):
    stub = FailingEmbedding()
    budget = {"embedding_calls": 0}
    with patch.object(EmbeddingService, "create_embedding", side_effect=stub):
        retrieval_acquisition.prime_embedding_cache(
            [f"query-{index}" for index in range(query_count)],
            {},
            budget,
        )

    assert budget["embedding_calls"] == len(stub.calls) == query_count


@pytest.mark.parametrize("query_count", [1, 2])
def test_priming_propagates_unexpected_errors(query_count):
    stub = FailingEmbedding(error=lambda: RuntimeError("defect"))
    with (
        patch.object(EmbeddingService, "create_embedding", side_effect=stub),
        pytest.raises(RuntimeError, match="defect"),
    ):
        retrieval_acquisition.prime_embedding_cache(
            [f"query-{index}" for index in range(query_count)],
            {},
            {"embedding_calls": 0},
        )


def test_failed_pool_embeddings_count_toward_total_limit():
    stub = FailingEmbedding()
    budget = {"embedding_calls": 0, "provider_calls": 0, "candidate_chunks": 0}
    failures = 0
    with (
        patch.object(retrieval_acquisition, "PROVIDERS", []),
        patch.object(EmbeddingService, "create_embedding", side_effect=stub),
    ):
        for _ in range(LEGACY_MAX_TOTAL_EMBEDDING_CALLS + 5):
            try:
                retrieval_acquisition.retrieve_queries_into_pool(
                    MagicMock(),
                    ["query"],
                    3,
                    budget=budget,
                )
            except AIProviderError:
                failures += 1

    assert failures == len(stub.calls) == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert budget["embedding_calls"] == LEGACY_MAX_TOTAL_EMBEDDING_CALLS


def test_uncached_query_at_limit_does_not_block_later_cached_queries():
    provider = CountingProvider("CONTRACT")
    searched = []
    provider.search = lambda db, query_embedding, limit=5, *, authorization=None: (
        searched.append(query_embedding) or []
    )
    budget = {
        "embedding_calls": LEGACY_MAX_TOTAL_EMBEDDING_CALLS,
        "provider_calls": 0,
        "candidate_chunks": 0,
    }
    with (
        patch.object(retrieval_acquisition, "PROVIDERS", [provider]),
        patch.object(EmbeddingService, "create_embedding") as create,
    ):
        retrieval_acquisition.retrieve_queries_into_pool(
            MagicMock(),
            ["uncached", "cached-a", "cached-b"],
            3,
            embedding_cache={"cached-a": [1.0], "cached-b": [2.0]},
            budget=budget,
        )

    create.assert_not_called()
    assert searched == [[1.0], [2.0]]
    assert retrieval_acquisition.curtailed_embeddings(budget) == 1


def test_counted_embedding_refuses_at_limit_without_dispatch():
    from app.services.ai_model_gateway import AttemptAllowanceExhausted

    budget = {"embedding_calls": LEGACY_MAX_TOTAL_EMBEDDING_CALLS}
    with (
        patch.object(EmbeddingService, "create_embedding") as create,
        pytest.raises(AttemptAllowanceExhausted),
    ):
        retrieval_acquisition.create_counted_embedding("query", budget)

    create.assert_not_called()
    assert budget["embedding_calls"] == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert retrieval_acquisition.curtailed_embeddings(budget) == 1


def _record_agents(calls):
    def retrieve(self, db, request, authorization, query_embedding):
        calls.append(self.identity.name)
        return AgentRetrievalResult(identity=self.identity, status="success")

    return retrieve


def _supplement_at_limit(query, embedding_cache, issue_analysis=None):
    stub = FailingEmbedding()
    budget = {
        "embedding_calls": LEGACY_MAX_TOTAL_EMBEDDING_CALLS,
        "provider_calls": 0,
        "candidate_chunks": 0,
    }
    agents = []
    statuses = []
    with (
        patch.object(EmbeddingService, "create_embedding", side_effect=stub),
        patch.object(SqlVectorRetrievalAgent, "retrieve", _record_agents(agents)),
        patch(
            "app.services.analysis_timing.record",
            side_effect=lambda _stage, _start, **context: statuses.append(context.get("status")),
        ),
    ):
        KnowledgeRetrievalService._supplement_with_orchestrator(
            db=MagicMock(),
            query=query,
            issue_pools={},
            authorization=AUTH,
            embedding_cache=embedding_cache,
            budget=budget,
            issue_analysis=issue_analysis,
            indexed_source_types={"CONTRACT"},
        )
    return stub, budget, agents, statuses


@pytest.mark.parametrize("cached", [True, False])
def test_orchestrator_supplement_respects_exhausted_embedding_limit(cached):
    query = "annual leave revoked"
    stub, budget, agents, statuses = _supplement_at_limit(
        query,
        {query: EMBEDDING} if cached else {},
    )

    assert stub.calls == []
    assert budget["embedding_calls"] == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert agents == (["ContractAgent"] if cached else [])
    assert statuses == ([None] if cached else ["embedding_budget_exhausted"])
    assert retrieval_acquisition.curtailed_embeddings(budget) == (0 if cached else 1)


def test_skipped_contract_domain_keeps_cached_information_rights_query():
    from app.services.issue_research_plan import information_rights_query

    query = "annual leave revoked"
    analysis = {
        "information_rights_issues": [
            {"issue": "Leave records", "search_queries": ["union request for leave records"]},
        ],
    }
    info_query = information_rights_query(analysis, query)
    stub, budget, agents, statuses = _supplement_at_limit(
        query,
        {info_query: EMBEDDING},
        issue_analysis=analysis,
    )

    assert stub.calls == []
    assert agents == ["ContractAgent"]
    assert statuses == ["embedding_budget_exhausted", None]
    assert retrieval_acquisition.curtailed_embeddings(budget) == 1


def test_orchestrator_supplement_counts_failed_embeddings():
    stub = FailingEmbedding()
    budget = {"embedding_calls": 0, "provider_calls": 0, "candidate_chunks": 0}
    agents = []
    with (
        patch.object(EmbeddingService, "create_embedding", side_effect=stub),
        patch.object(SqlVectorRetrievalAgent, "retrieve", _record_agents(agents)),
    ):
        KnowledgeRetrievalService._supplement_with_orchestrator(
            db=MagicMock(),
            query="annual leave revoked",
            issue_pools={},
            authorization=AUTH,
            embedding_cache={},
            budget=budget,
            indexed_source_types={"CONTRACT", "ARBITRATION"},
        )

    assert len(stub.calls) == budget["embedding_calls"] == 2
    assert agents == []
    assert retrieval_acquisition.curtailed_embeddings(budget) == 0


def _issue_queries(*counts):
    return [
        [f"issue-{index} query {number}" for number in range(count)]
        for index, count in enumerate(counts)
    ]


def _search_all_without_results(
    create_embedding,
    queries,
    *,
    question="annual leave revoked",
    expanded=(),
    analysis_fields=None,
    supplement=False,
):
    issues = [
        {"issue_id": f"issue-{index}", "issue_type": "legal", "issue": f"Issue {index}"}
        for index in range(len(queries))
    ]
    queries_by_issue = {issue["issue_id"]: list(items) for issue, items in zip(issues, queries)}
    with (
        patch(
            "app.services.legal_issue_analyzer.LegalIssueAnalyzer.analyze",
            return_value={"dispute_frame": {}, "decomposed_issues": issues, **(analysis_fields or {})},
        ),
        patch("app.services.issue_discovery.discover_issues", return_value={}),
        patch(
            "app.services.issue_discovery.merge_into_analysis",
            side_effect=lambda analysis, _discovered: analysis,
        ),
        patch(
            "app.services.knowledge_retrieval_service.collect_decomposed_issues",
            side_effect=lambda analysis: list(analysis["decomposed_issues"]),
        ),
        patch(
            "app.services.knowledge_retrieval_service.build_search_queries",
            return_value=list(expanded),
        ),
        patch(
            "app.services.knowledge_retrieval_service.build_queries_for_issue",
            side_effect=lambda issue, _frame: list(queries_by_issue[issue["issue_id"]]),
        ),
        patch(
            "app.services.knowledge_retrieval_service.build_issue_type_backfill_queries",
            return_value=[],
        ),
        patch.object(retrieval_acquisition, "PROVIDERS", []),
        patch.object(retrieval_acquisition, "get_indexed_source_types", return_value=set()),
        patch.object(EmbeddingService, "create_embedding", side_effect=create_embedding),
        patch.object(SqlVectorRetrievalAgent, "retrieve", _record_agents([])),
    ):
        return KnowledgeRetrievalService.search_all(
            MagicMock(),
            question,
            AUTH,
            supplement_with_orchestrator=supplement,
        )


def test_search_all_reports_completed_retrieval_without_results():
    payload = _search_all_without_results(lambda text: EMBEDDING, _issue_queries(2, 2))

    assert {gap["reason"] for gap in payload["retrieval_gaps"]} == {
        "no_chunks_above_retrieval_threshold"
    }
    assert payload["retrieval_budget"]["embedding_operations_curtailed"] == 0


def test_search_all_labels_only_curtailed_issues_as_budget_exhausted():
    payload = _search_all_without_results(
        lambda text: EMBEDDING,
        _issue_queries(*[LEGACY_MAX_QUERIES_PER_ISSUE] * LEGACY_MAX_DECOMPOSED_ISSUES),
        question="overtime distribution grievance",
    )

    reasons = {gap["issue_id"]: gap["reason"] for gap in payload["retrieval_gaps"]}
    assert reasons.pop(f"issue-{LEGACY_MAX_DECOMPOSED_ISSUES - 1}") == "retrieval_budget_exhausted"
    assert len(reasons) == LEGACY_MAX_DECOMPOSED_ISSUES - 1
    assert set(reasons.values()) == {"no_chunks_above_retrieval_threshold"}
    assert payload["retrieval_budget"]["embedding_calls"] == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert payload["retrieval_budget"]["embedding_operations_curtailed"] == 1


def test_curtailed_global_fallback_marks_every_empty_issue():
    counts = [LEGACY_MAX_QUERIES_PER_ISSUE] * (LEGACY_MAX_DECOMPOSED_ISSUES - 1)
    counts.append(LEGACY_MAX_TOTAL_EMBEDDING_CALLS - 2 - sum(counts))
    payload = _search_all_without_results(
        lambda text: EMBEDDING,
        _issue_queries(*counts),
        question="overtime distribution grievance",
        expanded=("expanded query 0", "expanded query 1"),
    )

    assert len(payload["retrieval_gaps"]) == LEGACY_MAX_DECOMPOSED_ISSUES
    assert {gap["reason"] for gap in payload["retrieval_gaps"]} == {"retrieval_budget_exhausted"}
    assert payload["retrieval_budget"]["embedding_calls"] == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert payload["retrieval_budget"]["embedding_operations_curtailed"] == 1


def test_orchestrator_curtailment_does_not_relabel_completed_issue_gaps():
    question = "overtime distribution grievance"
    queries = _issue_queries(*[LEGACY_MAX_QUERIES_PER_ISSUE] * LEGACY_MAX_DECOMPOSED_ISSUES)
    queries[0][0] = question
    payload = _search_all_without_results(
        lambda text: EMBEDDING,
        queries,
        question=question,
        analysis_fields={
            "information_rights_issues": [
                {"issue": "Overtime records", "search_queries": ["union request for overtime records"]},
            ],
        },
        supplement=True,
    )

    assert len(payload["retrieval_gaps"]) == LEGACY_MAX_DECOMPOSED_ISSUES
    assert {gap["reason"] for gap in payload["retrieval_gaps"]} == {
        "no_chunks_above_retrieval_threshold"
    }
    assert payload["retrieval_budget"]["embedding_calls"] == LEGACY_MAX_TOTAL_EMBEDDING_CALLS
    assert payload["retrieval_budget"]["embedding_operations_curtailed"] == 1


def test_search_all_provider_outage_still_raises():
    stub = FailingEmbedding()
    with pytest.raises(AIProviderError) as error:
        _search_all_without_results(stub, _issue_queries(2, 2))

    assert error.value.category == "timeout"


def _backfill_contract_coverage(budget, embedding_cache, provider):
    issues = [
        {"issue_id": "legal-1", "issue_type": "legal", "issue": "Overtime bypass"},
        {"issue_id": "local-1", "issue_type": "local_agreement", "issue": "Local overtime list"},
    ]
    with (
        patch.object(retrieval_acquisition, "PROVIDERS", [provider]),
        patch.object(EmbeddingService, "create_embedding") as create,
        patch(
            "app.services.knowledge_retrieval_service.build_queries_for_issue",
            return_value=["first query", "second query"],
        ),
        patch(
            "app.services.knowledge_retrieval_service.build_source_type_backfill_queries",
            return_value=[],
        ),
    ):
        audit = KnowledgeRetrievalService._backfill_missing_source_types(
            db=MagicMock(),
            issue_pools={},
            decomposed_issues=issues,
            dispute_frame={},
            issue_keywords=["overtime"],
            limit_per_source=3,
            indexed_source_types={"CONTRACT"},
            question="overtime distribution grievance",
            authorization=AUTH,
            embedding_cache=embedding_cache,
            budget=budget,
        )
    create.assert_not_called()
    return audit


@pytest.mark.parametrize(
    "cached,embedding_calls,searches,expected_audit,expected_summary",
    [
        (("first query", "second query"), 0, 2, [(True, "no_embedding_matches")], ["searched_no_matches"]),
        (("first query",), LEGACY_MAX_TOTAL_EMBEDDING_CALLS, 1, [], []),
        ((), LEGACY_MAX_TOTAL_EMBEDDING_CALLS, 0, [], []),
    ],
    ids=["completed", "partially_curtailed", "fully_curtailed"],
)
def test_source_coverage_claims_no_matches_only_for_completed_search(
    cached, embedding_calls, searches, expected_audit, expected_summary
):
    from app.services.analysis_service import AnalysisService

    provider = CountingProvider("CONTRACT")
    budget = {"embedding_calls": embedding_calls, "provider_calls": 0, "candidate_chunks": 0}
    audit = _backfill_contract_coverage(budget, {text: EMBEDDING for text in cached}, provider)

    assert provider.calls == searches
    assert [(entry["searched"], entry["disposition"]) for entry in audit] == expected_audit
    summary = AnalysisService._summarize_source_coverage_audit(audit, [], [])
    assert [entry["final_disposition"] for entry in summary] == expected_summary
    assert budget.get("_curtailed_issue_ids", set()) == ({"legal-1"} if embedding_calls else set())


@pytest.mark.parametrize(
    "retain,expected",
    [
        (False, (True, "retrieval_budget_exhausted", 1, 0)),
        (True, (True, "retained_in_pool", 1, 1)),
    ],
    ids=["none_retained", "retained"],
)
def test_curtailed_source_coverage_reports_the_passages_it_found(retain, expected):
    chunk = SimpleNamespace(
        source_document_id=1,
        page_number=1,
        chunk_index=0,
        text="Overtime must be offered in seniority order.",
    )
    provider = CountingProvider("CONTRACT")
    provider.search = lambda db, query_embedding, limit=5, *, authorization=None: [(chunk, 0.1)]

    def append_passing(chunk_map, pool, *_args, **_kwargs):
        if retain:
            pool.extend(chunk_map.values())

    budget = {
        "embedding_calls": LEGACY_MAX_TOTAL_EMBEDDING_CALLS,
        "provider_calls": 0,
        "candidate_chunks": 0,
    }
    with patch.object(retrieval_pool, "append_passing_chunks_to_pool", side_effect=append_passing):
        audit = _backfill_contract_coverage(budget, {"first query": EMBEDDING}, provider)

    assert [
        (entry["searched"], entry["disposition"], entry["passages_found"], entry["passages_retained"])
        for entry in audit
    ] == [expected]


@pytest.mark.parametrize(
    "cached,embedding_calls,provider_calls,expected",
    [
        (("first query", "second query"), 0, 0, ["first query", "second query"]),
        (("first query",), LEGACY_MAX_TOTAL_EMBEDDING_CALLS, 0, ["first query"]),
        (("first query", "second query"), 0, LEGACY_MAX_PROVIDER_CALLS, []),
    ],
    ids=["completed", "partially_curtailed", "provider_limited"],
)
def test_source_coverage_lists_only_the_queries_it_searched(
    cached, embedding_calls, provider_calls, expected
):
    from app.services.analysis_service import AnalysisService

    chunk = SimpleNamespace(
        source_document_id=1,
        page_number=1,
        chunk_index=0,
        text="Overtime must be offered in seniority order.",
    )
    provider = CountingProvider("CONTRACT")
    provider.search = lambda db, query_embedding, limit=5, *, authorization=None: [(chunk, 0.1)]
    budget = {"embedding_calls": embedding_calls, "provider_calls": provider_calls, "candidate_chunks": 0}
    with patch.object(retrieval_pool, "append_passing_chunks_to_pool"):
        audit = _backfill_contract_coverage(budget, {text: EMBEDDING for text in cached}, provider)

    assert [entry["queries_issued"] for entry in audit] == [expected]
    summary = AnalysisService._summarize_source_coverage_audit(audit, [], [])
    assert [entry["queries_issued"] for entry in summary] == [expected]


def test_exhausted_embedding_allowance_is_a_declared_retrieval_status():
    from app.services.ai_model_gateway import AttemptAllowanceExhausted
    from app.services.retrieval.models import RETRIEVAL_STATUSES, RetrievalRequest
    from app.services.retrieval.orchestrator import RetrievalOrchestrator

    def refuse(_query):
        raise AttemptAllowanceExhausted()

    result = RetrievalOrchestrator(embedding_provider=refuse).retrieve(
        MagicMock(),
        RetrievalRequest(query="annual leave revoked", domain="contract"),
        AUTH,
    )

    assert result.status == "budget_exhausted"
    assert result.status in RETRIEVAL_STATUSES
    assert [(failure.code, failure.retriable) for failure in result.failures] == [
        ("embedding_budget_exhausted", False)
    ]
