"""Case row queries and authoritative row locks on the caller Session."""
from __future__ import annotations
from datetime import datetime
from sqlalchemy.orm import Session, selectinload
from app.database.models import CaseMessage, CaseReportVersion, GrievanceCase
from app.services.case_contracts import (
    AI_CONTEXT_RECENT_MESSAGE_LIMIT,
    AI_CONTEXT_PRIOR_FOLLOWUP_LIMIT,
    AI_CONTEXT_DURABLE_SIGNAL_LIMIT,
    CONVERSATION_HISTORY_DEFAULT_LIMIT,
    CONVERSATION_HISTORY_MAX_LIMIT,
    require_active_status,
    CaseNotFoundError,
    ReportVersionNotFoundError,
)
from app.services import case_context_values

def _get_case_row(db: Session, case_uuid: str, *, for_update: bool = False) -> GrievanceCase | None:
    query = db.query(GrievanceCase).filter(GrievanceCase.case_uuid == case_uuid)
    if for_update:
        query = query.populate_existing().with_for_update()
    return query.first()


def require_case_row(db: Session, case_uuid: str, *, for_update: bool = False) -> GrievanceCase:
    """Require the case row without loading unrelated workspace relationships."""
    case = _get_case_row(db, case_uuid, for_update=for_update)
    if case is None:
        raise CaseNotFoundError(case_uuid)
    return case


def require_active_case(db: Session, case_uuid: str) -> GrievanceCase:
    case = require_case_row(db, case_uuid, for_update=True)
    require_active_status(case.status)
    return case


def get_case(db: Session, case_uuid: str) -> GrievanceCase:
    case = (
        db.query(GrievanceCase)
        .options(
            selectinload(GrievanceCase.messages),
            selectinload(GrievanceCase.report_versions),
            selectinload(GrievanceCase.assets),
        )
        .filter(GrievanceCase.case_uuid == case_uuid)
        .first()
    )
    if case is None:
        raise CaseNotFoundError(case_uuid)
    case.messages.sort(key=lambda m: m.created_at)
    case.report_versions.sort(key=lambda v: v.version_number)
    case.assets.sort(key=lambda a: (a.created_at or datetime.min, a.id))
    return case


def get_case_for_workspace(db: Session, case_uuid: str) -> GrievanceCase:
    """Load case for lean workspace restore (no full message transcript joined)."""
    case = (
        db.query(GrievanceCase)
        .options(
            selectinload(GrievanceCase.report_versions),
            selectinload(GrievanceCase.assets),
        )
        .filter(GrievanceCase.case_uuid == case_uuid)
        .first()
    )
    if case is None:
        raise CaseNotFoundError(case_uuid)
    case.report_versions.sort(key=lambda v: v.version_number)
    case.assets.sort(key=lambda a: (a.created_at or datetime.min, a.id))
    return case


def get_case_for_chat(db: Session, case_uuid: str) -> GrievanceCase:
    """Load chat state without preloading the full conversation transcript.

    Report versions and case assets are loaded with separate SELECTs to avoid
    collection-join multiplication. Conversation context is fetched through
    bounded message queries during continuity assembly.
    """
    return get_case_for_workspace(db, case_uuid)


def count_case_messages(db: Session, case_id: int) -> int:
    return (
        db.query(CaseMessage)
        .filter(CaseMessage.case_id == case_id)
        .count()
    )


def fetch_recent_case_messages(
    db: Session,
    case_id: int,
    *,
    limit: int = AI_CONTEXT_RECENT_MESSAGE_LIMIT,
) -> list[CaseMessage]:
    """Return the newest ``limit`` messages in chronological order (case-scoped)."""
    if limit <= 0:
        return []
    rows = (
        db.query(CaseMessage)
        .filter(CaseMessage.case_id == case_id)
        .order_by(CaseMessage.created_at.desc(), CaseMessage.id.desc())
        .limit(limit)
        .all()
    )
    return list(reversed(rows))


def fetch_recent_follow_up_messages(
    db: Session,
    case_id: int,
    *,
    limit: int = AI_CONTEXT_PRIOR_FOLLOWUP_LIMIT,
) -> list[CaseMessage]:
    """Return a bounded recent follow-up thread in chronological order."""
    if limit <= 0:
        return []
    scan_limit = max(limit * 4, 24)
    rows = (
        db.query(CaseMessage)
        .filter(CaseMessage.case_id == case_id)
        .order_by(CaseMessage.created_at.desc(), CaseMessage.id.desc())
        .limit(scan_limit)
        .all()
    )
    filtered = [
        message
        for message in rows
        if case_context_values.is_follow_up_message(message)
        or (
            message.role == "assistant"
            and isinstance(message.message_metadata, dict)
            and message.message_metadata.get("answer_type")
        )
    ][:limit]
    return list(reversed(filtered))


def list_case_messages(
    db: Session,
    case_uuid: str,
    *,
    limit: int = CONVERSATION_HISTORY_DEFAULT_LIMIT,
    offset: int = 0,
    newest_first: bool = False,
) -> dict:
    """Paginated case-scoped conversation history (does not mutate messages)."""
    case = _get_case_row(db, case_uuid)
    if case is None:
        raise CaseNotFoundError(case_uuid)

    safe_limit = max(1, min(int(limit), CONVERSATION_HISTORY_MAX_LIMIT))
    safe_offset = max(0, int(offset))
    total = count_case_messages(db, case.id)

    order_by = (
        (CaseMessage.created_at.desc(), CaseMessage.id.desc())
        if newest_first
        else (CaseMessage.created_at.asc(), CaseMessage.id.asc())
    )
    rows = (
        db.query(CaseMessage)
        .filter(CaseMessage.case_id == case.id)
        .order_by(*order_by)
        .offset(safe_offset)
        .limit(safe_limit)
        .all()
    )
    return {
        "case_uuid": case.case_uuid,
        "count": len(rows),
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "order": "newest_first" if newest_first else "oldest_first",
        "has_more": (safe_offset + len(rows)) < total,
        "messages": [
            {
                "id": message.id,
                "role": message.role,
                "content": message.content,
                "metadata": message.message_metadata,
                "created_at": message.created_at.isoformat()
                if message.created_at
                else None,
            }
            for message in rows
        ],
    }


def list_cases(db: Session, status: str | None = None) -> list[GrievanceCase]:
    query = (
        db.query(GrievanceCase)
        .options(selectinload(GrievanceCase.report_versions))
        .order_by(GrievanceCase.updated_at.desc())
    )
    if status is not None:
        query = query.filter(GrievanceCase.status == status)
    return query.all()


def fetch_durable_conversation_signals(
    db: Session,
    case_id: int,
    *,
    limit: int = AI_CONTEXT_DURABLE_SIGNAL_LIMIT,
) -> list[dict]:
    """Persisted signals that must survive outside the recent-message window."""
    if limit <= 0:
        return []
    rows = (
        db.query(CaseMessage)
        .filter(CaseMessage.case_id == case_id)
        .order_by(CaseMessage.created_at.desc(), CaseMessage.id.desc())
        .limit(max(limit * 5, 50))
        .all()
    )
    signals: list[dict] = []
    for message in rows:
        meta = message.message_metadata if isinstance(message.message_metadata, dict) else {}
        meaning = meta.get("conversational_meaning")
        interesting = any(
            key in meta
            for key in (
                "fact_updates",
                "facts_updated",
                "facts_needed",
                "suggested_actions",
                "requires_report_regen",
                "answer_type",
                "important_decision",
                "workflow_decision",
                "decision_summary",
                "conversational_meaning",
            )
        )
        if not interesting:
            continue
        signals.append(
            {
                "message_id": message.id,
                "role": message.role,
                "created_at": message.created_at.isoformat()
                if message.created_at
                else None,
                "fact_updates": meta.get("fact_updates") or meta.get("facts_updated"),
                "facts_needed": meta.get("facts_needed"),
                "suggested_actions": meta.get("suggested_actions"),
                "requires_report_regen": meta.get("requires_report_regen"),
                "answer_type": meta.get("answer_type"),
                "conversational_meaning": meaning if isinstance(meaning, dict) else None,
                "content_preview": case_context_values._truncate_quote(message.content, 240),
            }
        )
        if len(signals) >= limit:
            break
    return list(reversed(signals))


def list_report_versions(db: Session, case_uuid: str) -> list[CaseReportVersion]:
    case = get_case(db, case_uuid)
    return list(case.report_versions)


def get_report_version(
    db: Session,
    case_uuid: str,
    version_number: int,
) -> CaseReportVersion:
    case = get_case(db, case_uuid)
    for version in case.report_versions:
        if version.version_number == version_number:
            return version
    raise ReportVersionNotFoundError(version_number)
