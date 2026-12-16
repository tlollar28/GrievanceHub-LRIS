from app.services.source_operation_result import SourceFailureCode, SourceOperationFailure
import hashlib
import shutil
from urllib.parse import urlsplit
from uuid import UUID
from app.services.source_file_storage import source_file_version, existing_source_content_matches
from pathlib import Path
from app.services.source_acquisition import download_source, extract_source_archive

from sqlalchemy.orm import Session

from app.database.models import SourceDocument
from app.settings import PROJECT_ROOT


SOURCE_DIR = PROJECT_ROOT / "data" / "sources"


class SourceSyncService:
    @staticmethod
    def calculate_sha256(file_path: Path):
        sha256 = hashlib.sha256()

        with file_path.open("rb") as file:
            for block in iter(lambda: file.read(8192), b""):
                sha256.update(block)

        return sha256.hexdigest()

    @staticmethod
    def get_local_folder_for_source(source_type: str):
        folder_map = {
            "CONTRACT": PROJECT_ROOT / "uploads" / "contract",
            "ELM": PROJECT_ROOT / "uploads" / "elm",
            "CIM": PROJECT_ROOT / "uploads" / "cim",
            "LMOU": PROJECT_ROOT / "uploads" / "lmou",
            "ARBITRATION": PROJECT_ROOT / "uploads" / "arbitration",
            "STEP4": PROJECT_ROOT / "uploads" / "step4",
            "MOU": PROJECT_ROOT / "uploads" / "mou",
            "SUPERVISOR_MANUAL": PROJECT_ROOT / "uploads" / "supervisor_manual",
        }

        return folder_map.get(source_type.upper())

    @staticmethod
    def _update_synced_file(source: SourceDocument, final_path: Path, file_hash: str):
        """Update file provenance and invalidate processing only when it changed."""
        path_changed = source.local_path != str(final_path)
        content_changed = source.sha256 != file_hash

        source.local_path = str(final_path)
        source.sha256 = file_hash

        if path_changed or content_changed:
            source.processing_status = "pending"
            source.processing_error = "Source content changed; processing required."

    @staticmethod
    def _resolve_local_pdf(
        source: SourceDocument,
        local_pdfs: list[Path],
    ) -> Path | None:
        """Choose from the acquisition folder, never from a stored snapshot."""
        def named(filename):
            matches = [candidate for candidate in local_pdfs
                       if candidate.name.casefold() == Path(str(filename)).name.casefold()]
            return matches[0] if len(matches) == 1 else None

        metadata = source.document_metadata if isinstance(getattr(source, "document_metadata", None), dict) else {}
        if metadata.get("local_filename"):
            # Explicit selection must not silently fall back to another file.
            return named(metadata["local_filename"])
        if source.local_path:
            configured = Path(source.local_path)
            exact = [candidate for candidate in local_pdfs if candidate.resolve() == configured.resolve()]
            if exact:
                return exact[0] if len(exact) == 1 else None
            # A generated content.pdf snapshot is not an explicit import choice.
            try:
                UUID(configured.parent.name)
                private_snapshot = configured.name.casefold() == "content.pdf"
            except ValueError:
                private_snapshot = False
            if not private_snapshot:
                return named(configured.name)
        return local_pdfs[0] if len(local_pdfs) == 1 else None

    @staticmethod
    def sync_source(db: Session, source_id: int):
        source = (
            db.query(SourceDocument)
            .filter(SourceDocument.id == source_id)
            .first()
        )

        if source is None:
            return SourceOperationFailure({"error": "Source not found."}, SourceFailureCode.NOT_FOUND, 'Source not found.')

        SOURCE_DIR.mkdir(parents=True, exist_ok=True)

        local_folder = SourceSyncService.get_local_folder_for_source(
            source.source_type
        )

        metadata = source.document_metadata if isinstance(getattr(source, "document_metadata", None), dict) else {}
        if local_folder and metadata.get("local_filename") and not local_folder.is_dir():
            return SourceOperationFailure({"error": "Configured local acquisition folder is unavailable.", "source_id": source.id}, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')
        if local_folder and local_folder.exists():
            local_pdfs = sorted(
                local_folder.glob("*.pdf"),
                key=lambda path: path.name.casefold(),
            )

            if not local_pdfs and metadata.get("local_filename"):
                return SourceOperationFailure({"error": "Selected local PDF not found.", "source_id": source.id}, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')
            if local_pdfs:
                final_path = SourceSyncService._resolve_local_pdf(
                    source,
                    local_pdfs,
                )
                if final_path is None:
                    return SourceOperationFailure({
                        "error": (
                            ("Multiple local PDFs found; " if len(local_pdfs) > 1 else "Selected local PDF not found; ")
                            + "configure local_path or document_metadata.local_filename for this source."
                        ),
                        "source_id": source.id,
                        "source_type": source.source_type,
                        "available_files": [path.name for path in local_pdfs],
                    }, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')

                file_hash = SourceSyncService.calculate_sha256(final_path)
                try:
                    unchanged = existing_source_content_matches(source, file_hash)
                except ValueError as error:
                    return SourceOperationFailure({"error": str(error)}, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')
                if unchanged:
                    return {"message": "Using existing local PDF.", "id": source.id,
                            "name": source.name, "source_type": source.source_type,
                            "local_path": source.local_path, "sha256": source.sha256}
                acquisition_filename = final_path.name
                with source_file_version(SOURCE_DIR) as version:
                    staged = version.directory / "local.part"
                    shutil.copyfile(final_path, staged)
                    if SourceSyncService.calculate_sha256(staged) != file_hash:
                        raise ValueError("Source changed while copying.")
                    final_path = version.publish(staged)
                    SourceSyncService._update_synced_file(source, final_path, file_hash)
                    metadata = source.document_metadata if isinstance(getattr(source, "document_metadata", None), dict) else {}
                    source.document_metadata = {**metadata, "local_filename": acquisition_filename}
                    version.commit(db)
                    db.refresh(source)

                return {
                    "message": "Using existing local PDF.",
                    "id": source.id,
                    "name": source.name,
                    "source_type": source.source_type,
                    "local_path": source.local_path,
                    "sha256": source.sha256,
                }

        if not source.download_url:
            return SourceOperationFailure({
                "error": "No local PDF found and no download URL exists.",
                "source_id": source.id,
                "name": source.name,
                "source_type": source.source_type,
                "expected_folder": str(local_folder) if local_folder else None,
            }, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')

        with source_file_version(SOURCE_DIR) as version:
            filename = "download.zip" if Path(urlsplit(source.download_url).path).suffix.lower() == ".zip" else "download.pdf"
            download_path = version.directory / filename

            download_source(source.download_url, download_path)

            final_path = download_path

            if download_path.suffix.lower() == ".zip":
                extract_dir = version.directory / "extracted"
                extract_dir.mkdir(parents=True, exist_ok=True)

                extract_source_archive(download_path, extract_dir)

                pdf_files = list(extract_dir.rglob("*.pdf"))

                if not pdf_files:
                    return SourceOperationFailure({
                        "error": "ZIP downloaded successfully but no PDFs were found."
                    }, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')

                final_path = pdf_files[0]

            file_hash = SourceSyncService.calculate_sha256(final_path)
            try:
                unchanged = existing_source_content_matches(source, file_hash)
            except ValueError as error:
                return SourceOperationFailure({"error": str(error)}, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')
            if unchanged:
                # Leaving the staging scope removes the unused download/archive.
                return {"message": "Source unchanged; existing source version preserved.",
                        "id": source.id, "name": source.name, "source_type": source.source_type,
                        "local_path": source.local_path, "sha256": source.sha256}
            final_path = version.publish(final_path)

            SourceSyncService._update_synced_file(source, final_path, file_hash)

            version.commit(db)
            db.refresh(source)

        return {
            "message": "Source synced successfully. Now run /sources/{id}/process.",
            "id": source.id,
            "name": source.name,
            "source_type": source.source_type,
            "local_path": source.local_path,
            "sha256": source.sha256,
        }
