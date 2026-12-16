"""Path-specific candidate validation and safe output disposition.

No generation loop, provider call, database session, or transaction ownership.
"""
from __future__ import annotations
from typing import Any
from app.schemas.follow_up_schema import FollowUpAnswerPayload, FollowUpCitation
from app.services.relevance_utils import verify_quote_in_chunk
from app.services.ai_guardrail_contracts import (
    GuardrailStatus,
    RecoveryAction,
    FailureCategory,
    AiPath,
    STEWARD_ABSTAIN_MESSAGE,
    STEWARD_ANALYSIS_INSUFFICIENT_MESSAGE,
    STEWARD_CLARIFICATION_PREFIX,
    MATERIAL_ANSWER_TYPES,
    SAFE_DISPOSITION_TYPES,
    _MATERIAL_MARKERS,
    _AMBIGUOUS_QUESTION,
    _DATE_ASK,
    _NAME_ASK,
    _LOCATION_ASK,
    ValidationFinding,
)

def looks_material(answer_text: str, answer_type: str) -> bool:
    """Detect contractual/legal assertions, not merely a topical answer type.

    Citation-typed answers always count as material because they claim source
    support. Remedy, fact, argument, and procedural answers are material only
    when the text itself asserts a provision, quotation, or named authority.
    """
    kind = str(answer_type or "")
    if kind == "citation":
        return True
    if kind in MATERIAL_ANSWER_TYPES or kind in SAFE_DISPOSITION_TYPES:
        return bool(_MATERIAL_MARKERS.search(answer_text or ""))
    return bool(_MATERIAL_MARKERS.search(answer_text or ""))


def steward_clarification_message(facts_needed: tuple[str, ...] | list[str]) -> str:
    needed = [item.strip() for item in facts_needed if str(item).strip()]
    if not needed:
        return (
            f"{STEWARD_CLARIFICATION_PREFIX} Which management action are you asking "
            "about, and what happened?"
        )
    if len(needed) == 1:
        return f"I need {needed[0][0].lower() + needed[0][1:] if needed[0] else needed[0]} before I can complete that."
    return f"{STEWARD_CLARIFICATION_PREFIX} Please provide: " + "; ".join(needed) + "."


def _known_fact_blob(grounding: dict[str, Any]) -> str:
    known = grounding.get("known_facts") or {}
    memory = grounding.get("retrieved_case_memory") or {}
    return " ".join(
        [
            str(known),
            str(memory),
            str(grounding.get("ai_continuity_context") or ""),
        ]
    ).casefold()


def _missing_requested_case_facts(
    question: str,
    grounding: dict[str, Any],
) -> tuple[str, ...]:
    blob = _known_fact_blob(grounding)
    needed: list[str] = []
    if _NAME_ASK.search(question) and not any(
        token in blob for token in ("name", "grievant")
    ):
        needed.append("the grievant's name")
    if _DATE_ASK.search(question) and not any(
        token in blob for token in ("date", "202", "january", "february", "march")
    ):
        needed.append("the date of the management action")
    if _LOCATION_ASK.search(question) and not any(
        token in blob for token in ("location", "facility", "installation", "station")
    ):
        needed.append("the location of the incident")
    return tuple(needed)


def _passages(grounding: dict[str, Any]) -> list[dict[str, Any]]:
    rows = grounding.get("retrieved_source_passages") or []
    return [row for row in rows if isinstance(row, dict)]


def _has_saved_authority(grounding: dict[str, Any]) -> bool:
    if grounding.get("saved_report_authorities") or grounding.get("saved_quotes"):
        return True
    quotes = grounding.get("saved_report_authority_quotes") or []
    return bool(quotes)


def classify_ungrounded_citation(
    citation: FollowUpCitation,
    grounding: dict[str, Any],
) -> FailureCategory:
    if not citation.quote:
        return FailureCategory.CITATION_MISSING
    names = {
        str(row.get("document_name") or "").casefold()
        for row in _passages(grounding)
    }
    source_ids = {
        str(row.get("source_id") or "").casefold()
        for row in _passages(grounding)
    }
    claimed = str(citation.document_name or "").casefold()
    if claimed and claimed not in names and claimed not in source_ids:
        return FailureCategory.CITATION_UNKNOWN_SOURCE
    return FailureCategory.CITATION_QUOTE_MISMATCH


def validate_chat_candidate(
    payload: FollowUpAnswerPayload,
    grounding: dict[str, Any],
    *,
    question: str,
    raw_citations: list[FollowUpCitation],
    path: AiPath,
) -> ValidationFinding:
    """Classify a chat/assistant candidate using deterministic citation checks."""

    del path
    answer = str(payload.answer or "").strip()
    if not answer:
        return ValidationFinding(
            status=GuardrailStatus.FAILED,
            action=RecoveryAction.ABSTAIN,
            failure_category=FailureCategory.GENERATION_FAILURE,
            steward_message=STEWARD_ABSTAIN_MESSAGE,
            unsupported_feedback="The model returned an empty answer.",
        )

    retrieval_status = str(grounding.get("retrieval_status") or "skipped")
    retrieval_failed = bool(grounding.get("retrieval_error")) or retrieval_status == "failed"
    passages = _passages(grounding)
    ungrounded = [item for item in raw_citations if item.quote and not item.grounded]
    material = looks_material(answer, payload.answer_type)

    missing_facts = _missing_requested_case_facts(question, grounding)
    if missing_facts and (
        payload.answer_type == "missing_evidence" or not material
    ):
        return ValidationFinding(
            status=GuardrailStatus.NEEDS_CLARIFICATION,
            action=RecoveryAction.ASK_FOR_EVIDENCE,
            failure_category=FailureCategory.MISSING_CASE_FACT,
            facts_needed=missing_facts,
            steward_message=steward_clarification_message(missing_facts),
        )

    if _AMBIGUOUS_QUESTION.search(question or "") and not passages and not material:
        return ValidationFinding(
            status=GuardrailStatus.NEEDS_CLARIFICATION,
            action=RecoveryAction.ASK_FOR_EVIDENCE,
            failure_category=FailureCategory.MISSING_CASE_FACT,
            facts_needed=("which management action you are asking about",),
            steward_message=steward_clarification_message(
                ("which management action you are asking about",)
            ),
        )

    if payload.answer_type == "missing_evidence" and payload.facts_needed and not ungrounded and not material:
        return ValidationFinding(
            status=GuardrailStatus.VALID,
            action=RecoveryAction.NONE,
            failure_category=FailureCategory.NONE,
        )

    if retrieval_failed and material and ungrounded:
        return ValidationFinding(
            status=GuardrailStatus.RECOVERABLE,
            action=RecoveryAction.RETRY_RETRIEVAL,
            failure_category=FailureCategory.RETRIEVAL_FAILURE,
            unsupported_feedback=(
                "Indexed retrieval failed. Do not cite unverified passages. "
                "If sources remain unavailable, abstain."
            ),
        )

    if ungrounded and not material:
        return ValidationFinding(
            status=GuardrailStatus.VALID,
            action=RecoveryAction.NONE,
            failure_category=FailureCategory.NONE,
        )

    if ungrounded:
        category = classify_ungrounded_citation(ungrounded[0], grounding)
        action = (
            RecoveryAction.RETRY_RETRIEVAL
            if not passages and category is not FailureCategory.CITATION_QUOTE_MISMATCH
            else RecoveryAction.REGENERATE
        )
        if not passages and not _has_saved_authority(grounding):
            action = RecoveryAction.RETRY_RETRIEVAL
            category = FailureCategory.INSUFFICIENT_RETRIEVAL
        return ValidationFinding(
            status=GuardrailStatus.RECOVERABLE,
            action=action,
            failure_category=category,
            unsupported_feedback=(
                "One or more citations were not verified against retrieved "
                "passages or saved report excerpts. Quote only verbatim "
                "approved source text or omit the citation."
            ),
        )

    union_roles = {
        str(row.get("evidence_role") or row.get("role") or "").lower()
        for row in passages
    }
    if (
        material
        and "union_supporting" in union_roles
        and "management_limiting" in union_roles
        and payload.answer_type not in SAFE_DISPOSITION_TYPES
        and not payload.disclosures
    ):
        return ValidationFinding(
            status=GuardrailStatus.RECOVERABLE,
            action=RecoveryAction.RETURN_UNCERTAINTY,
            failure_category=FailureCategory.CONFLICTING_EVIDENCE,
            unsupported_feedback=(
                "Retrieved authority includes both supporting and limiting "
                "excerpts. Distinguish what is supported from what remains uncertain."
            ),
        )

    no_remedy_authority = (
        payload.answer_type == "remedy"
        and grounding.get("report_summary", {}).get("has_remedy_authority") is False
    )
    if material and not any(item.grounded for item in raw_citations) and not no_remedy_authority:
        if retrieval_status == "empty" or (not passages and not _has_saved_authority(grounding)):
            return ValidationFinding(
                status=GuardrailStatus.RECOVERABLE,
                action=RecoveryAction.REFORMULATE_RETRIEVAL,
                failure_category=FailureCategory.INSUFFICIENT_RETRIEVAL,
                unsupported_feedback=(
                    "No supporting retrieved passage was available for a material "
                    "claim. Do not invent authority."
                ),
            )
        return ValidationFinding(
            status=GuardrailStatus.RECOVERABLE,
            action=RecoveryAction.REGENERATE,
            failure_category=FailureCategory.UNSUPPORTED_MATERIAL_CLAIM,
            unsupported_feedback=(
                "A material contractual or factual claim was not backed by a "
                "verified citation. Remove the unsupported claim or quote an "
                "approved passage."
            ),
        )

    return ValidationFinding(
        status=GuardrailStatus.VALID,
        action=RecoveryAction.NONE,
        failure_category=FailureCategory.NONE,
    )


def validate_analysis_report(report_result: dict[str, Any]) -> ValidationFinding:
    report = report_result.get("report") if isinstance(report_result, dict) else {}
    validation = (report.get("citation_validation") if isinstance(report, dict) else {}) or {}
    status = str(validation.get("status") or "")
    classes = [
        str(item)
        for item in (validation.get("failure_classes") or [])
        if str(item).strip()
    ]
    if status == "Passed" and not classes:
        return ValidationFinding(
            status=GuardrailStatus.VALID,
            action=RecoveryAction.NONE,
            failure_category=FailureCategory.NONE,
        )
    if "insufficient_retrieval" in classes or "No supporting evidence" in " ".join(
        validation.get("notes") or []
    ):
        return ValidationFinding(
            status=GuardrailStatus.RECOVERABLE,
            action=RecoveryAction.RETRY_RETRIEVAL,
            failure_category=FailureCategory.INSUFFICIENT_RETRIEVAL,
            unsupported_feedback=(
                "Analysis evidence was insufficient. Retrieve additional approved "
                "authority and omit unverified quotes."
            ),
            steward_message=STEWARD_ANALYSIS_INSUFFICIENT_MESSAGE,
        )
    if "citation_quote_mismatch" in classes:
        category = FailureCategory.CITATION_QUOTE_MISMATCH
        action = RecoveryAction.REGENERATE
    elif "citation_unknown_source" in classes:
        category = FailureCategory.CITATION_UNKNOWN_SOURCE
        action = RecoveryAction.REGENERATE
    elif "citation_missing" in classes:
        category = FailureCategory.CITATION_MISSING
        action = RecoveryAction.REGENERATE
    else:
        category = FailureCategory.UNSUPPORTED_MATERIAL_CLAIM
        action = RecoveryAction.REGENERATE
    return ValidationFinding(
        status=GuardrailStatus.RECOVERABLE,
        action=action,
        failure_category=category,
        unsupported_feedback=(
            "Analysis citation validation did not pass. Remove or replace "
            "quotes that are not present in ranked source excerpts."
        ),
        steward_message=STEWARD_ANALYSIS_INSUFFICIENT_MESSAGE,
    )


def validate_grievance_legal_fields(
    *,
    proposed: dict[str, Any],
    accepted: dict[str, str],
    legal_field_ids: set[str],
    source_ids: set[str],
) -> ValidationFinding:
    raw_fields = proposed.get("field_values") if isinstance(proposed, dict) else None
    if not isinstance(raw_fields, dict):
        return ValidationFinding(
            status=GuardrailStatus.FAILED,
            action=RecoveryAction.ABSTAIN,
            failure_category=FailureCategory.GENERATION_FAILURE,
            unsupported_feedback="Grievance model response was malformed.",
        )
    rejected_legal: list[str] = []
    for field_id, raw in raw_fields.items():
        if field_id not in legal_field_ids:
            continue
        if field_id in accepted:
            continue
        if not isinstance(raw, dict):
            rejected_legal.append(field_id)
            continue
        value = str(raw.get("value") or "").strip()
        if not value:
            continue
        refs = raw.get("source_refs")
        cleaned = {
            str(ref).strip()
            for ref in (refs if isinstance(refs, list) else [])
            if str(ref).strip() in source_ids
        }
        if not cleaned or not any(ref.startswith("authority:") for ref in cleaned):
            rejected_legal.append(field_id)
    if rejected_legal:
        return ValidationFinding(
            status=GuardrailStatus.RECOVERABLE,
            action=RecoveryAction.REGENERATE,
            failure_category=FailureCategory.UNSUPPORTED_MATERIAL_CLAIM,
            unsupported_feedback=(
                "Omit unsupported legal narrative. These fields lacked approved "
                f"authority source_refs: {', '.join(sorted(rejected_legal))}. "
                "Do not invent contract provisions or remedies."
            ),
        )
    return ValidationFinding(
        status=GuardrailStatus.VALID,
        action=RecoveryAction.NONE,
        failure_category=FailureCategory.NONE,
    )


def apply_chat_disposition(
    finding: ValidationFinding,
    candidate: FollowUpAnswerPayload | None,
    grounding: dict[str, Any],
) -> FollowUpAnswerPayload:
    """Replace an unsupported candidate with a steward-safe final response."""

    del grounding
    if finding.status is GuardrailStatus.NEEDS_CLARIFICATION:
        if candidate is not None and candidate.answer_type == "missing_evidence" and candidate.answer:
            return candidate
        facts = list(finding.facts_needed)
        return FollowUpAnswerPayload(
            answer=finding.steward_message or steward_clarification_message(facts),
            answer_type="missing_evidence",
            citations=[],
            disclosures=[],
            facts_needed=facts,
            requires_report_regen=False,
            suggested_actions=[],
        )
    if finding.action is RecoveryAction.RETURN_UNCERTAINTY and candidate is not None:
        disclosures = list(candidate.disclosures)
        if not any("uncertain" in item.casefold() for item in disclosures):
            disclosures.append(
                "Some authority is mixed or incomplete. Treat the following as uncertain until more support is available."
            )
        return FollowUpAnswerPayload(
            answer=(
                candidate.answer
                if candidate.answer_type == "uncertainty"
                else (
                    "Available sources do not settle this point in one direction. "
                    "I can only describe what is supported and what remains uncertain."
                )
            ),
            answer_type="uncertainty",
            citations=[item for item in candidate.citations if item.grounded],
            disclosures=disclosures,
            facts_needed=list(candidate.facts_needed),
            requires_report_regen=candidate.requires_report_regen,
            suggested_actions=list(candidate.suggested_actions),
        )
    return FollowUpAnswerPayload(
        answer=finding.steward_message or STEWARD_ABSTAIN_MESSAGE,
        answer_type="uncertainty",
        citations=[],
        disclosures=[],
        facts_needed=list(finding.facts_needed),
        requires_report_regen=False,
        suggested_actions=[],
    )


def quote_supported_by_sources(quote: str, source_texts: list[str]) -> bool:
    cleaned = str(quote or "").strip()
    if not cleaned:
        return False
    return any(
        verify_quote_in_chunk(cleaned, text)
        for text in source_texts
        if str(text or "").strip()
    )
