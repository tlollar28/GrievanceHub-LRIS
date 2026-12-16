"""Allowlist-first vector search abstraction.

PostgreSQL remains the metadata and authorization authority. A vector backend
may rank only SourceChunk identifiers that the caller already approved.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from sqlalchemy import Select, false, select
from sqlalchemy.orm import Session

from app.database.models import SourceChunk, SourceDocument
from app.settings import get_settings
from app.services.source_eligibility import document_state_predicates


VECTOR_STORAGE_DIMENSIONS = 1536


def embedding_compatibility_predicates():
    """SQL eligibility for the actual configured model and vector schema.

    A historical NULL model or dimension never matches. Fail closed when
    runtime settings disagree with the fixed Vector(1536) database column.
    """
    settings = get_settings()
    model = str(settings.openai_embedding_model).strip()
    dimensions = int(settings.openai_embedding_dimensions)
    if not model:
        raise ValueError("Embedding model must be configured for retrieval.")
    if dimensions != VECTOR_STORAGE_DIMENSIONS:
        raise ValueError(
            "Retrieval requires 1536 embedding dimensions until the "
            "stored vector schema is migrated."
        )
    return (
        SourceChunk.embedding.isnot(None),
        SourceChunk.embedding_model == model,
        SourceChunk.embedding_dimensions == dimensions,
    )


PGVECTOR_BACKEND_ID = "pgvector"
TURBOVEC_BACKEND_ID = "turbovec"


@dataclass(frozen=True)
class VectorSearchHit:
    source_chunk_id: int
    raw_distance: float
    backend_id: str = PGVECTOR_BACKEND_ID


class VectorSearchBackend(Protocol):
    """Search within an explicit SourceChunk allowlist.

    An empty allowlist must return no hits and must not search the global
    corpus. Results outside the allowlist are invalid.
    """

    backend_id: str

    def search(
        self,
        db: Session,
        query_embedding: Sequence[float],
        *,
        allowed_source_chunk_ids: Sequence[int],
        limit: int,
    ) -> tuple[VectorSearchHit, ...]:
        """Return ranked hits constrained to ``allowed_source_chunk_ids``."""
        ...


def normalized_allowlist(allowed_source_chunk_ids: Sequence[int]) -> tuple[int, ...]:
    """Drop non-positive and duplicate IDs while preserving first-seen order."""

    seen: set[int] = set()
    ordered: list[int] = []
    for value in allowed_source_chunk_ids:
        chunk_id = int(value)
        if chunk_id <= 0 or chunk_id in seen:
            continue
        seen.add(chunk_id)
        ordered.append(chunk_id)
    return tuple(ordered)


def _normalized_allowlist(allowed_source_chunk_ids: Sequence[int]) -> tuple[int, ...]:
    return normalized_allowlist(allowed_source_chunk_ids)


class PgVectorSearchBackend:
    """Rank caller-approved chunks by pgvector cosine distance."""

    backend_id = PGVECTOR_BACKEND_ID

    def ranked_hits_selectable(
        self,
        query_embedding: Sequence[float],
        *,
        allowed_source_chunk_ids: Sequence[int] | Select,
        limit: int,
    ) -> Select:
        """Return ID+distance SQL constrained to the caller-provided allowlist.

        Authorization/metadata filters belong in the allowlist, not here. The
        SourceDocument join is used only to preserve the current tie-break
        order: distance, source_id, page, chunk_index, chunk id.
        """
        distance = SourceChunk.embedding.cosine_distance(list(query_embedding))
        effective_limit = max(0, int(limit))
        if isinstance(allowed_source_chunk_ids, Select):
            id_filter = SourceChunk.id.in_(allowed_source_chunk_ids)
        else:
            allowed = _normalized_allowlist(allowed_source_chunk_ids)
            if not allowed or effective_limit <= 0:
                return (
                    select(
                        SourceChunk.id.label("source_chunk_id"),
                        distance.label("raw_vector_distance"),
                    )
                    .where(false())
                    .limit(0)
                )
            id_filter = SourceChunk.id.in_(allowed)
        return (
            select(
                SourceChunk.id.label("source_chunk_id"),
                distance.label("raw_vector_distance"),
            )
            .select_from(SourceChunk)
            .join(
                SourceDocument,
                SourceDocument.id == SourceChunk.source_document_id,
            )
            .where(
                id_filter,
                *embedding_compatibility_predicates(),
                *document_state_predicates(),
            )
            .order_by(
                distance.asc(),
                SourceDocument.source_id.asc(),
                SourceChunk.page_number.asc().nullslast(),
                SourceChunk.chunk_index.asc(),
                SourceChunk.id.asc(),
            )
            .limit(effective_limit)
        )

    def search(
        self,
        db: Session,
        query_embedding: Sequence[float],
        *,
        allowed_source_chunk_ids: Sequence[int],
        limit: int,
    ) -> tuple[VectorSearchHit, ...]:
        allowed = _normalized_allowlist(allowed_source_chunk_ids)
        if not allowed or int(limit) <= 0:
            return ()

        statement = self.ranked_hits_selectable(
            query_embedding,
            allowed_source_chunk_ids=allowed,
            limit=limit,
        )
        rows = db.execute(statement).mappings().all()
        hits: list[VectorSearchHit] = []
        for row in rows:
            chunk_id = int(row["source_chunk_id"])
            if chunk_id not in allowed:
                continue
            distance = float(row["raw_vector_distance"])
            hits.append(
                VectorSearchHit(
                    source_chunk_id=chunk_id,
                    raw_distance=distance,
                    backend_id=self.backend_id,
                )
            )
        return tuple(hits)


def default_vector_search_backend() -> PgVectorSearchBackend:
    """Return the default pgvector backend without runtime selection or failover."""

    return PgVectorSearchBackend()
