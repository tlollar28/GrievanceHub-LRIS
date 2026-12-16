"""Case-owned uploads and generated assets with transaction-aware file recovery.

Asset commands own metadata and byte storage; generated_asset_transactions owns
Session compensation hooks, and case_asset_generation_journal records generation intents.
"""

from __future__ import annotations

from app.services import case_repository
from app.services.utc_time import storage_now
import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.chat_response_contract import MultimodalImage

from sqlalchemy.orm import Session

from app.settings import get_settings
from app.config import CASE_ASSET_DIR, PROJECT_ROOT
from app.database.models import CaseAsset, CaseTimelineEventRecord, GrievanceCase
from app.schemas.case_asset_schema import (
    EXECUTABLE_ASSET_CATEGORIES,
    PLACEHOLDER_ASSET_CATEGORIES,
    CaseAssetCategory,
    CaseAssetCategoryInfo,
    CaseAssetListResponse,
    CaseAssetMetadata,
    CaseAssetSource,
    CaseAssetUploadResponse,
)
from app.services.case_contracts import CaseNotFoundError, CaseTerminalError
from app.services.case_asset_generation_journal import write_generation_intent

from app.services.generated_asset_transactions import (
    _discard_generated_pair, _remove_intent_marker, track_generated_file,
)

_logger = logging.getLogger(__name__)


_UNSAFE_FILENAME_RE = re.compile(r"[^\w.\- ()\[\]]+", re.UNICODE)
_MAX_FILENAME_LEN = 180
_INLINE_MEDIA_TYPES = frozenset(
    {
        "application/pdf",
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/gif",
        "image/webp",
        "text/plain",
        "text/csv",
    }
)


@dataclass(frozen=True)
class CaseAssetFilePayload:
    """Server-owned file body for a case-scoped asset. No filesystem paths."""

    content: bytes
    filename: str
    media_type: str
    inline: bool


@dataclass(frozen=True)
class StagedCaseUpload:
    """Bytes already written under CASE_ASSET_DIR for a known case UUID."""

    asset_uuid: str
    original_filename: str
    stored_filename: str
    stored_path: str
    absolute_path: str
    mime_type: str | None
    sha256: str
    file_size: int
    asset_metadata: dict
    category: str = "uploaded_document"


class CaseAssetError(Exception):
    """Base error for case asset operations."""


class CaseAssetNotFoundError(CaseAssetError):
    def __init__(self, asset_uuid: str) -> None:
        self.asset_uuid = asset_uuid
        super().__init__(f"Case asset not found: {asset_uuid}")


class CaseAssetValidationError(CaseAssetError):
    pass


class CaseAssetDuplicateError(CaseAssetValidationError):
    def __init__(self, message: str, *, existing_asset_uuid: str, filename: str) -> None:
        super().__init__(message)
        self.existing_asset_uuid = existing_asset_uuid
        self.filename = filename


class CaseAssetCategoryNotExecutableError(CaseAssetError):
    def __init__(self, category: str) -> None:
        self.category = category
        super().__init__(
            f"Asset category '{category}' does not support direct uploads. "
            "Use 'uploaded_document' for evidence uploads."
        )


class CaseAssetService:
    """Canonical boundary for case asset metadata and local file storage."""

    CATEGORY_DESCRIPTIONS: dict[str, str] = {
        "uploaded_document": "Steward-uploaded evidence or supporting files.",
        "generated_report": "System-generated analysis report files; not supported for direct case-asset uploads.",
        "generated_grievance": "System-generated grievance files; not supported for direct case-asset uploads.",
        "future_export": "Reserved category for exported files; not supported for direct case-asset uploads.",
        "future_attachment": "Reserved category for additional attachment types; not supported for direct case-asset uploads.",
    }

    def __init__(self, db: Session) -> None:
        self.db = db

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @classmethod
    def list_category_info(cls) -> list[CaseAssetCategoryInfo]:
        infos: list[CaseAssetCategoryInfo] = []
        for category, description in cls.CATEGORY_DESCRIPTIONS.items():
            infos.append(
                CaseAssetCategoryInfo(
                    category=category,  # type: ignore[arg-type]
                    executable_in_w3=category in EXECUTABLE_ASSET_CATEGORIES,
                    description=description,
                )
            )
        return infos

    def list_assets(
        self,
        case_uuid: str,
        *,
        category: CaseAssetCategory | None = None,
        include_non_active: bool = False,
    ) -> CaseAssetListResponse:
        self._require_case(case_uuid)
        query = self.db.query(CaseAsset).filter(CaseAsset.case_uuid == case_uuid)
        if category is not None:
            query = query.filter(CaseAsset.asset_category == category)
        if not include_non_active:
            query = query.filter(CaseAsset.status == "active")
        rows = query.order_by(CaseAsset.created_at.asc(), CaseAsset.id.asc()).all()
        assets = [self.to_metadata(row) for row in rows]
        return CaseAssetListResponse(
            case_uuid=case_uuid,
            count=len(assets),
            assets=assets,
        )

    def get_asset(self, case_uuid: str, asset_uuid: str) -> CaseAssetMetadata:
        self._require_case(case_uuid)
        row = (
            self.db.query(CaseAsset)
            .filter(
                CaseAsset.case_uuid == case_uuid,
                CaseAsset.asset_uuid == asset_uuid,
            )
            .first()
        )
        if row is None:
            raise CaseAssetNotFoundError(asset_uuid)
        return self.to_metadata(row)

    def get_asset_row(self, case_uuid: str, asset_uuid: str) -> CaseAsset:
        row = (
            self.db.query(CaseAsset)
            .filter(
                CaseAsset.case_uuid == case_uuid,
                CaseAsset.asset_uuid == asset_uuid,
            )
            .first()
        )
        if row is None:
            raise CaseAssetNotFoundError(asset_uuid)
        return row

    def get_asset_file(self, case_uuid: str, asset_uuid: str) -> CaseAssetFilePayload:
        """Return the stored file body for an active asset on this case.

        Lookup is by case UUID + asset UUID only. Request paths, query
        parameters, and ``stored_path`` metadata are never used as a
        filesystem location. Missing, inactive, or unreadable files fail
        as not-found without exposing local paths.
        """
        self._require_case(case_uuid)
        row = self.get_asset_row(case_uuid, asset_uuid)
        if (row.status or "active") != "active":
            raise CaseAssetNotFoundError(asset_uuid)
        path = self._resolve_asset_file_path(row)
        if not path.is_file():
            raise CaseAssetNotFoundError(asset_uuid)
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise CaseAssetNotFoundError(asset_uuid) from exc
        media_type = (row.mime_type or "").strip() or "application/octet-stream"
        return CaseAssetFilePayload(
            content=content,
            filename=self._disposition_filename(row.original_filename),
            media_type=media_type,
            inline=media_type.lower() in _INLINE_MEDIA_TYPES,
        )

    def load_multimodal_images(
        self,
        case_uuid: str,
        asset_uuids: list[str],
    ) -> list["MultimodalImage"]:
        """Load supported image assets for model input. Unknown/non-image refs are skipped."""
        from app.services.chat_response_contract import MultimodalImage
        from app.services.media_validation import MediaValidationError, validate_image_bytes

        images: list[MultimodalImage] = []
        for asset_uuid in asset_uuids:
            try:
                payload = self.get_asset_file(case_uuid, asset_uuid)
            except (CaseAssetNotFoundError, CaseAssetValidationError):
                continue
            try:
                validated = validate_image_bytes(
                    payload.content,
                    filename=payload.filename,
                    claimed_type=payload.media_type,
                    max_bytes=get_settings().case_asset_max_upload_bytes,
                )
            except MediaValidationError:
                continue
            images.append(
                MultimodalImage(
                    filename=validated.filename,
                    mime_type=validated.mime_type,
                    content=validated.content,
                )
            )
        return images

    def upload_document(
        self,
        case_uuid: str,
        *,
        filename: str | None,
        content: bytes,
        mime_type: str | None = None,
        uploaded_by: str | None = None,
        source: CaseAssetSource | str = "api",
        asset_metadata: dict | None = None,
        commit: bool = True,
        allow_duplicate: bool = False,
    ) -> CaseAssetUploadResponse:
        """Persist an uploaded_document asset (metadata + local file bytes).

        ``commit`` is a legitimate composition option. ``commit=False`` leaves
        the outer transaction with the caller; see ``_store_uploaded_file``.
        """
        return self._store_uploaded_file(
            case_uuid,
            category="uploaded_document",
            filename=filename,
            content=content,
            mime_type=mime_type,
            uploaded_by=uploaded_by,
            source=source,
            asset_metadata=asset_metadata,
            commit=commit,
            allow_duplicate=allow_duplicate,
        )

    def create_asset(
        self,
        case_uuid: str,
        *,
        category: CaseAssetCategory,
        filename: str | None = None,
        content: bytes | None = None,
        mime_type: str | None = None,
        uploaded_by: str | None = None,
        source: CaseAssetSource | str = "api",
        asset_metadata: dict | None = None,
        commit: bool = True,
        allow_duplicate: bool = False,
    ) -> CaseAssetUploadResponse:
        """Create an asset. Only uploaded_document accepts file bodies via public create."""
        if category in PLACEHOLDER_ASSET_CATEGORIES:
            raise CaseAssetCategoryNotExecutableError(category)
        if category != "uploaded_document":
            raise CaseAssetValidationError(f"Unsupported asset category: {category}")
        if content is None:
            raise CaseAssetValidationError("uploaded_document requires file content.")
        return self.upload_document(
            case_uuid,
            filename=filename,
            content=content,
            mime_type=mime_type,
            uploaded_by=uploaded_by,
            source=source,
            asset_metadata=asset_metadata,
            commit=commit,
            allow_duplicate=allow_duplicate,
        )

    def store_system_generated_file(
        self,
        case_uuid: str,
        *,
        category: CaseAssetCategory,
        filename: str,
        content: bytes,
        mime_type: str = "application/pdf",
        uploaded_by: str | None = None,
        source: CaseAssetSource | str = "export",
        asset_metadata: dict | None = None,
        report_version_id: int | None = None,
        report_version_number: int | None = None,
        draft_record_uuid: str | None = None,
        commit: bool = True,
    ) -> CaseAsset:
        """Store system-generated report, grievance, or export file bytes."""
        if category not in {"generated_report", "generated_grievance", "future_export"}:
            raise CaseAssetValidationError(
                f"store_system_generated_file does not support category={category}"
            )
        if not content:
            raise CaseAssetValidationError("Generated file content is empty.")
        case = self._require_case(case_uuid)
        asset_uuid = str(uuid4())
        safe_original = self._safe_filename(filename)
        stored_filename = f"{asset_uuid}_{safe_original}"
        try:
            UUID(case_uuid)
        except (ValueError, TypeError, AttributeError) as exc:
            raise CaseAssetValidationError("Invalid case identifier.") from exc
        case_dir = (CASE_ASSET_DIR / case_uuid).resolve()
        self._assert_path_inside_asset_root(case_dir)
        absolute_path = (case_dir / stored_filename).resolve()
        self._assert_path_inside_asset_root(absolute_path)
        case_dir.mkdir(parents=True, exist_ok=True)
        # A filesystem write is not part of the SQL transaction. Compensate
        # failures here and track caller-owned transactions until final commit.
        committed = False
        marker_path = None
        try:
            marker_path = write_generation_intent(
                case_dir,
                case_uuid=case_uuid,
                asset_uuid=asset_uuid,
                stored_filename=stored_filename,
                category=category,
            )
            absolute_path.write_bytes(content)
            digest = hashlib.sha256(content).hexdigest()
            relative_path = self._relative_storage_path(absolute_path)
            now = storage_now()
            row = CaseAsset(
                asset_uuid=asset_uuid,
                case_id=case.id,
                case_uuid=case_uuid,
                asset_category=category,
                original_filename=safe_original,
                stored_filename=stored_filename,
                stored_path=relative_path,
                mime_type=mime_type,
                file_size=len(content),
                sha256=digest,
                uploaded_by=uploaded_by or case.user_name,
                source=source,
                version_number=1,
                report_version_id=report_version_id,
                report_version_number=report_version_number,
                draft_record_uuid=draft_record_uuid,
                status="active",
                asset_metadata=asset_metadata,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
            case.updated_at = now
            if commit:
                self.db.commit()
                committed = True
                _remove_intent_marker(marker_path)
                self.db.refresh(row)
            else:
                self.db.flush()
                if isinstance(self.db, Session):
                    track_generated_file(self.db, absolute_path, marker_path)
            return row
        except Exception:
            # A refresh failure after a successful commit must NOT delete the
            # file: the committed DB row still points to it.
            if not committed:
                if commit:
                    try:
                        self.db.rollback()
                    except Exception:
                        _logger.exception("generated_asset_db_rollback_failed")
                if marker_path is not None:
                    _discard_generated_pair(absolute_path, marker_path)
            raise

    def resolve_upload_refs_for_context(
        self,
        case_uuid: str,
        upload_refs: list[str] | None,
    ) -> list[dict]:
        """Resolve upload_refs (asset UUIDs or legacy refs) into context dicts.

        Assets belonging to another case are rejected and never loaded.
        """
        if not upload_refs:
            return []
        resolved: list[dict] = []
        for ref in upload_refs:
            if not ref:
                continue
            row = (
                self.db.query(CaseAsset)
                .filter(
                    CaseAsset.case_uuid == case_uuid,
                    CaseAsset.asset_uuid == ref,
                )
                .first()
            )
            if row is not None:
                resolved.append(self.to_context_dict(row))
                continue
            # Only ownership-check UUID-shaped refs; legacy string refs stay legacy.
            if CaseAssetService._looks_like_asset_uuid(ref):
                foreign = (
                    self.db.query(CaseAsset)
                    .filter(CaseAsset.asset_uuid == ref)
                    .first()
                )
                if foreign is not None and foreign.case_uuid != case_uuid:
                    resolved.append(
                        {
                            "ref": ref,
                            "asset_uuid": None,
                            "rejected": True,
                            "reason": "asset_not_on_case",
                        }
                    )
                    continue
            resolved.append({"file_id": ref, "ref": ref, "asset_uuid": None})
        return resolved

    def assets_for_case_context(self, case_uuid: str) -> list[dict]:
        """Active uploaded_document assets as analysis/follow-up context dicts."""
        rows = (
            self.db.query(CaseAsset)
            .filter(
                CaseAsset.case_uuid == case_uuid,
                CaseAsset.asset_category == "uploaded_document",
                CaseAsset.status == "active",
            )
            .order_by(CaseAsset.created_at.asc(), CaseAsset.id.asc())
            .all()
        )
        return [self.to_context_dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Serialization helpers
    # ------------------------------------------------------------------

    @staticmethod
    def to_metadata(row: CaseAsset) -> CaseAssetMetadata:
        return CaseAssetMetadata(
            asset_uuid=row.asset_uuid,
            case_uuid=row.case_uuid,
            asset_category=row.asset_category,  # type: ignore[arg-type]
            original_filename=row.original_filename,
            stored_filename=row.stored_filename,
            stored_path=row.stored_path,
            mime_type=row.mime_type,
            file_size=row.file_size,
            sha256=row.sha256,
            uploaded_by=row.uploaded_by,
            source=row.source,
            version_number=row.version_number or 1,
            parent_asset_uuid=row.parent_asset_uuid,
            report_version_id=row.report_version_id,
            report_version_number=row.report_version_number,
            draft_record_uuid=row.draft_record_uuid,
            status=row.status,  # type: ignore[arg-type]
            asset_metadata=row.asset_metadata,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def to_context_dict(self, row: CaseAsset) -> dict:
        """Shape compatible with CaseService uploaded_files context."""
        raw_meta = getattr(row, "asset_metadata", None)
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        extracted = str(meta.get("extracted_text") or "").strip()
        extractable = meta.get("text_extractable")
        if not extracted and extractable is not False:
            extracted = self._extract_row_text(row)
        payload = {
            "asset_uuid": row.asset_uuid,
            "file_id": row.asset_uuid,
            "ref": row.asset_uuid,
            "filename": row.original_filename,
            "original_filename": row.original_filename,
            "stored_filename": row.stored_filename,
            "stored_path": row.stored_path,
            "mime_type": row.mime_type,
            "file_size": row.file_size,
            "sha256": row.sha256,
            "asset_category": row.asset_category,
            "source": row.source,
            "uploaded_by": row.uploaded_by,
            "version_number": row.version_number,
            "status": row.status,
        }
        if extracted:
            payload["extracted_text"] = extracted
            payload["text_extractable"] = True
        elif extractable is False or str(row.mime_type or "").lower() == "application/pdf":
            payload["text_extractable"] = False
        return payload

    def _extract_row_text(self, row: CaseAsset) -> str:
        mime = str(row.mime_type or "").lower()
        name = str(row.original_filename or "").lower()
        if mime not in {"application/pdf", "text/plain", "text/markdown"} and not name.endswith(
            (".pdf", ".txt", ".md")
        ):
            return ""
        try:
            path = self._resolve_asset_file_path(row)
            content = path.read_bytes()
        except Exception:
            return ""
        from app.services.document_text import extract_supported_document_text

        text, _status = extract_supported_document_text(
            content,
            mime_type=row.mime_type,
            filename=row.original_filename,
        )
        return text

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    @staticmethod
    def _looks_like_asset_uuid(value: str) -> bool:
        text = str(value or "").strip()
        if len(text) != 36:
            return False
        parts = text.split("-")
        if len(parts) != 5:
            return False
        return all(part and all(ch in "0123456789abcdefABCDEF" for ch in part) for part in parts)

    def _require_case(self, case_uuid: str) -> GrievanceCase:
        case = (
            self.db.query(GrievanceCase)
            .filter(GrievanceCase.case_uuid == case_uuid)
            .first()
        )
        if case is None:
            raise CaseNotFoundError(case_uuid)
        return case

    def stage_uploaded_document(
        self,
        case_uuid: str,
        *,
        filename: str | None,
        content: bytes,
        mime_type: str | None = None,
        asset_metadata: dict | None = None,
        category: CaseAssetCategory = "uploaded_document",
    ) -> StagedCaseUpload:
        """Write upload bytes for a known case UUID. Does not query or lock rows.

        Safe to call before the case row exists. Caller must persist or clean up.
        """
        if not content:
            raise CaseAssetValidationError("Uploaded file is empty.")
        if len(content) > get_settings().case_asset_max_upload_bytes:
            raise CaseAssetValidationError(
                f"File exceeds maximum size of {get_settings().case_asset_max_upload_bytes} bytes."
            )

        from app.services.document_text import (
            extract_supported_document_text,
            looks_like_pdf,
        )

        safe_original = self._safe_filename(filename)
        resolved_mime = mime_type
        meta = dict(asset_metadata) if isinstance(asset_metadata, dict) else {}
        if looks_like_pdf(content):
            extracted, status = extract_supported_document_text(
                content,
                mime_type="application/pdf",
                filename=safe_original,
            )
            resolved_mime = "application/pdf"
            if extracted:
                meta["extracted_text"] = extracted
                meta["text_extractable"] = True
            else:
                meta["text_extractable"] = False
                if status == "empty":
                    meta["extraction_note"] = "no_extractable_text"
        elif str(mime_type or "").lower() in {
            "text/plain",
            "text/markdown",
        } or safe_original.lower().endswith((".txt", ".md")):
            extracted, status = extract_supported_document_text(
                content,
                mime_type=mime_type,
                filename=safe_original,
            )
            if extracted:
                meta["extracted_text"] = extracted
                meta["text_extractable"] = True
            elif status == "unreadable":
                raise CaseAssetValidationError("Text attachments must be valid UTF-8.")

        asset_uuid = str(uuid4())
        stored_filename = f"{asset_uuid}_{safe_original}"
        try:
            UUID(case_uuid)
        except (ValueError, TypeError, AttributeError) as exc:
            raise CaseAssetValidationError("Invalid case identifier.") from exc
        case_dir = (CASE_ASSET_DIR / case_uuid).resolve()
        self._assert_path_inside_asset_root(case_dir)
        absolute_path = (case_dir / stored_filename).resolve()
        self._assert_path_inside_asset_root(absolute_path)
        case_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(content).hexdigest()
        try:
            absolute_path.write_bytes(content)
        except OSError:
            self._assert_path_inside_asset_root(absolute_path)
            absolute_path.unlink(missing_ok=True)
            raise
        return StagedCaseUpload(
            asset_uuid=asset_uuid,
            original_filename=safe_original,
            stored_filename=stored_filename,
            stored_path=self._relative_storage_path(absolute_path),
            absolute_path=str(absolute_path),
            mime_type=resolved_mime,
            sha256=digest,
            file_size=len(content),
            asset_metadata=meta,
            category=category,
        )

    def persist_staged_upload(
        self,
        case_uuid: str,
        staged: StagedCaseUpload,
        *,
        uploaded_by: str | None = None,
        source: CaseAssetSource | str = "api",
        commit: bool = True,
        allow_duplicate: bool = False,
    ) -> CaseAssetUploadResponse:
        """Insert asset metadata for a file that is already on disk. Database only.

        Evidence metadata, the domain-event row, and Case Memory projection
        are one unit of work. Projection failure is visible: this method
        raises so the caller cannot observe a persisted asset with a missing
        Case Memory evidence projection.

        Transaction ownership
        ---------------------
        ``commit=True``: this service owns commit and rollback of the unit.
        ``commit=False``: the caller owns the outer transaction. This unit
        runs in a SAVEPOINT so projection failure rolls back only the asset
        / event / projection work, not unrelated caller-owned rows.
        """
        try:
            case = case_repository.require_active_case(self.db, case_uuid)
            if not commit:
                self.db.flush()
                with self.db.begin_nested():
                    return self._persist_staged_upload_unit(
                        case,
                        staged,
                        uploaded_by=uploaded_by,
                        source=source,
                        allow_duplicate=allow_duplicate,
                    )
            result = self._persist_staged_upload_unit(
                case,
                staged,
                uploaded_by=uploaded_by,
                source=source,
                allow_duplicate=allow_duplicate,
            )
            self.db.commit()
            return result
        except Exception as exc:
            if commit:
                self.db.rollback()
                if isinstance(exc, (CaseNotFoundError, CaseTerminalError)):
                    Path(staged.absolute_path).unlink(missing_ok=True)
            raise

    def _persist_staged_upload_unit(
        self,
        case: GrievanceCase,
        staged: StagedCaseUpload,
        *,
        uploaded_by: str | None,
        source: CaseAssetSource | str,
        allow_duplicate: bool,
    ) -> CaseAssetUploadResponse:
        if not allow_duplicate:
            duplicate = (
                self.db.query(CaseAsset)
                .filter(
                    CaseAsset.case_id == case.id,
                    CaseAsset.sha256 == staged.sha256,
                    CaseAsset.status == "active",
                )
                .first()
            )
            if duplicate is not None and isinstance(duplicate, CaseAsset):
                raise CaseAssetDuplicateError(
                    "This file is already attached to the case.",
                    existing_asset_uuid=duplicate.asset_uuid,
                    filename=duplicate.original_filename or "upload.bin",
                )

        now = storage_now()
        meta = dict(staged.asset_metadata or {})
        row = CaseAsset(
            asset_uuid=staged.asset_uuid,
            case_id=case.id,
            case_uuid=case.case_uuid,
            asset_category=staged.category,
            original_filename=staged.original_filename,
            stored_filename=staged.stored_filename,
            stored_path=staged.stored_path,
            mime_type=staged.mime_type,
            file_size=staged.file_size,
            sha256=staged.sha256,
            uploaded_by=uploaded_by or case.user_name,
            source=source,
            version_number=1,
            status="active",
            asset_metadata=meta,
            created_at=now,
            updated_at=now,
        )
        self.db.add(row)
        case.updated_at = now
        is_management_response = bool(
            meta.get("management_response")
            or meta.get("document_role") == "management_response"
            or "management response" in staged.original_filename.lower()
        )
        event_type = (
            "management_response_uploaded"
            if is_management_response
            else "files_uploaded"
        )
        title = (
            "Management response uploaded"
            if is_management_response
            else "Evidence uploaded"
        )
        self.db.add(
            CaseTimelineEventRecord(
                event_uuid=str(uuid4()),
                case_id=case.id,
                case_uuid=case.case_uuid,
                event_type=event_type,
                event_timestamp=now,
                title=title,
                details=staged.original_filename,
                upload_refs=[staged.asset_uuid],
                created_at=now,
            )
        )
        from app.services.case_memory_service import CaseMemoryService

        CaseMemoryService(self.db).record_evidence(
            case.case_uuid,
            asset_uuid=staged.asset_uuid,
            filename=staged.original_filename,
            management_response=is_management_response,
            summary=staged.original_filename,
            commit=False,
        )
        self.db.flush()
        return CaseAssetUploadResponse(
            case_uuid=case.case_uuid,
            asset=self.to_metadata(row),
        )

    def _store_uploaded_file(
        self,
        case_uuid: str,
        *,
        category: CaseAssetCategory,
        filename: str | None,
        content: bytes,
        mime_type: str | None,
        uploaded_by: str | None,
        source: CaseAssetSource | str,
        asset_metadata: dict | None,
        commit: bool,
        allow_duplicate: bool = False,
    ) -> CaseAssetUploadResponse:
        """Combined path for non-conversion callers. Conversion stages files
        before the locked DB transaction and persists separately.

        ``commit=True``: this method owns the DB unit. Failure rolls back the
        owned transaction, removes the staged file written here, and
        propagates the original error.

        ``commit=False``: the caller owns the outer transaction. Persistence
        uses the SAVEPOINT in ``persist_staged_upload``. Failure does not
        roll back caller-owned work; only the staged file for this upload is
        removed.
        """
        staged = None
        try:
            try:
                UUID(case_uuid)
            except (ValueError, TypeError, AttributeError) as exc:
                raise CaseAssetValidationError("Invalid case identifier.") from exc
            case_repository.require_active_case(self.db, case_uuid)
            staged = self.stage_uploaded_document(
                case_uuid,
                filename=filename,
                content=content,
                mime_type=mime_type,
                asset_metadata=asset_metadata,
                category=category,
            )
            return self.persist_staged_upload(
                case_uuid,
                staged,
                uploaded_by=uploaded_by,
                source=source,
                commit=commit,
                allow_duplicate=allow_duplicate,
            )
        except Exception:
            if commit:
                self.db.rollback()
            if staged is not None:
                Path(staged.absolute_path).unlink(missing_ok=True)
            raise

    @staticmethod
    def _safe_filename(filename: str | None) -> str:
        raw = (filename or "upload.bin").strip().replace("\\", "/").split("/")[-1]
        if not raw or raw in {".", ".."}:
            raw = "upload.bin"
        cleaned = _UNSAFE_FILENAME_RE.sub("_", raw).strip(" ._")
        if not cleaned:
            cleaned = "upload.bin"
        if len(cleaned) > _MAX_FILENAME_LEN:
            stem = Path(cleaned).stem[: _MAX_FILENAME_LEN - 20]
            suffix = Path(cleaned).suffix[:20]
            cleaned = f"{stem}{suffix}"
        return cleaned

    @staticmethod
    def _disposition_filename(filename: str | None) -> str:
        cleaned = CaseAssetService._safe_filename(filename)
        return cleaned.replace('"', "").replace("\r", "").replace("\n", "")

    def _resolve_asset_file_path(self, row: CaseAsset) -> Path:
        """Resolve the on-disk file from server-owned case UUID + stored name.

        ``stored_path`` is never opened. Path separators in ``stored_filename``
        are stripped to a basename so traversal cannot leave the case directory.
        """
        case_dir = (CASE_ASSET_DIR / row.case_uuid).resolve()
        self._assert_path_inside_asset_root(case_dir)
        raw_name = (row.stored_filename or "").replace("\\", "/")
        stored_name = Path(raw_name).name
        if not stored_name or stored_name in {".", ".."}:
            raise CaseAssetNotFoundError(row.asset_uuid)
        candidate = (case_dir / stored_name).resolve()
        try:
            candidate.relative_to(case_dir)
        except ValueError as exc:
            raise CaseAssetNotFoundError(row.asset_uuid) from exc
        self._assert_path_inside_asset_root(candidate)
        return candidate

    @staticmethod
    def _assert_path_inside_asset_root(path: Path) -> None:
        root = CASE_ASSET_DIR.resolve()
        try:
            path.resolve().relative_to(root)
        except ValueError as exc:
            raise CaseAssetValidationError(
                "Refusing to store asset outside CASE_ASSET_DIR."
            ) from exc

    @staticmethod
    def _relative_storage_path(absolute_path: Path) -> str:
        try:
            return str(absolute_path.resolve().relative_to(PROJECT_ROOT.resolve()))
        except ValueError:
            return str(absolute_path)
