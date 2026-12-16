
from app.services.issue_research_plan import build_search_queries
from sqlalchemy.orm import Session

from app.retrieval_config import MAX_CHUNKS_TO_RANKER
from app.settings import get_settings
from app.services import retrieval_pool, retrieval_acquisition
from app.services.ai_observability import fingerprint_text, trace_ai_operation
from app.services.relevance_utils import RetrievedChunk, extract_keywords_from_text, dispute_concerns_management_revoking_approved_leave
from app.services.issue_research_plan import build_issue_type_backfill_queries, build_queries_for_issue, build_source_type_backfill_queries, collect_decomposed_issues, extract_issue_keywords, extract_issue_keywords_for_issue


def _legacy_retrieval_trace_fields(result: dict) -> dict[str, object]:
    budget = result.get("retrieval_budget") or {}
    return {
        "retrieved_chunk_count": len(result.get("all_chunks") or []),
        "eligible_candidate_count": budget.get("candidate_chunks"),
        "retrieval_limit": result.get("limit_per_source"),
        "grounding_outcome": (
            "success" if result.get("all_chunks") else "no_relevant_results"
        ),
        "query_fingerprint": fingerprint_text(str(result.get("query") or "")),
    }


def _embedding_budget_status(result) -> str | None:
    if result.status == "budget_exhausted":
        return "embedding_budget_exhausted"
    return None


class KnowledgeRetrievalService:


    @staticmethod
    def _supplement_with_orchestrator(
        db: Session,
        query: str,
        issue_pools: dict[str, list[RetrievedChunk]],
        authorization,
        embedding_cache: dict[str, list[float]],
        budget: dict[str, int],
        issue_analysis: dict | None = None,
        indexed_source_types: set[str] | None = None,
    ) -> None:
        from app.services.issue_research_plan import information_rights_query, orchestrator_domains, supervisor_manual_query
        from app.services.retrieval.orchestrator import RetrievalOrchestrator
        from app.services.retrieval.models import RetrievalRequest
        from app.services.analysis_timing import record, started

        if not query.strip():
            return

        def embedding_provider(text: str):
            if text in embedding_cache:
                return embedding_cache[text]
            embedding = retrieval_acquisition.create_counted_embedding(text, budget)
            embedding_cache[text] = list(embedding)
            return embedding

        domains = orchestrator_domains(issue_analysis, indexed_source_types)
        if not domains:
            domains = ("contract",)
        for domain in domains:
            domain_query = query
            if domain == "supervisor_manual":
                domain_query = supervisor_manual_query(issue_analysis, query)
            domain_started = started()
            try:
                result = RetrievalOrchestrator(
                    embedding_provider=embedding_provider,
                ).retrieve(
                    db,
                    RetrievalRequest(
                        query=domain_query,
                        domain=domain,
                        workflow_context="grievance_analysis",
                    ),
                    authorization,
                )
            except Exception:
                record(f"{domain}_agent", domain_started, status="error")
                continue
            record(
                f"{domain}_agent",
                domain_started,
                result_count=len(result.results),
                status=_embedding_budget_status(result),
            )
            retrieval_pool.ingest_orchestration_result(issue_pools, result)
            if (
                domain == "contract"
                and issue_analysis
                and (issue_analysis.get("information_rights_issues") or [])
            ):
                info_query = information_rights_query(issue_analysis, query)
                if info_query.strip() and info_query.strip() != domain_query.strip():
                    info_started = started()
                    try:
                        info_result = RetrievalOrchestrator(
                            embedding_provider=embedding_provider,
                        ).retrieve(
                            db,
                            RetrievalRequest(
                                query=info_query,
                                domain="contract",
                                workflow_context="grievance_analysis",
                            ),
                            authorization,
                        )
                    except Exception:
                        record("contract_information_rights_agent", info_started, status="error")
                    else:
                        record(
                            "contract_information_rights_agent",
                            info_started,
                            result_count=len(info_result.results),
                            status=_embedding_budget_status(info_result),
                        )
                        retrieval_pool.ingest_orchestration_result(
                            issue_pools,
                            info_result,
                        )


    @staticmethod
    def _backfill_empty_issue_pools(
        db: Session,
        issue_pools: dict[str, list[RetrievedChunk]],
        decomposed_issues: list[dict],
        dispute_frame: dict | None,
        issue_keywords: list[str],
        limit_per_source: int,
        indexed_source_types: set[str],
        *,
        authorization=None,
        embedding_cache: dict[str, list[float]] | None = None,
        budget: dict[str, int] | None = None,
    ) -> None:
        """Second-pass retrieval for issue pools still empty after global fallback."""
        for issue in decomposed_issues:
            issue_id = issue.get("issue_id")
            if not issue_id or issue_pools.get(issue_id):
                continue

            issue_type = str(issue.get("issue_type") or "").lower()
            if issue_type == "local_agreement" and "LMOU" not in indexed_source_types:
                continue

            backfill_queries = build_issue_type_backfill_queries(
                issue,
                dispute_frame,
            )
            if not backfill_queries:
                continue

            chunk_map = retrieval_acquisition.retrieve_queries_into_pool(
                db=db,
                queries=backfill_queries[:get_settings().retrieval.legacy_max_backfill_queries],
                limit_per_source=limit_per_source,
                issue=issue,
                allowed_source_types=indexed_source_types,
                authorization=authorization,
                embedding_cache=embedding_cache,
                budget=budget,
            )

            issue_keywords_for_issue = extract_issue_keywords_for_issue(
                issue,
                dispute_frame=dispute_frame,
            )
            pool = issue_pools.setdefault(issue_id, [])
            retrieval_pool.append_passing_chunks_to_pool(
                chunk_map,
                pool,
                issue_keywords_for_issue,
                dispute_frame,
                issue,
                issue_keywords,
            )
            pool.sort(key=lambda item: item.combined_score, reverse=True)
            issue_pools[issue_id] = pool

    @staticmethod
    def _backfill_missing_source_types(
        db: Session,
        issue_pools: dict[str, list[RetrievedChunk]],
        decomposed_issues: list[dict],
        dispute_frame: dict | None,
        issue_keywords: list[str],
        limit_per_source: int,
        indexed_source_types: set[str],
        question: str = "",
        *,
        authorization=None,
        embedding_cache: dict[str, list[float]] | None = None,
        budget: dict[str, int] | None = None,
    ) -> list[dict]:
        """One retrieval pass per indexed source type absent from all issue pools."""
        applicable_issue_types = {
            "legal",
            "remedy",
            "timeline",
            "information_rights",
        }
        applicable_issues = [
            issue
            for issue in decomposed_issues
            if str(issue.get("issue_type") or "").lower() in applicable_issue_types
        ]
        if not applicable_issues:
            return []

        pool_source_types: set[str] = set()
        for pool in issue_pools.values():
            for item in pool:
                doc = getattr(item.chunk, "source_document", None)
                if doc and doc.source_type:
                    pool_source_types.add(str(doc.source_type).upper())

        audit: list[dict] = []

        for source_type in sorted(indexed_source_types):
            if source_type == "LMOU" and source_type not in indexed_source_types:
                continue

            if source_type in pool_source_types:
                retained = sum(
                    1
                    for pool in issue_pools.values()
                    for item in pool
                    if str(item.chunk.source_document.source_type or "").upper()
                    == source_type
                )
                audit.append(
                    {
                        "source_type": source_type,
                        "searched": True,
                        "queries_issued": [],
                        "passages_found": retained,
                        "passages_retained": retained,
                        "disposition": "retained_in_pool",
                    }
                )
                continue

            combined_queries: list[str] = []
            for issue in applicable_issues:
                combined_queries.extend(
                    build_queries_for_issue(issue, dispute_frame)[:3]
                )
                combined_queries.extend(
                    build_source_type_backfill_queries(
                        issue,
                        dispute_frame,
                        source_type,
                        question=question,
                    )[
                        :2
                    ]
                )
            combined_queries = list(dict.fromkeys(combined_queries))[
                :get_settings().retrieval.legacy_max_backfill_queries
            ]
            if (
                source_type == "CONTRACT"
                and dispute_concerns_management_revoking_approved_leave(
                    dispute_frame,
                    question,
                )
                and question.strip()
            ):
                combined_queries = list(
                    dict.fromkeys([question.strip()[:160], *combined_queries])
                )[:get_settings().retrieval.legacy_max_backfill_queries]

            curtailed_before = retrieval_acquisition.curtailed_embeddings(budget)
            queries_issued: list[str] = []
            chunk_map = retrieval_acquisition.retrieve_queries_into_pool(
                db=db,
                queries=combined_queries,
                limit_per_source=limit_per_source,
                issue=None,
                allowed_source_types={source_type},
                authorization=authorization,
                embedding_cache=embedding_cache,
                budget=budget,
                issued_queries=queries_issued,
            )
            curtailed = retrieval_acquisition.curtailed_embeddings(budget) > curtailed_before
            if curtailed:
                retrieval_acquisition.record_curtailed_issues(budget, applicable_issues)

            retained_total = 0
            for issue in applicable_issues:
                issue_id = issue.get("issue_id")
                if not issue_id:
                    continue
                issue_keywords_for_issue = extract_issue_keywords_for_issue(
                    issue,
                    dispute_frame=dispute_frame,
                )
                pool = issue_pools.setdefault(issue_id, [])
                before = len(pool)
                for retrieved in chunk_map.values():
                    metadata = retrieved.retrieval_metadata or {}
                    ids = set(metadata.get("matched_issue_ids") or [])
                    ids.add(issue_id)
                    retrieved.retrieval_metadata = {
                        **metadata,
                        "matched_issue_ids": sorted(ids),
                    }
                retrieval_pool.append_passing_chunks_to_pool(
                    chunk_map,
                    pool,
                    issue_keywords_for_issue,
                    dispute_frame,
                    issue,
                    issue_keywords,
                    question=question,
                )
                pool.sort(key=lambda item: item.combined_score, reverse=True)
                issue_pools[issue_id] = pool
                retained_total += max(0, len(pool) - before)

            found = len(chunk_map)
            if curtailed and not found:
                # A curtailed pass that found nothing makes no coverage claim.
                continue
            if retained_total:
                disposition = "retained_in_pool"
            elif curtailed:
                disposition = "retrieval_budget_exhausted"
            elif found:
                disposition = "none_passed_gates"
            else:
                disposition = "no_embedding_matches"

            audit.append(
                {
                    "source_type": source_type,
                    "searched": True,
                    "queries_issued": queries_issued,
                    "passages_found": found,
                    "passages_retained": retained_total,
                    "disposition": disposition,
                }
            )

            if retained_total:
                pool_source_types.add(source_type)

        return audit


    @staticmethod
    def _supplement_contract_leave_commitment_pool(
        db: Session,
        issue_pools: dict[str, list[RetrievedChunk]],
        decomposed_issues: list[dict],
        dispute_frame: dict | None,
        issue_keywords: list[str],
        limit_per_source: int,
        question: str,
        *,
        authorization=None,
        embedding_cache: dict[str, list[float]] | None = None,
        budget: dict[str, int] | None = None,
    ) -> None:
        """Extra CONTRACT retrieval when leave-revocation disputes lack commitment language."""
        if not dispute_concerns_management_revoking_approved_leave(
            dispute_frame,
            question,
        ):
            return
        if retrieval_pool.pool_has_contract_leave_commitment(issue_pools):
            return

        legal_issues = [
            issue
            for issue in decomposed_issues
            if str(issue.get("issue_type") or "").lower() == "legal"
        ]
        target_issue = legal_issues[0] if legal_issues else None
        if target_issue is None:
            for issue in decomposed_issues:
                if str(issue.get("issue_type") or "").lower() in {
                    "legal",
                    "remedy",
                }:
                    target_issue = issue
                    break

        supplement_queries = [
            question.strip()[:160],
            "national agreement advance annual leave commitment honored emergency",
            "contract approved annual leave must be honored except emergency",
            "previously approved annual leave commitment national agreement",
        ]
        supplement_queries = [
            q for q in dict.fromkeys(supplement_queries) if q and q.strip()
        ]

        chunk_map = retrieval_acquisition.retrieve_queries_into_pool(
            db=db,
            queries=supplement_queries,
            limit_per_source=limit_per_source,
            issue=target_issue,
            allowed_source_types={"CONTRACT"},
            authorization=authorization,
            embedding_cache=embedding_cache,
            budget=budget,
        )

        if not chunk_map:
            return

        issue_id = (
            str(target_issue.get("issue_id") or "global")
            if target_issue
            else "global"
        )
        issue_keywords_for_issue = (
            extract_issue_keywords_for_issue(target_issue, dispute_frame=dispute_frame)
            if target_issue
            else issue_keywords
        )
        pool = issue_pools.setdefault(issue_id, [])

        retrieval_pool.append_passing_chunks_to_pool(
            chunk_map,
            pool,
            issue_keywords_for_issue,
            dispute_frame,
            target_issue or {"issue_id": issue_id, "issue_type": "legal", "issue": ""},
            issue_keywords,
            question=question,
        )
        pool.sort(key=lambda item: item.combined_score, reverse=True)
        issue_pools[issue_id] = pool

    @staticmethod
    def retrieve_with_agents(
        db: Session,
        query: str,
        authorization,
        *,
        domain: str = "auto",
        limit_per_source: int = 8,
        result_limit: int | None = None,
        source_types: tuple[str, ...] = (),
        source_ids: tuple[str, ...] = (),
        include_diagnostics: bool = False,
        workflow_context: str | None = None,
    ):
        """Run the bounded retrieval-agent path.

        ``authorization`` is required. Omitting it is a TypeError at the call
        site; passing ``None`` fails closed inside the orchestrator. Trusted
        global-corpus access must use
        ``retrieve_global_corpus_internal`` or an explicit
        ``RetrievalAuthorizationContext``.
        """
        from app.services.retrieval.models import (
            RetrievalAuthorizationContext,
            RetrievalRequest,
        )
        from app.services.retrieval.orchestrator import RetrievalOrchestrator

        if not isinstance(authorization, RetrievalAuthorizationContext):
            authorization = RetrievalAuthorizationContext.unauthenticated()

        return RetrievalOrchestrator().retrieve(
            db,
            RetrievalRequest(
                query=query,
                domain=domain,
                workflow_context=workflow_context,
                per_agent_result_limit=limit_per_source,
                per_source_result_limit=limit_per_source,
                result_limit=result_limit or limit_per_source * 2,
                source_types=source_types,
                source_ids=source_ids,
                include_diagnostics=include_diagnostics,
            ),
            authorization,
        )

    @staticmethod
    def retrieve_global_corpus_internal(
        db: Session,
        query: str,
        *,
        principal_id: str,
        domain: str = "auto",
        limit_per_source: int = 8,
        result_limit: int | None = None,
        source_types: tuple[str, ...] = (),
        source_ids: tuple[str, ...] = (),
        include_diagnostics: bool = False,
        workflow_context: str | None = None,
    ):
        """Explicit trusted-internal global-corpus retrieval.

        API routes must never call this helper. Use only from audited internal
        service code that cannot accept client-supplied scope.
        """
        from app.services.retrieval.models import RetrievalAuthorizationContext

        if not str(principal_id or "").strip():
            raise ValueError("principal_id is required for trusted internal retrieval")

        return KnowledgeRetrievalService.retrieve_with_agents(
            db,
            query,
            RetrievalAuthorizationContext.global_corpus(
                principal_id=str(principal_id).strip(),
            ),
            domain=domain,
            limit_per_source=limit_per_source,
            result_limit=result_limit,
            source_types=source_types,
            source_ids=source_ids,
            include_diagnostics=include_diagnostics,
            workflow_context=workflow_context,
        )

    @staticmethod
    def search_with_agents(
        db: Session,
        query: str,
        authorization,
        *,
        domain: str = "auto",
        limit_per_source: int = 8,
        include_diagnostics: bool = False,
    ) -> dict:
        """Compatibility JSON adapter for the structured agent result."""
        effective_limit = (
            min(limit_per_source, 5)
            if isinstance(limit_per_source, int)
            and not isinstance(limit_per_source, bool)
            and limit_per_source > 0
            else 1
        )
        result = KnowledgeRetrievalService.retrieve_with_agents(
            db,
            query,
            authorization,
            domain=domain,
            limit_per_source=effective_limit,
            include_diagnostics=include_diagnostics,
        )
        grouped_results = {
            source_type: []
            for source_type in (
                "CONTRACT",
                "ELM",
                "CIM",
                "LMOU",
                "ARBITRATION",
                "SUPERVISOR_MANUAL",
            )
        }
        for evidence in result.results:
            grouped_results.setdefault(evidence.source_type, [])
            if len(grouped_results[evidence.source_type]) >= effective_limit:
                continue
            grouped_results[evidence.source_type].append(
                {
                    "source_id": evidence.canonical_source_id,
                    "document_name": evidence.source_title,
                    "document_type": evidence.source_type,
                    "page": evidence.page_number,
                    "chunk": evidence.chunk_index,
                    "text": evidence.chunk_text,
                    "retrieval_metadata": {
                        "best_embedding_distance": evidence.raw_vector_distance,
                        "embedding_similarity": evidence.raw_vector_similarity,
                        "normalized_score": evidence.normalized_score,
                        "combined_score": evidence.final_relevance_score,
                        "retrieval_agent": evidence.retrieval_agent,
                        "retrieval_domain": evidence.retrieval_domain,
                        "evidence_role": evidence.evidence_role,
                        "content_trust": evidence.content_trust,
                    },
                    "retrieval_relationship": "embedding_retrieval",
                }
            )
        payload = {
            "query": query,
            "limit_per_source": effective_limit,
            "results_by_source": grouped_results,
            "retrieval_status": result.status,
            "partial": result.partial,
            "failures": [failure.to_dict() for failure in result.failures],
        }
        if include_diagnostics:
            payload["diagnostics"] = result.to_dict(
                include_text=False,
                include_diagnostics=True,
            ).get("diagnostics", {})
        return payload

    @staticmethod
    @trace_ai_operation(
        "retrieval",
        static_fields={"retrieval_backend_identifier": "pgvector"},
        result_mapper=_legacy_retrieval_trace_fields,
    )
    def search_all(
        db: Session,
        query: str,
        authorization,
        limit_per_source: int = 8,
        known_facts=None,
        named_provisions=None,
        conversation_context: str = "",
        supplement_with_orchestrator: bool = True,
    ):
        """Issue-decomposition retrieval facade.

        ``authorization`` is required. Trusted global-corpus callers must use
        ``search_global_corpus_internal`` or pass an explicit
        ``RetrievalAuthorizationContext``.
        """
        from app.services.case_facts import CanonicalCaseFacts
        from app.services.analysis_timing import record, started
        from app.services.legal_issue_analyzer import LegalIssueAnalyzer
        from app.services.retrieval.models import RetrievalAuthorizationContext

        if not isinstance(authorization, RetrievalAuthorizationContext):
            raise TypeError(
                "search_all requires an explicit RetrievalAuthorizationContext"
            )
        if not authorization.authenticated:
            raise PermissionError("Authentication is required for search_all")

        effective_limit = (
            min(int(limit_per_source), get_settings().retrieval.legacy_max_limit_per_source)
            if isinstance(limit_per_source, int)
            and not isinstance(limit_per_source, bool)
            and limit_per_source > 0
            else 1
        )

        total_started = started()
        analyzer_started = started()
        analysis = LegalIssueAnalyzer.analyze(
            query,
            known_facts=known_facts,
        )
        record("legal_issue_analyzer", analyzer_started)
        from app.services.issue_discovery import discover_issues, merge_into_analysis

        discovery_started = started()
        analysis = merge_into_analysis(
            analysis,
            discover_issues(
                query,
                known_facts,
                named_provisions=named_provisions,
                conversation_context=conversation_context,
            ),
        )
        record("deterministic_issue_discovery", discovery_started)

        query_started = started()
        expanded_queries = build_search_queries(
            question=query,
            analysis=analysis,
        )
        record("query_generation", query_started, query_count=len(expanded_queries))

        issue_keywords = extract_issue_keywords(
            question=query,
            analysis=analysis,
            expanded_queries=expanded_queries,
        )

        dispute_frame = analysis.get("dispute_frame") or {}
        decomposed_issues = collect_decomposed_issues(analysis)[
            :get_settings().retrieval.legacy_max_decomposed_issues
        ]
        issue_pools: dict[str, list[RetrievedChunk]] = {}
        retrieval_gaps: list[dict] = []
        embedding_cache: dict[str, list[float]] = {}
        budget = {
            "embedding_calls": 0,
            "provider_calls": 0,
            "candidate_chunks": 0,
        }
        queries_by_issue: dict[str, list[str]] = {}
        for issue in decomposed_issues:
            per_issue_queries = build_queries_for_issue(issue, dispute_frame)
            if not per_issue_queries:
                per_issue_queries = [str(issue.get("issue") or query).strip()]
            queries_by_issue[issue["issue_id"]] = per_issue_queries
        global_queries = [query] + expanded_queries[
            :get_settings().retrieval.legacy_max_global_expanded_queries
        ]
        embedding_started = started()
        retrieval_acquisition.prime_embedding_cache(
            [
                issue_queries[0]
                for issue_queries in queries_by_issue.values()
                if issue_queries
            ][:3]
            + [query],
            embedding_cache,
            budget,
        )
        record(
            "embedding_preparation",
            embedding_started,
            embedding_calls=budget["embedding_calls"],
            embedding_attempts_admitted=retrieval_acquisition.embedding_allowance(budget).used,
        )

        vector_started = started()
        for issue in decomposed_issues:
            issue_id = issue["issue_id"]
            per_issue_queries = queries_by_issue[issue_id]

            chunk_map = retrieval_acquisition.retrieve_queries_into_pool(
                db=db,
                queries=per_issue_queries,
                limit_per_source=effective_limit,
                issue=issue,
                authorization=authorization,
                embedding_cache=embedding_cache,
                budget=budget,
            )

            issue_keywords_for_issue = extract_issue_keywords_for_issue(
                issue,
                dispute_frame=dispute_frame,
            )

            scored_pool: list[RetrievedChunk] = []

            retrieval_pool.append_passing_chunks_to_pool(
                chunk_map, scored_pool, issue_keywords_for_issue, dispute_frame,
                issue, issue_keywords, question=query,
            )

            issue_pools[issue_id] = scored_pool

            if not scored_pool:
                retrieval_gaps.append(
                    {
                        "issue_id": issue_id,
                        "issue_type": issue.get("issue_type"),
                        "issue": issue.get("issue"),
                        "reason": "no_chunks_above_retrieval_threshold",
                    }
                )

        # Global fallback retrieval
        curtailed_before = retrieval_acquisition.curtailed_embeddings(budget)
        global_map = retrieval_acquisition.retrieve_queries_into_pool(
            db=db,
            queries=global_queries,
            limit_per_source=effective_limit,
            issue=None,
            authorization=authorization,
            embedding_cache=embedding_cache,
            budget=budget,
        )
        if retrieval_acquisition.curtailed_embeddings(budget) > curtailed_before:
            retrieval_acquisition.record_curtailed_issues(budget, decomposed_issues)

        retrieval_pool.assign_global_candidates(
            global_map, issue_pools, decomposed_issues, issue_keywords,
            dispute_frame, query,
        )

        indexed_source_types = retrieval_acquisition.get_indexed_source_types(
            db,
            authorization=authorization,
        )

        KnowledgeRetrievalService._backfill_empty_issue_pools(
            db=db,
            issue_pools=issue_pools,
            decomposed_issues=decomposed_issues,
            dispute_frame=dispute_frame,
            issue_keywords=issue_keywords,
            limit_per_source=effective_limit,
            indexed_source_types=indexed_source_types,
            authorization=authorization,
            embedding_cache=embedding_cache,
            budget=budget,
        )

        source_coverage_audit = KnowledgeRetrievalService._backfill_missing_source_types(
            db=db,
            issue_pools=issue_pools,
            decomposed_issues=decomposed_issues,
            dispute_frame=dispute_frame,
            issue_keywords=issue_keywords,
            limit_per_source=effective_limit,
            indexed_source_types=indexed_source_types,
            question=query,
            authorization=authorization,
            embedding_cache=embedding_cache,
            budget=budget,
        )

        KnowledgeRetrievalService._supplement_contract_leave_commitment_pool(
            db=db,
            issue_pools=issue_pools,
            decomposed_issues=decomposed_issues,
            dispute_frame=dispute_frame,
            issue_keywords=issue_keywords,
            limit_per_source=effective_limit,
            question=query,
            authorization=authorization,
            embedding_cache=embedding_cache,
            budget=budget,
        )
        record(
            "per_issue_vector_retrieval",
            vector_started,
            issue_count=len(decomposed_issues),
            provider_calls=budget["provider_calls"],
            candidate_chunks=budget["candidate_chunks"],
        )

        named_started = started()
        try:
            named_result = retrieval_acquisition.merge_named_authority(
                db=db,
                query=query,
                conversation_context=conversation_context,
                named_provisions=named_provisions,
                issue_pools=issue_pools,
                retrieval_gaps=retrieval_gaps,
                authorization=authorization,
            )
        except Exception:
            named_result = {"obligations": [], "gaps": []}
        record(
            "named_provision_retrieval",
            named_started,
            obligations=len(named_result.get("obligations") or []),
        )
        if supplement_with_orchestrator:
            orchestrator_started = started()
            KnowledgeRetrievalService._supplement_with_orchestrator(
                db=db,
                query=query,
                issue_pools=issue_pools,
                authorization=authorization,
                embedding_cache=embedding_cache,
                budget=budget,
                issue_analysis=analysis,
                indexed_source_types=indexed_source_types,
            )
            record("retrieval_agents", orchestrator_started)
        cross_reference_started = started()
        cross_reference_result = (
            retrieval_acquisition.merge_grounded_cross_references(
                db=db,
                issue_pools=issue_pools,
                retrieval_gaps=retrieval_gaps,
                authorization=authorization,
            )
        )
        record(
            "grounded_cross_reference_retrieval",
            cross_reference_started,
            obligations=len(cross_reference_result.get("obligations") or []),
        )

        curtailed_issue_ids = budget.get("_curtailed_issue_ids", set())
        retrieval_gaps = [
            {**gap, "reason": "retrieval_budget_exhausted"}
            if gap["issue_id"] in curtailed_issue_ids
            and gap.get("reason") == "no_chunks_above_retrieval_threshold"
            else gap
            for gap in retrieval_gaps
            if len(issue_pools.get(gap["issue_id"], [])) == 0
            or gap.get("issue_type") == "named_authority"
        ]

        retrieved_chunks, merge_metadata = retrieval_pool.merge_issue_retrieval_pools(
            issue_pools,
            MAX_CHUNKS_TO_RANKER,
        )

        all_chunks = [item.chunk for item in retrieved_chunks]

        for chunk, retrieved in zip(all_chunks, retrieved_chunks):
            chunk.retrieval_metadata = retrieved.retrieval_metadata

        grouped_results = {
            provider.source_type: []
            for provider in retrieval_acquisition.PROVIDERS
        }
        grouped_results.setdefault("ARBITRATION", [])
        grouped_results.setdefault("SUPERVISOR_MANUAL", [])

        for retrieved in retrieved_chunks:
            chunk = retrieved.chunk
            source_type = chunk.source_document.source_type

            if source_type not in grouped_results:
                continue

            if len(grouped_results[source_type]) >= effective_limit:
                continue

            grouped_results[source_type].append(
                retrieval_pool.chunk_to_source_dict(chunk)
            )

        indexed_source_types = sorted(indexed_source_types)

        record(
            "knowledge_retrieval_total",
            total_started,
            returned_chunks=len(all_chunks),
            embedding_calls=budget["embedding_calls"],
            embedding_attempts_admitted=retrieval_acquisition.embedding_allowance(budget).used,
            embedding_operations_curtailed=retrieval_acquisition.curtailed_embeddings(budget),
            provider_calls=budget["provider_calls"],
            provider_cache_hits=budget.get("_provider_cache_hits", 0),
            candidate_chunks=budget["candidate_chunks"],
        )
        return {
            "query": query,
            "known_facts": CanonicalCaseFacts.from_any(known_facts).to_label_list(),
            "issue_analysis": analysis,
            "decomposed_issues": decomposed_issues,
            "expanded_queries": expanded_queries,
            "issue_keywords": issue_keywords,
            "keywords": extract_keywords_from_text(query, limit=12),
            "article_mentions": retrieval_pool.extract_article_mentions(
                query
            ),
            "limit_per_source": effective_limit,
            "results_by_source": grouped_results,
            "all_chunks": all_chunks,
            "retrieved_chunks": retrieved_chunks,
            "issue_pools": issue_pools,
            "merge_metadata": merge_metadata,
            "retrieval_gaps": retrieval_gaps,
            "named_authority_obligations": named_result.get("obligations") or [],
            "named_authority_gaps": named_result.get("gaps") or [],
            "grounded_cross_reference_obligations": (
                cross_reference_result.get("obligations") or []
            ),
            "grounded_cross_reference_gaps": (
                cross_reference_result.get("gaps") or []
            ),
            "indexed_source_types": indexed_source_types,
            "source_coverage_audit": source_coverage_audit,
            "retrieval_budget": {
                "embedding_calls": budget["embedding_calls"],
                "embedding_attempts_admitted": retrieval_acquisition.embedding_allowance(budget).used,
                "embedding_operations_curtailed": retrieval_acquisition.curtailed_embeddings(budget),
                "provider_calls": budget["provider_calls"],
                "candidate_chunks": budget["candidate_chunks"],
                "max_embedding_calls": get_settings().retrieval.legacy_max_total_embedding_calls,
                "max_provider_calls": get_settings().retrieval.legacy_max_provider_calls,
                "max_candidate_chunks": get_settings().retrieval.legacy_max_total_candidate_chunks,
            },
        }

    @staticmethod
    def search_global_corpus_internal(
        db: Session,
        query: str,
        *,
        principal_id: str,
        limit_per_source: int = 8,
        known_facts=None,
        named_provisions=None,
        conversation_context: str = "",
    ):
        """Explicit trusted-internal legacy search over the global corpus.

        API routes must never call this helper.
        """
        from app.services.retrieval.models import RetrievalAuthorizationContext

        if not str(principal_id or "").strip():
            raise ValueError("principal_id is required for trusted internal search")

        return KnowledgeRetrievalService.search_all(
            db,
            query,
            RetrievalAuthorizationContext.global_corpus(
                principal_id=str(principal_id).strip(),
            ),
            limit_per_source=limit_per_source,
            known_facts=known_facts,
            named_provisions=named_provisions,
            conversation_context=conversation_context,
        )
