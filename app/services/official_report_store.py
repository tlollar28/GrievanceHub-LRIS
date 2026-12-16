"""Immutable report allocation under the case lock, within the supplied unit of work.

Explicit Save calls with commit=False. Compatibility callers may request commit;
no separate session or competing version allocator exists.
"""
from __future__ import annotations
from sqlalchemy.orm import Session
from app.database.models import CaseReportVersion
from app.services.utc_time import storage_now
from app.services import case_repository, case_report_metadata

def persist_report_version_from_preview(
    db: Session,
    case_uuid: str,
    preview: dict,
    *,
    trigger_message_id: int | None = None,
    commit: bool = True,
) -> CaseReportVersion:
    """Persist a temporary analysis preview as the next immutable report version."""
    # Reject unusable previews before taking the case lock or reading versions.
    if preview.get("support_status") == "insufficient_evidence":
        raise ValueError(
            "An Analysis Report cannot be saved until it has enough reliable support."
        )
    report_result = preview.get("report_data")
    if not isinstance(report_result, dict):
        raise ValueError("Analysis preview report_data is required to save.")

    case = case_repository.require_active_case(db, case_uuid)
    latest = (
        db.query(CaseReportVersion.version_number)
        .filter(CaseReportVersion.case_id == case.id)
        .order_by(CaseReportVersion.version_number.desc())
        .first()
    )
    next_version = (latest[0] if latest else 0) + 1

    version = CaseReportVersion(
        case_id=case.id,
        version_number=next_version,
        trigger_message_id=trigger_message_id,
        report_data=report_result,
        ranked_authorities=preview.get("ranked_authorities")
        or report_result.get("ranked_authorities"),
        issue_analysis=preview.get("issue_analysis")
        or report_result.get("issue_analysis"),
        evidence_items=preview.get("evidence_items"),
        retrieval_gaps=preview.get("retrieval_gaps")
        if isinstance(preview.get("retrieval_gaps"), dict)
        else {},
        source_coverage_audit=preview.get("source_coverage_audit"),
        report_summary=preview.get("report_summary")
        if isinstance(preview.get("report_summary"), dict)
        else case_report_metadata.build_report_summary(
            case,
            report_result,
            message_count=len(case.messages or []),
        ),
    )
    db.add(version)
    case.updated_at = storage_now()
    if commit:
        db.commit()
        db.refresh(version)
    else:
        db.flush()
        db.refresh(version)
    return version
