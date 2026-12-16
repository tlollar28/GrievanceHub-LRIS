from abc import ABC, abstractmethod

from app.services.source_eligibility import evidence_predicates

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.database.models import SourceChunk, SourceDocument
from app.services.vector_search import (
    PgVectorSearchBackend,
    default_vector_search_backend,
    embedding_compatibility_predicates,
)


class BaseProvider(ABC):
    """Shared base for vector-search knowledge providers."""

    name = ""
    source_type = ""

    def __init__(
        self,
        vector_backend: PgVectorSearchBackend | None = None,
    ) -> None:
        self._vector_backend = vector_backend or default_vector_search_backend()

    @abstractmethod
    def search(
        self,
        db: Session,
        query_embedding,
        limit=5,
        *,
        authorization=None,
    ) -> list[tuple]:
        """
        Return list of (SourceChunk, cosine_distance) tuples ordered by
        ascending distance (best match first).
        """
        pass

    @staticmethod
    def _authorization_predicates(authorization) -> list:
        """Translate trusted scope into SQL predicates.

        When authorization is omitted, providers fail closed to global corpus
        only so legacy callers cannot accidentally scan organization-owned rows.

        Implemented as a staticmethod so helpers (for example indexed-source-type
        discovery) can reuse the same predicates without instantiating the
        abstract BaseProvider — required on Python 3.14+.
        """
        if authorization is None:
            return [SourceDocument.organization_id.is_(None)]

        if (
            getattr(authorization, "is_admin", False)
            and getattr(authorization, "allow_all_organizations", False)
        ):
            return []

        predicates = []
        if getattr(authorization, "allow_global_sources", False):
            predicates.append(SourceDocument.organization_id.is_(None))
        allowed_orgs = getattr(authorization, "allowed_organization_ids", None) or ()
        if allowed_orgs:
            predicates.append(
                SourceDocument.organization_id.in_(sorted(allowed_orgs))
            )
        if not predicates:
            # Explicit empty scope: match nothing.
            predicates.append(SourceDocument.id.is_(None))
        return predicates

    def _eligible_chunk_ids_selectable(self, authorization=None):
        """PostgreSQL authorization/metadata allowlist for this source type."""

        statement = (
            select(SourceChunk.id)
            .select_from(SourceChunk)
            .join(SourceDocument)
            .where(
                SourceDocument.source_type == self.source_type,
                *evidence_predicates(authorization),
            )
        )
        predicates = self._authorization_predicates(authorization)
        if len(predicates) == 1:
            statement = statement.where(predicates[0])
        elif predicates:
            statement = statement.where(or_(*predicates))
        return statement

    def vector_search(
        self,
        db: Session,
        query_embedding,
        limit=5,
        *,
        authorization=None,
    ) -> list[tuple]:
        eligible_ids = self._eligible_chunk_ids_selectable(authorization)
        hits = self._vector_backend.ranked_hits_selectable(
            query_embedding,
            allowed_source_chunk_ids=eligible_ids,
            limit=limit,
        ).subquery("vector_hits")
        rows = (
            db.query(SourceChunk, hits.c.raw_vector_distance)
            .options(joinedload(SourceChunk.source_document))
            .join(hits, SourceChunk.id == hits.c.source_chunk_id)
            .order_by(hits.c.raw_vector_distance.asc(), SourceChunk.id.asc())
            .all()
        )
        return [(chunk, float(dist)) for chunk, dist in rows]
