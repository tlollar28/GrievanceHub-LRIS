"""Official artifact save commands, with established public read compatibility."""

from __future__ import annotations

from app.services.case_contracts import TERMINAL_CASE_STATUSES

from app.services import case_context_values, case_repository, official_report_store
from app.services.utc_time import storage_now
import hashlib
import json
import logging
from datetime import datetime
from uuid import uuid4

from pypdf.errors import PdfReadError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models import CaseFormDraftRecord, CaseReportVersion, CaseSavedArtifact, CaseStep, CaseTimelineEventRecord, GrievanceCase
from app.schemas.case_saved_artifact_schema import ArtifactCompareResponse, CaseHistoryResponse, CaseSavedArtifactDetail, CaseSavedArtifactListResponse, SaveAndPrintGrievanceRequest, SaveAndPrintReportRequest, SaveAndPrintResponse
from app.services.case_asset_service import CaseAssetNotFoundError, CaseAssetService
from app.services.case_contracts import ReportVersionNotFoundError
from app.services.case_step_progression_persistence_service import (
    CaseStepProgressionPersistenceService,
)
from app.services.grievance_template_registry import get_grievance_template_by_id
from app.services.grievance_form_draft_builder import get_exact_template_field_mappings
from app.services.grievance_pdf_export_service import GrievancePdfExportService
from app.services.idempotency_conflict_utils import (
    CASE_FORM_DRAFT_RECORDS_IDEMPOTENCY_INDEX,
    CASE_SAVED_ARTIFACTS_IDEMPOTENCY_INDEX,
    is_idempotency_conflict,
)
from app.services.report_export_service import NoReportVersionError

logger = logging.getLogger(__name__)


from app.services.case_artifact_errors import (
    CaseSavedArtifactNotFoundError, CaseSavedArtifactValidationError,
    CaseSavedArtifactClosedError, ArtifactOperationConflict,
)
from app.services.case_artifact_reader import CaseArtifactReader, artifact_summary
from app.services.official_print_service import OfficialPrintService, _printable_pdf


def _payload_digest(request):
    payload = request.model_dump(mode="json", exclude={"prepare_pdf", "idempotency_key"})
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class CaseSavedArtifactService:
    """Own official Save transactions; reads and PDF preparation have separate owners."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self._assets = CaseAssetService(db)
        self._progression = CaseStepProgressionPersistenceService(db)

    # ------------------------------------------------------------------
    # Save and Print — analysis report
    # ------------------------------------------------------------------

    def save_and_print_report(
        self,
        case_uuid: str,
        request: SaveAndPrintReportRequest,
        *,
        commit: bool = True,
    ) -> SaveAndPrintResponse:
        with self.db.begin_nested():
            result = self._save_report(case_uuid, request)
        return self._finish_save(result, commit=commit)

    def _save_report(
        self,
        case_uuid: str,
        request: SaveAndPrintReportRequest,
    ) -> SaveAndPrintResponse:
        case = self._require_saveable_case(case_uuid)
        if not request.idempotency_key or not request.idempotency_key.strip():
            raise CaseSavedArtifactValidationError("A stable idempotency_key is required for each confirmed Save.")
        if request.idempotency_key:
            existing = self._find_by_idempotency(case_uuid, request.idempotency_key)
            if existing is not None:
                return self._replay_report(case, existing, request)

        # The version-resolution/creation and artifact insert below are one
        # contested unit of work: a concurrent request with the same
        # idempotency_key may race us to the unique index on
        # (case_uuid, idempotency_key). A savepoint lets us cleanly discard
        # only this block (including an orphaned preview-persisted version)
        # and fall back to the winner's row, without disturbing anything
        # already committed on the outer transaction.
        try:
            with self.db.begin_nested():
                self._lock_case_for_artifact_save(case.id)
                # Steward Save from a temporary Generate preview creates the version now.
                if request.idempotency_key and request.report_version_number is None:
                    winner = self._find_by_idempotency(case_uuid, request.idempotency_key)
                    if winner is not None:
                        return self._replay_report(case, winner, request)
                current = self._reviewed_analysis(case, request)
                if current.get("source_version_number") is None:
                    version = official_report_store.persist_report_version_from_preview(
                        self.db, case_uuid, current, commit=False,
                    )
                else:
                    version = self._resolve_report_version(case, current["source_version_number"])
                    if version.report_data != current["report_data"]:
                        raise CaseSavedArtifactValidationError("Stored report has changed. Review it again.")
                if not isinstance(version.report_data, dict):
                    raise CaseSavedArtifactValidationError("Report content is invalid.")

                step = self._require_or_ensure_step(case_uuid, request.grievance_step)
                grievance_step = step.step_type
                next_version = self._next_artifact_version(case.id, "analysis_report")
                title = request.title or f"Analysis Report v{next_version}"
                version_label = title
                now = storage_now()
                content = {
                    "report_data": version.report_data,
                    "report_summary": version.report_summary,
                    "issue_analysis": version.issue_analysis,
                    "ranked_authorities": version.ranked_authorities,
                    "evidence_items": version.evidence_items,
                    "retrieval_gaps": version.retrieval_gaps,
                    "source_coverage_audit": version.source_coverage_audit,
                }
                key_summary = self._report_key_summary(version, grievance_step)

                self._clear_latest_flag(case.id, "analysis_report")
                artifact = CaseSavedArtifact(
                    artifact_uuid=str(uuid4()),
                    case_id=case.id,
                    case_uuid=case_uuid,
                    artifact_type="analysis_report",
                    title=title,
                    version_number=next_version,
                    version_label=version_label,
                    grievance_step=grievance_step,
                    content_json=content,
                    key_summary_json={**key_summary, "operation_digest": _payload_digest(request)},
                    source_report_version_id=version.id,
                    source_report_version_number=version.version_number,
                    pdf_status="pending",
                    printed=False,
                    is_latest_official=True,
                    saved_by=request.saved_by or case.user_name,
                    saved_at=now,
                    idempotency_key=request.idempotency_key,
                    status="official",
                    created_at=now,
                )
                self.db.add(artifact)
                self.db.flush()
        except IntegrityError as exc:
            if not is_idempotency_conflict(exc, CASE_SAVED_ARTIFACTS_IDEMPOTENCY_INDEX):
                raise
            winner = self._find_by_idempotency(case_uuid, request.idempotency_key)
            if winner is None:
                raise
            logger.info(
                "save_and_print_report idempotent_conflict case_uuid=%s",
                case_uuid,
            )
            return self._replay_report(case, winner, request)

        pdf_error = None
        print_ready = False
        export_path = None
        if request.prepare_pdf:
            self.db.flush()
            pdf_error = OfficialPrintService(self.db).prepare_report(
                artifact, uploaded_by=request.saved_by or case.user_name,
            )
            print_ready = pdf_error is None
            if print_ready:
                export_path = f"/cases/{case_uuid}/artifacts/{artifact.artifact_uuid}/pdf"

        # Publish the saved artifact and PDF preparation outcome to memory and timeline.
        summary = version.report_summary if isinstance(version.report_summary, dict) else {}
        from app.services.case_domain_event_service import CaseDomainEventService
        from app.services.case_workflow_service import CaseWorkflowService

        analysis_event_type = (
            "analysis_saved_and_printed" if print_ready else "analysis_saved"
        )
        CaseDomainEventService(self.db).publish_required(
            case_uuid,
            event_type=analysis_event_type,
            actor_id=request.saved_by or case.user_name,
            grievance_step=grievance_step,
            source_type="analysis_report",
            source_uuid=artifact.artifact_uuid,
            metadata={
                "report_version_number": version.version_number,
                "report_summary": {
                    k: v
                    for k, v in (summary or {}).items()
                    if k
                    not in {
                        "report_data",
                        "full_text",
                        "ranked_authorities",
                        "evidence_items",
                    }
                },
                "primary_issue": summary.get("primary_issue")
                or key_summary.get("primary_issue"),
                "recommendation": key_summary.get("key_conclusions"),
                "rationale": key_summary.get("key_conclusions"),
                "artifact_uuid": artifact.artifact_uuid,
                "official": True,
                "printed": bool(print_ready),
                "saved_and_printed": bool(print_ready),
                "version_label": version_label,
            },
            idempotency_key=request.idempotency_key
            or f"{analysis_event_type}:{artifact.artifact_uuid}",
            append_steward_timeline=False,
        )
        analysis_target_state = (
            "step_1_official"
            if grievance_step and "step_1" in grievance_step
            else "step_2_official"
            if grievance_step and "step_2" in grievance_step
            else "step_1_official"
        )
        CaseWorkflowService(self.db).transition(
            case_uuid,
            analysis_target_state,
            reason=analysis_event_type,
            actor_id=request.saved_by or case.user_name,
            grievance_step=grievance_step,
            source_type="analysis_report",
            source_uuid=artifact.artifact_uuid,
            allow_authorized_override=True,
            commit=False,
            publish_event=False,
        )

        self._append_timeline(
            case,
            event_type="analysis_report_saved_and_printed"
            if print_ready
            else "analysis_report_saved",
            title=f"Analysis Report v{next_version} saved"
            + (" and printed" if print_ready else ""),
            details=(
                "Official analysis saved and printable PDF prepared."
                if print_ready
                else "Official analysis saved (not printed)."
            ),
            report_version_id=version.id,
            report_version_number=version.version_number,
            step_type=grievance_step,
            export_ref=artifact.artifact_uuid,
        )

        case.updated_at = now
        self.db.flush()

        status = "saved_pdf_failed" if pdf_error else "saved"
        if pdf_error:
            message = "Official analysis report saved; PDF generation failed."
        elif request.prepare_pdf:
            message = "Official analysis report saved and print package prepared."
        else:
            message = "Official analysis report saved."
        return SaveAndPrintResponse(
            case_uuid=case_uuid,
            status=status,
            message=message,
            artifact=self._to_summary(artifact),
            print_ready=print_ready,
            pdf_error=pdf_error,
            export_path=export_path,
        )

    # ------------------------------------------------------------------
    # Save and Print — grievance form
    # ------------------------------------------------------------------

    def save_and_print_grievance(
        self,
        case_uuid: str,
        request: SaveAndPrintGrievanceRequest,
        *,
        commit: bool = True,
    ) -> SaveAndPrintResponse:
        with self.db.begin_nested():
            result = self._save_grievance(case_uuid, request)
        return self._finish_save(result, commit=commit)

    def _save_grievance(
        self,
        case_uuid: str,
        request: SaveAndPrintGrievanceRequest,
    ) -> SaveAndPrintResponse:
        case = self._require_saveable_case(case_uuid)
        if not request.idempotency_key or not request.idempotency_key.strip():
            raise CaseSavedArtifactValidationError("A stable idempotency_key is required for each confirmed Save.")
        if request.idempotency_key:
            existing = self._find_by_idempotency(case_uuid, request.idempotency_key)
            if existing is not None:
                return self._replay_grievance(case, existing, request)

        if not isinstance(request.field_values, dict):
            raise CaseSavedArtifactValidationError("field_values must be an object.")

        now = storage_now()
        field_values = dict(request.field_values)
        # The draft + artifact inserts below are one contested unit of work:
        # a concurrent request with the same idempotency_key may race us to
        # either table's unique index on (case_uuid, idempotency_key). A
        # savepoint lets us cleanly discard both attempted rows and fall back
        # to the winner's artifact, without disturbing the outer transaction.
        try:
            with self.db.begin_nested():
                self._lock_case_for_artifact_save(case.id)
                template_step = GrievancePdfExportService.step_for_template(request.template_id)
                grievance_step = request.grievance_step or template_step
                if template_step is None or grievance_step not in {"step_1_initial", "step_2_appeal"}:
                    raise CaseSavedArtifactValidationError(
                        "Only Step 1 and Step 2 official grievance templates are supported."
                    )
                if template_step != grievance_step:
                    raise CaseSavedArtifactValidationError("Template does not match the requested grievance step.")
                step = self._require_or_ensure_step(case_uuid, grievance_step)
                template_id = GrievancePdfExportService.resolve_template_id(request.template_id)
                mappings = {m.field_id: m for m in get_exact_template_field_mappings(template_id)}
                template = get_grievance_template_by_id(template_id)
                if request.template_version not in (None, template.template_version):
                    raise CaseSavedArtifactValidationError("Unknown official template revision.")
                if request.working_draft_uuid:
                    working = self.db.query(CaseFormDraftRecord).filter_by(
                        case_id=case.id, draft_uuid=request.working_draft_uuid,
                    ).one_or_none()
                    if (working is None or working.case_step_id != step.id
                            or GrievancePdfExportService.resolve_template_id(working.template_id) != template_id
                            or working.template_version not in (None, template.template_version)):
                        raise CaseSavedArtifactValidationError("Working draft does not match this case, step, or template.")
                for name, value in field_values.items():
                    if name not in mappings or not mappings[name].steward_editable or not isinstance(value, str):
                        raise CaseSavedArtifactValidationError(f"Invalid editable form field: {name}.")
                if set(request.steward_override_field_ids) - field_values.keys():
                    raise CaseSavedArtifactValidationError("Field overrides must identify submitted fields.")
                missing = sorted(name for name, mapping in mappings.items()
                                 if mapping.required_before_approval and not field_values.get(name, "").strip())
                validation = "pending_required_fields" if missing else "ready_for_steward_review"
                content_snapshot = {
                    "template_id": request.template_id, "template_version": template.template_version,
                    "grievance_step": grievance_step, "field_values": field_values,
                    "steward_override_field_ids": list(request.steward_override_field_ids),
                    "missing_required_field_ids": missing, "validation_status": validation,
                }
                if request.content_snapshot is not None and any(
                    k not in content_snapshot or content_snapshot[k] != v for k, v in request.content_snapshot.items()
                ):
                    raise CaseSavedArtifactValidationError("Snapshot conflicts with the confirmed form.")
                next_version = self._next_artifact_version(case.id, "grievance_form")
                title = request.title or f"Step 1 Grievance v{next_version}"
                if grievance_step and "step_2" in grievance_step:
                    title = request.title or f"Step 2 Grievance v{next_version}"
                elif grievance_step and "step_1" in grievance_step:
                    title = request.title or f"Step 1 Grievance v{next_version}"

                draft = CaseFormDraftRecord(
                    draft_uuid=str(uuid4()),
                    case_id=case.id,
                    case_uuid=case_uuid,
                    case_step_id=step.id,
                    template_id=request.template_id,
                    template_version=template.template_version,
                    draft_version=next_version,
                    draft_status=validation,
                    validation_status=validation,
                    missing_required_field_ids=missing,
                    steward_override_field_ids=list(request.steward_override_field_ids),
                    field_values=field_values,
                    content_snapshot=content_snapshot,
                    is_official=True,
                    saved_by=request.saved_by or case.user_name,
                    printed_at=None,
                    export_status="pending",
                    export_attempted=bool(request.prepare_pdf),
                    idempotency_key=request.idempotency_key,
                    created_at=now,
                )
                self.db.add(draft)
                self.db.flush()

                key_summary = {
                    "template_id": request.template_id,
                    "template_version": template.template_version,
                    "grievance_step": grievance_step,
                    "field_count": len(field_values),
                    "populated_field_ids": sorted(
                        [k for k, v in field_values.items() if v not in (None, "")]
                    )[:40],
                    "key_field_values": {
                        k: field_values[k]
                        for k in (
                            "grievant_name",
                            "grievant_name_or_class",
                            "violation_articles_citations",
                            "corrective_action_requested",
                            "facts_what_happened",
                        )
                        if k in field_values and field_values[k] not in (None, "")
                    },
                    "validation_status": validation,
                    "steward_override_field_ids": list(request.steward_override_field_ids),
                    "is_latest_official": True,
                    "printed": False,
                }

                self._clear_latest_flag(case.id, "grievance_form")
                artifact = CaseSavedArtifact(
                    artifact_uuid=str(uuid4()),
                    case_id=case.id,
                    case_uuid=case_uuid,
                    artifact_type="grievance_form",
                    title=title,
                    version_number=next_version,
                    version_label=title,
                    grievance_step=grievance_step,
                    template_id=request.template_id,
                    template_version=template.template_version,
                    content_json=content_snapshot,
                    key_summary_json={**key_summary, "operation_digest": _payload_digest(request)},
                    source_draft_record_uuid=draft.draft_uuid,
                    pdf_status="pending",
                    printed=False,
                    is_latest_official=True,
                    saved_by=request.saved_by or case.user_name,
                    saved_at=now,
                    idempotency_key=request.idempotency_key,
                    status="official",
                    created_at=now,
                )
                self.db.add(artifact)
                self.db.flush()
        except IntegrityError as exc:
            if not is_idempotency_conflict(
                exc,
                CASE_FORM_DRAFT_RECORDS_IDEMPOTENCY_INDEX,
                CASE_SAVED_ARTIFACTS_IDEMPOTENCY_INDEX,
            ):
                raise
            winner = self._find_by_idempotency(case_uuid, request.idempotency_key)
            if winner is None:
                raise
            logger.info(
                "save_and_print_grievance idempotent_conflict case_uuid=%s",
                case_uuid,
            )
            return self._replay_grievance(case, winner, request)

        print_result = OfficialPrintService(self.db).prepare_grievance(artifact, draft) if request.prepare_pdf else None
        print_ready = bool(print_result and print_result.print_ready)
        pdf_error = print_result.pdf_error if print_result else None
        export_path = print_result.export_path if print_result else None

        step_label = "Step 1"
        if grievance_step and "step_2" in grievance_step:
            step_label = "Step 2"
        # Publish the saved artifact and PDF preparation outcome to memory and timeline.
        from app.services.case_domain_event_service import CaseDomainEventService
        from app.services.case_workflow_service import CaseWorkflowService

        grievance_event_type = (
            "grievance_saved_and_printed" if print_ready else "grievance_saved"
        )
        CaseDomainEventService(self.db).publish_required(
            case_uuid,
            event_type=grievance_event_type,
            actor_id=request.saved_by or case.user_name,
            grievance_step=grievance_step,
            source_type="grievance_form",
            source_uuid=artifact.artifact_uuid,
            metadata={
                "version_number": next_version,
                "artifact_uuid": artifact.artifact_uuid,
                "title": title,
                "template_id": request.template_id,
                "key_field_values": key_summary.get("key_field_values") or {},
                "generated": False,
                "printed": bool(print_ready),
                "saved_and_printed": bool(print_ready),
                "revised": next_version > 1,
            },
            idempotency_key=request.idempotency_key
            or f"{grievance_event_type}:{artifact.artifact_uuid}",
            append_steward_timeline=False,
        )
        if next_version > 1:
            CaseDomainEventService(self.db).publish_required(
                case_uuid,
                event_type="grievance_revised",
                actor_id=request.saved_by or case.user_name,
                grievance_step=grievance_step,
                source_type="grievance_form",
                source_uuid=artifact.artifact_uuid,
                metadata={
                    "version_number": next_version,
                    "artifact_uuid": artifact.artifact_uuid,
                    "title": title,
                    "generated": False,
                    "printed": bool(print_ready),
                    "saved_and_printed": bool(print_ready),
                },
                idempotency_key=f"grievance_revised:{artifact.artifact_uuid}",
                append_steward_timeline=False,
            )
        grievance_target_state = (
            "step_1_official"
            if "step_1" in (grievance_step or "")
            else "step_2_official"
            if "step_2" in (grievance_step or "")
            else "step_1_official"
        )
        CaseWorkflowService(self.db).transition(
            case_uuid,
            grievance_target_state,
            reason=grievance_event_type,
            actor_id=request.saved_by or case.user_name,
            grievance_step=grievance_step,
            source_type="grievance_form",
            source_uuid=artifact.artifact_uuid,
            allow_authorized_override=True,
            commit=False,
            publish_event=False,
        )

        self._append_timeline(
            case,
            event_type="grievance_form_saved_and_printed"
            if print_ready
            else "grievance_form_saved",
            title=f"{step_label} Grievance v{next_version} saved"
            + (" and printed" if print_ready else ""),
            details=(
                "Official grievance saved and printable PDF prepared."
                if print_ready
                else "Official grievance saved (not printed)."
            ),
            step_type=grievance_step,
            draft_record_id=draft.id,
            draft_record_uuid=draft.draft_uuid,
            export_ref=artifact.artifact_uuid,
        )
        if next_version > 1:
            self._append_timeline(
                case,
                event_type="grievance_revision_created",
                title=f"{step_label} grievance revised (v{next_version})",
                details="New official grievance version created; prior versions retained.",
                step_type=grievance_step,
                draft_record_uuid=draft.draft_uuid,
                export_ref=artifact.artifact_uuid,
            )

        case.updated_at = now
        self.db.flush()

        status = "saved_pdf_failed" if pdf_error else "saved"
        return SaveAndPrintResponse(
            case_uuid=case_uuid,
            status=status,
            message=(
                "Official grievance form saved; PDF generation failed."
                if pdf_error
                else (
                    "Official grievance form saved and print package prepared."
                    if request.prepare_pdf
                    else "Official grievance form saved."
                )
            ),
            artifact=self._to_summary(artifact),
            print_ready=print_ready,
            pdf_error=pdf_error,
            export_path=export_path,
        )


    def _replay_grievance(self, case, artifact, request):
        self._check_replay(artifact, request)
        if not request.prepare_pdf:
            return self._idempotent_response(artifact)
        self._lock_case_for_artifact_save(case.id)
        self.db.refresh(artifact)
        if artifact.printed and artifact.pdf_asset_uuid and artifact.pdf_status == "ready":
            return self._idempotent_response(artifact)
        draft = self.db.query(CaseFormDraftRecord).filter_by(
            case_id=case.id, draft_uuid=artifact.source_draft_record_uuid,
        ).one()
        result = OfficialPrintService(self.db).prepare_grievance(artifact, draft)
        result.reused_artifact = True
        if result.print_ready:
            from app.services.case_domain_event_service import CaseDomainEventService

            CaseDomainEventService(self.db).publish_required(
                case.case_uuid, event_type="grievance_saved_and_printed", actor_id=artifact.saved_by,
                grievance_step=artifact.grievance_step, source_type="grievance_form",
                source_uuid=artifact.artifact_uuid, metadata={"artifact_uuid": artifact.artifact_uuid,
                    "printed": True, "version_number": artifact.version_number, "template_id": artifact.template_id},
                idempotency_key=f"printed:{artifact.artifact_uuid}", append_steward_timeline=False,
            )
            self._append_timeline(case, event_type="grievance_form_saved_and_printed",
                title=f"{artifact.version_label} printed", details="Printable PDF prepared.",
                step_type=artifact.grievance_step, draft_record_uuid=draft.draft_uuid, export_ref=artifact.artifact_uuid)
        return result

    @staticmethod
    def _check_replay(artifact, request):
        report = isinstance(request, SaveAndPrintReportRequest)
        expected_type = "analysis_report" if report else "grievance_form"
        digest = (artifact.key_summary_json or {}).get("operation_digest")
        if digest:
            matches = digest == _payload_digest(request)
        elif report:
            matches = request.preview is None and request.report_version_number == artifact.source_report_version_number
        else:
            matches = (artifact.template_id == request.template_id
                       and artifact.content_json.get("field_values") == request.field_values
                       and request.grievance_step in (None, artifact.grievance_step))
        if artifact.artifact_type != expected_type or not matches:
            raise ArtifactOperationConflict("This Save key was already used for a different document revision.")

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def list_artifacts(
        self,
        case_uuid: str,
        *,
        artifact_type: str | None = None,
    ) -> CaseSavedArtifactListResponse:
        return CaseArtifactReader(self.db).list_artifacts(case_uuid, artifact_type=artifact_type)

    def get_artifact(
        self,
        case_uuid: str,
        artifact_uuid: str,
        *,
        include_content: bool = True,
    ) -> CaseSavedArtifactDetail:
        return CaseArtifactReader(self.db).get_artifact(case_uuid, artifact_uuid, include_content=include_content)

    def get_artifact_pdf_bytes(
        self, case_uuid: str, artifact_uuid: str, *, download: bool = False
    ) -> tuple[bytes, str]:
        return CaseArtifactReader(self.db).get_artifact_pdf_bytes(case_uuid, artifact_uuid, download=download)


    def list_steward_case_history(
        self,
        case_uuid: str,
        *,
        order: str = "oldest_first",
        limit: int = 100,
    ) -> CaseHistoryResponse:
        return CaseArtifactReader(self.db).list_steward_case_history(case_uuid, order=order, limit=limit)

    def official_artifact_index(self, case_uuid: str) -> list[dict]:
        return CaseArtifactReader(self.db).official_artifact_index(case_uuid)

    def compare_artifacts(
        self,
        case_uuid: str,
        left_artifact_uuid: str,
        right_artifact_uuid: str,
    ) -> ArtifactCompareResponse:
        return CaseArtifactReader(self.db).compare_artifacts(case_uuid, left_artifact_uuid, right_artifact_uuid)

    def compare_artifact_versions(
        self,
        case_uuid: str,
        artifact_type: str,
        left_version: int,
        right_version: int,
    ) -> ArtifactCompareResponse:
        return CaseArtifactReader(self.db).compare_artifact_versions(case_uuid, artifact_type, left_version, right_version)

    def find_official_pdf_for_report_version(
        self,
        case_uuid: str,
        report_version_number: int | None,
    ) -> CaseSavedArtifact | None:
        return CaseArtifactReader(self.db).find_official_pdf_for_report_version(case_uuid, report_version_number)

    def continuity_artifacts(self, case_uuid: str, *, limit: int = 12) -> list[dict]:
        return CaseArtifactReader(self.db).continuity_artifacts(case_uuid, limit=limit)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _finish_save(self, result: SaveAndPrintResponse, *, commit: bool) -> SaveAndPrintResponse:
        if commit:
            try:
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
        return result


    def _require_saveable_case(self, case_uuid: str) -> GrievanceCase:
        case = case_repository.require_case_row(self.db, case_uuid)
        if case.status in TERMINAL_CASE_STATUSES:
            raise CaseSavedArtifactClosedError(
                "Official documents cannot be saved on closed, settled, or archived cases. Reopen the case first."
            )
        return case


    def _find_by_idempotency(
        self, case_uuid: str, idempotency_key: str
    ) -> CaseSavedArtifact | None:
        return (
            self.db.query(CaseSavedArtifact)
            .filter(
                CaseSavedArtifact.case_uuid == case_uuid,
                CaseSavedArtifact.idempotency_key == idempotency_key,
            )
            .first()
        )

    def _idempotent_response(self, artifact: CaseSavedArtifact) -> SaveAndPrintResponse:
        ready = bool(artifact.printed and artifact.pdf_status == "ready" and artifact.pdf_asset_uuid)
        if ready:
            try:
                pdf = self._assets.get_asset_file(artifact.case_uuid, artifact.pdf_asset_uuid)
                _printable_pdf(pdf.content)
            except (CaseAssetNotFoundError, ValueError, PdfReadError, OSError):
                return SaveAndPrintResponse(
                    case_uuid=artifact.case_uuid, artifact=self._to_summary(artifact),
                    status="saved_pdf_failed", reused_artifact=True, print_ready=False,
                    pdf_error="Previously prepared PDF is unavailable in case storage.",
                    message="Official document saved. Restore the stored PDF and retry printing.",
                )
        return SaveAndPrintResponse(
            case_uuid=artifact.case_uuid,
            status="idempotent_replay", reused_artifact=True,
            message="Idempotent Save and Print replay; no new version created.",
            artifact=self._to_summary(artifact),
            print_ready=ready,
            export_path=(
                f"/cases/{artifact.case_uuid}/artifacts/{artifact.artifact_uuid}/pdf"
                if ready
                else None
            ),
        )

    def _replay_report(self, case, artifact, request):
        self._check_replay(artifact, request)
        if request.prepare_pdf and not (artifact.printed and artifact.pdf_status == "ready" and artifact.pdf_asset_uuid):
            self._lock_case_for_artifact_save(case.id)
            self.db.refresh(artifact)
            if not (artifact.printed and artifact.pdf_status == "ready" and artifact.pdf_asset_uuid):
                return self._prepare_existing_analysis_pdf(artifact, request)
        return self._idempotent_response(artifact)

    def _prepare_existing_analysis_pdf(
        self,
        artifact: CaseSavedArtifact,
        request: SaveAndPrintReportRequest,
    ) -> SaveAndPrintResponse:
        """Add print output to an existing saved Analysis without a duplicate."""

        version_number = artifact.source_report_version_number
        if version_number is None:
            raise CaseSavedArtifactValidationError(
                "Saved analysis has no report version."
            )

        pdf_error = OfficialPrintService(self.db).prepare_report(
            artifact, uploaded_by=request.saved_by or artifact.saved_by,
        )
        if pdf_error:
            return SaveAndPrintResponse(
                case_uuid=artifact.case_uuid,
                status="saved_pdf_failed", reused_artifact=True,
                message="Official analysis remains saved; PDF generation failed.",
                artifact=self._to_summary(artifact), print_ready=False, pdf_error=pdf_error,
            )

        from app.services.case_domain_event_service import CaseDomainEventService

        CaseDomainEventService(self.db).publish_required(
            artifact.case_uuid,
            event_type="analysis_saved_and_printed",
            actor_id=request.saved_by or artifact.saved_by,
            grievance_step=artifact.grievance_step,
            source_type="analysis_report",
            source_uuid=artifact.artifact_uuid,
            metadata={
                "report_version_number": version_number,
                "artifact_uuid": artifact.artifact_uuid,
                "official": True,
                "printed": True,
                "saved_and_printed": True,
                "version_label": artifact.version_label,
            },
            idempotency_key=f"analysis_printed:{artifact.artifact_uuid}",
            append_steward_timeline=False,
        )
        case = case_repository.require_case_row(self.db, artifact.case_uuid)
        self._append_timeline(
            case,
            event_type="analysis_report_saved_and_printed",
            title=f"Analysis Report v{version_number} printed",
            details="Existing official analysis reused; printable PDF prepared.",
            report_version_id=artifact.source_report_version_id,
            report_version_number=version_number,
            step_type=artifact.grievance_step,
            export_ref=artifact.artifact_uuid,
        )
        self.db.flush()
        return SaveAndPrintResponse(
            case_uuid=artifact.case_uuid,
            status="saved", reused_artifact=True,
            message=(
                "Existing official analysis reused and print package prepared."
            ),
            artifact=self._to_summary(artifact),
            print_ready=True,
            export_path=(
                f"/cases/{artifact.case_uuid}/artifacts/"
                f"{artifact.artifact_uuid}/pdf"
            ),
        )

    def _reviewed_analysis(self, case: GrievanceCase, request: SaveAndPrintReportRequest) -> dict:
        from app.services.case_memory_service import CaseMemoryService
        from app.services.citation_validator import CitationValidator

        submitted = request.preview
        identity = request.preview_id or (submitted or {}).get("preview_id")
        if not identity:
            raise CaseSavedArtifactValidationError("Missing analysis preview identity. Generate again.")
        _, _, memory = CaseMemoryService(self.db).load_for_update(case.case_uuid)
        current = memory.get("workspace", {}).get("current_analysis_preview")
        if (not current or current.get("preview_id") != identity or current.get("case_uuid") != case.case_uuid
                or (submitted is not None and json.dumps(current, sort_keys=True) != json.dumps(submitted, sort_keys=True))):
            raise CaseSavedArtifactValidationError("Invalid or superseded analysis preview. Generate again.")
        if datetime.fromisoformat(current["expires_at"]) <= storage_now():
            raise CaseSavedArtifactValidationError("Analysis preview expired. Generate again.")
        self.db.refresh(case)
        next_version = max((v.version_number for v in case.report_versions), default=0) + 1
        source_version = current.get("source_version_number")
        if request.report_version_number is not None and request.report_version_number != source_version:
            raise CaseSavedArtifactValidationError("Reviewed report version does not match.")
        if source_version is not None and source_version != next_version - 1:
            raise CaseSavedArtifactValidationError("Stored report version has been superseded.")
        if source_version is None and (current.get("context_snapshot") != case_context_values.preview_source_snapshot(case)
                or current.get("suggested_version_number_if_saved") != next_version):
            raise CaseSavedArtifactValidationError("Case changed after generation. Generate again.")
        if current.get("support_status") != "valid" or not isinstance(current.get("report_data"), dict):
            raise CaseSavedArtifactValidationError("Generate an analysis with sufficient verified support.")
        report = current["report_data"].get("report", current["report_data"])
        ranked = current.get("ranked_authorities") or []
        sources = current.get("provenance", [])
        if source_version is None:
            cited_ids = CitationValidator.cited_chunk_ids(current["report_data"]) | CitationValidator.cited_chunk_ids(ranked) | CitationValidator.cited_chunk_ids(current.get("evidence_items"))
            if not sources or not cited_ids.issubset({s["source_chunk_id"] for s in sources}):
                raise CaseSavedArtifactValidationError("Analysis source provenance is incomplete. Generate again.")
        if sources:
            ids = [s["source_chunk_id"] for s in sources]
            from app.services.source_eligibility import lock_current_evidence
            chunks = lock_current_evidence(self.db, sources)
            if {chunk.id for chunk in chunks} != set(ids):
                raise CaseSavedArtifactValidationError("Cited source is no longer eligible. Generate again.")
            if CitationValidator.review_provenance(chunks) != sources:
                raise CaseSavedArtifactValidationError("Cited source revision changed. Generate again.")
            if not CitationValidator.official_quotes_match(
                    [current["report_data"], ranked, current.get("evidence_items")], chunks):
                raise CaseSavedArtifactValidationError("Analysis citation is not grounded in current evidence. Generate again.")
        authorities = {**report, "ranked_authorities": ranked}
        if not CitationValidator.official_labels_match(authorities, sources if source_version is None else ranked):
            raise CaseSavedArtifactValidationError("Analysis citation conflicts with its retrieved authority. Generate again.")
        return current

    def _resolve_report_version(
        self, case: GrievanceCase, version_number: int | None
    ) -> CaseReportVersion:
        versions = sorted(case.report_versions or [], key=lambda v: v.version_number)
        if not versions:
            case_full = case_repository.get_case(self.db, case.case_uuid)
            versions = sorted(
                case_full.report_versions or [], key=lambda v: v.version_number
            )
        if not versions:
            raise NoReportVersionError(case.case_uuid)
        if version_number is None:
            return versions[-1]
        for version in versions:
            if version.version_number == version_number:
                return version
        raise ReportVersionNotFoundError(version_number)

    def _lock_case_for_artifact_save(self, case_id: int) -> None:
        """Serialize official artifact saves on their parent case row."""
        status = (
            self.db.query(GrievanceCase.status)
            .filter(GrievanceCase.id == case_id)
            .with_for_update()
            .scalar()
        )
        if status in TERMINAL_CASE_STATUSES:
            raise CaseSavedArtifactClosedError("Reopen the case before saving an official document.")

    def _next_artifact_version(self, case_id: int, artifact_type: str) -> int:
        latest = (
            self.db.query(CaseSavedArtifact.version_number)
            .filter(
                CaseSavedArtifact.case_id == case_id,
                CaseSavedArtifact.artifact_type == artifact_type,
            )
            .order_by(CaseSavedArtifact.version_number.desc())
            .first()
        )
        return (latest[0] if latest else 0) + 1

    def _clear_latest_flag(self, case_id: int, artifact_type: str) -> None:
        rows = (
            self.db.query(CaseSavedArtifact)
            .filter(
                CaseSavedArtifact.case_id == case_id,
                CaseSavedArtifact.artifact_type == artifact_type,
                CaseSavedArtifact.is_latest_official.is_(True),
            )
            .all()
        )
        for row in rows:
            row.is_latest_official = False
        # The partial unique index must see these updates before
        # the replacement artifact is inserted.
        self.db.flush()

    def _require_or_ensure_step(self, case_uuid: str, requested_step: str | None) -> CaseStep:
        state = self._progression.ensure_case_progression(case_uuid, commit=False)
        step_type = state.current_step_type
        if step_type not in {"step_1_initial", "step_2_appeal"}:
            raise CaseSavedArtifactValidationError("Only Step 1 and Step 2 are active.")
        if requested_step is not None and step_type != requested_step:
            raise CaseSavedArtifactValidationError("Requested grievance step is not current.")
        step = (
            self.db.query(CaseStep)
            .filter(CaseStep.case_uuid == case_uuid, CaseStep.step_type == step_type)
            .first()
        )
        if step is None or step.is_closed:
            raise CaseSavedArtifactValidationError("The requested grievance step is not open.")
        return step

    def _append_timeline(
        self,
        case: GrievanceCase,
        *,
        event_type: str,
        title: str,
        details: str | None,
        step_type: str | None = None,
        report_version_id: int | None = None,
        report_version_number: int | None = None,
        draft_record_id: int | None = None,
        draft_record_uuid: str | None = None,
        export_ref: str | None = None,
    ) -> None:
        step_id = None
        if step_type:
            step = (
                self.db.query(CaseStep)
                .filter(
                    CaseStep.case_uuid == case.case_uuid,
                    CaseStep.step_type == step_type,
                )
                .first()
            )
            if step is not None:
                step_id = step.id
        now = storage_now()
        self.db.add(
            CaseTimelineEventRecord(
                event_uuid=str(uuid4()),
                case_id=case.id,
                case_uuid=case.case_uuid,
                case_step_id=step_id,
                step_type=step_type,
                event_type=event_type,
                event_timestamp=now,
                title=title,
                details=details,
                report_version_id=report_version_id,
                report_version_number=report_version_number,
                draft_record_id=draft_record_id,
                draft_record_uuid=draft_record_uuid,
                export_ref=export_ref,
                created_at=now,
            )
        )

    @staticmethod
    def _report_key_summary(version: CaseReportVersion, grievance_step: str | None) -> dict:
        summary = version.report_summary if isinstance(version.report_summary, dict) else {}
        report = version.report_data if isinstance(version.report_data, dict) else {}
        root = report.get("report") if isinstance(report.get("report"), dict) else report
        quick = root.get("quick_assessment") if isinstance(root.get("quick_assessment"), dict) else {}
        return {
            "primary_issue": summary.get("primary_issue") or quick.get("summary"),
            "grievability": quick.get("grievability"),
            "confidence": quick.get("confidence"),
            "key_conclusions": quick.get("summary"),
            "authority_count": summary.get("authority_count"),
            "grievance_step": grievance_step,
            "source_report_version_number": version.version_number,
            "printed": False,
            "is_latest_official": True,
        }

    _to_summary = staticmethod(artifact_summary)


    _render_grievance_fields_pdf = staticmethod(OfficialPrintService._render_grievance_fields_pdf)
