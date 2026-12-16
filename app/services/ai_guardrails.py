"""Bounded AI recovery with compatibility exports for validators and value types.

Candidate validation lives in ai_output_validation. This module limits recovery
attempts, classifies provider failures, and records recovery outcomes. Provider
retries and request-level budgets belong to the model gateway and execution layer.
"""
from __future__ import annotations
from time import perf_counter
from typing import Any
from app.services.ai_guardrail_contracts import (
    GuardrailStatus,
    RecoveryAction,
    FailureCategory,
    AiPath,
    MAX_GENERATION_ATTEMPTS,
    MAX_RETRIEVAL_RECOVERIES,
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
    RecoveryResult,
    T,
    GenerateFn,
    ValidateFn,
    RetrieveFn,
    DispositionFn,
    AttemptBudget,
)
from app.services.ai_output_validation import (
    looks_material,
    steward_clarification_message,
    _known_fact_blob,
    _missing_requested_case_facts,
    _passages,
    _has_saved_authority,
    classify_ungrounded_citation,
    validate_chat_candidate,
    validate_analysis_report,
    validate_grievance_legal_fields,
    apply_chat_disposition,
    quote_supported_by_sources,
)

def provider_failure_category(exc):
    category = getattr(exc, "category", None)
    if category == "budget_exhausted":
        return FailureCategory.BUDGET_EXHAUSTED
    if category == "timeout":
        return FailureCategory.PROVIDER_TIMEOUT
    return FailureCategory.MODEL_INVOCATION_FAILURE


def reformulate_retrieval_query(original_query: str, failure_category: FailureCategory) -> str:
    """Deterministic, authorization-preserving query reformulation.

    The original steward/case issue remains primary. No corpus or principal is
    added here; callers must reuse the original retrieval principal and allowlist.
    """

    base = str(original_query or "").strip()
    if failure_category is FailureCategory.INSUFFICIENT_RETRIEVAL:
        suffix = "contract article procedure management obligation"
    elif failure_category is FailureCategory.CITATION_UNKNOWN_SOURCE:
        suffix = "named contract article or manual provision"
    else:
        suffix = "supporting contract or manual excerpt"
    if not base:
        return suffix
    if suffix.lower() in base.lower():
        return base
    return f"{base}\nAuthority focus: {suffix}"


def recovery_feedback_for(finding: ValidationFinding) -> str:
    if finding.unsupported_feedback:
        return finding.unsupported_feedback
    if finding.failure_category is FailureCategory.NONE:
        return ""
    return (
        "The previous candidate was not presented. "
        f"Unsupported-output class: {finding.failure_category.value}. "
        "Remove or qualify unsupported claims. Quote only verbatim retrieved "
        "passages or saved report excerpts. Do not invent provisions, "
        "arbitration decisions, quotations, or case facts."
    )


def run_bounded_recovery(
    *,
    grounding: dict[str, Any],
    generate: GenerateFn[T],
    validate: ValidateFn[T],
    apply_disposition: DispositionFn[T],
    retry_retrieval: RetrieveFn | None = None,
) -> tuple[T, RecoveryResult]:
    """Run initial generation plus at most one retrieval cycle and one regeneration."""

    started = perf_counter()
    actions: list[str] = []
    model_calls = 0
    retrieval_calls = 0
    attempt_count = 0

    def _generate(current: dict[str, Any], feedback: str | None) -> T:
        nonlocal model_calls, attempt_count
        if attempt_count >= MAX_GENERATION_ATTEMPTS:
            raise RuntimeError("recovery attempt budget exceeded")
        attempt_count += 1
        model_calls += 1
        return generate(current, feedback)

    try:
        candidate = _generate(grounding, None)
    except Exception as exc:
        elapsed = (perf_counter() - started) * 1000
        finding = ValidationFinding(
            status=GuardrailStatus.FAILED,
            action=RecoveryAction.ABSTAIN,
            failure_category=provider_failure_category(exc),
            steward_message="AI processing is temporarily unavailable or exceeded its budget. This does not establish whether contractual authority exists. Please retry.",
        )
        safe = apply_disposition(finding, None, grounding)
        return safe, RecoveryResult(
            initial_validation_status=GuardrailStatus.FAILED,
            final_validation_status=GuardrailStatus.FAILED,
            attempt_count=max(1, attempt_count),
            model_call_count=model_calls,
            retrieval_call_count=0,
            recovery_actions=(RecoveryAction.ABSTAIN.value,),
            abstained=True,
            clarification_required=False,
            recovery_succeeded=False,
            failure_category=provider_failure_category(exc),
            recovery_latency_ms=elapsed,
        )

    finding = validate(candidate, grounding)
    initial = finding.status
    current = grounding

    def _finish(final_candidate: T, final_finding: ValidationFinding, succeeded: bool) -> tuple[T, RecoveryResult]:
        elapsed = (perf_counter() - started) * 1000
        abstained = final_finding.status in {
            GuardrailStatus.ABSTAIN,
            GuardrailStatus.FAILED,
        } or final_finding.action is RecoveryAction.ABSTAIN
        clarification = final_finding.status is GuardrailStatus.NEEDS_CLARIFICATION
        recorded_actions = tuple(actions) if actions else (final_finding.action.value,)
        if not actions and final_finding.action is RecoveryAction.NONE:
            recorded_actions = (RecoveryAction.NONE.value,)
        return final_candidate, RecoveryResult(
            initial_validation_status=initial,
            final_validation_status=final_finding.status,
            attempt_count=attempt_count,
            model_call_count=model_calls,
            retrieval_call_count=retrieval_calls,
            recovery_actions=recorded_actions,
            abstained=abstained and not succeeded,
            clarification_required=clarification,
            recovery_succeeded=succeeded,
            failure_category=(
                FailureCategory.NONE if succeeded else final_finding.failure_category
            ),
            recovery_latency_ms=elapsed,
        )

    if finding.status is GuardrailStatus.VALID:
        return _finish(candidate, finding, True)

    if finding.status in {GuardrailStatus.NEEDS_CLARIFICATION, GuardrailStatus.FAILED, GuardrailStatus.ABSTAIN}:
        actions.append(finding.action.value)
        return _finish(apply_disposition(finding, candidate, current), finding, False)

    if finding.status is GuardrailStatus.RECOVERABLE:
        if (
            finding.action
            in {RecoveryAction.RETRY_RETRIEVAL, RecoveryAction.REFORMULATE_RETRIEVAL}
            and retry_retrieval is not None
            and retrieval_calls < MAX_RETRIEVAL_RECOVERIES
        ):
            try:
                current = retry_retrieval(current, finding.action, finding)
                retrieval_calls += 1
                actions.append(finding.action.value)
            except Exception as exc:
                finding = ValidationFinding(
                    status=GuardrailStatus.FAILED,
                    action=RecoveryAction.ABSTAIN,
                    failure_category=FailureCategory.RETRIEVAL_FAILURE,
                    steward_message="AI processing is temporarily unavailable or exceeded its budget. This does not establish whether contractual authority exists. Please retry.",
                )
                actions.append(RecoveryAction.ABSTAIN.value)
                return _finish(
                    apply_disposition(finding, candidate, grounding),
                    finding,
                    False,
                )
            feedback = recovery_feedback_for(finding)
            actions.append(RecoveryAction.REGENERATE.value)
            try:
                candidate = _generate(current, feedback)
            except Exception as exc:
                finding = ValidationFinding(
                    status=GuardrailStatus.FAILED,
                    action=RecoveryAction.ABSTAIN,
                    failure_category=provider_failure_category(exc),
                    steward_message="AI processing is temporarily unavailable or exceeded its budget. This does not establish whether contractual authority exists. Please retry.",
                )
                return _finish(
                    apply_disposition(finding, None, current),
                    finding,
                    False,
                )
            finding = validate(candidate, current)
        elif attempt_count < MAX_GENERATION_ATTEMPTS and finding.action in {
            RecoveryAction.REGENERATE,
            RecoveryAction.RETURN_UNCERTAINTY,
        }:
            actions.append(RecoveryAction.REGENERATE.value)
            feedback = recovery_feedback_for(finding)
            try:
                candidate = _generate(current, feedback)
            except Exception as exc:
                finding = ValidationFinding(
                    status=GuardrailStatus.FAILED,
                    action=RecoveryAction.ABSTAIN,
                    failure_category=provider_failure_category(exc),
                    steward_message="AI processing is temporarily unavailable or exceeded its budget. This does not establish whether contractual authority exists. Please retry.",
                )
                return _finish(
                    apply_disposition(finding, None, current),
                    finding,
                    False,
                )
            finding = validate(candidate, current)
        else:
            actions.append(RecoveryAction.ABSTAIN.value)
            exhausted = ValidationFinding(
                status=GuardrailStatus.ABSTAIN,
                action=RecoveryAction.ABSTAIN,
                failure_category=FailureCategory.RECOVERY_EXHAUSTED,
                facts_needed=finding.facts_needed,
                steward_message=finding.steward_message or STEWARD_ABSTAIN_MESSAGE,
            )
            return _finish(
                apply_disposition(exhausted, candidate, current),
                exhausted,
                False,
            )

        if finding.status is GuardrailStatus.VALID:
            return _finish(candidate, finding, True)
        if finding.status is GuardrailStatus.NEEDS_CLARIFICATION:
            actions.append(finding.action.value)
            return _finish(apply_disposition(finding, candidate, current), finding, False)
        exhausted = ValidationFinding(
            status=GuardrailStatus.ABSTAIN,
            action=RecoveryAction.ABSTAIN,
            failure_category=FailureCategory.RECOVERY_EXHAUSTED,
            facts_needed=finding.facts_needed,
            steward_message=finding.steward_message or STEWARD_ABSTAIN_MESSAGE,
            unsupported_feedback=finding.unsupported_feedback,
        )
        actions.append(RecoveryAction.ABSTAIN.value)
        return _finish(apply_disposition(exhausted, candidate, current), exhausted, False)

    actions.append(RecoveryAction.ABSTAIN.value)
    return _finish(apply_disposition(finding, candidate, current), finding, False)
