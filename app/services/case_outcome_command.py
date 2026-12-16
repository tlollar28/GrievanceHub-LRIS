"""Compose a step outcome and its lifecycle projections as one unit of work.

This command owns the outer commit/rollback. Progression, workflow, Case Memory,
and lifecycle collaborators participate with commit=False. Response restoration
runs before commit, preserving the existing all-or-nothing outcome contract.
"""
from sqlalchemy.orm import Session
from app.schemas.case_memory_schema import RecordStepOutcomeRequest
from app.schemas.case_step_progression_schema import CaseStepOutcomeInput
from app.services.case_memory_service import CaseMemoryService
from app.services.case_lifecycle_service import CaseLifecycleService, CaseLifecycleTransitionError
from app.services.case_step_progression_persistence_service import CaseStepProgressionPersistenceService
from app.services.case_workflow_service import CaseWorkflowService
from app.services import case_workspace_reader


def record_case_outcome(db: Session, case_uuid: str, payload: RecordStepOutcomeRequest) -> dict:
    try:
        # Canonical parent-case -> Case Memory lock order, held through commit.
        case, _, _ = CaseMemoryService(db).load_for_update(case_uuid)
        if case.status in CaseLifecycleService.TERMINAL:
            raise CaseLifecycleTransitionError("Reopen the case before recording an outcome.")
        progression = CaseStepProgressionPersistenceService(db)
        progression.ensure_case_progression(case_uuid, commit=False)
        state = progression.get_progression(case_uuid)
        step_type = payload.step_type or state.current_step_type
        if step_type != state.current_step_type or step_type not in {"step_1_initial", "step_2_appeal"}:
            raise CaseLifecycleTransitionError("Outcome must identify the current active step.")
        if payload.close_case and payload.appeal_to_next_step:
            raise CaseLifecycleTransitionError("Choose either closure or appeal for this outcome.")
        workflow = CaseWorkflowService(db)
        if payload.appeal_to_next_step and step_type == "step_1_initial":
            workflow.transition(
                case_uuid, "step_1_appealed", reason="outcome_appeal",
                grievance_step=step_type, allow_authorized_override=True,
                commit=False,
            )
        outcome, step = progression.add_step_outcome(
            case_uuid,
            step_type,  # type: ignore[arg-type]
            CaseStepOutcomeInput(
                outcome_type=payload.outcome_type,  # type: ignore[arg-type]
                decision_summary=payload.decision_summary,
                decision_date=payload.decision_date,
                steward_notes=payload.steward_notes,
                close_case=payload.close_case,
                close_step=payload.close_step or payload.close_case,
                appeal_to_next_step=payload.appeal_to_next_step,
                decision_document_refs=payload.decision_document_refs,
            ),
            commit=False,
            defer_case_transition=True,
        )
        CaseMemoryService(db).record_outcome(
            case_uuid,
            step_type=step_type,
            outcome_type=payload.outcome_type,
            decision_summary=payload.decision_summary,
            appeal_to_next_step=payload.appeal_to_next_step,
            close_case=payload.close_case,
            commit=False,
        )
        if payload.appeal_to_next_step:
            if step_type and "step_1" in step_type:
                workflow.transition(
                    case_uuid, "step_2_analysis",
                    reason="appeal_advances_same_case",
                    allow_authorized_override=True, commit=False,
                )
            elif step_type and "step_2" in step_type:
                workflow.transition(
                    case_uuid, "step_2_appealed", reason="outcome_appeal",
                    grievance_step=step_type, allow_authorized_override=True,
                    commit=False,
                )
        elif payload.close_case:
            CaseLifecycleService(db).transition(
                case_uuid, "closed", reason="outcome_close",
                actor_id=payload.closed_by, source="step_outcome",
                commit=False,
                memory_operation=lambda active_step: CaseMemoryService(db).record_close(
                    case_uuid,
                    outcome=payload.decision_summary or payload.outcome_type,
                    outcome_notes=payload.steward_notes,
                    resolution_type=payload.resolution_type or payload.outcome_type,
                    close_date=None,
                    closed_by=payload.closed_by,
                    final_grievance_step=active_step,
                    commit=False,
                ),
            )
        else:
            prefix = (
                "step_1" if step_type and "step_1" in step_type
                else "step_2" if step_type and "step_2" in step_type
                else None
            )
            if prefix:
                workflow.transition(
                    case_uuid, f"{prefix}_resolved", reason="outcome_resolved",
                    grievance_step=step_type, allow_authorized_override=True,
                    commit=False,
                )
        result = {
            "case_uuid": case_uuid,
            "outcome": outcome.model_dump(mode="json"),
            "step": step.model_dump(mode="json"),
            "workflow": CaseWorkflowService(db).get_state(case_uuid).model_dump(
                mode="json"
            ),
            "case_overview": CaseMemoryService(db).get_overview(case_uuid).model_dump(
                mode="json"
            ),
            "workspace": case_workspace_reader.get_case_workspace(db, case_uuid),
        }
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise
