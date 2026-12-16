"""Progression DTO queries on the caller's session; no initialization or writes."""
from __future__ import annotations
from datetime import datetime
from sqlalchemy.orm import Session, joinedload
from app.database.models import CaseFormDraftRecord, CaseStep, CaseStepOutcome, CaseTimelineEventRecord, GrievanceCase
from app.schemas.case_step_progression_schema import (
    CaseFormDraftHistoryRecord, CaseStepOutcomeRecord, CaseStepProgressionState,
    CaseStepStage, CaseTimelineEvent, CaseTimelineEventReferences,
)
from app.services.case_step_progression_errors import CaseStepProgressionNotFoundError
from app.services.utc_time import aware_utc as _to_aware_utc


class CaseStepProgressionReadService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _get_case_row(self, case_uuid: str) -> GrievanceCase:
        row = (
            self.db.query(GrievanceCase)
            .filter(GrievanceCase.case_uuid == case_uuid)
            .first()
        )
        if row is None:
            raise CaseStepProgressionNotFoundError(case_uuid)
        return row


    @staticmethod
    def _outcome_row_to_schema(row: CaseStepOutcome) -> CaseStepOutcomeRecord:
        return CaseStepOutcomeRecord(
            outcome_id=row.outcome_uuid,
            step_type=row.step_type,  # type: ignore[arg-type]
            outcome_type=row.outcome_type,  # type: ignore[arg-type]
            decision_summary=row.decision_summary,
            decision_date=row.decision_date,
            decision_maker_name=row.decision_maker_name,
            decision_maker_title=row.decision_maker_title,
            decision_document_refs=list(row.decision_document_refs or []),
            steward_notes=row.steward_notes,
            step_closed=row.close_step,
            case_closed=row.close_case,
            appeal_requested=row.appeal_to_next_step,
            next_step_target=row.next_step_type,  # type: ignore[arg-type]
            recorded_at=_to_aware_utc(row.recorded_at),
        )


    @staticmethod
    def _timeline_row_to_schema(row: CaseTimelineEventRecord) -> CaseTimelineEvent:
        return CaseTimelineEvent(
            event_id=row.event_uuid,
            case_uuid=row.case_uuid,
            step_type=row.step_type,  # type: ignore[arg-type]
            event_type=row.event_type,  # type: ignore[arg-type]
            event_timestamp=_to_aware_utc(row.event_timestamp),
            title=row.title,
            details=row.details,
            references=CaseTimelineEventReferences(
                report_version_id=row.report_version_id,
                report_version_number=row.report_version_number,
                follow_up_message_ids=list(row.follow_up_message_ids or []),
                form_draft_id=row.draft_record_uuid,
                upload_refs=list(row.upload_refs or []),
                outcome_id=row.outcome_uuid,
                prior_step_type=row.prior_step_type,  # type: ignore[arg-type]
                next_step_type=row.next_step_type,  # type: ignore[arg-type]
                export_ref=row.export_ref,
            ),
        )


    @staticmethod
    def _draft_row_to_schema(row: CaseFormDraftRecord) -> CaseFormDraftHistoryRecord:
        return CaseFormDraftHistoryRecord(
            draft_id=row.draft_uuid,
            case_uuid=row.case_uuid,
            step_type=row.case_step.step_type,  # type: ignore[arg-type]
            template_id=row.template_id,
            draft_version=row.draft_version,
            report_version_id=row.report_version_id,
            report_version_number=row.report_version_number,
            follow_up_message_ids=list(row.follow_up_message_ids or []),
            validation_status=row.validation_status or row.draft_status,  # type: ignore[arg-type]
            missing_required_field_ids=list(row.missing_required_field_ids or []),
            steward_override_field_ids=list(row.steward_override_field_ids or []),
            approval_status=row.approval_status,
            export_status=row.export_status,
            created_at=_to_aware_utc(row.created_at),
        )


    def _step_row_to_schema(
        self,
        step: CaseStep,
        *,
        outcomes: list[CaseStepOutcome] | None = None,
        draft_uuids: list[str] | None = None,
    ) -> CaseStepStage:
        outcome_rows = outcomes
        if outcome_rows is None:
            outcome_rows = (
                self.db.query(CaseStepOutcome)
                .filter(CaseStepOutcome.case_step_id == step.id)
                .order_by(CaseStepOutcome.recorded_at.asc())
                .all()
            )
        draft_ids = draft_uuids
        if draft_ids is None:
            draft_ids = [
                item.draft_uuid
                for item in (
                    self.db.query(CaseFormDraftRecord)
                    .filter(CaseFormDraftRecord.case_step_id == step.id)
                    .order_by(CaseFormDraftRecord.created_at.asc())
                    .all()
                )
            ]
        return CaseStepStage(
            step_type=step.step_type,  # type: ignore[arg-type]
            step_number=step.step_number,
            status=step.status,  # type: ignore[arg-type]
            is_closed=step.is_closed,
            was_reopened=step.was_reopened,
            appealed_from_prior_step=step.appealed_from_prior_step,  # type: ignore[arg-type]
            prior_step_outcome_id=step.prior_step_outcome_uuid,
            report_version_id=step.report_version_id,
            report_version_number=step.report_version_number,
            follow_up_message_ids=list(step.follow_up_message_ids or []),
            form_draft_ids=draft_ids,
            template_id=step.template_id,
            template_availability=step.template_availability,  # type: ignore[arg-type]
            outcomes=[self._outcome_row_to_schema(item) for item in outcome_rows],
            opened_at=_to_aware_utc(step.opened_at),
            closed_at=_to_aware_utc(step.closed_at) if step.closed_at else None,
            reopened_at=_to_aware_utc(step.reopened_at) if step.reopened_at else None,
        )


    def _derive_workspace_status(
        self,
        timeline_rows: list[CaseTimelineEventRecord],
    ) -> tuple[str, datetime | None, datetime | None]:
        closed_at: datetime | None = None
        reopened_at: datetime | None = None
        status = "open"
        for row in sorted(timeline_rows, key=lambda item: item.event_timestamp):
            if row.event_type == "case_closed":
                closed_at = _to_aware_utc(row.event_timestamp)
                status = "closed"
            elif row.event_type == "case_settled":
                closed_at = _to_aware_utc(row.event_timestamp)
                status = "settled"
            elif row.event_type == "case_archived":
                closed_at = _to_aware_utc(row.event_timestamp)
                status = "archived"
            elif row.event_type == "case_reopened":
                reopened_at = _to_aware_utc(row.event_timestamp)
                status = "open"
        return status, closed_at, reopened_at


    def _build_progression_state(self, case_uuid: str) -> CaseStepProgressionState:
        case = self._get_case_row(case_uuid)
        steps = (
            self.db.query(CaseStep)
            .filter(CaseStep.case_id == case.id)
            .order_by(CaseStep.step_number.asc())
            .all()
        )
        if not steps:
            raise CaseStepProgressionNotFoundError(case_uuid)

        step_ids = [step.id for step in steps]
        outcome_rows = (
            self.db.query(CaseStepOutcome)
            .filter(CaseStepOutcome.case_step_id.in_(step_ids))
            .order_by(CaseStepOutcome.recorded_at.asc())
            .all()
            if step_ids
            else []
        )
        outcomes_by_step: dict[int, list[CaseStepOutcome]] = {}
        for outcome in outcome_rows:
            outcomes_by_step.setdefault(outcome.case_step_id, []).append(outcome)

        timeline_rows = (
            self.db.query(CaseTimelineEventRecord)
            .filter(CaseTimelineEventRecord.case_id == case.id)
            .order_by(CaseTimelineEventRecord.event_timestamp.asc())
            .all()
        )
        draft_rows = (
            self.db.query(CaseFormDraftRecord)
            .options(joinedload(CaseFormDraftRecord.case_step))
            .filter(CaseFormDraftRecord.case_id == case.id)
            .order_by(CaseFormDraftRecord.created_at.asc())
            .all()
        )
        drafts_by_step: dict[int, list[str]] = {}
        for draft in draft_rows:
            drafts_by_step.setdefault(draft.case_step_id, []).append(draft.draft_uuid)

        workspace_status, closed_at, reopened_at = self._derive_workspace_status(
            timeline_rows
        )
        current_step_type = steps[-1].step_type  # type: ignore[arg-type]
        created_at = _to_aware_utc(steps[0].opened_at)
        updated_at = _to_aware_utc(
            timeline_rows[-1].event_timestamp if timeline_rows else steps[-1].updated_at
        )

        return CaseStepProgressionState(
            case_uuid=case_uuid,
            workspace_status=workspace_status,  # type: ignore[arg-type]
            current_step_type=current_step_type,
            steps=[
                self._step_row_to_schema(
                    step,
                    outcomes=outcomes_by_step.get(step.id, []),
                    draft_uuids=drafts_by_step.get(step.id, []),
                )
                for step in steps
            ],
            timeline=[self._timeline_row_to_schema(row) for row in timeline_rows],
            form_draft_history=[self._draft_row_to_schema(row) for row in draft_rows],
            created_at=created_at,
            updated_at=updated_at,
            closed_at=closed_at,
            reopened_at=reopened_at,
        )


    def list_timeline_events(
        self,
        case_uuid: str,
        *,
        newest_first: bool = False,
    ) -> list[CaseTimelineEvent]:
        case = self._get_case_row(case_uuid)
        query = (
            self.db.query(CaseTimelineEventRecord)
            .filter(CaseTimelineEventRecord.case_id == case.id)
            .order_by(CaseTimelineEventRecord.event_timestamp.asc())
        )
        rows = query.all()
        events = [self._timeline_row_to_schema(row) for row in rows]
        if newest_first:
            return sorted(events, key=lambda item: item.event_timestamp, reverse=True)
        return events
