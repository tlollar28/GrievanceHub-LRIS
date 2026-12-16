from app.services.source_file_storage import source_file_version, existing_source_content_matches
from http.client import HTTPException
from app.services.source_acquisition import download_source

from sqlalchemy.orm import Session

from app.database.models import SourceDocument
from app.config import DATA_DIR


DOWNLOAD_DIR = DATA_DIR / "sources"
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


class SourceService:
    @staticmethod
    def download_source(db: Session, source_id: int):
        source = db.query(SourceDocument).filter(SourceDocument.id == source_id).first()

        if source is None:
            return {"error": "Source not found."}

        if not source.download_url:
            return {"error": "Source has no download URL."}

        with source_file_version(DOWNLOAD_DIR) as version:
            staged = version.directory / "download.part"
            try:
                acquired = download_source(source.download_url, staged)
            except (OSError, ValueError, HTTPException):
                # Transport errors must not disclose credentials, addresses or response bodies.
                return {"error": "Download failed."}
            sha256 = acquired.sha256
            try:
                unchanged = existing_source_content_matches(source, sha256)
            except ValueError as error:
                return {"error": str(error)}
            if unchanged:
                return {"message": "Download unchanged; existing source version preserved.",
                        "source_id": source.id, "file": source.local_path, "sha256": source.sha256,
                        "content_type": source.content_type, "final_url": source.final_url}
            destination = version.publish(staged)
            source.local_path = str(destination)
            source.sha256 = sha256
            source.final_url = acquired.final_url
            source.content_type = acquired.content_type

            source.processing_status = "pending"
            source.processing_error = "Source content changed; processing required."
            version.commit(db)
            db.refresh(source)

        return {
            "message": "Download complete.",
            "source_id": source.id,
            "file": str(destination),
            "sha256": sha256,
            "content_type": source.content_type,
            "final_url": source.final_url,
        }