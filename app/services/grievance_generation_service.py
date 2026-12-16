"""Grounded, unsaved Step 1/Step 2 grievance draft generation.

This service assembles bounded authoritative case context, asks the shared JSON
model helper for official-form-appropriate narrative values, and validates the
result before it reaches the existing official template/draft pipeline.
Generation never persists an artifact; steward Save remains the persistence
boundary.
"""

from __future__ import annotations

from app.services import case_repository, grievance_generation_context, grievance_model_proposal
import logging
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.services.ai_observability import ai_trace_span, current_ai_span, trace_ai_operation
from app.settings import get_settings
from app.services.ai_guardrails import (
    run_bounded_recovery,
    validate_grievance_legal_fields,
)
from app.services.case_contracts import CaseNotFoundError
from app.services.follow_up_chat_service import FollowUpChatService
from app.services.grievance_form_draft_builder import build_grievance_form_draft
from app.services.grievance_pdf_export_service import GrievancePdfExportService

logger = logging.getLogger(__name__)

JsonLlmCallable = Callable[[str, str], dict[str, Any]]


@dataclass(frozen=True)
class GeneratedGrievanceDraft:
    template_id: str
    step_type: str
    draft_status: str
    field_values: dict[str, str]
    generation_mode: str
    context_sources: tuple[str, ...]


class GrievanceGenerationService:
    """Create a safe temporary official-form draft from authoritative case state."""

    def __init__(
        self,
        db: Session,
        *,
        llm_callable: JsonLlmCallable | None = None,
    ) -> None:
        self.db = db
        self._llm_callable = llm_callable or self._call_shared_json_model

    @trace_ai_operation("grievance_generation", case_uuid_arg="case_uuid")
    def generate(
        self,
        case_uuid: str,
        *,
        step_type: str,
        template_id: str,
    ) -> GeneratedGrievanceDraft:
        resolved_template_id = GrievancePdfExportService.resolve_template_id(template_id)
        if step_type not in {"step_1_initial", "step_2_appeal"}:
            raise ValueError("Only Step 1 and Step 2 grievance generation is supported.")
        if not GrievancePdfExportService.supports_official_template(
            resolved_template_id
        ):
            raise ValueError("An official Step 1 or Step 2 template is required.")

        case = case_repository._get_case_row(self.db, case_uuid)
        if case is None:
            raise CaseNotFoundError(case_uuid)

        context, source_ids, latest_report = grievance_generation_context.assemble_authoritative_context(self.db,
            case,
            step_type=step_type,
            template_id=resolved_template_id,
        )
        draft_input = grievance_generation_context.build_draft_input(self.db, case, latest_report)
        deterministic = build_grievance_form_draft(
            resolved_template_id,
            draft_input,
        )
        field_values = {
            field_id: field.value or ""
            for field_id, field in deterministic.fields.items()
        }

        generation_mode = "grounded_ai"
        try:
            def generate(_grounding: dict[str, Any], feedback: str | None) -> dict[str, Any]:
                user_prompt = grievance_model_proposal.user_prompt(context)
                if feedback:
                    user_prompt += (
                        "\nUNSUPPORTED_OUTPUT_FEEDBACK:\n"
                        f"{feedback}\n"
                        "Omit unsupported legal narrative. Do not invent provisions or remedies."
                    )
                payload = self._llm_callable(grievance_model_proposal.system_prompt(), user_prompt)
                accepted = grievance_model_proposal.validated_model_values(
                    payload,
                    mappings=deterministic.field_mappings,
                    source_ids=source_ids,
                    source_context=context,
                )
                return {"payload": payload, "accepted": accepted}

            def validate(candidate: dict[str, Any], _grounding: dict[str, Any]):
                return validate_grievance_legal_fields(
                    proposed=candidate.get("payload") or {},
                    accepted=candidate.get("accepted") or {},
                    legal_field_ids=set(grievance_model_proposal.LEGAL_FIELDS),
                    source_ids=source_ids,
                )

            def apply_disposition(_finding, candidate, _grounding):
                if candidate is None:
                    return {"payload": {}, "accepted": {}}
                return candidate

            candidate, recovery = run_bounded_recovery(
                grounding={"path": "grievance", "source_ids": sorted(source_ids)},
                generate=generate,
                validate=validate,
                apply_disposition=apply_disposition,
            )
            span = current_ai_span()
            if span is not None:
                try:
                    span.update(**recovery.trace_fields())
                except Exception:
                    pass
            field_values.update(candidate.get("accepted") or {})
            if recovery.final_validation_status.value != "valid" and not (
                candidate.get("accepted")
            ):
                generation_mode = "safe_partial_fallback"
        except Exception as exc:
            # A missing model credential or malformed response must not tempt the
            # product to invent values. The deterministic partial draft is safer.
            logger.warning(
                "grievance_generation_model_fallback case_uuid=%s error_class=%s",
                case_uuid,
                type(exc).__name__,
            )
            generation_mode = "safe_partial_fallback"

        final_draft = build_grievance_form_draft(
            resolved_template_id,
            grievance_generation_context.build_draft_input(self.db,
                case,
                latest_report,
                generated_values=field_values,
            ),
        )
        return GeneratedGrievanceDraft(
            template_id=resolved_template_id,
            step_type=step_type,
            draft_status=final_draft.status,
            field_values={
                field_id: field.value or ""
                for field_id, field in final_draft.fields.items()
            },
            generation_mode=generation_mode,
            context_sources=tuple(sorted(source_ids)),
        )


    @staticmethod
    def _call_shared_json_model(
        system_prompt: str,
        user_prompt: str,
    ) -> dict[str, Any]:
        with ai_trace_span(
            "grievance_generation",
            model_identifier=get_settings().openai_chat_model,
        ):
            return FollowUpChatService.call_json_llm(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
            )
