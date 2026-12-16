"""Case message persistence and optional conversation projection transactions."""
from __future__ import annotations
from app.services import case_context_values, case_repository
from app.services.utc_time import storage_now
from sqlalchemy.orm import Session
from app.database.models import CaseMessage, CaseReportVersion

def add_message(
    db: Session,
    case_uuid: str,
    role: str,
    content: str,
    metadata: dict | None = None,
    *,
    commit: bool = True,
) -> CaseMessage:
    case = case_repository.require_active_case(db, case_uuid)

    message = CaseMessage(
        case_id=case.id,
        role=role,
        content=content,
        message_metadata=metadata,
    )
    db.add(message)
    case.updated_at = storage_now()
    if commit:
        db.commit()
        db.refresh(message)
    else:
        db.flush()
    return message


def add_follow_up_exchange(
    db: Session,
    case_uuid: str,
    question: str,
    answer,
    report_version: CaseReportVersion | None = None,
) -> tuple[CaseMessage, CaseMessage]:
    case = case_repository.require_active_case(db, case_uuid)

    meaning = case_context_values.build_conversational_meaning(
        question=question,
        answer=answer,
        report_version=report_version,
    )
    user_metadata = {
        "intent": "follow_up",
        "linked_report_version_id": (
            report_version.id if report_version is not None else None
        ),
        "linked_report_version_number": (
            report_version.version_number if report_version is not None else None
        ),
        "conversational_meaning": {
            "problem_discussed": meaning["problem_discussed"],
            "unresolved_questions": meaning["unresolved_questions"],
            "report_resulted": meaning["report_resulted"],
        },
    }
    user_message = CaseMessage(
        case_id=case.id,
        role="user",
        content=question,
        message_metadata=user_metadata,
    )
    db.add(user_message)
    db.flush()

    assistant_metadata = {
        "intent": "follow_up",
        "linked_report_version_id": (
            report_version.id if report_version is not None else None
        ),
        "linked_report_version_number": (
            report_version.version_number if report_version is not None else None
        ),
        "answer_type": answer.answer_type,
        "citations": [c.model_dump() for c in answer.citations],
        "disclosures": answer.disclosures,
        "facts_needed": answer.facts_needed,
        "requires_report_regen": answer.requires_report_regen,
        "suggested_actions": answer.suggested_actions,
        "conversational_meaning": meaning,
        "important_decision": bool(
            answer.answer_type in {"remedy", "action", "procedural"}
            or answer.suggested_actions
        ),
    }
    assistant_message = CaseMessage(
        case_id=case.id,
        role="assistant",
        content=answer.answer,
        message_metadata=assistant_metadata,
    )
    db.add(assistant_message)
    case.updated_at = storage_now()
    db.flush()
    from app.services.case_memory_service import CaseMemoryService

    memory_update_status = "failed"
    try:
        # Isolate the optional memory projection so conversation persistence can
        # still commit if projection fails.
        with db.begin_nested():
            event = CaseMemoryService(db).publish_conversation_event(
                case_uuid,
                meaning=meaning,
                message_ids=[user_message.id, assistant_message.id],
                report_version_number=(
                    report_version.version_number
                    if report_version is not None
                    else None
                ),
                commit=False,
            )
        memory_update_status = (
            "updated"
            if event.processing_status == "processed"
            else "projection_failed"
        )
    except Exception:
        memory_update_status = "failed"

    assistant_message.message_metadata = {
        **assistant_metadata,
        "case_memory_update_status": memory_update_status,
    }
    db.commit()
    db.refresh(user_message)
    db.refresh(assistant_message)
    return user_message, assistant_message
