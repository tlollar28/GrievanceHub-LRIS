"""First-class Case Memory — durable structured understanding of a case.

Physically stored as versioned JSON (case_memory_v1). Logically modular:
each domain event updates only the affected sections via apply_event.
"""

from __future__ import annotations

from app.services import case_repository
from app.services.utc_time import storage_now
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import uuid4
from typing import Any
import json

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models import CaseMemoryRecord, GrievanceCase
from app.schemas.case_domain_event_schema import CaseDomainEventRecord
from app.schemas.case_memory_schema import CaseOverview
from app.database.constraint_utils import (
    CASE_MEMORIES_CASE_ID_KEY,
    CASE_MEMORIES_CASE_UUID_KEY,
    is_named_constraint_conflict,
)
from app.services.case_contracts import CaseNotFoundError

from app.services.case_memory_document import (
    CaseMemoryDocument, CASE_MEMORY_SCHEMA, REQUIRED_SECTIONS,
    _now, _iso,
)


class CaseMemoryProjectionError(Exception):
    """Case Memory projection did not apply. Callers must not treat memory as updated."""


class CaseMemoryService:
    """Owns load/update of durable Case Memory and Case Overview."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Core load / ensure
    # ------------------------------------------------------------------

    def ensure(self, case_uuid: str, *, commit: bool = True) -> CaseMemoryRecord:
        case = self._require_case(case_uuid)
        return self.ensure_for_case(case, commit=commit)

    def ensure_for_case(
        self, case: GrievanceCase, *, commit: bool = True, for_update: bool = False
    ) -> CaseMemoryRecord:
        query = self.db.query(CaseMemoryRecord).filter(
            CaseMemoryRecord.case_uuid == case.case_uuid
        )
        if for_update:
            query = query.with_for_update()
        row = query.first()
        if isinstance(row, CaseMemoryRecord):
            # Unlocked ensure/load must not persist a whole-document rewrite.
            # Normalization for read-only callers is applied in-memory by load().
            if for_update:
                raw = (
                    deepcopy(row.memory_json)
                    if isinstance(row.memory_json, dict)
                    else {}
                )
                memory = self.normalize_memory(raw)
                if memory != raw or not row.workflow_state:
                    row.memory_json = memory
                    if not row.workflow_state:
                        wf = memory.get("workflow") or {}
                        row.workflow_state = (
                            wf.get("explicit_state") if isinstance(wf, dict) else None
                        ) or "case_open"
                    if commit:
                        self.db.commit()
                        self.db.refresh(row)
                    else:
                        self.db.flush()
            return row
        now = _now()
        memory = self._initial_memory(case)
        row = CaseMemoryRecord(
            case_id=case.id,
            case_uuid=case.case_uuid,
            schema_version=CASE_MEMORY_SCHEMA,
            memory_json=memory,
            workflow_state="case_open",
            reopen_count=0,
            created_at=now,
            updated_at=now,
        )
        try:
            with self.db.begin_nested():
                self.db.add(row)
                self.db.flush()
        except IntegrityError as exc:
            # Reachable: ensure()/load() do not take the parent-case mutation
            # lock, so they can INSERT concurrently with each other or with a
            # missing-memory canonical mutation that is about to create the row.
            if not is_named_constraint_conflict(
                exc,
                CASE_MEMORIES_CASE_ID_KEY,
                CASE_MEMORIES_CASE_UUID_KEY,
            ):
                raise
            winner = (
                self.db.query(CaseMemoryRecord)
                .filter(CaseMemoryRecord.case_uuid == case.case_uuid)
            )
            if for_update:
                winner = winner.with_for_update()
            existing = winner.first()
            if not isinstance(existing, CaseMemoryRecord):
                raise
            row = existing
        if commit:
            self.db.commit()
            self.db.refresh(row)
        else:
            self.db.flush()
        return row

    def lock_case_and_memory_for_mutation(
        self, case_uuid: str
    ) -> tuple[GrievanceCase, CaseMemoryRecord]:
        """Acquire case-scoped mutation locks in canonical parent→child order.

        1. SELECT grievance_cases WHERE case_uuid = :uuid FOR UPDATE
        2. SELECT case_memories WHERE case_uuid = :uuid FOR UPDATE
           (create the memory row while still holding the case lock if missing)

        Read-only loads must not call this. Must not perform AI, network,
        filesystem, or sleep work while these locks are held.
        """
        case = (
            self.db.query(GrievanceCase)
            .filter(GrievanceCase.case_uuid == case_uuid)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if case is None:
            raise CaseNotFoundError(case_uuid)
        row = (
            self.db.query(CaseMemoryRecord)
            .filter(CaseMemoryRecord.case_uuid == case_uuid)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if isinstance(row, CaseMemoryRecord):
            return case, row
        from app.services.canonical_fact_service import CanonicalFactError

        # Parent-row lock serializes canonical mutations against each other.
        # Concurrent CaseMemoryService.ensure()/load() does not take that
        # lock, so two INSERTs can still collide. ensure_for_case owns the
        # SAVEPOINT + named uniqueness recovery for that reachable race.
        row = self.ensure_for_case(case, commit=False, for_update=False)
        if not isinstance(row, CaseMemoryRecord):
            raise CanonicalFactError(
                f"Case Memory could not be created for {case_uuid}."
            )
        locked = (
            self.db.query(CaseMemoryRecord)
            .filter(CaseMemoryRecord.case_uuid == case_uuid)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if isinstance(locked, CaseMemoryRecord):
            return case, locked
        return case, row

    def load_for_update(
        self, case_uuid: str
    ) -> tuple[GrievanceCase, CaseMemoryRecord, dict[str, Any]]:
        """Lock case then memory, then read the document to mutate."""
        case, row = self.lock_case_and_memory_for_mutation(case_uuid)
        memory = deepcopy(row.memory_json) if isinstance(row.memory_json, dict) else {}
        memory = self.normalize_memory(memory)
        memory["reopen_count"] = int(row.reopen_count or memory.get("reopen_count") or 0)
        memory["schema_version"] = row.schema_version or CASE_MEMORY_SCHEMA
        return case, row, memory

    @staticmethod
    def _snapshot_document(
        row: CaseMemoryRecord | None, initial_memory: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Make an independent document without changing the ORM object."""
        if row is None:
            return deepcopy(initial_memory or {})
        return deepcopy(row.memory_json) if isinstance(row.memory_json, dict) else {}

    def read_snapshot(
        self, case_uuid: str
    ) -> tuple[CaseMemoryRecord | None, dict[str, Any]]:
        """Read Case Memory without inserting, flushing, or committing anything.

        A legacy case may lack a CaseMemoryRecord. Such a case gets a transient
        bootstrap projection for display only. Creating the durable row remains
        the responsibility of an explicit write/ensure operation. Preventing
        autoflush also protects unrelated pending writes in caller-owned sessions.
        """
        with self.db.no_autoflush:
            case = self._require_case(case_uuid)
            row = (
                self.db.query(CaseMemoryRecord)
                .filter(CaseMemoryRecord.case_uuid == case_uuid)
                .first()
            )
        if not isinstance(row, CaseMemoryRecord):
            row = None
        initial = self._initial_memory(case) if row is None else None
        memory = self._snapshot_document(row, initial)
        memory = self.normalize_memory(memory)
        memory["reopen_count"] = int(
            (row.reopen_count if row is not None else 0)
            or memory.get("reopen_count")
            or 0
        )
        memory["schema_version"] = (
            (row.schema_version if row is not None else None)
            or CASE_MEMORY_SCHEMA
        )
        return row, memory

    def read(self, case_uuid: str) -> dict[str, Any]:
        """Read-only memory for GET endpoints and AI context assembly."""
        return self.read_snapshot(case_uuid)[1]

    def load(self, case_uuid: str, *, commit: bool = True) -> dict[str, Any]:
        """Legacy ensure-and-load for mutation flows; may insert and commit.

        Use read() for projections and endpoints that must not mutate the DB.
        """
        row = self.ensure(case_uuid, commit=commit)
        memory = self._snapshot_document(row)
        memory = self.normalize_memory(memory)
        memory["reopen_count"] = int(row.reopen_count or memory.get("reopen_count") or 0)
        memory["schema_version"] = row.schema_version or CASE_MEMORY_SCHEMA
        return memory

    @staticmethod
    def _json_safe(value: Any) -> Any:
        try:
            return json.loads(json.dumps(value, default=str))
        except TypeError:
            return {}

    def store_current_analysis_preview(
        self,
        case_uuid: str,
        preview: dict[str, Any],
        *,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Replace the case's sole review copy and return exactly what was stored."""
        created = storage_now()
        compact = self._json_safe({
            **preview,
            "case_uuid": case_uuid,
            "preview_id": str(uuid4()),
            "created_at": created.isoformat(),
            "expires_at": (created + timedelta(minutes=30)).isoformat(),
        })
        from app.services.case_contracts import require_active_status

        case, row, memory = self.load_for_update(case_uuid)
        require_active_status(case.status)
        workspace = memory.get("workspace")
        if not isinstance(workspace, dict):
            workspace = {}
        workspace["current_analysis_preview"] = compact
        workspace["current_analysis_at"] = _iso(_now())
        memory["workspace"] = workspace
        self._persist_locked(row, memory, commit=commit)

        return compact

    def current_analysis_preview(self, case_uuid: str) -> dict[str, Any] | None:
        memory = self.read(case_uuid)
        workspace = memory.get("workspace")
        if not isinstance(workspace, dict):
            return None
        preview = workspace.get("current_analysis_preview")
        return preview if isinstance(preview, dict) else None

    def get_row(self, case_uuid: str) -> CaseMemoryRecord:
        return self.ensure(case_uuid, commit=True)

    def get_overview(self, case_uuid: str) -> CaseOverview:
        memory = self.read(case_uuid)
        return self._overview_from_memory(case_uuid, memory)

    def to_ai_foundation(self, case_uuid: str) -> dict[str, Any]:
        """Bounded Case Memory foundation for AI (not transcript replay)."""
        memory = self.read(case_uuid)
        recommendation = self._current_recommendation(memory)
        return {
            "schema_version": memory.get("schema_version") or CASE_MEMORY_SCHEMA,
            "case_is_system_of_record": True,
            "restored_from": "case_memory",
            "identity_and_facts": memory.get("identity_and_facts") or {},
            "facts": memory.get("facts") or {},
            "status": memory.get("status"),
            "status_and_lifecycle": memory.get("status_and_lifecycle") or {},
            "current_grievance_step": memory.get("current_grievance_step"),
            "workflow": memory.get("workflow") or {},
            "workflow_state": memory.get("workflow_state") or memory.get("workflow") or {},
            "important_decisions": (memory.get("decisions") or memory.get("important_decisions") or [])[-12:],
            "important_conclusions": (memory.get("conclusions") or memory.get("important_conclusions") or [])[-12:],
            "union_arguments": (memory.get("union_arguments") or [])[-10:],
            "management_arguments": (memory.get("management_arguments") or [])[-10:],
            "evidence_summaries": (
                (memory.get("evidence") or {}).get("summaries")
                or memory.get("evidence_summaries")
                or []
            )[-15:],
            "open_questions": (memory.get("open_questions") or [])[:20],
            "resolved_questions": (memory.get("resolved_questions") or [])[-15:],
            "outstanding_issues": (memory.get("outstanding_issues") or [])[:20],
            "conversation_meanings": (
                (memory.get("conversations") or {}).get("meanings")
                or memory.get("conversation_meanings")
                or []
            )[-12:],
            "conversation_summaries": (
                (memory.get("conversations") or {}).get("summaries")
                or memory.get("conversation_summaries")
                or []
            )[-8:],
            "grievance_history": (
                (memory.get("grievances") or {}).get("history")
                or memory.get("grievance_history")
                or []
            )[-12:],
            "analysis_reports": (
                (memory.get("reports") or {}).get("items")
                or memory.get("analysis_reports")
                or []
            )[-8:],
            "official_artifacts": memory.get("official_artifacts") or {
                "latest": {},
                "all": [],
            },
            "relationships": (memory.get("relationships") or [])[-20:],
            "settlement": memory.get("settlement") or {},
            "closure": memory.get("closure") or {},
            "reopen_history": (memory.get("reopen_history") or [])[-10:],
            "reopen_count": int(memory.get("reopen_count") or 0),
            "recommendations": memory.get("recommendations") or {},
            "current_recommendation": recommendation.get("recommendation")
            if recommendation
            else memory.get("current_recommendation"),
            "ai_recommendation": recommendation,
            "overview": memory.get("overview") or {},
            "full_transcript_embedded": False,
            "full_artifact_bodies_embedded": False,
            "sections": list(REQUIRED_SECTIONS),
        }

    # ------------------------------------------------------------------
    # Event-driven modular updates
    # ------------------------------------------------------------------

    def apply_event(
        self,
        event: CaseDomainEventRecord,
        *,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Route a domain event to section handlers; update only affected sections."""
        _case, _row, memory = self.load_for_update(event.case_uuid)
        memory = CaseMemoryDocument().apply_event(memory, event)
        return self._persist_locked(_row, memory, commit=commit)

    def normalize_memory(self, memory: dict[str, Any]) -> dict[str, Any]:
        return CaseMemoryDocument().normalize_memory(memory)

    # ------------------------------------------------------------------
    # Compatibility record_* APIs (delegate to section writers)
    # ------------------------------------------------------------------

    def publish_conversation_event(
        self,
        case_uuid: str,
        *,
        meaning: dict[str, Any],
        message_ids: list[int] | None = None,
        report_version_number: int | None = None,
        commit: bool = True,
    ) -> CaseDomainEventRecord:
        """Persist one conversation-meaning event and return projection status."""
        from app.services.case_domain_event_service import CaseDomainEventService

        return CaseDomainEventService(self.db).publish(
            case_uuid,
            event_type="conversation_meaning_recorded",
            source_type="conversation",
            metadata={
                "meaning": meaning,
                "message_ids": list(message_ids or []),
                "report_version_number": report_version_number,
                "recommendation": (
                    None
                    if meaning.get("rejected")
                    else meaning.get("conclusion_reached")
                ),
                "rationale": meaning.get("problem_discussed"),
                "unresolved_questions": meaning.get("unresolved_questions") or [],
            },
            idempotency_key=(
                f"conversation:{case_uuid}:{','.join(str(i) for i in (message_ids or []))}"
                if message_ids
                else None
            ),
            append_steward_timeline=False,
            commit=commit,
        )

    def record_conversation(
        self,
        case_uuid: str,
        *,
        meaning: dict[str, Any],
        message_ids: list[int] | None = None,
        report_version_number: int | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        self.publish_conversation_event(
            case_uuid,
            meaning=meaning,
            message_ids=message_ids,
            report_version_number=report_version_number,
            commit=commit,
        )
        return self.load(case_uuid, commit=commit)

    def record_report(
        self,
        case_uuid: str,
        *,
        report_version_number: int,
        report_summary: dict | None = None,
        primary_issue: str | None = None,
        recommendation: str | None = None,
        open_questions: list[str] | None = None,
        official: bool = False,
        artifact_uuid: str | None = None,
        commit: bool = True,
        via_event: bool = True,
    ) -> dict[str, Any]:
        if via_event:
            from app.services.case_domain_event_service import CaseDomainEventService

            event_type = (
                "analysis_saved_and_printed" if official else "analysis_generated"
            )
            CaseDomainEventService(self.db).publish(
                case_uuid,
                event_type=event_type,
                source_type="analysis_report",
                source_uuid=artifact_uuid,
                metadata={
                    "report_version_number": report_version_number,
                    "report_summary": report_summary or {},
                    "primary_issue": primary_issue,
                    "recommendation": recommendation,
                    "rationale": (report_summary or {}).get("rationale")
                    or recommendation,
                    "open_questions": open_questions or [],
                    "artifact_uuid": artifact_uuid,
                    "official": official,
                },
                idempotency_key=(
                    f"{event_type}:{case_uuid}:{artifact_uuid or report_version_number}"
                ),
                append_steward_timeline=False,
                commit=commit,
            )
            return self.load(case_uuid, commit=commit)

        _case, row, memory = self.load_for_update(case_uuid)
        self._section_report(
            memory,
            {
                "report_version_number": report_version_number,
                "report_summary": report_summary or {},
                "primary_issue": primary_issue,
                "recommendation": recommendation,
                "open_questions": open_questions or [],
                "artifact_uuid": artifact_uuid,
            },
            official=official,
        )
        self._sync_section_aliases(memory)
        return self._persist_locked(row, memory, commit=commit)

    def record_grievance(
        self,
        case_uuid: str,
        *,
        grievance_step: str | None,
        version_number: int,
        artifact_uuid: str,
        title: str,
        template_id: str | None = None,
        key_field_values: dict | None = None,
        generated: bool = False,
        saved_and_printed: bool = False,
        commit: bool = True,
        via_event: bool = True,
    ) -> dict[str, Any]:
        if via_event:
            from app.services.case_domain_event_service import CaseDomainEventService

            if saved_and_printed:
                event_type = "grievance_saved_and_printed"
            elif version_number > 1:
                event_type = "grievance_revised"
            else:
                event_type = "grievance_generated"
            CaseDomainEventService(self.db).publish(
                case_uuid,
                event_type=event_type,
                grievance_step=grievance_step,
                source_type="grievance_form",
                source_uuid=artifact_uuid,
                metadata={
                    "version_number": version_number,
                    "artifact_uuid": artifact_uuid,
                    "title": title,
                    "template_id": template_id,
                    "key_field_values": key_field_values or {},
                    "generated": generated,
                    "saved_and_printed": saved_and_printed,
                },
                idempotency_key=f"{event_type}:{case_uuid}:{artifact_uuid}",
                append_steward_timeline=False,
                commit=commit,
            )
            return self.load(case_uuid, commit=commit)

        _case, row, memory = self.load_for_update(case_uuid)
        fake = CaseDomainEventRecord(
            event_id="local",
            case_uuid=case_uuid,
            event_type="grievance_saved_and_printed",
            occurred_at=_now(),
            grievance_step=grievance_step,
            metadata={
                "version_number": version_number,
                "artifact_uuid": artifact_uuid,
                "title": title,
                "template_id": template_id,
                "key_field_values": key_field_values or {},
            },
        )
        self._section_grievance(
            memory,
            fake.metadata,
            fake,
            generated=generated,
            saved_and_printed=saved_and_printed,
        )
        self._sync_section_aliases(memory)
        return self._persist_locked(row, memory, commit=commit)

    def record_evidence(
        self,
        case_uuid: str,
        *,
        asset_uuid: str,
        filename: str | None,
        management_response: bool = False,
        summary: str | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Record uploaded evidence onto Case Memory through the domain event.

        Transaction ownership
        ---------------------
        ``commit=True``: this method owns event persistence + Case Memory
        projection as one unit. Projection failure rolls back before the
        error propagates. ``commit=False``: the caller owns the outer
        transaction. This unit runs in a SAVEPOINT so projection failure
        rolls back only the evidence event/projection, not unrelated
        caller-owned work.

        ``CaseDomainEventService.publish`` may mark ``memory_apply_failed``
        instead of raising. This evidence path treats that as failure so
        the caller cannot observe a successful asset operation with a stale
        Case Memory projection.
        """
        try:
            if not commit:
                self.db.flush()
                with self.db.begin_nested():
                    return self._record_evidence_unit(
                        case_uuid,
                        asset_uuid=asset_uuid,
                        filename=filename,
                        management_response=management_response,
                        summary=summary,
                    )
            result = self._record_evidence_unit(
                case_uuid,
                asset_uuid=asset_uuid,
                filename=filename,
                management_response=management_response,
                summary=summary,
            )
            self.db.commit()
            return result
        except Exception:
            if commit:
                self.db.rollback()
            raise

    def _record_evidence_unit(
        self,
        case_uuid: str,
        *,
        asset_uuid: str,
        filename: str | None,
        management_response: bool,
        summary: str | None,
    ) -> dict[str, Any]:
        from app.services.case_domain_event_service import CaseDomainEventService

        event = CaseDomainEventService(self.db).publish(
            case_uuid,
            event_type=(
                "management_response_uploaded"
                if management_response
                else "evidence_uploaded"
            ),
            source_type="case_asset",
            source_uuid=asset_uuid,
            metadata={
                "asset_uuid": asset_uuid,
                "filename": filename,
                "summary": summary or filename,
                "upload_refs": [asset_uuid],
            },
            idempotency_key=f"evidence:{case_uuid}:{asset_uuid}",
            append_steward_timeline=False,
            commit=False,
        )
        if event.processing_status != "processed":
            raise CaseMemoryProjectionError(
                "Case Memory evidence projection failed"
            )
        self.db.flush()
        return self.load(case_uuid, commit=False)

    def record_outcome(
        self,
        case_uuid: str,
        *,
        step_type: str | None,
        outcome_type: str,
        decision_summary: str | None,
        appeal_to_next_step: bool = False,
        close_case: bool = False,
        commit: bool = True,
    ) -> dict[str, Any]:
        from app.services.case_domain_event_service import CaseDomainEventService

        event = CaseDomainEventService(self.db).publish(
            case_uuid,
            event_type="outcome_recorded",
            grievance_step=step_type,
            source_type="step_outcome",
            metadata={
                "step_type": step_type,
                "outcome_type": outcome_type,
                "decision_summary": decision_summary,
                "appeal_to_next_step": appeal_to_next_step,
                "close_case": close_case,
                "recommendation": decision_summary,
                "rationale": f"Steward outcome: {outcome_type}",
            },
            idempotency_key=None,
            append_steward_timeline=False,
            commit=commit,
        )
        if event.processing_status != "processed":
            raise CaseMemoryProjectionError(
                "Case Memory record_outcome projection failed"
            )
        return self.load(case_uuid, commit=commit)

    def record_close(
        self,
        case_uuid: str,
        *,
        outcome: str,
        outcome_notes: str | None,
        resolution_type: str,
        close_date: datetime | None,
        closed_by: str | None,
        final_grievance_step: str | None,
        supporting_document_refs: list[str] | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        from app.services.case_domain_event_service import CaseDomainEventService

        event = CaseDomainEventService(self.db).publish(
            case_uuid,
            event_type="case_closed",
            actor_id=closed_by,
            grievance_step=final_grievance_step,
            metadata={
                "outcome": outcome,
                "outcome_notes": outcome_notes,
                "resolution_type": resolution_type,
                "close_date": _iso(close_date or _now()),
                "closed_by": closed_by,
                "final_grievance_step": final_grievance_step,
                "supporting_document_refs": list(supporting_document_refs or []),
            },
            idempotency_key=f"case_closed:{case_uuid}:{_iso(close_date or _now())}",
            append_steward_timeline=False,
            commit=commit,
        )
        if event.processing_status != "processed":
            raise CaseMemoryProjectionError(
                "Case Memory record_close projection failed"
            )
        return self.load(case_uuid, commit=commit)

    def record_settle(
        self,
        case_uuid: str,
        *,
        settlement_notes: str | None,
        settlement_date: datetime | None,
        settlement_document_refs: list[str] | None = None,
        settlement_amount: float | None = None,
        settled_by: str | None = None,
        grievance_step: str | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        from app.services.case_domain_event_service import CaseDomainEventService

        event = CaseDomainEventService(self.db).publish(
            case_uuid,
            event_type="case_settled",
            grievance_step=grievance_step,
            actor_id=settled_by,
            metadata={
                "settlement_notes": settlement_notes,
                "settlement_date": _iso(settlement_date or _now()),
                "settlement_document_refs": list(settlement_document_refs or []),
                "settlement_amount": settlement_amount,
                "settled_by": settled_by,
                "settlement_status": "settled",
            },
            idempotency_key=f"case_settled:{case_uuid}:{_iso(settlement_date or _now())}",
            append_steward_timeline=False,
            commit=commit,
        )
        if event.processing_status != "processed":
            raise CaseMemoryProjectionError(
                "Case Memory record_settle projection failed"
            )
        return self.load(case_uuid, commit=commit)

    def record_reopen(
        self,
        case_uuid: str,
        *,
        reason: str | None,
        reopened_by: str | None,
        source: str | None = None,
        grievance_step: str | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        from app.services.case_domain_event_service import CaseDomainEventService

        _case, row, _memory = self.load_for_update(case_uuid)
        next_count = int(row.reopen_count or 0) + 1
        event = CaseDomainEventService(self.db).publish(
            case_uuid,
            event_type="case_reopened",
            grievance_step=grievance_step,
            actor_id=reopened_by,
            source_type=source,
            metadata={
                "reason_reopened": reason,
                "reopened_by": reopened_by,
                "source": source,
                "reopen_number": next_count,
            },
            idempotency_key=f"case_reopened:{case_uuid}:{next_count}",
            append_steward_timeline=False,
            commit=False,
        )
        if event.processing_status != "processed":
            raise CaseMemoryProjectionError(
                "Case Memory record_reopen projection failed"
            )
        # apply_event increments via section; sync row counter
        memory = deepcopy(row.memory_json) if isinstance(row.memory_json, dict) else {}
        memory = self.normalize_memory(memory)
        row.reopen_count = int(memory.get("reopen_count") or next_count)
        if commit:
            self.db.commit()
            self.db.refresh(row)
        else:
            self.db.flush()
        return deepcopy(memory)

    def promote_confirmed_facts(
        self,
        case_uuid: str,
        facts: dict[str, Any] | None,
        *,
        provenance: str = "accepted_conversation",
        commit: bool = True,
    ) -> dict[str, Any]:
        """Facade: confirmed facts mutate only through CanonicalFactService."""
        from app.services.canonical_fact_service import CanonicalFactService

        result = CanonicalFactService(self.db).apply_confirmed_facts(
            case_uuid,
            facts,
            provenance=provenance,
            confirmation_status="accepted",
            mode="merge",
            commit=commit,
        )
        return result.memory

    def sync_facts_and_status(
        self,
        case_uuid: str,
        *,
        facts: dict | None = None,
        status: str | None = None,
        current_step: str | None = None,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Compose steward fact mutation with status projection in one transaction.

        Fact mutation uses ``commit=False`` so this method remains the
        transaction owner. Remaining work is database-only. Row locks from
        the canonical mutation stay held until this method commits or the
        caller rolls back. No filesystem/network/AI work is performed here.
        """
        from app.services.case_lifecycle_service import CaseLifecycleTransitionError
        from app.services.case_step_progression_persistence_service import (
            CaseStepProgressionPersistenceService,
        )

        with self.db.begin_nested():
            case, row, memory = self.load_for_update(case_uuid)
            if status is not None and status != case.status:
                raise CaseLifecycleTransitionError("Use the lifecycle transition to change the case status.")
            if current_step is not None:
                progression = CaseStepProgressionPersistenceService(self.db).get_progression(case_uuid)
                if current_step != progression.current_step_type:
                    raise CaseLifecycleTransitionError("Step must match current case progression.")
                memory["current_grievance_step"] = current_step
            self._section_status(memory, status=case.status)
            memory["last_activity_at"] = _iso(_now())
            result = self._persist_locked(row, memory, commit=False)
            if facts is not None:
                from app.services.canonical_fact_service import CanonicalFactService

                result = CanonicalFactService(self.db).apply_steward_updates(
                    case_uuid, facts, commit=False,
                ).memory
        if commit:
            self.db.commit()
        return result

    # ------------------------------------------------------------------
    # Section handlers
    # ------------------------------------------------------------------

    def _section_identity(self, memory: dict[str, Any], meta: dict[str, Any]) -> None:
        return CaseMemoryDocument()._section_identity(memory, meta)

    def _section_status(self, memory: dict[str, Any], *, status: str) -> None:
        return CaseMemoryDocument()._section_status(memory, status=status)

    def _section_workflow_set(
        self,
        memory: dict[str, Any],
        explicit_state: str,
        grievance_step: str | None,
    ) -> None:
        return CaseMemoryDocument()._section_workflow_set(memory, explicit_state, grievance_step)

    def _section_conversation(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        event: CaseDomainEventRecord,
    ) -> None:
        return CaseMemoryDocument()._section_conversation(memory, meta, event)

    def _section_evidence(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        *,
        management: bool,
    ) -> None:
        return CaseMemoryDocument()._section_evidence(memory, meta, management=management)

    def _section_report(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        *,
        official: bool,
    ) -> None:
        return CaseMemoryDocument()._section_report(memory, meta, official=official)

    def _section_grievance(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        event: CaseDomainEventRecord,
        *,
        generated: bool,
        saved_and_printed: bool,
    ) -> None:
        return CaseMemoryDocument()._section_grievance(memory, meta, event, generated=generated, saved_and_printed=saved_and_printed)

    def _section_decision(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        event: CaseDomainEventRecord,
    ) -> None:
        return CaseMemoryDocument()._section_decision(memory, meta, event)

    def _section_closure(self, memory: dict[str, Any], meta: dict[str, Any]) -> None:
        return CaseMemoryDocument()._section_closure(memory, meta)

    def _section_settlement(self, memory: dict[str, Any], meta: dict[str, Any]) -> None:
        return CaseMemoryDocument()._section_settlement(memory, meta)

    def _section_reopen(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        event: CaseDomainEventRecord,
    ) -> None:
        return CaseMemoryDocument()._section_reopen(memory, meta, event)

    def _section_recommendation(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        event: CaseDomainEventRecord,
        *,
        force: bool = False,
    ) -> None:
        return CaseMemoryDocument()._section_recommendation(memory, meta, event, force=force)

    def _maybe_update_recommendation(
        self,
        memory: dict[str, Any],
        meta: dict[str, Any],
        event: CaseDomainEventRecord,
        *,
        trigger: str,
    ) -> None:
        return CaseMemoryDocument()._maybe_update_recommendation(memory, meta, event, trigger=trigger)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _require_case(self, case_uuid: str) -> GrievanceCase:
        case = case_repository._get_case_row(self.db, case_uuid)
        if case is None:
            raise CaseNotFoundError(case_uuid)
        return case

    @staticmethod
    def _safe_str(value: Any) -> str | None:
        return value if isinstance(value, str) else None

    def _initial_memory(self, case: GrievanceCase) -> dict[str, Any]:
        """Build a new Case Memory document.

        LEGACY BOOTSTRAP: if this case already has ``known_facts`` (an older
        case whose Case Memory row is missing), copy them into
        ``identity_and_facts`` so the reconstructed document is not empty.
        This is not the normal new-case write path. ``CaseService.create_case``
        inserts ``known_facts=None`` and applies initial facts through
        CanonicalFactService after the case and memory rows exist.
        """
        now = _iso(_now())
        facts = case.known_facts if isinstance(case.known_facts, dict) else {}
        status = self._safe_str(case.status) or "open"
        case_uuid = self._safe_str(case.case_uuid) or ""
        memory: dict[str, Any] = {
            "schema_version": CASE_MEMORY_SCHEMA,
            "case_uuid": case_uuid,
            "identity_and_facts": {
                "facts": dict(facts),
                "issue": self._safe_str(case.initial_question),
                "employee": None,
                "case_number": self._safe_str(case.local_number),
                "assigned_steward": self._safe_str(case.user_name),
            },
            "status_and_lifecycle": {"status": status, "last_activity_at": now},
            "workflow": {
                "explicit_state": "case_open",
                "phase": "case_open",
                "inference_confidence": "confirmed",
                "transition_history": [],
            },
            "decisions": [],
            "conclusions": [],
            "union_arguments": [],
            "management_arguments": [],
            "evidence": {
                "references": [],
                "summaries": [],
                "uploaded_documents": [],
            },
            "reports": {"items": []},
            "grievances": {"history": []},
            "conversations": {"summaries": [], "meanings": []},
            "open_questions": [],
            "resolved_questions": [],
            "outstanding_issues": [],
            "recommendations": {
                "current": {
                    "status": "no_recommendation",
                    "kind": "ai_recommendation",
                },
                "history": [],
            },
            "relationships": [],
            "official_artifacts": {"latest": {}, "all": []},
            "settlement": {},
            "closure": {},
            "reopen_history": [],
            "reopen_count": 0,
            "current_grievance_step": "step_1_initial",
            "status": status,
            "last_activity_at": now,
        }
        memory = self.normalize_memory(memory)
        return self._refresh_overview(case_uuid or "unknown", memory)

    def _persist_locked(
        self,
        row: CaseMemoryRecord,
        memory: dict[str, Any],
        *,
        commit: bool,
    ) -> dict[str, Any]:
        """Persist a document already read under ``load_for_update``."""
        memory = self.normalize_memory(memory)
        # A new reopen event increments the document while the locked row still
        # holds the previous count. Do not overwrite that increment on the
        # second and subsequent reopens: it would reuse an earlier event key.
        memory["reopen_count"] = max(int(row.reopen_count or 0), int(memory.get("reopen_count") or 0))
        row.reopen_count = memory["reopen_count"]
        memory = self._refresh_overview(row.case_uuid, memory)
        row.memory_json = memory
        row.schema_version = CASE_MEMORY_SCHEMA
        wf = memory.get("workflow") or {}
        if isinstance(wf, dict) and wf.get("explicit_state"):
            row.workflow_state = str(wf["explicit_state"])
        row.updated_at = _now()
        if commit:
            self.db.commit()
            self.db.refresh(row)
        else:
            self.db.flush()
        return deepcopy(memory)

    def _refresh_overview(self, case_uuid: str, memory: dict[str, Any]) -> dict[str, Any]:
        return CaseMemoryDocument()._refresh_overview(case_uuid, memory)

    def _overview_from_memory(self, case_uuid: str, memory: dict[str, Any]) -> CaseOverview:
        return CaseMemoryDocument()._overview_from_memory(case_uuid, memory)

    @staticmethod
    def _current_recommendation(memory: dict[str, Any]) -> dict[str, Any] | None:
        return CaseMemoryDocument._current_recommendation(memory)

    def _sync_section_aliases(self, memory: dict[str, Any]) -> None:
        return CaseMemoryDocument()._sync_section_aliases(memory)

    def _bound_lists(self, memory: dict[str, Any]) -> None:
        return CaseMemoryDocument()._bound_lists(memory)

    @staticmethod
    def _strip_bodies_from_memory(memory: dict[str, Any]) -> None:
        return CaseMemoryDocument._strip_bodies_from_memory(memory)

    @staticmethod
    def _add_unique(memory: dict[str, Any], key: str, value: str) -> None:
        return CaseMemoryDocument._add_unique(memory, key, value)

    @staticmethod
    def _add_relationship(memory: dict[str, Any], *, kind: str, **payload: Any) -> None:
        return CaseMemoryDocument._add_relationship(memory, kind=kind, **payload)

    @staticmethod
    def _upsert_official_artifact(
        memory: dict[str, Any],
        *,
        artifact_type: str,
        artifact_uuid: str,
        version: int,
        title: str,
        grievance_step: str | None = None,
    ) -> None:
        return CaseMemoryDocument._upsert_official_artifact(memory, artifact_type=artifact_type, artifact_uuid=artifact_uuid, version=version, title=title, grievance_step=grievance_step)

    @staticmethod
    def _parse_dt(value: Any) -> datetime | None:
        return CaseMemoryDocument._parse_dt(value)
