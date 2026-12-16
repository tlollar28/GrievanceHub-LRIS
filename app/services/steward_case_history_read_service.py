"""Read-only assembly of the steward's timeline and historical artifact entries.

The caller validates case existence and owns the supplied session's transaction.
Queries retain normal autoflush; this service never commits or recovers that transaction.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.database.models import CaseSavedArtifact, CaseTimelineEventRecord
from app.schemas.case_saved_artifact_schema import CaseHistoryItem, CaseHistoryResponse

_STEWARD_HISTORY_EVENT_TYPES = frozenset(
    {
        "case_created",
        "case_opened",
        "case_reopened",
        "case_closed",
        "case_settled",
        "case_archived",
        "files_uploaded",
        "analysis_report_generated",
        "analysis_report_saved",
        "analysis_report_saved_and_printed",
        "form_draft_created",
        "grievance_form_saved",
        "grievance_form_saved_and_printed",
        "grievance_revision_created",
        "step_decision_added",
        "step_closed",
        "step_reopened",
        "step_changed",
        "appealed_to_next_step",
        "important_case_decision_recorded",
        "management_response_uploaded",
    }
)

_ICON_BY_EVENT = {
    "case_created": "case",
    "case_opened": "case",
    "case_reopened": "case",
    "case_closed": "case",
    "case_settled": "case",
    "case_archived": "case",
    "files_uploaded": "upload",
    "management_response_uploaded": "upload",
    "analysis_report_generated": "report",
    "analysis_report_saved": "report",
    "analysis_report_saved_and_printed": "printed",
    "form_draft_created": "grievance",
    "grievance_form_saved": "grievance",
    "grievance_form_saved_and_printed": "printed",
    "grievance_revision_created": "grievance",
    "step_decision_added": "decision",
    "important_case_decision_recorded": "decision",
    "step_closed": "step",
    "step_reopened": "step",
    "step_changed": "step",
    "appealed_to_next_step": "step",
}


class StewardCaseHistoryReadService:
    """Project an already validated case's history without command dependencies."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def list_steward_case_history(
        self,
        case_uuid: str,
        *,
        order: str = "oldest_first",
        limit: int = 100,
    ) -> CaseHistoryResponse:
        limit = max(1, min(limit, 200))
        rows = (
            self.db.query(CaseTimelineEventRecord)
            .filter(
                CaseTimelineEventRecord.case_uuid == case_uuid,
                CaseTimelineEventRecord.event_type.in_(_STEWARD_HISTORY_EVENT_TYPES),
            )
            .order_by(
                CaseTimelineEventRecord.event_timestamp.asc()
                if order == "oldest_first"
                else CaseTimelineEventRecord.event_timestamp.desc(),
                CaseTimelineEventRecord.id.asc()
                if order == "oldest_first"
                else CaseTimelineEventRecord.id.desc(),
            )
            .limit(limit)
            .all()
        )
        # Also surface official artifacts that may predate timeline wiring.
        artifacts = (
            self.db.query(CaseSavedArtifact)
            .filter(CaseSavedArtifact.case_uuid == case_uuid)
            .order_by(CaseSavedArtifact.saved_at.asc())
            .all()
        )
        artifact_by_uuid = {a.artifact_uuid: a for a in artifacts}
        events: list[CaseHistoryItem] = []
        seen_artifact_exports: set[str] = set()
        for row in rows:
            artifact = None
            if row.export_ref and row.export_ref in artifact_by_uuid:
                artifact = artifact_by_uuid[row.export_ref]
                seen_artifact_exports.add(row.export_ref)
            events.append(self._history_item_from_timeline(row, artifact))

        for artifact in artifacts:
            if artifact.artifact_uuid in seen_artifact_exports:
                continue
            events.append(self._history_item_from_artifact(artifact))

        events.sort(key=lambda item: item.event_timestamp)
        if order == "newest_first":
            events = list(reversed(events))
        events = events[:limit]
        return CaseHistoryResponse(
            case_uuid=case_uuid,
            label="Official Case Record",
            count=len(events),
            order="oldest_first" if order == "oldest_first" else "newest_first",
            events=events,
        )

    def _history_item_from_timeline(
        self,
        row: CaseTimelineEventRecord,
        artifact: CaseSavedArtifact | None,
    ) -> CaseHistoryItem:
        retrieval = None
        artifact_uuid = None
        artifact_type = None
        if artifact is not None:
            artifact_uuid = artifact.artifact_uuid
            artifact_type = artifact.artifact_type
            retrieval = f"/cases/{row.case_uuid}/artifacts/{artifact.artifact_uuid}"
        elif row.report_version_number is not None:
            retrieval = (
                f"/cases/{row.case_uuid}/versions/{row.report_version_number}"
            )
        elif row.draft_record_uuid:
            retrieval = f"/cases/{row.case_uuid}/workspace"
        elif row.upload_refs:
            first = row.upload_refs[0]
            retrieval = f"/cases/{row.case_uuid}/assets/{first}"
        record_class = self._record_class_for_event(row.event_type)
        display_label = self._display_label_for_event(row.event_type, row.title)
        context_path = f"/cases/{row.case_uuid}/history/{row.event_uuid}/context"
        return CaseHistoryItem(
            event_id=row.event_uuid,
            event_type=row.event_type,
            title=row.title,
            details=row.details,
            event_timestamp=row.event_timestamp,
            icon=_ICON_BY_EVENT.get(row.event_type, "case"),
            clickable=True,
            artifact_uuid=artifact_uuid,
            artifact_type=artifact_type,
            asset_uuid=(row.upload_refs or [None])[0] if row.upload_refs else None,
            report_version_number=row.report_version_number,
            draft_uuid=row.draft_record_uuid,
            retrieval_path=retrieval,
            context_path=context_path,
            record_class=record_class,  # type: ignore[arg-type]
            display_label=display_label,
        )

    def _history_item_from_artifact(self, artifact: CaseSavedArtifact) -> CaseHistoryItem:
        event_type = (
            "analysis_report_saved_and_printed"
            if artifact.artifact_type == "analysis_report"
            else "grievance_form_saved_and_printed"
        )
        if not artifact.printed:
            event_type = event_type.removesuffix("_and_printed")
        return CaseHistoryItem(
            event_id=artifact.artifact_uuid,
            event_type=event_type,
            title=artifact.version_label,
            details="Official saved artifact",
            event_timestamp=artifact.saved_at,
            icon="printed" if artifact.printed else (
                "report" if artifact.artifact_type == "analysis_report" else "grievance"
            ),
            clickable=True,
            artifact_uuid=artifact.artifact_uuid,
            artifact_type=artifact.artifact_type,
            retrieval_path=(
                f"/cases/{artifact.case_uuid}/artifacts/{artifact.artifact_uuid}"
            ),
            context_path=(
                f"/cases/{artifact.case_uuid}/artifacts/{artifact.artifact_uuid}"
            ),
            record_class="official_record",
            display_label="Official saved",
        )

    @staticmethod
    def _record_class_for_event(event_type: str) -> str:
        if event_type in {
            "analysis_report_saved",
            "analysis_report_saved_and_printed",
            "grievance_form_saved",
            "grievance_form_saved_and_printed",
        }:
            return "official_record"
        if event_type in {
            "analysis_report_generated",
            "form_draft_created",
            "grievance_revision_created",
        }:
            return "working_draft"
        if event_type.startswith("case_") or event_type in {
            "step_decision_added",
            "appealed_to_next_step",
            "important_case_decision_recorded",
        }:
            return "lifecycle"
        return "other"

    @staticmethod
    def _display_label_for_event(event_type: str, title: str) -> str:
        mapping = {
            "analysis_report_generated": "Draft generated",
            "form_draft_created": "Draft generated",
            "grievance_revision_created": "Revised draft",
            "analysis_report_saved": "Official saved",
            "grievance_form_saved": "Official saved",
            "analysis_report_saved_and_printed": "Official printed",
            "grievance_form_saved_and_printed": "Official printed",
        }
        return mapping.get(event_type) or title
