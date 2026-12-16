"""Acquire eligible evidence with bounded embedding/provider work and isolated read sessions.

Pool assembly and research planning are separate. No caller transaction is
committed or rolled back here; provider sessions are owned and closed locally.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context

from sqlalchemy.orm import Session

from app.retrieval_config import MIN_EMBEDDING_SIMILARITY
from app.settings import get_settings
from app.services.ai_execution import AttemptAllowance, embedding_attempt_allowance
from app.services.ai_model_gateway import AIGatewayError, AttemptAllowanceExhausted
from app.services.embedding_service import EmbeddingService
from app.services.source_eligibility import evidence_predicates
from app.services import retrieval_pool
from app.services.providers.contract_provider import ContractProvider
from app.services.providers.elm_provider import ELMProvider
from app.services.providers.cim_provider import CIMProvider
from app.services.providers.lmou_provider import LMOUProvider
from app.services.relevance_utils import RetrievedChunk, is_boilerplate_chunk


PROVIDERS = [
    ContractProvider(),
    ELMProvider(),
    CIMProvider(),
    LMOUProvider(),
]


def get_indexed_source_types(db: Session, authorization=None) -> set[str]:
    from app.database.models import SourceChunk, SourceDocument
    from app.services.providers.base_provider import BaseProvider

    query = (
        db.query(SourceDocument.source_type)
        .join(SourceChunk, SourceChunk.source_document_id == SourceDocument.id)
        .filter(*evidence_predicates(authorization))
    )
    # Reuse provider authorization predicates without instantiating
    # the abstract BaseProvider (Python 3.14+ rejects abstract __new__).
    predicates = BaseProvider._authorization_predicates(authorization)
    if len(predicates) == 1:
        query = query.filter(predicates[0])
    elif predicates:
        from sqlalchemy import or_

        query = query.filter(or_(*predicates))
    rows = query.distinct().all()
    return {
        str(row[0]).upper()
        for row in rows
        if row and row[0]
    }


def merge_named_authority(
    db: Session,
    query: str,
    conversation_context: str,
    named_provisions,
    issue_pools: dict[str, list[RetrievedChunk]],
    retrieval_gaps: list[dict],
    authorization,
) -> dict:
    from app.services.named_authority import (
        extract_named_provisions,
        retrieve_named_provisions,
    )

    provisions = list(named_provisions or [])
    if not provisions:
        provisions = extract_named_provisions(
            "\n".join(part for part in (query, conversation_context) if part)
        )
    obligations = [
        {
            "label": item.label,
            "number": item.number,
            "kind": item.kind,
        }
        for item in provisions
    ]
    if not provisions:
        return {"obligations": [], "gaps": []}

    result = retrieve_named_provisions(db, provisions, authorization)
    named_pool = issue_pools.setdefault("named_authority", [])
    existing = {
        retrieval_pool.chunk_key(item.chunk) for item in named_pool
    }
    for hit in result.hits:
        key = retrieval_pool.chunk_key(hit.retrieved.chunk)
        if key in existing:
            continue
        named_pool.append(hit.retrieved)
        existing.add(key)
        for pool in issue_pools.values():
            pool_keys = {
                retrieval_pool.chunk_key(item.chunk) for item in pool
            }
            if key not in pool_keys:
                pool.append(hit.retrieved)
                break
    for gap in result.gaps:
        retrieval_gaps.append(
            {
                "issue_id": f"named_{gap.get('number')}",
                "issue_type": "named_authority",
                "issue": gap.get("provision") or gap.get("number"),
                "reason": gap.get("reason") or "named_provision_not_in_indexed_corpus",
            }
        )
    return {"obligations": obligations, "gaps": result.gaps}


def merge_grounded_cross_references(
    db: Session,
    issue_pools: dict[str, list[RetrievedChunk]],
    retrieval_gaps: list[dict],
    authorization,
    *,
    max_follow_ups: int = 4,
) -> dict:
    """Follow explicit CONTRACT/CIM references found in retrieved text."""
    from app.services.named_authority import (
        extract_named_provisions,
        retrieve_named_provisions,
    )

    follow_ups: dict[tuple[str, str], tuple] = {}
    candidates = sorted(
        (
            item
            for pool in issue_pools.values()
            for item in pool
            if getattr(item.chunk, "source_document", None) is not None
        ),
        key=lambda item: float(item.combined_score or 0),
        reverse=True,
    )
    for origin in candidates:
        source_type = str(
            getattr(origin.chunk.source_document, "source_type", "") or ""
        ).upper()
        if source_type not in {"CONTRACT", "CIM"}:
            continue
        target_type = "CONTRACT" if source_type == "CIM" else "CIM"
        for provision in extract_named_provisions(origin.chunk.text or ""):
            key = (provision.number.casefold(), target_type)
            follow_ups.setdefault(key, (provision, origin, target_type))
            if len(follow_ups) >= max_follow_ups:
                break
        if len(follow_ups) >= max_follow_ups:
            break

    cross_pool = issue_pools.setdefault("grounded_cross_references", [])
    existing = {
        retrieval_pool.chunk_key(item.chunk)
        for pool in issue_pools.values()
        for item in pool
    }
    obligations: list[dict] = []
    gaps: list[dict] = []
    for provision, origin, target_type in follow_ups.values():
        obligations.append(
            {
                "provision": provision.label,
                "target_source_type": target_type,
                "origin_source_type": str(
                    getattr(origin.chunk.source_document, "source_type", "") or ""
                ).upper(),
            }
        )
        result = retrieve_named_provisions(
            db,
            [provision],
            authorization,
            source_types=(target_type,),
            limit_per_provision=2,
        )
        for hit in result.hits:
            key = retrieval_pool.chunk_key(hit.retrieved.chunk)
            if key in existing:
                continue
            metadata = dict(hit.retrieved.retrieval_metadata or {})
            metadata.update(
                {
                    "named_authority_obligation": False,
                    "retrieval_relationship": "grounded_cross_reference",
                    "cross_reference_from_source_type": str(
                        getattr(
                            origin.chunk.source_document,
                            "source_type",
                            "",
                        )
                        or ""
                    ).upper(),
                    "matched_issue_ids": list(
                        (origin.retrieval_metadata or {}).get(
                            "matched_issue_ids",
                            [],
                        )
                    ),
                }
            )
            hit.retrieved.retrieval_metadata = metadata
            cross_pool.append(hit.retrieved)
            existing.add(key)
        for gap in result.gaps:
            gap_payload = {
                "issue_id": (
                    f"cross_reference_{target_type.lower()}_"
                    f"{gap.get('number')}"
                ),
                "issue_type": "grounded_cross_reference",
                "issue": gap.get("provision") or gap.get("number"),
                "reason": "cross_referenced_provision_not_in_indexed_corpus",
                "source_type": target_type,
            }
            gaps.append(gap_payload)
            retrieval_gaps.append(gap_payload)
    return {"obligations": obligations, "gaps": gaps}


def embedding_allowance(budget: dict) -> AttemptAllowance:
    return budget.setdefault(
        "_embedding_attempts",
        AttemptAllowance(get_settings().retrieval.legacy_max_total_embedding_calls),
    )


def remaining_embedding_calls(budget: dict) -> int:
    allowance = embedding_allowance(budget)
    return max(0, allowance.limit - max(int(budget["embedding_calls"]), allowance.used))


def curtailed_embeddings(budget: dict | None) -> int:
    return int((budget or {}).get("_embedding_curtailed", 0))


def record_curtailed_issues(budget: dict, issues: list[dict | None]) -> None:
    budget.setdefault("_curtailed_issue_ids", set()).update(
        issue["issue_id"] for issue in issues if issue and issue.get("issue_id")
    )


def create_counted_embedding(text: str, budget: dict) -> list[float]:
    try:
        if not remaining_embedding_calls(budget):
            raise AttemptAllowanceExhausted()
        budget["embedding_calls"] += 1
        with embedding_attempt_allowance(embedding_allowance(budget)):
            return EmbeddingService.create_embedding(text)
    except AttemptAllowanceExhausted:
        budget["_embedding_curtailed"] = curtailed_embeddings(budget) + 1
        raise


def prime_embedding_cache(
    queries: list[str],
    embedding_cache: dict[str, list[float]],
    budget: dict[str, int],
    *,
    max_workers: int = 4,
) -> None:
    """Embed independent, deduplicated first-pass queries concurrently."""
    remaining = remaining_embedding_calls(budget)
    unique = [
        query
        for query in dict.fromkeys(
            str(item or "").strip() for item in queries if str(item or "").strip()
        )
        if query not in embedding_cache
    ][:remaining]
    if not unique:
        return
    workers = max(1, min(max_workers, len(unique)))
    budget["embedding_calls"] += len(unique)
    with embedding_attempt_allowance(embedding_allowance(budget)), ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix="analysis-embedding",
    ) as executor:
        futures = {
            executor.submit(copy_context().run, EmbeddingService.create_embedding, query): query
            for query in unique
        }
        for future in as_completed(futures):
            query = futures[future]
            try:
                embedding_cache[query] = future.result()
            except AIGatewayError:
                # The main-thread pass embeds an uncached query again and surfaces its error.
                continue


def retrieve_queries_into_pool(
    db: Session,
    queries: list[str],
    limit_per_source: int,
    issue: dict | None = None,
    allowed_source_types: set[str] | None = None,
    *,
    authorization=None,
    embedding_cache: dict[str, list[float]] | None = None,
    budget: dict[str, int] | None = None,
    issued_queries: list[str] | None = None,
) -> dict[tuple, RetrievedChunk]:
    chunk_map: dict[tuple, RetrievedChunk] = {}
    cache = embedding_cache if embedding_cache is not None else {}
    counters = budget if budget is not None else {
        "embedding_calls": 0,
        "provider_calls": 0,
        "candidate_chunks": 0,
    }
    provider_result_cache = counters.setdefault("_provider_result_cache", {})
    counters.setdefault("_provider_cache_hits", 0)
    bind = None
    try:
        bind = db.get_bind()
    except Exception:
        bind = None
    dialect_name = str(
        getattr(getattr(bind, "dialect", None), "name", "") or ""
    ).casefold()

    deduped_queries = list(
        dict.fromkeys(
            str(item).strip()
            for item in queries
            if item is not None and str(item).strip()
        )
    )[:get_settings().retrieval.legacy_max_queries_per_issue]

    for expanded_query in deduped_queries:
        if counters["candidate_chunks"] >= get_settings().retrieval.legacy_max_total_candidate_chunks:
            break

        if expanded_query in cache:
            query_embedding = cache[expanded_query]
        else:
            try:
                query_embedding = create_counted_embedding(expanded_query, counters)
            except AttemptAllowanceExhausted:
                record_curtailed_issues(counters, [issue])
                continue
            cache[expanded_query] = query_embedding

        eligible_providers = []
        results_by_source = {}
        for provider in PROVIDERS:
            if (
                allowed_source_types is not None
                and provider.source_type not in allowed_source_types
            ):
                continue
            cache_key = (
                expanded_query,
                provider.source_type,
                limit_per_source,
            )
            if cache_key in provider_result_cache:
                results_by_source[provider.source_type] = provider_result_cache[
                    cache_key
                ]
                counters["_provider_cache_hits"] += 1
                continue
            if counters["provider_calls"] >= get_settings().retrieval.legacy_max_provider_calls:
                continue
            counters["provider_calls"] += 1
            eligible_providers.append(provider)

        def search_provider(provider):
            # SQLAlchemy sessions are not thread-safe. Live PostgreSQL
            # searches therefore use one short-lived read session per
            # independent source provider; tests and non-PostgreSQL
            # adapters retain the established sequential session path.
            if dialect_name == "postgresql" and bind is not None:
                with Session(bind=bind) as provider_db:
                    return provider.search(
                        db=provider_db,
                        query_embedding=query_embedding,
                        limit=limit_per_source,
                        authorization=authorization,
                    )
            return provider.search(
                db=db,
                query_embedding=query_embedding,
                limit=limit_per_source,
                authorization=authorization,
            )

        if len(eligible_providers) > 1 and dialect_name == "postgresql":
            with ThreadPoolExecutor(
                max_workers=len(eligible_providers),
                thread_name_prefix="analysis-provider",
            ) as executor:
                futures = {
                    executor.submit(copy_context().run, search_provider, provider): provider
                    for provider in eligible_providers
                }
                for future in as_completed(futures):
                    provider = futures[future]
                    results_by_source[provider.source_type] = future.result()
        else:
            for provider in eligible_providers:
                results_by_source[provider.source_type] = search_provider(provider)

        if issued_queries is not None and results_by_source:
            issued_queries.append(expanded_query)

        for provider in PROVIDERS:
            if (
                allowed_source_types is not None
                and provider.source_type not in allowed_source_types
            ):
                continue
            results = results_by_source.get(provider.source_type)
            if results is None:
                continue
            cache_key = (
                expanded_query,
                provider.source_type,
                limit_per_source,
            )
            provider_result_cache.setdefault(cache_key, results)

            for chunk, distance in results:
                if counters["candidate_chunks"] >= get_settings().retrieval.legacy_max_total_candidate_chunks:
                    break
                counters["candidate_chunks"] += 1
                embedding_similarity = max(0.0, 1.0 - float(distance))

                if embedding_similarity < MIN_EMBEDDING_SIMILARITY:
                    continue

                if is_boilerplate_chunk(chunk.text or ""):
                    continue

                key = retrieval_pool.chunk_key(chunk)

                if key not in chunk_map:
                    metadata = {}
                    if issue and issue.get("issue_id"):
                        metadata["matched_issue_ids"] = [issue["issue_id"]]

                    chunk_map[key] = RetrievedChunk(
                        chunk=chunk,
                        best_embedding_distance=float(distance),
                        matched_query_count=1,
                        retrieval_metadata=metadata,
                    )
                else:
                    existing = chunk_map[key]
                    existing.matched_query_count += 1
                    if float(distance) < existing.best_embedding_distance:
                        existing.best_embedding_distance = float(distance)

                    if issue and issue.get("issue_id"):
                        ids = set(
                            existing.retrieval_metadata.get(
                                "matched_issue_ids",
                                [],
                            )
                        )
                        ids.add(issue["issue_id"])
                        existing.retrieval_metadata["matched_issue_ids"] = sorted(
                            ids
                        )

    return chunk_map
