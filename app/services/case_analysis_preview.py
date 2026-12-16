"""Analysis generation and server-owned review previews; no official version allocation."""
from __future__ import annotations
from app.services import case_context_values, case_report_metadata, case_repository
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.services.ai_observability import current_ai_span, trace_ai_operation
from app.services.ai_guardrails import FailureCategory, RecoveryAction, STEWARD_ANALYSIS_INSUFFICIENT_MESSAGE, reformulate_retrieval_query, run_bounded_recovery, validate_analysis_report
from app.services.analysis_insufficiency import build_steward_insufficiency, steward_visible_text
from app.services.analysis_service import AnalysisService
from app.services.knowledge_retrieval_service import KnowledgeRetrievalService
from app.services.case_contracts import AI_CONTEXT_RECENT_MESSAGE_LIMIT

def review_existing_report(db: Session, case_uuid: str, version_number: int) -> dict:
    """Issue a review copy of an immutable stored report through the same case slot."""
    from app.services.case_memory_service import CaseMemoryService

    version = case_repository.get_report_version(db, case_uuid, version_number)
    preview = {field: getattr(version, field) for field in (
        "report_data", "report_summary", "issue_analysis", "evidence_items",
        "ranked_authorities", "retrieval_gaps", "source_coverage_audit",
    )}
    preview.update(source_version_number=version_number, support_status="valid",
                   review_mode="read_only", editable=False, temporary=True)
    return CaseMemoryService(db).store_current_analysis_preview(case_uuid, preview)


@trace_ai_operation(
    "analysis_generation",
    case_uuid_arg="case_uuid",
    static_fields={"retrieval_backend_identifier": "pgvector"},
)
def build_analysis_report_preview(
    db: Session,
    case_uuid: str,
    limit_per_source: int = 8,
) -> dict:
    """Run the analysis pipeline and return a temporary preview payload.

    Does not create CaseReportVersion, CaseSavedArtifact, or domain events.
    Version numbers are allocated only when the steward Saves.
    """
    from app.services.analysis_timing import record, started

    total_started = started()
    assembly_started = started()
    case = case_repository.get_case(db, case_uuid)
    source_snapshot = case_context_values.preview_source_snapshot(case)
    from app.services.case_memory_service import CaseMemoryService

    case_memory = {}
    try:
        case_memory = CaseMemoryService(db).to_ai_foundation(case_uuid)
    except SQLAlchemyError:
        raise
    except Exception:
        case_memory = {}
    analysis_input = case_context_values.build_analysis_input(
        case,
        case_memory=case_memory if isinstance(case_memory, dict) else {},
    )
    analysis_question = analysis_input.retrieval_query
    case_context = case_context_values.build_case_context(
        case,
        recent_message_limit=AI_CONTEXT_RECENT_MESSAGE_LIMIT,
    )
    case_context["steward_issue"] = analysis_input.steward_issue
    case_context["conversation_context"] = analysis_input.conversation_context
    case_context["known_facts_structured"] = analysis_input.known_facts.to_dict()
    record("case_context_assembly", assembly_started, case_uuid=case_uuid)

    analysis_principal = "case-report-preview-internal"
    retrieval_started = started()
    results = KnowledgeRetrievalService.search_global_corpus_internal(
        db=db,
        query=analysis_question,
        principal_id=analysis_principal,
        limit_per_source=limit_per_source,
        known_facts=analysis_input.known_facts.to_dict(),
        named_provisions=analysis_input.named_provisions,
        conversation_context=analysis_input.conversation_context,
    )
    record(
        "authority_retrieval_total",
        retrieval_started,
        case_uuid=case_uuid,
        chunks=len(results.get("all_chunks") or []),
    )

    known_facts_list = analysis_input.facts_for_analyzer()
    from app.services.analysis_input import sanitize_steward_issue

    initial_question = sanitize_steward_issue(case.initial_question or "")
    for message in reversed(case.messages or []):
        if str(getattr(message, "role", "") or "").casefold() != "user":
            continue
        latest_update = sanitize_steward_issue(
            str(getattr(message, "content", "") or "")
        )
        if (
            latest_update
            and latest_update.casefold() != initial_question.casefold()
            and latest_update not in known_facts_list
        ):
            known_facts_list.append(latest_update)
        break

    def generate_from_results(search_results: dict, feedback: str | None) -> dict:
        return AnalysisService.generate_report(
            feedback=feedback,
            question=analysis_question,
            chunks=search_results["all_chunks"],
            issue_analysis=search_results.get("issue_analysis"),
            issue_keywords=search_results.get("issue_keywords"),
            case_context=case_context,
            known_facts=known_facts_list,
            all_chunks=search_results.get("all_chunks"),
            retrieval_gaps_list=search_results.get("retrieval_gaps"),
            indexed_source_types=search_results.get("indexed_source_types"),
            source_coverage_audit=search_results.get("source_coverage_audit"),
        )

    current_results = results
    generated_candidates: dict[tuple[int, str | None], dict] = {}

    def generate(_grounding: dict, feedback: str | None) -> dict:
        result_key = (id(current_results), feedback)
        cached = generated_candidates.get(result_key)
        if cached is not None:
            return cached
        candidate = generate_from_results(current_results, feedback)
        generated_candidates[result_key] = candidate
        return candidate

    def validate(report_result: dict, _grounding: dict):
        return validate_analysis_report(report_result)

    def retry_retrieval(_grounding, action: RecoveryAction, finding) -> dict:
        nonlocal current_results
        query = analysis_question
        if action is RecoveryAction.REFORMULATE_RETRIEVAL:
            query = reformulate_retrieval_query(
                analysis_question,
                getattr(finding, "failure_category", FailureCategory.INSUFFICIENT_RETRIEVAL),
            )
        current_results = KnowledgeRetrievalService.search_global_corpus_internal(
            db=db,
            query=query,
            principal_id=analysis_principal,
            limit_per_source=limit_per_source,
            known_facts=analysis_input.known_facts.to_dict(),
            named_provisions=analysis_input.named_provisions,
            conversation_context=analysis_input.conversation_context,
        )
        return _grounding

    def apply_disposition(finding, candidate, _grounding):
        if finding.status.value in {"valid"} and isinstance(candidate, dict):
            return candidate
        gaps = {}
        issue_analysis = None
        if isinstance(candidate, dict):
            if isinstance(candidate.get("retrieval_gaps"), dict):
                gaps = candidate.get("retrieval_gaps") or {}
            issue_analysis = candidate.get("issue_analysis")
        if issue_analysis is None:
            issue_analysis = current_results.get("issue_analysis")
        if not gaps:
            gaps = current_results.get("retrieval_gaps") or {}
        return {
            "support_status": "insufficient_evidence",
            "steward_message": finding.steward_message
            or STEWARD_ANALYSIS_INSUFFICIENT_MESSAGE,
            "failure_category": finding.failure_category.value,
            "report": None,
            "issue_analysis": issue_analysis,
            "retrieval_gaps": gaps if isinstance(gaps, dict) else {},
            "known_facts": known_facts_list,
        }

    synthesis_started = started()
    report_result, recovery = run_bounded_recovery(
        grounding={"path": "analysis"},
        generate=generate,
        validate=validate,
        apply_disposition=apply_disposition,
        retry_retrieval=retry_retrieval,
    )
    record(
        "analysis_synthesis_and_recovery",
        synthesis_started,
        case_uuid=case_uuid,
        generated_candidates=len(generated_candidates),
    )
    span = current_ai_span()
    if span is not None:
        try:
            span.update(**recovery.trace_fields())
        except Exception:
            pass

    if report_result.get("support_status") == "insufficient_evidence":
        next_if_saved = 1
        if case.report_versions:
            next_if_saved = max(v.version_number for v in case.report_versions) + 1
        messages = [
            {"role": message.role, "content": message.content}
            for message in (case.messages or [])
        ]
        assets = []
        try:
            assets = case_context_values.serialize_case_assets(case) or []
        except SQLAlchemyError:
            raise
        except Exception:
            assets = case_context_values._collect_upload_metadata(case) or []
        steward_insufficiency = build_steward_insufficiency(
            issue_analysis=report_result.get("issue_analysis")
            or current_results.get("issue_analysis"),
            retrieval_gaps=report_result.get("retrieval_gaps")
            if isinstance(report_result.get("retrieval_gaps"), dict)
            else {},
            known_facts=case.known_facts or known_facts_list,
            case_memory=case_memory if isinstance(case_memory, dict) else {},
            messages=messages,
            assets=assets if isinstance(assets, list) else [],
            initial_question=case.initial_question,
            case_title=case.title,
        )
        failure_category = report_result.get("failure_category")
        if failure_category in {"model_invocation_failure", "provider_timeout", "budget_exhausted", "retrieval_failure"}:
            steward_insufficiency = {
                "heading": "Analysis temporarily unavailable",
                "summary": report_result.get("steward_message") or "AI processing is temporarily unavailable. Please retry.",
                "information_still_needed": [],
                "evidence_that_would_help": [],
                "authority_status": "Authority could not be evaluated during this attempt.",
                "next_steps": "Retry analysis. This failure does not establish that contractual authority is missing.",
            }
        record(
            "analysis_request_total",
            total_started,
            case_uuid=case_uuid,
            support_status="insufficient_evidence",
        )
        insufficient = {
            "temporary": True,
            "persisted": False,
            "review_mode": "read_only",
            "editable": False,
            "support_status": "insufficient_evidence",
            "failure_category": failure_category,
            "steward_message": steward_visible_text(steward_insufficiency)
            or report_result.get("steward_message")
            or STEWARD_ANALYSIS_INSUFFICIENT_MESSAGE,
            "steward_insufficiency": steward_insufficiency,
            "suggested_version_number_if_saved": next_if_saved,
            "report_data": None,
            "ranked_authorities": None,
            "issue_analysis": report_result.get("issue_analysis"),
            "evidence_items": None,
            "retrieval_gaps": {},
            "source_coverage_audit": None,
            "report_summary": None,
        }

        if CaseMemoryService(db).current_analysis_preview(case_uuid):
            CaseMemoryService(db).store_current_analysis_preview(case_uuid, insufficient)
        return insufficient

    report_data = report_result.get("report") or report_result
    evidence_items = None
    if isinstance(report_data, dict):
        evidence_items = report_data.get("supporting_evidence")

    retrieval_gaps = report_result.get("retrieval_gaps")
    if not isinstance(retrieval_gaps, dict):
        retrieval_gaps = {}

    source_coverage_audit = retrieval_gaps.get("source_coverage_audit")
    if source_coverage_audit is None:
        source_coverage_audit = current_results.get("source_coverage_audit")

    report_summary = case_report_metadata.build_report_summary(
        case,
        report_result,
        message_count=len(case.messages or []),
    )
    next_if_saved = 1
    if case.report_versions:
        next_if_saved = max(v.version_number for v in case.report_versions) + 1

    from app.services.citation_validator import CitationValidator

    ranked_ids = CitationValidator.cited_chunk_ids(report_result)
    cited_chunks = [chunk for chunk in current_results["all_chunks"] if getattr(chunk, "id", None) in ranked_ids
                    and getattr(chunk, "id", None) is not None]
    preview = {
        "provenance": CitationValidator.review_provenance(cited_chunks),
        "temporary": True,
        "persisted": False,
        "review_mode": "read_only",
        "editable": False,
        "support_status": "valid",
        "suggested_version_number_if_saved": next_if_saved,
        "report_data": report_result,
        "ranked_authorities": report_result.get("ranked_authorities"),
        "issue_analysis": report_result.get("issue_analysis"),
        "evidence_items": evidence_items,
        "retrieval_gaps": retrieval_gaps,
        "source_coverage_audit": source_coverage_audit,
        "report_summary": report_summary,
        "context_snapshot": source_snapshot,
    }
    preview = CaseMemoryService(db).store_current_analysis_preview(case_uuid, preview)
    record(
        "analysis_request_total",
        total_started,
        case_uuid=case_uuid,
        support_status="valid",
    )
    return preview


def generate_report_version(
    db: Session,
    case_uuid: str,
    limit_per_source: int = 8,
    trigger_message_id: int | None = None,
) -> dict:
    """Legacy refresh entry point. Return a temporary review copy."""
    return build_analysis_report_preview(db, case_uuid, limit_per_source)
