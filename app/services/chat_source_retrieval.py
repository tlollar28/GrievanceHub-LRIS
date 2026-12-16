"""Bounded chat evidence acquisition and revalidation, using shared retrieval authorization."""

from __future__ import annotations

from app.services import retrieval_acquisition
import re
from typing import Any
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.services.ai_guardrails import RecoveryAction, FailureCategory, reformulate_retrieval_query
from app.services.chat_response_contract import AUTHORITY_SECTION_KEYS


CHAT_RETRIEVAL_LIMIT_PER_SOURCE = 4

CHAT_RETRIEVAL_MAX_PASSAGES = 12

CHAT_PASSAGE_EXCERPT_CHARS = 1200

CHAT_RETRIEVAL_FACT_LIMIT = 6

CHAT_RETRIEVAL_FACT_VALUE_CHARS = 80



def live_indexed_source_types(db: Session | None) -> list[str]:
    """Source types in the index; caller-session SQL faults propagate."""
    if db is None:
        return []
    try:
        return sorted(retrieval_acquisition.get_indexed_source_types(db))
    except SQLAlchemyError:
        raise
    except Exception:
        return []


def tokenize_question(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-zA-Z0-9.']+", (text or "").lower())
        if len(token) >= 4
    }


def build_chat_retrieval_query(
    question: str,
    *,
    known_facts: Any = None,
    max_facts: int = CHAT_RETRIEVAL_FACT_LIMIT,
) -> str:
    """Build a question-centered retrieval query with bounded overlapping facts.

    The current steward question is always primary and is never replaced by
    prior conversation or historical case narrative.
    """
    question = str(question or "").strip()
    if not question:
        return ""

    question_tokens = tokenize_question(question)
    fact_snippets: list[str] = []
    if isinstance(known_facts, dict) and question_tokens:
        for key, value in known_facts.items():
            if len(fact_snippets) >= max_facts:
                break
            key_text = str(key or "").strip()
            value_text = str(value or "").strip()
            if not value_text:
                continue
            if len(value_text) > CHAT_RETRIEVAL_FACT_VALUE_CHARS:
                value_text = value_text[:CHAT_RETRIEVAL_FACT_VALUE_CHARS].rstrip()
            fact_tokens = tokenize_question(
                f"{key_text} {value_text}"
            )
            if not fact_tokens.intersection(question_tokens):
                continue
            fact_snippets.append(f"{key_text}: {value_text}" if key_text else value_text)

    extras: list[str] = []
    if fact_snippets:
        extras.append("Relevant case facts: " + "; ".join(fact_snippets))
    from app.services.issue_discovery import collect_generated_queries

    generated = collect_generated_queries(question, known_facts)
    concept_queries = [
        item
        for item in (generated.get("queries") or [])
        if item and item.casefold() not in question.casefold()
    ][:4]
    if concept_queries:
        extras.append("Research concepts: " + "; ".join(concept_queries))
    named = generated.get("named_provisions") or []
    if named:
        extras.append("Named provisions: " + "; ".join(named[:6]))
    if not extras:
        return question
    combined = question + "\n" + "\n".join(extras)
    return combined[:2000]


def named_authority_chat_passages(
    db: Session,
    query: str,
    *,
    principal_id: str,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    from sqlalchemy.orm import Session as SqlAlchemySession

    from app.services.named_authority import (
        extract_named_provisions,
        retrieve_named_provisions,
    )
    from app.services.retrieval.models import RetrievalAuthorizationContext

    if not isinstance(db, SqlAlchemySession):
        return [], []
    provisions = extract_named_provisions(query)
    if not provisions:
        return [], []
    result = retrieve_named_provisions(
        db,
        provisions,
        RetrievalAuthorizationContext.global_corpus(
            principal_id=str(principal_id).strip() or "follow-up-chat-internal"
        ),
    )
    passages: list[dict[str, Any]] = []
    for hit in result.hits:
        chunk = hit.retrieved.chunk
        source = getattr(chunk, "source_document", None)
        text = str(getattr(chunk, "text", "") or "").strip()
        if not text:
            continue
        passages.append(
            {
                "source_id": getattr(source, "source_id", None),
                "document_type": getattr(source, "source_type", ""),
                "document_name": getattr(source, "name", ""),
                "page": getattr(chunk, "page_number", None),
                "chunk": getattr(chunk, "chunk_index", None),
                "article_or_section": hit.provision.label,
                "excerpt": text[:CHAT_PASSAGE_EXCERPT_CHARS],
                "combined_score": float(hit.retrieved.combined_score or 0.0),
                "provenance": "named_authority_lookup",
                "evidence_role": "named_authority",
                "source_document_id": getattr(chunk, "source_document_id", None),
                "source_chunk_id": getattr(chunk, "id", None),
            }
        )
    return passages, list(result.gaps)


def retrieve_indexed_source_passages(
    db: Session,
    query: str,
    *,
    known_facts: Any = None,
    limit_per_source: int = CHAT_RETRIEVAL_LIMIT_PER_SOURCE,
    max_passages: int = CHAT_RETRIEVAL_MAX_PASSAGES,
    principal_id: str = "follow-up-chat-internal",
) -> dict[str, Any]:
    """Retrieve relevant passages from the configured indexed corpus for chat.

    Uses the shared KnowledgeRetrievalService relevance controls. Does not
    run AuthorityRanker, ReportBuilder, or report-level citation validation.

    ``retrieval_status`` is one of: ``ok``, ``empty``, ``failed``, ``skipped``.
    """
    from app.services.knowledge_retrieval_service import KnowledgeRetrievalService

    # known_facts are incorporated upstream via build_chat_retrieval_query.
    _ = known_facts

    empty: dict[str, Any] = {
        "retrieved_source_passages": [],
        "indexed_source_types": live_indexed_source_types(db),
        "retrieval_query": query,
        "retrieval_performed": False,
        "retrieval_status": "skipped",
        "retrieval_error": False,
        "retrieval_error_class": None,
    }
    if db is None or not str(query or "").strip():
        return empty

    # Chat needs bounded passages, not report issue-decomposition. Use the
    # retrieval orchestrator with an explicit trusted-internal principal so
    # Supervisor Manual evidence is available and authorization cannot be
    # omitted accidentally.
    try:
        orchestration = KnowledgeRetrievalService.retrieve_global_corpus_internal(
            db=db,
            query=query,
            principal_id=principal_id,
            domain="auto",
            limit_per_source=limit_per_source,
            result_limit=max_passages,
        )
    except SQLAlchemyError:
        raise
    except Exception as exc:
        return {
            **empty,
            "indexed_source_types": live_indexed_source_types(
                db
            ),
            "retrieval_status": "failed",
            "retrieval_error": True,
            "retrieval_error_class": type(exc).__name__,
        }

    if orchestration.status in {
        "authorization_failure",
        "validation_failure",
        "complete_failure",
    }:
        return {
            **empty,
            "indexed_source_types": live_indexed_source_types(
                db
            ),
            "retrieval_status": "failed",
            "retrieval_error": True,
            "retrieval_error_class": orchestration.status,
        }

    passages: list[dict[str, Any]] = []
    named_gaps: list[dict[str, str]] = []
    try:
        named_passages, named_gaps = named_authority_chat_passages(
            db,
            query,
            principal_id=principal_id,
        )
        passages.extend(named_passages)
    except SQLAlchemyError:
        raise
    except Exception:
        named_gaps = []

    for evidence in orchestration.results[:max_passages]:
        text = str(evidence.chunk_text or "").strip()
        if not text:
            continue
        metadata = evidence.safe_chunk_metadata or {}
        passages.append(
            {
                "source_id": evidence.canonical_source_id,
                "document_type": evidence.source_type,
                "document_name": evidence.source_title,
                "page": evidence.page_number,
                "chunk": evidence.chunk_index,
                "article_or_section": metadata.get("article_or_section")
                or metadata.get("section")
                or "",
                "excerpt": text[:CHAT_PASSAGE_EXCERPT_CHARS],
                "combined_score": evidence.final_relevance_score,
                "provenance": "retrieved_passage",
                "evidence_role": evidence.evidence_role,
                "content_trust": evidence.content_trust,
                "retrieval_agent": evidence.retrieval_agent,
                "source_document_id": evidence.source_document_id,
                "source_chunk_id": evidence.chunk_id,
            }
        )

    indexed_from_results = {
        str(item.source_type).upper()
        for item in orchestration.results
        if item.source_type
    }
    indexed = sorted(
        indexed_from_results
        or live_indexed_source_types(db)
    )
    seen_keys: set[tuple] = set()
    unique_passages: list[dict[str, Any]] = []
    for item in passages:
        key = (
            item.get("source_document_id"),
            item.get("source_chunk_id"),
            item.get("excerpt"),
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique_passages.append(item)
        if len(unique_passages) >= max_passages:
            break
    return {
        "retrieved_source_passages": unique_passages,
        "indexed_source_types": indexed,
        "retrieval_query": query,
        "retrieval_performed": True,
        "retrieval_status": "ok" if unique_passages else "empty",
        "retrieval_error": False,
        "retrieval_error_class": None,
        "named_authority_gaps": named_gaps,
    }


def attach_source_retrieval(
    package: dict[str, Any],
    db: Session | None,
    question: str,
    *,
    limit_per_source: int = CHAT_RETRIEVAL_LIMIT_PER_SOURCE,
) -> dict[str, Any]:
    """Attach live indexed-corpus retrieval to a chat grounding package."""
    retrieval_query = build_chat_retrieval_query(
        question,
        known_facts=package.get("known_facts"),
    )
    retrieved = retrieve_indexed_source_passages(
        db,
        retrieval_query,
        known_facts=package.get("known_facts"),
        limit_per_source=limit_per_source,
    )
    package["retrieved_source_passages"] = retrieved["retrieved_source_passages"]
    package["retrieval_query"] = retrieved.get("retrieval_query")
    package["retrieval_performed"] = bool(retrieved.get("retrieval_performed"))
    package["retrieval_status"] = retrieved.get("retrieval_status") or "skipped"
    package["retrieval_error"] = bool(retrieved.get("retrieval_error"))
    package["retrieval_error_class"] = retrieved.get("retrieval_error_class")
    package["named_authority_gaps"] = retrieved.get("named_authority_gaps") or []
    package["indexed_source_types_available"] = list(
        retrieved.get("indexed_source_types") or []
    )

    # Stored authority is historical context, not automatic current eligibility.
    from app.services.source_eligibility import revalidate_saved_authorities
    original = package.get("saved_report_authorities") or []
    verified = revalidate_saved_authorities(db, original) if db is not None else []
    rejected_quotes = {str(item.get("direct_quote") or "").strip()
                       for item in original if item not in verified} - {""}
    # Rebuild every citable alias from this single set. Saved summaries and
    # restored artifact bodies are history, never an alternate evidence lane.
    package["saved_report_authorities"] = verified
    package["saved_report_authority_quotes"] = [item["direct_quote"] for item in verified]
    package["saved_quotes"] = list(package["saved_report_authority_quotes"])
    package["authority_sections"] = {
        key: [item for item in verified if item.get("authority_section") == key]
        for key in AUTHORITY_SECTION_KEYS}
    package["key_violations"] = package["authority_sections"].get("key_contract_violations", [])
    package["evidence_items"] = list(verified)
    if rejected_quotes:
        # Conclusions derived from withdrawn evidence cannot be certified by
        # substring filtering. Omit those summaries; retain steward facts.
        for key in ("report_summary", "quick_assessment", "recommended_remedy", "issue_analysis"):
            package[key] = {}

        def historical(value):
            if isinstance(value, dict):
                return {key: (item if key == "known_facts" else historical(item))
                        for key, item in value.items()
                        if key not in {"authority_sections", "key_violations", "evidence_items",
                                       "ranked_authorities", "supporting_evidence", "report_data",
                                       "saved_report_authorities", "saved_quotes", "saved_report_authority_quotes"}}
            if isinstance(value, list):
                return [historical(item) for item in value]
            if isinstance(value, str) and any(quote.casefold() in value.casefold() for quote in rejected_quotes):
                return "[Historical authority omitted: current eligibility was not verified.]"
            return value

        current_fields = {"known_facts", "initial_question", "retrieved_source_passages",
                          "saved_report_authorities", "saved_report_authority_quotes", "saved_quotes",
                          "authority_sections", "key_violations", "evidence_items"}
        for key in list(package):
            if key not in current_fields:
                package[key] = historical(package[key])

    if package.get("report_version_id") is not None:
        package["grounding_mode"] = "case_report_and_indexed_sources"
    else:
        package["grounding_mode"] = "case_memory_and_indexed_sources"

    caveats = [
        str(item)
        for item in (package.get("limitations_caveats") or [])
        if "Case Memory and conversation only" not in str(item)
    ]
    status = package["retrieval_status"]
    if status == "failed":
        caveats.append(
            "Indexed source retrieval was temporarily unavailable for this "
            "question. Answer from Case Memory and conversation context only."
        )
    elif status == "empty":
        caveats.append(
            "No relevant indexed passage was found for this question."
        )
    package["limitations_caveats"] = caveats
    return package


def retry_chat_retrieval(
    db: Session,
    question: str,
    grounding: dict[str, Any],
    action: RecoveryAction,
    finding: object,
    *,
    principal_id: str,
    limit_per_source: int = CHAT_RETRIEVAL_LIMIT_PER_SOURCE,
) -> dict[str, Any]:
    """Retry or reformulate retrieval without changing authorization scope."""

    original = str(grounding.get("retrieval_query") or question)
    category = getattr(finding, "failure_category", FailureCategory.INSUFFICIENT_RETRIEVAL)
    query = original
    if action is RecoveryAction.REFORMULATE_RETRIEVAL:
        query = reformulate_retrieval_query(original, category)
    retrieved = retrieve_indexed_source_passages(
        db,
        query,
        known_facts=grounding.get("known_facts"),
        limit_per_source=limit_per_source,
        principal_id=principal_id,
    )
    updated = dict(grounding)
    updated["retrieved_source_passages"] = retrieved["retrieved_source_passages"]
    updated["indexed_source_types_available"] = retrieved["indexed_source_types"]
    updated["retrieval_query"] = retrieved.get("retrieval_query") or query
    updated["retrieval_performed"] = retrieved.get("retrieval_performed", False)
    updated["retrieval_status"] = retrieved.get("retrieval_status") or "skipped"
    updated["retrieval_error"] = bool(retrieved.get("retrieval_error"))
    updated["retrieval_error_class"] = retrieved.get("retrieval_error_class")
    updated["retrieval_reformulated"] = action is RecoveryAction.REFORMULATE_RETRIEVAL
    return updated
