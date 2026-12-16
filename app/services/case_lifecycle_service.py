"""Authoritative, transactional case lifecycle transitions.

The case row is the lifecycle authority. Step timeline, domain events, and
Case Memory are projections of the same transition. The caller can own the
outer transaction with commit=False; this service never partially commits.

Status, saved-case, outcome and legacy progression commands share this owner.
"""
from __future__ import annotations

from app.services.utc_time import storage_now
from app.services.case_contracts import TERMINAL_CASE_STATUSES, VALID_CASE_STATUSES
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.database.models import GrievanceCase
from app.services.case_domain_event_service import CaseDomainEventService
from app.services.case_memory_service import CaseMemoryService
from app.services.case_step_progression_persistence_service import (
    CaseStepProgressionPersistenceService,
)


class CaseLifecycleTransitionError(Exception):
    """Requested status change is not permitted by the lifecycle state machine."""


class CaseLifecycleProjectionError(Exception):
    """The status event failed to update Case Memory. Reject the entire write."""


class CaseLifecycleService:
    """Single transition owner; preserve the case -> memory locking order."""

    TERMINAL = TERMINAL_CASE_STATUSES
    VALID = VALID_CASE_STATUSES

    def __init__(self, db: Session):
        self.db = db

    @contextmanager
    def _transition_scope(self, *, commit: bool):
        if not commit:
            # Keep earlier caller work outside the transition's rollback boundary.
            with self.db.begin_nested():
                yield
            return
        try:
            yield
        except Exception:
            self.db.rollback()
            raise

    def transition(
        self,
        case_uuid: str,
        status: str,
        *,
        reason: str | None = None,
        grievance_step: str | None = None,
        event_timestamp: datetime | None = None,
        actor_id: str | None = None,
        source: str = "legacy_status",
        commit: bool = True,
        memory_operation: Callable[[str], dict[str, Any]] | None = None,
    ) -> GrievanceCase:
        if status not in self.VALID:
            raise CaseLifecycleTransitionError("Unsupported case status.")
        with self._transition_scope(commit=commit):
            memory_service = CaseMemoryService(self.db)
            case, memory_row, memory = memory_service.load_for_update(case_uuid)
            current = str(case.status)
            if current not in self.VALID:
                raise CaseLifecycleTransitionError("Case has an unknown lifecycle status.")
            if current in self.TERMINAL and status not in {"open", current}:
                raise CaseLifecycleTransitionError(
                    "A closed, settled, or archived case must reopen before a different transition."
                )

            progression = CaseStepProgressionPersistenceService(self.db)
            current_progression = progression.ensure_case_progression(case_uuid, commit=False)
            if grievance_step is not None and grievance_step != current_progression.current_step_type:
                raise CaseLifecycleTransitionError("Step must match current case progression.")
            if (current == status
                    and current_progression.workspace_status == status
                    and memory.get("status", "open") == status):
                # Truly aligned no-op, with the case lock released by the owner.
                if commit:
                    self.db.commit()
                else:
                    self.db.flush()
                return case

            if status == "closed":
                title = "Case closed"
                details = reason
                event_type = "case_closed"
                metadata = {
                    "outcome": reason,
                    "outcome_notes": reason,
                    "resolution_type": "legacy_status",
                    "closed_by": actor_id,
                }
            elif status == "settled":
                title = "Case settled"
                details = reason or "Case settled; permanent record retained."
                event_type = "case_settled"
                metadata = {"settlement_notes": reason, "settled_by": actor_id}
            elif status == "archived":
                title = "Case archived"
                details = reason
                event_type = "case_archived"
                metadata = {"reason": reason, "archived_by": actor_id}
            else:
                current_step = current_progression.steps[-1]
                if current_step.is_closed and current_step.step_type in {"step_1_initial", "step_2_appeal"}:
                    progression.reopen_step(case_uuid, current_step.step_type, commit=False)
                title = "Case reopened"
                details = "; ".join(filter(None, (f"source={source}" if source else None, reason)))
                event_type = "case_reopened"
                metadata = {
                    "reason_reopened": reason,
                    "reopened_by": actor_id,
                    "source": source,
                    "reopen_number": int(memory_row.reopen_count or 0) + 1,
                }

            progression.record_lifecycle_timeline(
                case, event_type=event_type, title=title, step_type=current_progression.current_step_type,
                details=details, event_timestamp=event_timestamp,
            )
            if memory_operation is not None:
                # Saved-case routes supply the original domain-specific Case
                # Memory operation so detailed closure/settlement metadata survives.
                # The callback MUST use commit=False. This transaction owns commit.
                updated_memory = memory_operation(current_progression.current_step_type)
                if not isinstance(updated_memory, dict) or updated_memory.get(
                    "status", "open"
                ) != status:
                    raise CaseLifecycleProjectionError(
                        "Case Memory projection did not complete; transition cancelled."
                    )
            else:
                event = CaseDomainEventService(self.db).publish(
                    case_uuid,
                    event_type=event_type,
                    grievance_step=current_progression.current_step_type,
                    occurred_at=event_timestamp,
                    actor_id=actor_id,
                    source_type=source,
                    metadata=metadata,
                    append_steward_timeline=False,
                    apply_to_memory=(status != "archived"),
                    commit=False,
                )
                if event.processing_status != "processed":
                    raise CaseLifecycleProjectionError(
                        "Case Memory projection did not complete; status transition cancelled."
                    )

            if status == "archived":
                # Older Case Memory event projectors do not support archiving.
                # Preserve a domain event while updating this projection explicitly.
                memory_service._section_status(memory, status="archived")
                memory_service._section_workflow_set(memory, "archived", current_progression.current_step_type)
                memory_service._persist_locked(memory_row, memory, commit=False)

            # Keep the existing explicit workflow history, as well as the
            # durable domain event and steward-facing progression timeline.
            _case, row, projected = memory_service.load_for_update(case_uuid)
            workflow = dict(projected.get("workflow") or {})
            history = list(workflow.get("transition_history") or [])
            history.append({
                "from": current,
                "to": "reopened" if status == "open" else status,
                "at": storage_now().isoformat(),
                "reason": reason,
                "actor_id": actor_id,
                "source_type": source,
                "source_uuid": None,
            })
            workflow["transition_history"] = history[-40:]
            projected["workflow"] = workflow
            projected["workflow_state"] = workflow
            memory_service._persist_locked(row, projected, commit=False)

            case.status = status
            case.updated_at = storage_now()
            self.db.flush()
            if commit:
                self.db.commit()
                self.db.refresh(case)
            return case
