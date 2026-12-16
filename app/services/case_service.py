"""Case creation/deletion commands and the established public Python facade.

Read, preview, message and official-report implementations have independent owners.
Public aliases preserve callable contracts; internal helpers are not re-exported.
"""

from __future__ import annotations

from app.services.utc_time import storage_now
import shutil
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from sqlalchemy.orm import Session

from app.database.models import CaseMessage, CaseReportVersion, GrievanceCase
from app.services.ai_observability import ai_trace_span

from app.services.case_contracts import (
    AI_CONTEXT_RECENT_MESSAGE_LIMIT,
    AI_CONTEXT_SOURCE_GROUNDING_LIMIT,
    CaseNotFoundError,
    ReportVersionNotFoundError,
    CaseReportRequiredError,
    CaseDeletionError,
)
from app.services import case_context_values, case_report_metadata, case_repository, official_report_store


from app.services import case_workspace_reader, case_analysis_preview, case_message_commands


class CaseService:


    require_active_case = staticmethod(case_repository.require_active_case)

    @staticmethod
    def create_case(
        db: Session,
        question: str,
        user_name: str | None = None,
        local_number: str | None = None,
        known_facts: dict | None = None,
        *,
        title: str | None = None,
        case_uuid: str | None = None,
        commit: bool = True,
    ) -> GrievanceCase:
        """Create a case and initialize step progression in one transaction."""
        from app.services.case_step_progression_persistence_service import (
            CaseStepProgressionPersistenceService,
        )

        try:
            with db.begin_nested():
                case = GrievanceCase(
                    case_uuid=case_uuid or str(uuid4()),
                    title=(" ".join(title.split())[:255] if title else case_context_values._title_from_question(question)),
                    user_name=user_name,
                    local_number=local_number,
                    initial_question=question,
                    status="open",
                )
                db.add(case)
                db.flush()
                CaseStepProgressionPersistenceService(db).ensure_case_progression(
                    case.case_uuid,
                    commit=False,
                )
                from app.services.case_memory_service import CaseMemoryService

                CaseMemoryService(db).ensure_for_case(case, commit=False)
                from app.services.case_domain_event_service import CaseDomainEventService

                CaseDomainEventService(db).publish_required(
                    case.case_uuid,
                    event_type="case_created",
                    actor_id=user_name,
                    grievance_step="step_1_initial",
                    source_type="case",
                    source_uuid=case.case_uuid,
                    metadata={
                        "issue": question,
                        "facts": known_facts or {},
                        "assigned_steward": user_name,
                        "case_number": local_number,
                    },
                    idempotency_key=f"case_created:{case.case_uuid}",
                    append_steward_timeline=True,
                    steward_timeline_title="Case created",
                )
                if known_facts:
                    from app.services.canonical_fact_service import CanonicalFactService

                    # Caller owns this transaction when commit=False. Remaining work
                    # in create_case is database-only (commit/refresh). Locks release
                    # when this method or its caller commits.
                    CanonicalFactService(db).apply_confirmed_facts(
                        case.case_uuid,
                        known_facts,
                        provenance="case_created",
                        confirmation_status="confirmed",
                        mode="merge",
                        commit=False,
                    )
            if commit:
                db.commit()
                db.refresh(case)
            else:
                db.flush()
            return case
        except Exception:
            # The transaction owner discards a half-created case; a caller
            # using commit=False owns rollback of its larger unit of work.
            if commit:
                db.rollback()
            raise

    get_case = staticmethod(case_repository.get_case)

    get_case_for_workspace = staticmethod(case_repository.get_case_for_workspace)

    get_case_for_chat = staticmethod(case_repository.get_case_for_chat)

    count_case_messages = staticmethod(case_repository.count_case_messages)

    fetch_recent_case_messages = staticmethod(case_repository.fetch_recent_case_messages)

    fetch_recent_follow_up_messages = staticmethod(case_repository.fetch_recent_follow_up_messages)

    list_case_messages = staticmethod(case_repository.list_case_messages)

    list_cases = staticmethod(case_repository.list_cases)


    build_retrieval_gaps_summary = staticmethod(case_report_metadata.build_retrieval_gaps_summary)

    build_report_summary = staticmethod(case_report_metadata.build_report_summary)

    build_export_metadata = staticmethod(case_report_metadata.build_export_metadata)

    get_case_workspace = staticmethod(case_workspace_reader.get_case_workspace)


    fetch_durable_conversation_signals = staticmethod(case_repository.fetch_durable_conversation_signals)

    build_bounded_ai_context = staticmethod(case_context_values.build_bounded_ai_context)


    serialize_report_version_summary = staticmethod(case_report_metadata.serialize_report_version_summary)

    serialize_case_list_summary = staticmethod(case_context_values.serialize_case_list_summary)

    add_message = staticmethod(case_message_commands.add_message)

    @staticmethod
    def update_known_facts(
        db: Session,
        case_uuid: str,
        facts: dict,
        *,
        commit: bool = True,
    ) -> GrievanceCase:
        """Steward-facing fact replacement via the canonical mutation boundary.

        When ``commit=False``, the caller owns the outer transaction and the
        canonical row locks remain held until that caller commits. The
        follow-on ``_get_case_row`` is a database read only.

        When ``commit=True``, ``replace_facts`` already committed. The
        follow-on case SELECT would otherwise autobegin a leftover
        transaction; this façade commits that read snapshot before return
        so it does not leak a service-owned transaction. API semantics
        (return the replaced ``GrievanceCase``) are unchanged.
        """
        from app.services.canonical_fact_service import CanonicalFactService

        CanonicalFactService(db).replace_facts(
            case_uuid,
            facts,
            provenance="steward_overwrite",
            commit=commit,
        )
        case = case_repository._get_case_row(db, case_uuid)
        if case is None:
            if commit:
                db.rollback()
            raise CaseNotFoundError(case_uuid)
        if commit:
            db.commit()
        return case

    @staticmethod
    def update_case_number(
        db: Session,
        case_uuid: str,
        case_number: str | None,
    ) -> GrievanceCase:
        case = case_repository.require_active_case(db, case_uuid)
        normalized = case_number.strip() if isinstance(case_number, str) else None
        case.case_number = normalized or None
        case.updated_at = storage_now()
        db.commit()
        db.refresh(case)
        return case

    @staticmethod
    def close_case(db: Session, case_uuid: str) -> GrievanceCase:
        """Compatibility entry point; the lifecycle owner updates every projection."""
        from app.services.case_lifecycle_service import CaseLifecycleService

        return CaseLifecycleService(db).transition(
            case_uuid, "closed", source="legacy_case_service"
        )

    @staticmethod
    def settle_case(db: Session, case_uuid: str) -> GrievanceCase:
        """Compatibility entry point; the lifecycle owner updates every projection."""
        from app.services.case_lifecycle_service import CaseLifecycleService

        return CaseLifecycleService(db).transition(
            case_uuid, "settled", source="legacy_case_service"
        )

    @staticmethod
    def archive_case(db: Session, case_uuid: str) -> GrievanceCase:
        """Compatibility entry point; the lifecycle owner updates every projection."""
        from app.services.case_lifecycle_service import CaseLifecycleService

        return CaseLifecycleService(db).transition(
            case_uuid, "archived", source="legacy_case_service"
        )

    @staticmethod
    def reopen_case(db: Session, case_uuid: str) -> GrievanceCase:
        """Compatibility entry point; the lifecycle owner updates every projection."""
        from app.services.case_lifecycle_service import CaseLifecycleService

        return CaseLifecycleService(db).transition(
            case_uuid, "open", source="legacy_case_service"
        )

    @staticmethod
    def delete_case(db: Session, case_uuid: str) -> dict:
        """Delete one case and its owned rows/files through one canonical boundary."""

        from app.config import CASE_ASSET_DIR
        from app.database.models import (
            CaseAsset,
            CaseDomainEvent,
            CaseFormDraftRecord,
            CaseMemoryRecord,
            CaseSavedArtifact,
            CaseStep,
            CaseStepOutcome,
            CaseTimelineEventRecord,
        )

        started = perf_counter()
        with ai_trace_span("case_deletion", case_uuid=case_uuid) as span:
            case = (
                db.query(GrievanceCase)
                .filter(GrievanceCase.case_uuid == case_uuid)
                .with_for_update()
                .first()
            )
            if case is None:
                raise CaseNotFoundError(case_uuid)

            asset_root = CASE_ASSET_DIR.resolve()
            case_dir = (asset_root / case_uuid).resolve()
            try:
                case_dir.relative_to(asset_root)
            except ValueError as exc:
                raise CaseDeletionError("Invalid case asset path.") from exc

            quarantine: Path | None = None
            if case_dir.exists():
                quarantine = asset_root / f".deleting-{case_uuid}-{uuid4()}"
                case_dir.rename(quarantine)

            deleted_rows = 0
            try:
                filters = {"synchronize_session": False}
                deleted_rows += (
                    db.query(CaseTimelineEventRecord)
                    .filter(CaseTimelineEventRecord.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseDomainEvent)
                    .filter(CaseDomainEvent.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseMemoryRecord)
                    .filter(CaseMemoryRecord.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseSavedArtifact)
                    .filter(CaseSavedArtifact.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseAsset)
                    .filter(CaseAsset.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseFormDraftRecord)
                    .filter(CaseFormDraftRecord.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseStepOutcome)
                    .filter(CaseStepOutcome.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseStep)
                    .filter(CaseStep.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseReportVersion)
                    .filter(CaseReportVersion.case_id == case.id)
                    .delete(**filters)
                )
                deleted_rows += (
                    db.query(CaseMessage)
                    .filter(CaseMessage.case_id == case.id)
                    .delete(**filters)
                )
                db.delete(case)
                db.commit()
                deleted_rows += 1
            except Exception:
                db.rollback()
                if quarantine is not None and quarantine.exists() and not case_dir.exists():
                    quarantine.rename(case_dir)
                raise

            try:
                if quarantine is not None:
                    shutil.rmtree(quarantine)
            except OSError as exc:
                raise CaseDeletionError(
                    "The case was deleted, but case-owned file cleanup failed."
                ) from exc

            span.update(
                persistence_latency_ms=round((perf_counter() - started) * 1_000, 3)
            )
            return {
                "case_uuid": case_uuid,
                "deleted": True,
                "deleted_row_count": deleted_rows,
            }

    build_conversational_meaning = staticmethod(case_context_values.build_conversational_meaning)


    retrieve_relevant_case_memory = staticmethod(case_workspace_reader.retrieve_relevant_case_memory)

    build_restored_interaction_context = staticmethod(case_workspace_reader.build_restored_interaction_context)

    serialize_case_assets = staticmethod(case_context_values.serialize_case_assets)


    build_case_context = staticmethod(case_context_values.build_case_context)

    build_analysis_input = staticmethod(case_context_values.build_analysis_input)

    build_analysis_question = staticmethod(case_context_values.build_analysis_question)

    review_existing_report = staticmethod(case_analysis_preview.review_existing_report)

    preview_source_snapshot = staticmethod(case_context_values.preview_source_snapshot)

    build_analysis_report_preview = staticmethod(case_analysis_preview.build_analysis_report_preview)

    persist_report_version_from_preview = staticmethod(official_report_store.persist_report_version_from_preview)

    generate_report_version = staticmethod(case_analysis_preview.generate_report_version)

    list_report_versions = staticmethod(case_repository.list_report_versions)

    get_report_version = staticmethod(case_repository.get_report_version)

    get_grounding_report_version = staticmethod(case_context_values.get_grounding_report_version)

    is_follow_up_message = staticmethod(case_context_values.is_follow_up_message)

    serialize_message = staticmethod(case_context_values.serialize_message)

    list_follow_up_messages = staticmethod(case_context_values.list_follow_up_messages)

    add_follow_up_exchange = staticmethod(case_message_commands.add_follow_up_exchange)
