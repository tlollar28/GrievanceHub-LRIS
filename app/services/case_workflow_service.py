"""Central explicit grievance workflow transition service."""

from __future__ import annotations

from app.services.case_contracts import TERMINAL_CASE_STATUSES

from app.services.utc_time import storage_now
from copy import deepcopy
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.schemas.case_workflow_schema import WorkflowStateView

DEFAULT_WORKFLOW_STATE = "case_open"

# Permitted transitions for the explicit FSM. Closed/settled require reopen.
_TRANSITIONS: dict[str, frozenset[str]] = {
    "case_open": frozenset({"step_1_analysis", "closed", "settled"}),
    "step_1_analysis": frozenset(
        {"step_1_draft", "step_1_decision_required", "closed", "settled"}
    ),
    "step_1_draft": frozenset({"step_1_awaiting_steward_review", "step_1_analysis"}),
    "step_1_awaiting_steward_review": frozenset(
        {"step_1_official", "step_1_draft", "step_1_analysis"}
    ),
    "step_1_official": frozenset(
        {
            "step_1_awaiting_management_response",
            "step_1_decision_required",
            "step_1_resolved",
        }
    ),
    "step_1_awaiting_management_response": frozenset(
        {"step_1_response_received", "step_1_decision_required"}
    ),
    "step_1_response_received": frozenset({"step_1_decision_required"}),
    "step_1_decision_required": frozenset(
        {"step_1_resolved", "step_1_appealed", "settled", "closed"}
    ),
    "step_1_resolved": frozenset({"closed", "settled", "reopened"}),
    "step_1_appealed": frozenset({"step_2_analysis"}),
    "step_2_analysis": frozenset(
        {"step_2_draft", "step_2_decision_required", "closed", "settled"}
    ),
    "step_2_draft": frozenset({"step_2_awaiting_steward_review", "step_2_analysis"}),
    "step_2_awaiting_steward_review": frozenset(
        {"step_2_official", "step_2_draft", "step_2_analysis"}
    ),
    "step_2_official": frozenset(
        {
            "step_2_awaiting_management_response",
            "step_2_decision_required",
            "step_2_resolved",
        }
    ),
    "step_2_awaiting_management_response": frozenset(
        {"step_2_response_received", "step_2_decision_required"}
    ),
    "step_2_response_received": frozenset({"step_2_decision_required"}),
    "step_2_decision_required": frozenset(
        {"step_2_resolved", "step_2_appealed", "settled", "closed"}
    ),
    "step_2_resolved": frozenset({"closed", "settled", "reopened"}),
    # Step 2 appeal is recorded on the same case. GrievanceHub does not support
    # Step 3, so this state has close/settle exit ramps only.
    "step_2_appealed": frozenset({"closed", "settled"}),
    # Historical Step 3 workflow values may still exist in persisted memory.
    # They remain readable and can close/settle/reopen; they are not product
    # destinations for new cases.
    "step_3_analysis": frozenset({"closed", "settled"}),
    "step_3_draft": frozenset({"closed", "settled"}),
    "step_3_awaiting_steward_review": frozenset({"closed", "settled"}),
    "step_3_official": frozenset({"closed", "settled"}),
    "step_3_awaiting_management_response": frozenset({"closed", "settled"}),
    "step_3_response_received": frozenset({"closed", "settled"}),
    "step_3_decision_required": frozenset({"closed", "settled"}),
    "step_3_resolved": frozenset({"closed", "settled", "reopened"}),
    "settled": frozenset({"reopened"}),
    "closed": frozenset({"reopened"}),
    "reopened": frozenset(
        {
            "step_1_analysis",
            "step_2_analysis",
            "case_open",
            "closed",
            "settled",
        }
    ),
}

_STEP_PREFIX = {
    "step_1_initial": "step_1",
    "step_2_appeal": "step_2",
    "step_3_appeal": "step_3",
}


class CaseWorkflowError(Exception):
    """Invalid or unauthorized workflow transition."""


class CaseWorkflowConflict(CaseWorkflowError):
    """The current case state prevents the requested transition."""


class CaseWorkflowService:
    """Owns explicit workflow state transitions (not artifact inference alone)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _view_from_memory(
        self, case_uuid: str, memory: dict[str, Any]
    ) -> WorkflowStateView:
        """Build a workflow view from memory already loaded for this operation.

        Used after owned writes so ``commit=True`` can return without a
        post-commit reread that would autobegin a new transaction.
        """
        explicit, inferred, confidence = self._resolve_explicit(memory)
        step = memory.get("current_grievance_step")
        status = memory.get("status") or "open"
        if not isinstance(status, str):
            status = "open"
        step_val = step if isinstance(step, str) else None
        return WorkflowStateView(
            case_uuid=case_uuid,
            explicit_state=explicit,
            current_grievance_step=step_val,
            case_status=status,
            inferred=inferred,
            inference_confidence=confidence,  # type: ignore[arg-type]
            permitted_next_states=self._product_next_states(explicit),
            updated_at=self._parse_dt(memory.get("last_activity_at")),
        )

    def get_state(self, case_uuid: str) -> WorkflowStateView:
        from app.services.case_memory_service import CaseMemoryService

        # Reading a workflow view never owns a transaction or creates Case Memory.
        memory = CaseMemoryService(self.db).read(case_uuid)
        return self._view_from_memory(case_uuid, memory)

    def _finish_owned_transaction(self, *, commit: bool) -> None:
        """Complete this method's unit of work according to ownership.

        ``commit=True``: this service owns commit. A commit failure rolls the
        session back so it remains usable before the error propagates.
        ``commit=False``: the caller owns completion; flush only.
        """
        if commit:
            try:
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
        else:
            self.db.flush()

    def _abandon_owned_transaction(self, *, commit: bool) -> None:
        """Release locks this service acquired when it owns the transaction.

        ``commit=True`` rolls back before a domain/persistence error leaves
        the method. ``commit=False`` must not roll back caller-owned work.
        """
        if commit:
            self.db.rollback()

    def transition(
        self,
        case_uuid: str,
        to_state: str,
        *,
        reason: str | None = None,
        actor_id: str | None = None,
        grievance_step: str | None = None,
        allow_authorized_override: bool = False,
        source_type: str | None = None,
        source_uuid: str | None = None,
        metadata: dict[str, Any] | None = None,
        commit: bool = True,
        publish_event: bool = True,
    ) -> WorkflowStateView:
        """Apply an explicit workflow transition.

        Transaction ownership
        ---------------------
        ``commit=True``: this service owns completion. Successful transition
        and successful no-op commit (releasing FOR UPDATE locks). Validation
        failure after lock acquisition, persistence/domain-event failure, and
        commit failure all roll back before the error propagates so the
        session is usable and no stale row lock remains.

        ``commit=False``: the caller owns completion. This method does not
        commit or roll back merely because validation failed. Locks remain
        held by the outer transaction until that caller commits or rolls back.

        The returned ``WorkflowStateView`` is constructed from the locked
        memory already in hand. Neither success nor no-op issues a
        post-commit state reread.

        Case existence is established by the locked Case Memory loader
        (parent case FOR UPDATE, then memory). There is no unlocked
        preliminary SELECT. A missing case raises from that loader inside
        this owned error-handling scope so ``commit=True`` rolls back.
        """
        from app.services.case_memory_service import CaseMemoryService

        from app.services.case_step_progression_persistence_service import (
            CaseStepProgressionPersistenceService,
        )

        try:
            memory_service = CaseMemoryService(self.db)
            _case, row, memory = memory_service.load_for_update(case_uuid)
            current, _, _ = self._resolve_explicit(memory)
            if self._is_step3_state(to_state):
                raise CaseWorkflowError(
                    f"Invalid workflow transition: {current} → {to_state}"
                )
            if _case.status in TERMINAL_CASE_STATUSES:
                raise CaseWorkflowConflict("Reopen the case before changing its workflow.")
            if to_state in {"closed", "settled", "reopened"}:
                raise CaseWorkflowError("Use the case lifecycle transition for closure or reopening.")
            if to_state not in _TRANSITIONS:
                raise CaseWorkflowError("Unknown workflow state.")
            progression = CaseStepProgressionPersistenceService(self.db).ensure_case_progression(
                case_uuid, commit=False
            )
            active_step = progression.current_step_type
            target_step = self._step_from_state(to_state)
            if active_step not in {"step_1_initial", "step_2_appeal"} or any(
                step is not None and step != active_step for step in (grievance_step, target_step)
            ):
                raise CaseWorkflowError("Workflow step must match current case progression.")
            expected_metadata = {"from_state": current, "to_state": to_state, "grievance_step": active_step}
            if metadata and any(metadata.get(k, v) != v for k, v in expected_metadata.items()):
                raise CaseWorkflowError("Transition metadata conflicts with the current case or requested state.")
            if current == to_state:
                view = self._view_from_memory(case_uuid, memory)
                self._finish_owned_transaction(commit=commit)
                return view

            allowed = _TRANSITIONS.get(current, frozenset())
            if to_state not in allowed and not allow_authorized_override:
                raise CaseWorkflowError(
                    f"Invalid workflow transition: {current} → {to_state}"
                )

            if self._is_step_skip(current, to_state) and not allow_authorized_override:
                raise CaseWorkflowError(
                    "Step skipping is not permitted without authorized override."
                )

            now = storage_now()
            workflow = dict(memory.get("workflow") or memory.get("workflow_state") or {})
            if not isinstance(workflow, dict):
                workflow = {}
            history = list(workflow.get("transition_history") or [])
            history.append(
                {
                    "from": current,
                    "to": to_state,
                    "at": now.isoformat(),
                    "reason": reason,
                    "actor_id": actor_id,
                    "source_type": source_type,
                    "source_uuid": source_uuid,
                }
            )
            workflow["explicit_state"] = to_state
            workflow["phase"] = to_state
            workflow["transition_history"] = history[-40:]
            workflow["inference_confidence"] = "confirmed"
            memory["workflow"] = workflow
            memory["workflow_state"] = workflow
            memory["current_grievance_step"] = active_step
            memory["last_activity_at"] = now.isoformat()
            memory_service._persist_locked(row, memory, commit=False)
            row.workflow_state = to_state

            if publish_event:
                from app.services.case_domain_event_service import CaseDomainEventService

                CaseDomainEventService(self.db).publish(
                    case_uuid,
                    event_type="workflow_state_changed",
                    actor_id=actor_id,
                    grievance_step=memory.get("current_grievance_step"),
                    source_type=source_type,
                    source_uuid=source_uuid,
                    metadata={
                        **(metadata or {}),
                        "from_state": current,
                        "to_state": to_state,
                        "reason": reason,
                    },
                    idempotency_key=f"workflow:{case_uuid}:{current}:{to_state}:{now.isoformat()}",
                    append_steward_timeline=False,
                    apply_to_memory=False,
                    commit=False,
                )

            view = self._view_from_memory(case_uuid, memory)
            self._finish_owned_transaction(commit=commit)
            return view
        except Exception:
            self._abandon_owned_transaction(commit=commit)
            raise

    def suggest_state_for_event(
        self,
        current: str,
        event_type: str,
        *,
        grievance_step: str | None = None,
    ) -> str | None:
        """Map meaningful domain events to target workflow states."""
        prefix = self._prefix_for_step(grievance_step) or self._prefix_from_state(
            current
        )
        if event_type == "case_created":
            return "case_open"
        if event_type == "case_reopened":
            return "reopened"
        if event_type == "case_closed":
            return "closed"
        if event_type == "case_settled":
            return "settled"
        if prefix == "step_3":
            return None
        if event_type == "analysis_generated":
            return f"{prefix}_analysis" if prefix else "step_1_analysis"
        if event_type == "grievance_generated":
            return f"{prefix}_draft" if prefix else "step_1_draft"
        if event_type in {
            "analysis_saved",
            "analysis_saved_and_printed",
            "grievance_saved",
            "grievance_saved_and_printed",
        }:
            return f"{prefix}_official" if prefix else "step_1_official"
        if event_type == "management_response_uploaded":
            return (
                f"{prefix}_response_received"
                if prefix
                else "step_1_response_received"
            )
        if event_type == "outcome_recorded":
            return f"{prefix}_decision_required" if prefix else "step_1_decision_required"
        return None

    def ensure_default(self, case_uuid: str, *, commit: bool = True) -> WorkflowStateView:
        """Ensure explicit workflow state exists.

        Always obtains Case Memory through the canonical parent-case →
        Case Memory lock order. The returned view is built from that locked
        document.

        ``commit=True``: this service owns the transaction. Every successful
        return path commits, including when explicit state was already
        present. Owned failures roll back. No service-owned transaction
        remains open.

        ``commit=False``: the caller owns completion. This method does not
        commit or roll back merely because no mutation was necessary. Locks
        remain held until the caller commits or rolls back.
        """
        from app.services.case_memory_service import CaseMemoryService

        try:
            memory_service = CaseMemoryService(self.db)
            _case, row, memory = memory_service.load_for_update(case_uuid)
            explicit, inferred, _ = self._resolve_explicit(memory)
            if inferred or not explicit:
                memory.setdefault("workflow", {})
                if not isinstance(memory["workflow"], dict):
                    memory["workflow"] = {}
                memory["workflow"]["explicit_state"] = (
                    explicit or DEFAULT_WORKFLOW_STATE
                )
                memory["workflow"]["inference_confidence"] = (
                    "inferred" if inferred else "confirmed"
                )
                memory["workflow_state"] = memory["workflow"]
                memory_service._persist_locked(row, memory, commit=False)
                row.workflow_state = memory["workflow"]["explicit_state"]
            view = self._view_from_memory(case_uuid, memory)
            self._finish_owned_transaction(commit=commit)
            return view
        except Exception:
            self._abandon_owned_transaction(commit=commit)
            raise

    @staticmethod
    def _resolve_explicit(
        memory: dict[str, Any],
    ) -> tuple[str, bool, str]:
        workflow = memory.get("workflow") or memory.get("workflow_state") or {}
        if isinstance(workflow, dict) and workflow.get("explicit_state"):
            return str(workflow["explicit_state"]), False, "confirmed"
        status = str(memory.get("status") or "open")
        if status == "closed":
            return "closed", True, "inferred"
        if status == "settled":
            return "settled", True, "inferred"
        step = str(memory.get("current_grievance_step") or "step_1_initial")
        if "step_3" in step:
            return "step_3_analysis", True, "inferred"
        if "step_2" in step:
            return "step_2_analysis", True, "inferred"
        return "case_open", True, "inferred"

    @staticmethod
    def _is_step3_state(state: str | None) -> bool:
        return bool(state and str(state).startswith("step_3"))

    @staticmethod
    def _product_next_states(explicit: str) -> list[str]:
        """Return steward-facing next states, never advertising Step 3."""
        allowed = _TRANSITIONS.get(explicit, frozenset())
        return sorted(
            state for state in allowed if not CaseWorkflowService._is_step3_state(state)
        )

    @staticmethod
    def _is_step_skip(current: str, to_state: str) -> bool:
        order = {"step_1": 1, "step_2": 2, "step_3": 3}
        cur_n = next((n for p, n in order.items() if current.startswith(p)), 0)
        to_n = next((n for p, n in order.items() if to_state.startswith(p)), 0)
        if cur_n == 0 or to_n == 0:
            return False
        return to_n > cur_n + 1 or (
            current.startswith("step_1")
            and to_state.startswith("step_2")
            and current not in {"step_1_appealed", "reopened"}
            and not to_state.endswith("_analysis")
            and current != "step_1_appealed"
        )

    @staticmethod
    def _step_from_state(state: str) -> str | None:
        if state.startswith("step_1"):
            return "step_1_initial"
        if state.startswith("step_2"):
            return "step_2_appeal"
        if state.startswith("step_3"):
            return "step_3_appeal"
        return None

    @staticmethod
    def _prefix_for_step(step: str | None) -> str | None:
        if not step:
            return None
        return _STEP_PREFIX.get(step) or (
            "step_1"
            if "step_1" in step
            else "step_2"
            if "step_2" in step
            else "step_3"
            if "step_3" in step
            else None
        )

    @staticmethod
    def _prefix_from_state(state: str) -> str | None:
        for prefix in ("step_1", "step_2", "step_3"):
            if state.startswith(prefix):
                return prefix
        return "step_1"

    @staticmethod
    def _parse_dt(value: Any) -> datetime | None:
        if not value:
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value))
        except ValueError:
            return None

    def snapshot_for_memory(self, case_uuid: str) -> dict[str, Any]:
        view = self.get_state(case_uuid)
        return deepcopy(view.model_dump(mode="json"))
