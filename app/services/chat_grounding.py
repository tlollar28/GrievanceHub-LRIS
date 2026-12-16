"""Assemble chat context from bounded case reads and optional current evidence."""

from __future__ import annotations
from typing import Any
from sqlalchemy.orm import Session
from app.database.models import CaseReportVersion, GrievanceCase
from app.services import case_repository, case_context_values, case_report_metadata, case_workspace_reader
from app.services import chat_source_retrieval
from app.services.chat_source_retrieval import CHAT_RETRIEVAL_LIMIT_PER_SOURCE
from app.services.chat_response_contract import AUTHORITY_SECTION_KEYS


FOLLOW_UP_INTENT = "follow_up"



def report_root(report_version: CaseReportVersion) -> dict:
    report_data = report_version.report_data or {}
    if isinstance(report_data.get("report"), dict):
        return report_data["report"]
    return report_data if isinstance(report_data, dict) else {}


def wrapper_data(report_version: CaseReportVersion) -> dict:
    report_data = report_version.report_data or {}
    return report_data if isinstance(report_data, dict) else {}


def authority_items(report: dict, key: str) -> list[dict]:
    section = report.get(key)
    if isinstance(section, list):
        return [item for item in section if isinstance(item, dict)]
    return []


def collect_saved_authorities(
    report_version: CaseReportVersion,
) -> list[dict[str, Any]]:
    """Return deduplicated saved-report authorities with source metadata."""
    report = report_root(report_version)
    wrapper = wrapper_data(report_version)
    candidates: list[dict[str, Any]] = []

    for key in AUTHORITY_SECTION_KEYS:
        for item in authority_items(report, key):
            serialized = serialize_authority(item)
            serialized["authority_section"] = key
            candidates.append(serialized)

    for item in report.get("supporting_evidence") or []:
        if isinstance(item, dict):
            serialized = serialize_authority(item)
            serialized["authority_section"] = "supporting_evidence"
            candidates.append(serialized)

    ranked = wrapper.get("ranked_authorities") or report_version.ranked_authorities or []
    for item in ranked:
        if isinstance(item, dict):
            serialized = serialize_authority(item)
            serialized["authority_section"] = "ranked_authorities"
            candidates.append(serialized)

    authorities: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, int | None]] = set()
    for item in candidates:
        quote = str(item.get("direct_quote") or "").strip()
        if not quote:
            continue
        key = (
            quote.casefold(),
            str(item.get("document_type") or "").casefold(),
            str(item.get("document_name") or "").casefold(),
            item.get("page"),
        )
        if key in seen:
            continue
        seen.add(key)
        authorities.append(item)
    return authorities


def serialize_authority(item: dict) -> dict:
    citation = item.get("citation") if isinstance(item.get("citation"), dict) else {}
    return {
        **{key: citation.get(key) or item.get(key) for key in ("source_id", "source_document_id", "source_chunk_id")},
        "article_or_section": item.get("article_or_section"),
        "issue": item.get("issue") or item.get("legal_issue"),
        "role": item.get("role"),
        "direct_quote": item.get("direct_quote"),
        "document_type": citation.get("document_type") or item.get("document_type"),
        "document_name": citation.get("document_name") or item.get("document_name"),
        "page": citation.get("page") if citation.get("page") is not None else item.get("page"),
    }


def prior_followups(
    case: GrievanceCase,
    *,
    db: Session | None = None,
    limit: int | None = None,
) -> list[dict]:
    from app.services.case_contracts import AI_CONTEXT_PRIOR_FOLLOWUP_LIMIT

    if limit is None:
        limit = AI_CONTEXT_PRIOR_FOLLOWUP_LIMIT

    messages = (
        case_repository.fetch_recent_follow_up_messages(db, case.id, limit=limit)
        if db is not None and getattr(case, "id", None) is not None
        else sorted(case.messages or [], key=lambda m: m.created_at)
    )
    thread: list[dict] = []
    for message in messages:
        meta = message.message_metadata or {}
        if meta.get("intent") != FOLLOW_UP_INTENT:
            continue
        thread.append(
            {
                "role": message.role,
                "content": message.content,
                "metadata": meta,
            }
        )
    if limit is not None and limit >= 0:
        thread = thread[-limit:]
    return thread


def build_grounding_package(
    case: GrievanceCase,
    report_version: CaseReportVersion,
    *,
    db: Session | None = None,
    question: str | None = None,
    restored_case_context: dict[str, Any] | None = None,
    attach_retrieval: bool = False,
    limit_per_source: int = CHAT_RETRIEVAL_LIMIT_PER_SOURCE,
) -> dict[str, Any]:
    report = report_root(report_version)
    wrapper = wrapper_data(report_version)
    retrieval_gaps = report_version.retrieval_gaps
    if not isinstance(retrieval_gaps, dict):
        retrieval_gaps = wrapper.get("retrieval_gaps") or {}
        if not isinstance(retrieval_gaps, dict):
            retrieval_gaps = {}
        limitations = report.get("limitations")
        if isinstance(limitations, dict) and isinstance(limitations.get("retrieval_gaps"), dict):
            retrieval_gaps = {**retrieval_gaps, **limitations["retrieval_gaps"]}

    source_coverage_audit = report_version.source_coverage_audit
    if source_coverage_audit is None:
        source_coverage_audit = retrieval_gaps.get("source_coverage_audit") or []

    report_summary = report_version.report_summary or {}
    if not report_summary:
        report_summary = case_report_metadata.build_report_summary(case, wrapper)

    authority_sections = {
        key: [
            serialize_authority(item)
            for item in authority_items(report, key)
        ]
        for key in AUTHORITY_SECTION_KEYS
    }

    detailed = report.get("detailed_analysis") if isinstance(report.get("detailed_analysis"), dict) else {}
    limitations = report.get("limitations") if isinstance(report.get("limitations"), dict) else {}
    saved_report_authorities = collect_saved_authorities(
        report_version
    )
    saved_report_authority_quotes = [
        str(item.get("direct_quote") or "").strip()
        for item in saved_report_authorities
        if str(item.get("direct_quote") or "").strip()
    ]

    package: dict[str, Any] = {
        "case_uuid": case.case_uuid,
        "report_version_number": report_version.version_number,
        "report_version_id": report_version.id,
        "initial_question": case.initial_question,
        "known_facts": case.known_facts or {},
        "uploaded_files": case_context_values._collect_asset_upload_metadata(case),
        "report_summary": report_summary,
        "retrieval_gaps": retrieval_gaps,
        "source_coverage_audit": source_coverage_audit,
        "quick_assessment": report.get("quick_assessment") or {},
        "key_violations": authority_sections.get("key_contract_violations") or [],
        "authority_sections": authority_sections,
        "recommended_remedy": report.get("recommended_remedy") or {},
        "evidence_to_gather": detailed.get("evidence_to_gather") or [],
        "limitations_caveats": limitations.get("caveats") or [],
        "facts_still_needed": retrieval_gaps.get("facts_still_needed")
        or limitations.get("missing_facts")
        or [],
        "issue_analysis": report_version.issue_analysis or wrapper.get("issue_analysis") or {},
        "evidence_items": report_version.evidence_items
        or report.get("supporting_evidence")
        or [],
        "prior_followups": prior_followups(case, db=db),
        "saved_report_authorities": saved_report_authorities,
        "saved_report_authority_quotes": saved_report_authority_quotes,
        "saved_quotes": saved_report_authority_quotes,
        "indexed_source_types_available": chat_source_retrieval.live_indexed_source_types(
            db
        ),
        "unindexed_sources_disclosed": list(
            retrieval_gaps.get("unindexed_sources_requested") or []
        ),
        "retrieval_status": "skipped",
        "retrieval_error": False,
    }

    # Application owns case memory; AI consumes restored case state.
    continuity = restored_case_context
    if continuity is None and db is not None:
        continuity = case_workspace_reader.build_restored_interaction_context(
            db,
            case,
            question or "",
        )
    if continuity:
        package["ai_continuity_context"] = continuity
        package["case_state"] = continuity.get("case_state") or {}
        package["continuity_summary"] = continuity.get("continuity_summary") or {}
        package["important_historical_decisions"] = (
            continuity.get("important_historical_decisions") or []
        )
        package["durable_conversation_signals"] = (
            continuity.get("durable_conversation_signals") or []
        )
        package["official_artifacts"] = continuity.get("official_artifacts") or []
        package["official_artifact_index"] = (
            continuity.get("official_artifact_index") or []
        )
        package["official_artifact_count"] = continuity.get("official_artifact_count")
        package["latest_official_report"] = continuity.get("latest_official_report")
        package["latest_official_grievance"] = continuity.get(
            "latest_official_grievance"
        )
        package["retrieved_case_memory"] = continuity.get("retrieved_case_memory") or {}
        package["workflow_state"] = continuity.get("workflow_state") or {}
        package["draft_state"] = continuity.get("draft_state") or {}
        package["evidence_assets"] = continuity.get("evidence_assets") or []
        package["ai_context_restored"] = True
        package["restore_action_required"] = False
        package["case_is_system_of_record"] = True
        # Prefer cumulative known facts from restored case state.
        if continuity.get("known_facts"):
            package["known_facts"] = continuity["known_facts"]
    package["grounding_mode"] = "case_report"
    package.setdefault("retrieved_source_passages", [])
    if attach_retrieval and db is not None and question:
        chat_source_retrieval.attach_source_retrieval(
            package,
            db,
            question,
            limit_per_source=limit_per_source,
        )
    return package


def build_memory_only_grounding_package(
    case: GrievanceCase,
    *,
    db: Session | None = None,
    question: str | None = None,
    restored_case_context: dict[str, Any] | None = None,
    attach_retrieval: bool = False,
    limit_per_source: int = CHAT_RETRIEVAL_LIMIT_PER_SOURCE,
) -> dict[str, Any]:
    """Ground chat from Case Memory when no saved analysis report exists.

    Live indexed-corpus retrieval is attached separately via
    ``attach_source_retrieval`` so chat is not limited to Case Memory alone.
    """
    restored = restored_case_context
    if restored is None and db is not None:
        restored = case_workspace_reader.build_restored_interaction_context(
            db,
            case,
            question or "",
        )
    package: dict[str, Any] = {
        "case_uuid": case.case_uuid,
        "report_version_number": None,
        "report_version_id": None,
        "initial_question": case.initial_question,
        "known_facts": case.known_facts or {},
        "uploaded_files": case_context_values._collect_asset_upload_metadata(case),
        "report_summary": {},
        "retrieval_gaps": {},
        "source_coverage_audit": [],
        "quick_assessment": {},
        "key_violations": [],
        "authority_sections": {key: [] for key in AUTHORITY_SECTION_KEYS},
        "recommended_remedy": {},
        "evidence_to_gather": [],
        "limitations_caveats": [
            "No analysis report has been saved yet. "
            "Answer using Case Memory, conversation context, and retrieved "
            "indexed source passages."
        ],
        "facts_still_needed": [],
        "issue_analysis": {},
        "evidence_items": [],
        "prior_followups": prior_followups(case, db=db),
        "saved_report_authorities": [],
        "saved_report_authority_quotes": [],
        "saved_quotes": [],
        "retrieved_source_passages": [],
        "indexed_source_types_available": chat_source_retrieval.live_indexed_source_types(
            db
        ),
        "unindexed_sources_disclosed": [],
        "grounding_mode": "case_memory_only",
        "retrieval_status": "skipped",
        "retrieval_error": False,
    }
    if restored:
        package["ai_continuity_context"] = restored
        package["case_state"] = restored.get("case_state") or {}
        package["continuity_summary"] = restored.get("continuity_summary") or {}
        package["important_historical_decisions"] = (
            restored.get("important_historical_decisions") or []
        )
        package["durable_conversation_signals"] = (
            restored.get("durable_conversation_signals") or []
        )
        package["official_artifacts"] = restored.get("official_artifacts") or []
        package["official_artifact_index"] = (
            restored.get("official_artifact_index") or []
        )
        package["retrieved_case_memory"] = restored.get("retrieved_case_memory") or {}
        package["workflow_state"] = restored.get("workflow_state") or {}
        package["draft_state"] = restored.get("draft_state") or {}
        package["evidence_assets"] = restored.get("evidence_assets") or []
        package["ai_context_restored"] = True
        package["restore_action_required"] = False
        package["case_is_system_of_record"] = True
        if restored.get("known_facts"):
            package["known_facts"] = restored["known_facts"]
    if attach_retrieval and db is not None and question:
        chat_source_retrieval.attach_source_retrieval(
            package,
            db,
            question,
            limit_per_source=limit_per_source,
        )
    return package
