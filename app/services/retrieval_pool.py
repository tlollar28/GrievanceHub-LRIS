"""Deterministic retrieval pool assembly and source payload projection.

Acquisition, authorization and budgets remain with the retrieval coordinators.
These functions only score, deduplicate and project already-acquired evidence.
"""
import re
from app.database.models import SourceChunk
from app.retrieval_config import MAX_CHUNKS_PER_ISSUE, MIN_CHUNKS_PER_ISSUE
from app.services.relevance_utils import RetrievedChunk, score_chunk_for_issue, passes_retrieval_gate, passage_describes_management_leave_commitment, passage_states_employee_entitlement_rule
from app.services.issue_research_plan import extract_issue_keywords_for_issue



def extract_article_mentions(query: str) -> list[str]:
    q = query.lower()

    patterns = [
        r"article\s+\d+(?:\.\d+)?",
        r"section\s+\d+(?:\.\d+)?",
        r"elm\s+\d+(?:\.\d+)?",
    ]

    mentions = []

    for pattern in patterns:
        mentions.extend(re.findall(pattern, q))

    return list(dict.fromkeys(mentions))


def chunk_key(chunk):
    return (
        chunk.source_document_id,
        chunk.page_number,
        chunk.chunk_index,
    )


def evidence_to_retrieved(evidence) -> RetrievedChunk | None:
    from types import SimpleNamespace

    source = getattr(evidence, "source_document", None)
    if source is None:
        source = SimpleNamespace(
            source_id=evidence.canonical_source_id,
            name=evidence.source_title,
            source_type=evidence.source_type,
        )
    chunk = SimpleNamespace(
        id=evidence.chunk_id,
        source_document_id=evidence.source_document_id,
        source_document=source,
        page_number=evidence.page_number,
        chunk_index=evidence.chunk_index,
        text=evidence.chunk_text,
        retrieval_metadata={
            "retrieval_agent": evidence.retrieval_agent,
            "retrieval_domain": evidence.retrieval_domain,
            "evidence_role": evidence.evidence_role,
            "retrieval_relationship": "bounded_agent",
            "content_trust": evidence.content_trust,
        },
    )
    return RetrievedChunk(
        chunk=chunk,
        best_embedding_distance=float(evidence.raw_vector_distance),
        matched_query_count=1,
        combined_score=float(evidence.final_relevance_score),
        retrieval_metadata=chunk.retrieval_metadata,
    )


def ingest_orchestration_result(issue_pools, result) -> None:
    agent_pool = issue_pools.setdefault("bounded_agents", [])
    existing = {
        chunk_key(item.chunk)
        for pool in issue_pools.values()
        for item in pool
    }
    for evidence in getattr(result, "results", ()) or ():
        retrieved = evidence_to_retrieved(evidence)
        if retrieved is None:
            continue
        key = chunk_key(retrieved.chunk)
        if key in existing:
            continue
        agent_pool.append(retrieved)
        existing.add(key)


def score_chunk_match(
    retrieved: RetrievedChunk,
    issue_keywords: list[str],
    dispute_frame: dict | None = None,
    issue: dict | None = None,
    global_keywords: list[str] | None = None,
    question: str = "",
) -> float:
    mention_source = " ".join(issue_keywords)
    if global_keywords:
        mention_source = f"{mention_source} {' '.join(global_keywords)}"
    article_mentions = extract_article_mentions(
        mention_source
    )

    return score_chunk_for_issue(
        retrieved=retrieved,
        issue_keywords=issue_keywords,
        dispute_frame=dispute_frame,
        issue=issue,
        article_mentions=article_mentions,
        global_keywords=global_keywords,
        question=question,
    )


def append_passing_chunks_to_pool(
    chunk_map: dict[tuple, RetrievedChunk],
    pool: list[RetrievedChunk],
    issue_keywords_for_issue: list[str],
    dispute_frame: dict | None,
    issue: dict,
    global_keywords: list[str],
    question: str = "",
) -> None:
    existing_keys = {
        chunk_key(item.chunk) for item in pool
    }
    scored_candidates: list[tuple[float, RetrievedChunk]] = []

    for retrieved in chunk_map.values():
        score = score_chunk_match(
            retrieved,
            issue_keywords_for_issue,
            dispute_frame=dispute_frame,
            issue=issue,
            global_keywords=global_keywords,
            question=question,
        )
        if passes_retrieval_gate(
            retrieved,
            score,
            dispute_frame=dispute_frame,
            question=question,
        ):
            retrieved.combined_score = score
            scored_candidates.append((score, retrieved))

    scored_candidates.sort(key=lambda item: item[0], reverse=True)

    for _score, retrieved in scored_candidates:
        key = chunk_key(retrieved.chunk)
        if key in existing_keys:
            continue
        existing_keys.add(key)
        pool.append(retrieved)


def pool_has_contract_leave_commitment(
    issue_pools: dict[str, list[RetrievedChunk]],
) -> bool:
    for pool in issue_pools.values():
        for item in pool:
            doc = getattr(item.chunk, "source_document", None)
            if not doc or str(doc.source_type or "").upper() != "CONTRACT":
                continue
            text = item.chunk.text or ""
            if passage_describes_management_leave_commitment(
                text
            ) or passage_states_employee_entitlement_rule(text):
                return True
    return False


def assign_global_candidates(
    global_map: dict[tuple, RetrievedChunk], issue_pools: dict[str, list[RetrievedChunk]],
    decomposed_issues: list[dict], issue_keywords: list[str],
    dispute_frame: dict | None, query: str,
) -> None:
    for retrieved in global_map.values():
        best_score = 0.0
        best_issue_id = "global"
        best_issue = None
        best_keywords = issue_keywords

        global_score = score_chunk_match(
            retrieved,
            issue_keywords,
            dispute_frame=dispute_frame,
            issue=None,
            global_keywords=issue_keywords,
            question=query,
        )
        best_score = global_score

        for issue in decomposed_issues:
            ikw = extract_issue_keywords_for_issue(issue, dispute_frame)
            scored = score_chunk_match(
                retrieved,
                ikw,
                dispute_frame=dispute_frame,
                issue=issue,
                global_keywords=issue_keywords,
                question=query,
            )
            if scored > best_score:
                best_score = scored
                best_issue_id = issue["issue_id"]
                best_issue = issue
                best_keywords = ikw

        if not passes_retrieval_gate(
            retrieved,
            best_score,
            dispute_frame=dispute_frame,
            question=query,
        ):
            continue

        score_chunk_match(
            retrieved,
            best_keywords,
            dispute_frame=dispute_frame,
            issue=best_issue,
            global_keywords=issue_keywords,
            question=query,
        )
        retrieved.combined_score = best_score

        pool = issue_pools.setdefault(best_issue_id, [])
        key = chunk_key(retrieved.chunk)
        existing_keys = {
            chunk_key(item.chunk) for item in pool
        }
        if key in existing_keys:
            continue

        pool.append(retrieved)



def merge_issue_retrieval_pools(
    issue_pools: dict[str, list],
    max_total: int,
) -> tuple[list, dict]:
    merged_by_key: dict[tuple, RetrievedChunk] = {}
    per_issue_counts: dict[str, int] = {}

    for issue_id, pool in (issue_pools or {}).items():
        sorted_pool = sorted(
            pool or [],
            key=lambda item: getattr(item, "combined_score", 0.0),
            reverse=True,
        )
        kept = 0

        for retrieved in sorted_pool[:MAX_CHUNKS_PER_ISSUE]:
            chunk = retrieved.chunk
            key = (
                chunk.source_document_id,
                chunk.page_number,
                chunk.chunk_index,
            )

            if key not in merged_by_key:
                merged_by_key[key] = retrieved
            else:
                existing = merged_by_key[key]
                existing_ids = set(
                    existing.retrieval_metadata.get("matched_issue_ids", [])
                )
                new_ids = set(
                    retrieved.retrieval_metadata.get("matched_issue_ids", [])
                )
                existing_ids.update(new_ids)
                existing.retrieval_metadata["matched_issue_ids"] = sorted(
                    existing_ids
                )
                if retrieved.combined_score > existing.combined_score:
                    existing.combined_score = retrieved.combined_score
                    existing.keyword_overlap = retrieved.keyword_overlap
                    existing.best_embedding_distance = (
                        retrieved.best_embedding_distance
                    )
                    existing.matched_query_count = max(
                        existing.matched_query_count,
                        retrieved.matched_query_count,
                    )

            kept += 1

        per_issue_counts[issue_id] = kept

    merged = sorted(
        merged_by_key.values(),
        key=lambda item: item.combined_score,
        reverse=True,
    )

    if len(merged) > max_total:
        merged = merged[:max_total]

    for issue_id, pool in (issue_pools or {}).items():
        if len(pool or []) < MIN_CHUNKS_PER_ISSUE:
            per_issue_counts.setdefault(issue_id, len(pool or []))

    metadata = {
        "per_issue_counts": per_issue_counts,
        "total_merged": len(merged),
    }

    return merged, metadata


def chunk_to_source_dict(chunk: SourceChunk) -> dict:
    source = chunk.source_document
    metadata = getattr(chunk, "retrieval_metadata", {}) or {}

    return {
                "source_id": getattr(source, "source_id", None),
                "source_document_id": getattr(chunk, "source_document_id", None) or getattr(source, "id", None),
                "source_chunk_id": getattr(chunk, "id", None),
                "document_name": source.name,
        "document_type": source.source_type,
        "page": chunk.page_number,
        "chunk": chunk.chunk_index,
        "text": chunk.text,
        "retrieval_metadata": metadata,
        "retrieval_relationship": "embedding_retrieval",
    }
