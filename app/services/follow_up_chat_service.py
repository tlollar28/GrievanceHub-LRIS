"""Case chat grounded in Case Memory, conversation context, and indexed sources."""

from __future__ import annotations

from app.services import chat_grounding, chat_response_contract, chat_source_retrieval
from app.services.chat_source_retrieval import CHAT_RETRIEVAL_LIMIT_PER_SOURCE
from app.services.chat_grounding import FOLLOW_UP_INTENT
from app.services.chat_response_contract import MultimodalImage

from app.services import case_message_commands, case_workspace_reader
from app.services import case_context_values, case_repository
import base64
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.schemas.follow_up_schema import FollowUpAnswerPayload
from app.services.case_contracts import CaseReportRequiredError
from app.services.ai_observability import current_ai_span, trace_ai_operation
from app.services.ai_model_gateway import get_ai_gateway
from app.services.ai_guardrails import AiPath, RecoveryAction, apply_chat_disposition, run_bounded_recovery, validate_chat_candidate




_MODEL_IMAGE_MAX_BYTES = 4 * 1024 * 1024


class FollowUpChatService:
    validate_citations = staticmethod(chat_response_contract.validate_citations)
    detect_requires_report_regen = staticmethod(chat_response_contract.detect_requires_report_regen)
    build_system_prompt = staticmethod(chat_response_contract.build_system_prompt)
    build_user_prompt = staticmethod(chat_response_contract.build_user_prompt)
    build_chat_retrieval_query = staticmethod(chat_source_retrieval.build_chat_retrieval_query)
    retrieve_indexed_source_passages = staticmethod(chat_source_retrieval.retrieve_indexed_source_passages)
    attach_source_retrieval = staticmethod(chat_source_retrieval.attach_source_retrieval)
    retry_chat_retrieval = staticmethod(chat_source_retrieval.retry_chat_retrieval)
    build_grounding_package = staticmethod(chat_grounding.build_grounding_package)
    build_memory_only_grounding_package = staticmethod(chat_grounding.build_memory_only_grounding_package)


    @staticmethod
    def call_llm(question: str, grounding: dict[str, Any]) -> dict[str, Any]:
        return FollowUpChatService.call_json_llm(
            system_prompt=chat_response_contract.build_system_prompt(),
            user_prompt=chat_response_contract.build_user_prompt(question, grounding),
        )

    _MULTIMODAL_ENABLED = True

    @classmethod
    def supports_multimodal(cls) -> bool:
        return bool(cls._MULTIMODAL_ENABLED)

    @staticmethod
    def images_for_model(
        images: list[MultimodalImage] | None,
    ) -> tuple[list[MultimodalImage], list[str]]:
        """Split attachable images from those that cannot be sent to the model."""

        usable: list[MultimodalImage] = []
        skipped: list[str] = []
        if not images:
            return usable, skipped
        if not FollowUpChatService.supports_multimodal():
            return [], [image.filename for image in images]
        for image in images:
            if len(image.content) > _MODEL_IMAGE_MAX_BYTES:
                skipped.append(image.filename)
                continue
            usable.append(image)
        return usable, skipped

    @staticmethod
    def call_json_llm(
        *,
        system_prompt: str,
        user_prompt: str,
        images: list[MultimodalImage] | None = None,
        gateway=None,
    ) -> dict[str, Any]:
        """Invoke the shared grounded-chat model with privacy-safe tracing."""
        resolved_gateway = gateway or get_ai_gateway()
        usable, _skipped = FollowUpChatService.images_for_model(images)
        user_content: Any
        if usable:
            parts: list[dict[str, Any]] = [{"type": "text", "text": user_prompt}]
            for image in usable:
                encoded = base64.b64encode(image.content).decode("ascii")
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{image.mime_type};base64,{encoded}",
                        },
                    }
                )
            user_content = parts
        else:
            user_content = user_prompt
        return resolved_gateway.complete_json(
            messages=[
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {
                    "role": "user",
                    "content": user_content,
                },
            ]
        )


    @staticmethod
    def generate_answer(
        question: str,
        grounding: dict[str, Any],
        *,
        llm_callable: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        retrieve_retry: Callable[
            [dict[str, Any], RecoveryAction, object],
            dict[str, Any],
        ]
        | None = None,
        path: AiPath = AiPath.CASE_CHAT,
    ) -> FollowUpAnswerPayload:
        caller = llm_callable or FollowUpChatService.call_llm
        last_grounding = grounding

        def generate(current: dict[str, Any], feedback: str | None) -> FollowUpAnswerPayload:
            nonlocal last_grounding
            last_grounding = current
            model_grounding = dict(current)
            if feedback:
                model_grounding["unsupported_output_feedback"] = feedback
            raw = caller(question, model_grounding)
            return chat_response_contract.materialize_answer(
                question,
                current,
                raw,
                strip_ungrounded=False,
            )

        def validate(payload: FollowUpAnswerPayload, current: dict[str, Any]):
            return validate_chat_candidate(
                payload,
                current,
                question=question,
                raw_citations=list(payload.citations),
                path=path,
            )

        candidate, recovery = run_bounded_recovery(
            grounding=grounding,
            generate=generate,
            validate=validate,
            apply_disposition=apply_chat_disposition,
            retry_retrieval=retrieve_retry,
        )
        span = current_ai_span()
        if span is not None:
            try:
                span.update(**recovery.trace_fields())
            except Exception:
                pass

        if recovery.final_validation_status.value == "valid":
            return chat_response_contract.materialize_answer(
                question,
                last_grounding,
                {
                    "answer": candidate.answer,
                    "answer_type": candidate.answer_type,
                    "citations": [item.model_dump() for item in candidate.citations],
                    "disclosures": candidate.disclosures,
                    "facts_needed": candidate.facts_needed,
                    "requires_report_regen": candidate.requires_report_regen,
                    "suggested_actions": candidate.suggested_actions,
                },
                strip_ungrounded=True,
            )
        return candidate


    @staticmethod
    @trace_ai_operation(
        "chat",
        case_uuid_arg="case_uuid",
        static_fields={"retrieval_backend_identifier": "pgvector"},
        result_mapper=lambda result: {
            "citation_count": len(result.get("citations") or []),
            "grounding_outcome": result.get("retrieval_status"),
        },
    )
    def answer_follow_up(
        db: Session,
        case_uuid: str,
        content: str,
        report_version_number: int | None = None,
        *,
        llm_callable: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        limit_per_source: int = CHAT_RETRIEVAL_LIMIT_PER_SOURCE,
        images: list[MultimodalImage] | None = None,
    ) -> dict[str, Any]:
        case = case_repository.get_case_for_chat(db, case_uuid)
        report_version = None
        if report_version_number is not None:
            report_version = case_context_values.get_grounding_report_version(
                case, report_version_number
            )
            if not report_version.report_data:
                raise CaseReportRequiredError("Saved report version has no report_data")
        elif case.report_versions:
            try:
                report_version = case_context_values.get_grounding_report_version(case, None)
                if report_version and not report_version.report_data:
                    report_version = None
            except CaseReportRequiredError:
                report_version = None

        restored = case_workspace_reader.build_restored_interaction_context(db, case, content)
        if report_version is not None:
            grounding = chat_grounding.build_grounding_package(
                case,
                report_version,
                db=db,
                question=content,
                restored_case_context=restored,
                attach_retrieval=True,
                limit_per_source=limit_per_source,
            )
        else:
            grounding = chat_grounding.build_memory_only_grounding_package(
                case,
                db=db,
                question=content,
                restored_case_context=restored,
                attach_retrieval=True,
                limit_per_source=limit_per_source,
            )
        usable_images, skipped_images = FollowUpChatService.images_for_model(images)
        grounding["attached_images"] = [
            {
                "filename": image.filename,
                "media_type": image.mime_type,
                "provided_to_model": True,
            }
            for image in usable_images
        ]
        if skipped_images:
            grounding["attached_images_not_interpreted"] = skipped_images
        if llm_callable is None:
            def default_llm(question: str, context: dict[str, Any]) -> dict[str, Any]:
                return FollowUpChatService.call_json_llm(
                    system_prompt=chat_response_contract.build_system_prompt(),
                    user_prompt=chat_response_contract.build_user_prompt(question, context),
                    images=usable_images,
                )

            llm_callable = default_llm
        answer = FollowUpChatService.generate_answer(
            content,
            grounding,
            llm_callable=llm_callable,
            retrieve_retry=lambda current, action, finding: chat_source_retrieval.retry_chat_retrieval(
                db,
                content,
                current,
                action,
                finding,
                principal_id="follow-up-chat-internal",
                limit_per_source=limit_per_source,
            ),
            path=AiPath.CASE_CHAT,
        )
        if skipped_images:
            note = (
                "Attached photos were saved as case material but could not be "
                "interpreted by the model."
            )
            if note not in answer.disclosures:
                answer.disclosures.append(note)

        user_message, assistant_message = case_message_commands.add_follow_up_exchange(
            db=db,
            case_uuid=case_uuid,
            question=content,
            answer=answer,
            report_version=report_version,
        )

        memory_update_status = str(
            (assistant_message.message_metadata or {}).get(
                "case_memory_update_status", "unknown"
            )
        )

        linked = None
        if report_version is not None:
            linked = {
                "id": report_version.id,
                "version_number": report_version.version_number,
            }

        return {
            "user_message": user_message,
            "assistant_message": assistant_message,
            "answer": answer.answer,
            "answer_type": answer.answer_type,
            "citations": [c.model_dump() for c in answer.citations],
            "disclosures": answer.disclosures,
            "facts_needed": answer.facts_needed,
            "linked_report_version": linked,
            "requires_report_regen": answer.requires_report_regen,
            "suggested_actions": answer.suggested_actions,
            "retrieval_status": grounding.get("retrieval_status"),
            "retrieval_query": grounding.get("retrieval_query"),
            "retrieval_error": bool(grounding.get("retrieval_error")),
            "case_memory_update_status": memory_update_status,
        }

    @staticmethod
    def list_follow_up_thread(db: Session, case_uuid: str) -> dict[str, Any]:
        case = case_repository.get_case(db, case_uuid)
        messages = case_context_values.list_follow_up_messages(case)
        linked = None
        for message in reversed(messages):
            meta = message.message_metadata or {}
            version_number = meta.get("linked_report_version_number")
            version_id = meta.get("linked_report_version_id")
            if version_number is not None and version_id is not None:
                linked = {"id": version_id, "version_number": version_number}
                break

        if linked is None and case.report_versions:
            latest = max(case.report_versions, key=lambda v: v.version_number)
            linked = {"id": latest.id, "version_number": latest.version_number}

        return {
            "case_uuid": case.case_uuid,
            "linked_report_version": linked,
            "messages": [
                case_context_values.serialize_message(message)
                for message in messages
            ],
        }
