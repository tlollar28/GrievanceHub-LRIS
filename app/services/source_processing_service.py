from app.services.utc_time import storage_now
from app.services.source_operation_result import SourceFailureCode, SourceOperationFailure
from pathlib import Path
from datetime import datetime
import traceback
import hashlib
from io import BytesIO
from app.services.ai_execution import execution_scope

from pypdf import PdfReader
from sqlalchemy.orm import Session

from app.database.models import SourceDocument, SourceChunk
from app.services.embedding_service import EmbeddingService
from app.settings import get_settings


MAX_CHARS = 6000


def split_text(text: str, max_chars: int = MAX_CHARS):
    text = text.strip()

    if not text:
        return []

    chunks = []

    while len(text) > max_chars:
        split_at = text.rfind(" ", 0, max_chars)

        if split_at == -1:
            split_at = max_chars

        chunks.append(text[:split_at].strip())
        text = text[split_at:].strip()

    if text:
        chunks.append(text)

    return chunks


class SourceProcessingService:
    @staticmethod
    def process_source(db: Session, source_id: int):
        """
        Process a source PDF into embedded, searchable chunks.

        Responsibilities:
        - Read an official source document.
        - Split it into searchable chunks.
        - Create embeddings.
        - Store chunk metadata.
        - Track processing status.
        """

        source = (
            db.query(SourceDocument)
            .filter(SourceDocument.id == source_id)
            .with_for_update()
            .populate_existing()
            .first()
        )

        if source is None:
            return SourceOperationFailure({"error": "Source not found."}, SourceFailureCode.NOT_FOUND, 'Source not found.')

        if not source.local_path:
            return SourceOperationFailure({"error": "Source has not been downloaded yet."}, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')

        pdf_path = Path(source.local_path)

        if not pdf_path.exists():
            return SourceOperationFailure({"error": f"File not found: {pdf_path}"}, SourceFailureCode.NOT_READY, 'Source is not ready for this operation.')

        settings = get_settings()
        if settings.openai_embedding_dimensions != 1536:
            raise ValueError(
                "Source ingestion requires 1536 embedding dimensions "
                "until the vector-column schema is migrated."
            )

        processing_identity = (source.local_path, source.sha256)
        source.processing_status = "processing"
        source.processing_error = None
        db.commit()

        try:
            # Source first, then chunks: matches official Save lock ordering.
            source = db.query(SourceDocument).filter(SourceDocument.id == source_id).with_for_update().populate_existing().first()
            physical_bytes = Path(source.local_path).read_bytes()
            verified_hash = hashlib.sha256(physical_bytes).hexdigest()
            if not source.sha256 or verified_hash != source.sha256:
                raise ValueError("Source file hash mismatch; explicit reconciliation required.")
            # Parse the exact verified snapshot, never reopen mutable legacy bytes.
            reader = PdfReader(BytesIO(physical_bytes))

            db.query(SourceChunk).filter(
                SourceChunk.source_document_id == source.id
            ).delete()

            chunk_count = 0

            with execution_scope(settings, ingestion=True):
                for page_number, page in enumerate(reader.pages, start=1):
                    text = page.extract_text() or ""

                    paragraphs = [
                        p.strip()
                        for p in text.split("\n\n")
                        if p.strip()
                    ]

                    for paragraph in paragraphs:
                        for safe_text in split_text(paragraph):

                            # Ingestion and retrieval share configured embedding timeout and retry limits.
                            embedding = EmbeddingService.create_embedding(safe_text)
                            if len(embedding) != 1536:
                                raise ValueError(
                                    "Embedding provider returned a vector "
                                    "incompatible with Vector(1536)."
                                )

                            chunk = SourceChunk(
                                source_document_id=source.id,
                                chunk_index=chunk_count,
                                page_number=page_number,
                                text=safe_text,
                                chunk_metadata={
                                    "page": page_number,
                                    "chunking_strategy": "generic_pdf_v1",
                                    "source_type": source.source_type,
                                },
                                embedding=embedding,
                                embedding_model=settings.openai_embedding_model,
                                embedding_dimensions=len(embedding),
                            )

                            db.add(chunk)
                            chunk_count += 1

            source.processing_status = "completed"
            source.processed_at = storage_now()
            source.processed_sha256 = verified_hash
            source.processing_strategy = "generic_pdf_v1"

            db.commit()

            return {
                "message": "Source processed successfully.",
                "source_id": source.id,
                "pages": len(reader.pages),
                "chunks_created": chunk_count,
            }

        except Exception as e:
            db.rollback()

            source = (
                db.query(SourceDocument)
                .filter(SourceDocument.id == source_id)
                .with_for_update()
                .populate_existing()
                .first()
            )

            if (source and source.processing_status == "processing"
                    and (source.local_path, source.sha256) == processing_identity):
                source.processing_status = "failed"
                source.processing_error = str(e)
            db.commit()

            traceback.print_exc()

            return SourceOperationFailure({
                "error": str(e),
                "type": type(e).__name__,
            }, SourceFailureCode.PROCESSING_FAILED, 'Source processing failed.')
