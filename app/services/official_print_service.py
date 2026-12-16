"""Optional PDF fulfillment inside the caller's official Save transaction.

Owns rendering, byte validation and asset attachment in a nested savepoint.
Never commits the outer transaction, allocates a version, or publishes events.
Database failures propagate; recoverable print failures leave Save policy to caller.
"""
from __future__ import annotations
import logging
from io import BytesIO
from pypdf import PdfReader
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.schemas.case_saved_artifact_schema import SaveAndPrintResponse
from app.services.case_asset_service import CaseAssetService
from app.services.case_artifact_reader import artifact_summary
from app.services.grievance_pdf_export_service import GrievancePdfExportService
from app.services.report_export_service import ReportExportService
from app.services.utc_time import storage_now

logger = logging.getLogger(__name__)

def _printable_pdf(content: bytes) -> bytes:
    reader = PdfReader(BytesIO(content))
    if not reader.pages:
        raise ValueError("The renderer returned a PDF without pages.")
    return content


class OfficialPrintService:
    def __init__(self, db: Session):
        self.db = db
        self._assets = CaseAssetService(db)

    def prepare_report(self, artifact, *, uploaded_by: str | None) -> str | None:
        """Attach one report PDF; return a safe recoverable error or propagate SQL."""
        try:
            with self.db.begin_nested():
                pdf_bytes, filename = ReportExportService.export_case_pdf(
                    self.db, artifact.case_uuid,
                    version_number=artifact.source_report_version_number,
                )
                asset = self._assets.store_system_generated_file(
                    artifact.case_uuid,
                    category="generated_report", filename=filename,
                    content=_printable_pdf(pdf_bytes), mime_type="application/pdf",
                    uploaded_by=uploaded_by, source="export",
                    asset_metadata={"artifact_uuid": artifact.artifact_uuid,
                                    "official": True, "save_and_print": True},
                    report_version_id=artifact.source_report_version_id,
                    report_version_number=artifact.source_report_version_number,
                    commit=False,
                )
                artifact.pdf_asset_uuid = asset.asset_uuid
                artifact.pdf_status = "ready"
                artifact.printed = True
                artifact.key_summary_json = {**artifact.key_summary_json, "printed": True}
        except SQLAlchemyError:
            raise
        except Exception as exc:
            artifact.pdf_status = "failed"
            logger.warning("report_pdf_failed case_uuid=%s error_class=%s", artifact.case_uuid, type(exc).__name__)
            return "PDF generation failed after the artifact was saved."
        return None

    def prepare_grievance(self, artifact, draft):
        now = storage_now()
        draft.export_attempted = True
        pdf_error = None
        print_ready = False
        export_path = None
        self.db.flush()
        try:
            with self.db.begin_nested():
                pdf_bytes = self._render_grievance_fields_pdf(
                    case_uuid=artifact.case_uuid,
                    title=artifact.title,
                    template_id=artifact.template_id,
                    template_version=artifact.template_version,
                    grievance_step=artifact.grievance_step,
                    field_values=draft.field_values,
                )
                filename = f"{artifact.case_uuid}_grievance_v{artifact.version_number}.pdf"
                asset = self._assets.store_system_generated_file(
                    artifact.case_uuid,
                    category="generated_grievance",
                    filename=filename,
                    content=_printable_pdf(pdf_bytes),
                    mime_type="application/pdf",
                    uploaded_by=artifact.saved_by,
                    source="export",
                    asset_metadata={
                        "artifact_uuid": artifact.artifact_uuid,
                        "official": True,
                        "save_and_print": True,
                        "template_id": artifact.template_id,
                    },
                    draft_record_uuid=draft.draft_uuid,
                    commit=False,
                )
                artifact.pdf_asset_uuid = asset.asset_uuid
                artifact.pdf_status = "ready"
                artifact.printed = True
                draft.pdf_asset_uuid = asset.asset_uuid
                draft.printed_at = now
                draft.export_status = "exported_pdf"
                draft.exported_at = now
                artifact.key_summary_json = {**artifact.key_summary_json, "printed": True}
            print_ready = True
            export_path = f"/cases/{artifact.case_uuid}/artifacts/{artifact.artifact_uuid}/pdf"
        except SQLAlchemyError:
            raise
        except Exception as exc:
            logger.warning(
                "save_and_print_grievance pdf_failed artifact.case_uuid=%s error_class=%s",
                artifact.case_uuid,
                type(exc).__name__,
            )
            artifact.pdf_status = "failed"
            draft.export_status = "pdf_failed"
            pdf_error = "PDF generation failed after the artifact was saved."

        return SaveAndPrintResponse(
            case_uuid=artifact.case_uuid, status="saved_pdf_failed" if pdf_error else "saved",
            message=pdf_error or "Official grievance PDF is ready.", artifact=artifact_summary(artifact),
            print_ready=print_ready, pdf_error=pdf_error, export_path=export_path,
        )


    @staticmethod
    def _render_grievance_fields_pdf(
        *,
        case_uuid: str,
        title: str,
        template_id: str,
        template_version: str | None,
        grievance_step: str | None,
        field_values: dict,
    ) -> bytes:
        """Fill the registered authoritative Step 1 or Step 2 AcroForm."""
        return GrievancePdfExportService.render_pdf(
            template_id=template_id,
            field_values=field_values,
        )
