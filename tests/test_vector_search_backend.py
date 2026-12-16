"""VectorSearchBackend contract and allowlist isolation tests."""

from __future__ import annotations

from sqlalchemy import select

from app.database.models import SourceChunk
from app.services.retrieval.contract_agent import ContractAgent
from app.services.retrieval.models import RetrievalRequest
from app.services.vector_search import (
    PGVECTOR_BACKEND_ID,
    PgVectorSearchBackend,
    VectorSearchHit,
    default_vector_search_backend,
)
from tests.test_retrieval_agents import AUTH, EMBEDDING, StubSession, _validated


def test_default_backend_is_pgvector():
    backend = default_vector_search_backend()
    assert isinstance(backend, PgVectorSearchBackend)
    assert backend.backend_id == PGVECTOR_BACKEND_ID


def test_empty_allowlist_returns_no_hits_without_executing_sql():
    session = StubSession([{"source_chunk_id": 1, "raw_vector_distance": 0.01}])
    hits = PgVectorSearchBackend().search(
        session,
        EMBEDDING,
        allowed_source_chunk_ids=(),
        limit=8,
    )
    assert hits == ()
    assert session.statements == []


def test_zero_limit_returns_no_hits_without_executing_sql():
    session = StubSession([{"source_chunk_id": 1, "raw_vector_distance": 0.01}])
    hits = PgVectorSearchBackend().search(
        session,
        EMBEDDING,
        allowed_source_chunk_ids=(11, 12),
        limit=0,
    )
    assert hits == ()
    assert session.statements == []


def test_search_sql_constrains_to_allowlist_and_does_not_select_star():
    session = StubSession(
        [
            {"source_chunk_id": 11, "raw_vector_distance": 0.1},
            {"source_chunk_id": 12, "raw_vector_distance": 0.2},
        ]
    )
    hits = PgVectorSearchBackend().search(
        session,
        EMBEDDING,
        allowed_source_chunk_ids=(11, 12, 13),
        limit=5,
    )
    assert len(session.statements) == 1
    sql = str(session.statements[0])
    assert "source_chunks.id IN" in sql
    assert "<=>" in sql or "cosine" in sql.lower()
    assert "source_chunks.text" not in sql.lower()
    assert [hit.source_chunk_id for hit in hits] == [11, 12]
    assert all(hit.backend_id == PGVECTOR_BACKEND_ID for hit in hits)


def test_search_drops_results_outside_the_allowlist():
    session = StubSession(
        [
            {"source_chunk_id": 11, "raw_vector_distance": 0.05},
            {"source_chunk_id": 99, "raw_vector_distance": 0.01},
        ]
    )
    hits = PgVectorSearchBackend().search(
        session,
        EMBEDDING,
        allowed_source_chunk_ids=(11, 12),
        limit=8,
    )
    assert [hit.source_chunk_id for hit in hits] == [11]
    assert all(isinstance(hit, VectorSearchHit) for hit in hits)


def test_malformed_or_non_positive_ids_are_ignored_before_search():
    session = StubSession([{"source_chunk_id": 5, "raw_vector_distance": 0.2}])
    hits = PgVectorSearchBackend().search(
        session,
        EMBEDDING,
        allowed_source_chunk_ids=(0, -3, 5, 5),
        limit=3,
    )
    assert [hit.source_chunk_id for hit in hits] == [5]
    assert len(session.statements) == 1


def test_ranked_hits_selectable_uses_subquery_allowlist_not_global_scan():
    allowlist = select(SourceChunk.id).where(SourceChunk.id.in_((7, 8, 9)))
    statement = PgVectorSearchBackend().ranked_hits_selectable(
        EMBEDDING,
        allowed_source_chunk_ids=allowlist,
        limit=4,
    )
    sql = str(statement)
    assert "source_chunks.id IN" in sql
    assert "organization_id" not in sql.lower()


def test_agent_candidate_sql_keeps_authorization_in_postgres_allowlist():
    statement = ContractAgent()._candidate_statement(
        _validated(RetrievalRequest(query="contract", domain="contract")),
        AUTH,
        EMBEDDING,
    )
    sql = str(statement)
    assert "vector_hits" in sql
    assert "source_documents.organization_id IS NULL" in sql
    assert "<=>" in sql or "cosine" in sql.lower()
