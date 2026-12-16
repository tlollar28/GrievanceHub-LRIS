"""Case-scoped artifact reads, comparison and immutable PDF downloads.

Receives only the caller Session. No Save allocator, lifecycle command, commit,
rollback, provider, or PDF renderer is owned here.
"""
from __future__ import annotations
from sqlalchemy.orm import Session
from app.database.models import CaseSavedArtifact, GrievanceCase
from app.schemas.case_saved_artifact_schema import (
    ArtifactCompareResponse, CaseHistoryResponse, CaseSavedArtifactDetail,
    CaseSavedArtifactListResponse, CaseSavedArtifactSummary,
)
from app.services import case_repository
from app.services.case_artifact_errors import CaseSavedArtifactNotFoundError, CaseSavedArtifactValidationError
from app.services.case_asset_service import CaseAssetNotFoundError, CaseAssetService
from app.services.steward_case_history_read_service import StewardCaseHistoryReadService

def artifact_summary(row: CaseSavedArtifact) -> CaseSavedArtifactSummary:
    return CaseSavedArtifactSummary(
        artifact_uuid=row.artifact_uuid,
        case_uuid=row.case_uuid,
        artifact_type=row.artifact_type,  # type: ignore[arg-type]
        title=row.title,
        version_number=row.version_number,
        version_label=row.version_label,
        grievance_step=row.grievance_step,
        template_id=row.template_id,
        template_version=row.template_version,
        printed=bool(row.printed),
        pdf_status=row.pdf_status,
        pdf_asset_uuid=row.pdf_asset_uuid,
        is_latest_official=bool(row.is_latest_official),
        saved_by=row.saved_by,
        saved_at=row.saved_at,
        source_report_version_number=row.source_report_version_number,
        source_draft_record_uuid=row.source_draft_record_uuid,
        key_summary={k: v for k, v in row.key_summary_json.items() if k != "operation_digest"}
        if isinstance(row.key_summary_json, dict)
        else None,
        retrieval={
            "artifact": f"/cases/{row.case_uuid}/artifacts/{row.artifact_uuid}",
            **({"pdf": f"/cases/{row.case_uuid}/artifacts/{row.artifact_uuid}/pdf"}
               if row.pdf_asset_uuid and row.pdf_status == "ready" else {}),
        },
    )


class CaseArtifactReader:
    def __init__(self, db: Session):
        self.db = db
        self._assets = CaseAssetService(db)

    def list_artifacts(
        self,
        case_uuid: str,
        *,
        artifact_type: str | None = None,
    ) -> CaseSavedArtifactListResponse:
        self._require_case(case_uuid)
        query = self.db.query(CaseSavedArtifact).filter(
            CaseSavedArtifact.case_uuid == case_uuid
        )
        if artifact_type:
            query = query.filter(CaseSavedArtifact.artifact_type == artifact_type)
        rows = query.order_by(
            CaseSavedArtifact.saved_at.asc(), CaseSavedArtifact.id.asc()
        ).all()
        summaries = [artifact_summary(row) for row in rows]
        groups: dict[str, list] = {
            "analysis_reports": [],
            "grievances": [],
            "management_responses": [],
            "evidence": [],
            "other": [],
        }
        for item in summaries:
            if item.artifact_type == "analysis_report":
                groups["analysis_reports"].append(item)
            elif item.artifact_type == "grievance_form":
                groups["grievances"].append(item)
            else:
                groups["other"].append(item)
        return CaseSavedArtifactListResponse(
            case_uuid=case_uuid,
            count=len(rows),
            artifacts=summaries,
            groups=groups,
        )


    def get_artifact(
        self,
        case_uuid: str,
        artifact_uuid: str,
        *,
        include_content: bool = True,
    ) -> CaseSavedArtifactDetail:
        row = self._get_artifact_row(case_uuid, artifact_uuid)
        summary = artifact_summary(row)
        return CaseSavedArtifactDetail(
            **summary.model_dump(),
            content_json=row.content_json if include_content else {},
            pdf_download_path=(
                f"/cases/{case_uuid}/artifacts/{artifact_uuid}/pdf"
                if row.pdf_asset_uuid
                else None
            ),
        )


    def get_artifact_pdf_bytes(
        self, case_uuid: str, artifact_uuid: str, *, download: bool = False
    ) -> tuple[bytes, str]:
        row = self._get_artifact_row(case_uuid, artifact_uuid)
        if not row.pdf_asset_uuid:
            raise CaseSavedArtifactValidationError("No PDF snapshot for this artifact.")
        try:
            pdf = self._assets.get_asset_file(case_uuid, row.pdf_asset_uuid)
        except CaseAssetNotFoundError as exc:
            raise CaseSavedArtifactValidationError("Stored PDF is unavailable.") from exc
        filename = self._download_filename(row) if download else pdf.filename
        return pdf.content, filename


    @staticmethod
    def _download_filename(row) -> str:
        case_id = getattr(row, "case_id", None) or "Case"
        saved_at = getattr(row, "saved_at", None)
        date_part = saved_at.strftime("%Y%m%d") if saved_at is not None else "undated"
        version = getattr(row, "version_number", 1) or 1
        artifact_type = getattr(row, "artifact_type", "") or ""
        if artifact_type == "analysis_report":
            kind = "Analysis"
        elif artifact_type == "grievance_form":
            template = ""
            if isinstance(getattr(row, "content_json", None), dict):
                template = str(row.content_json.get("template_id") or "")
            if "step_2" in template:
                kind = "Grievance_Step2"
            else:
                kind = "Grievance_Step1"
        else:
            kind = "Document"
        raw = f"{case_id}_{kind}_{date_part}_v{version}.pdf"
        return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in raw)


    def list_steward_case_history(
        self,
        case_uuid: str,
        *,
        order: str = "oldest_first",
        limit: int = 100,
    ) -> CaseHistoryResponse:
        self._require_case(case_uuid)
        return StewardCaseHistoryReadService(self.db).list_steward_case_history(
            case_uuid, order=order, limit=limit
        )


    def official_artifact_index(self, case_uuid: str) -> list[dict]:
        """Lightweight index of ALL official artifacts (no bodies)."""
        self._require_case(case_uuid)
        rows = (
            self.db.query(CaseSavedArtifact)
            .filter(CaseSavedArtifact.case_uuid == case_uuid)
            .order_by(
                CaseSavedArtifact.artifact_type.asc(),
                CaseSavedArtifact.version_number.asc(),
                CaseSavedArtifact.id.asc(),
            )
            .all()
        )
        return [
            {
                "artifact_uuid": row.artifact_uuid,
                "artifact_type": row.artifact_type,
                "title": row.title,
                "version": row.version_number,
                "version_label": row.version_label,
                "grievance_step": row.grievance_step,
                "saved_at": row.saved_at.isoformat() if row.saved_at else None,
                "printed": bool(row.printed),
                "is_latest_official": bool(row.is_latest_official),
                "template_id": row.template_id,
                "retrieval_path": f"/cases/{case_uuid}/artifacts/{row.artifact_uuid}",
                "content_embedded": False,
            }
            for row in rows
        ]


    def compare_artifacts(
        self,
        case_uuid: str,
        left_artifact_uuid: str,
        right_artifact_uuid: str,
    ) -> ArtifactCompareResponse:
        """Retrieve and compare two official artifact versions on one case."""
        left = self.get_artifact(case_uuid, left_artifact_uuid, include_content=True)
        right = self.get_artifact(case_uuid, right_artifact_uuid, include_content=True)
        if left.artifact_type != right.artifact_type:
            raise CaseSavedArtifactValidationError(
                "Compared artifacts must share the same artifact_type."
            )
        left_keys = set((left.key_summary or {}).keys())
        right_keys = set((right.key_summary or {}).keys())
        shared = left_keys & right_keys
        changed = sorted(
            key
            for key in shared
            if (left.key_summary or {}).get(key) != (right.key_summary or {}).get(key)
        )
        return ArtifactCompareResponse(
            case_uuid=case_uuid,
            artifact_type=left.artifact_type,
            left=left,
            right=right,
            changed_summary_keys=changed,
            left_only_summary_keys=sorted(left_keys - right_keys),
            right_only_summary_keys=sorted(right_keys - left_keys),
            version_delta=right.version_number - left.version_number,
        )


    def compare_artifact_versions(
        self,
        case_uuid: str,
        artifact_type: str,
        left_version: int,
        right_version: int,
    ) -> ArtifactCompareResponse:
        """Resolve official versions by number and compare (case-scoped)."""
        left_row = (
            self.db.query(CaseSavedArtifact)
            .filter(
                CaseSavedArtifact.case_uuid == case_uuid,
                CaseSavedArtifact.artifact_type == artifact_type,
                CaseSavedArtifact.version_number == left_version,
            )
            .first()
        )
        right_row = (
            self.db.query(CaseSavedArtifact)
            .filter(
                CaseSavedArtifact.case_uuid == case_uuid,
                CaseSavedArtifact.artifact_type == artifact_type,
                CaseSavedArtifact.version_number == right_version,
            )
            .first()
        )
        if left_row is None or right_row is None:
            raise CaseSavedArtifactNotFoundError(
                f"{artifact_type}:v{left_version}|v{right_version}"
            )
        return self.compare_artifacts(
            case_uuid,
            left_row.artifact_uuid,
            right_row.artifact_uuid,
        )


    def find_official_pdf_for_report_version(
        self,
        case_uuid: str,
        report_version_number: int | None,
    ) -> CaseSavedArtifact | None:
        """Return official saved artifact for a report version when present."""
        query = self.db.query(CaseSavedArtifact).filter(
            CaseSavedArtifact.case_uuid == case_uuid,
            CaseSavedArtifact.artifact_type == "analysis_report",
            CaseSavedArtifact.pdf_asset_uuid.isnot(None),
        )
        if report_version_number is not None:
            query = query.filter(
                CaseSavedArtifact.source_report_version_number == report_version_number
            )
        return query.order_by(
            CaseSavedArtifact.is_latest_official.desc(),
            CaseSavedArtifact.version_number.desc(),
        ).first()


    def continuity_artifacts(self, case_uuid: str, *, limit: int = 12) -> list[dict]:
        """Bounded official-artifact summaries for AI continuity."""
        rows = (
            self.db.query(CaseSavedArtifact)
            .filter(CaseSavedArtifact.case_uuid == case_uuid)
            .order_by(CaseSavedArtifact.saved_at.desc(), CaseSavedArtifact.id.desc())
            .limit(limit)
            .all()
        )
        compact: list[dict] = []
        for row in reversed(rows):
            summary = row.key_summary_json if isinstance(row.key_summary_json, dict) else {}
            compact.append(
                {
                    "artifact_uuid": row.artifact_uuid,
                    "artifact_type": row.artifact_type,
                    "title": row.title,
                    "version": row.version_number,
                    "version_label": row.version_label,
                    "grievance_step": row.grievance_step,
                    "saved_at": row.saved_at.isoformat() if row.saved_at else None,
                    "status": row.status,
                    "printed": bool(row.printed),
                    "is_latest_official": bool(row.is_latest_official),
                    "template_id": row.template_id,
                    "template_version": row.template_version,
                    "key_conclusions": summary.get("key_conclusions")
                    or summary.get("primary_issue"),
                    "key_field_values": summary.get("key_field_values") or {},
                    "retrieval_reference": {
                        "path": f"/cases/{case_uuid}/artifacts/{row.artifact_uuid}",
                        "pdf_path": (
                            f"/cases/{case_uuid}/artifacts/{row.artifact_uuid}/pdf"
                            if row.pdf_asset_uuid
                            else None
                        ),
                    },
                    "content_embedded": False,
                }
            )
        return compact


    def _require_case(self, case_uuid: str) -> GrievanceCase:
        return case_repository.require_case_row(self.db, case_uuid)


    def _get_artifact_row(self, case_uuid: str, artifact_uuid: str) -> CaseSavedArtifact:
        row = (
            self.db.query(CaseSavedArtifact)
            .filter(
                CaseSavedArtifact.case_uuid == case_uuid,
                CaseSavedArtifact.artifact_uuid == artifact_uuid,
            )
            .first()
        )
        if row is None:
            raise CaseSavedArtifactNotFoundError(artifact_uuid)
        return row
