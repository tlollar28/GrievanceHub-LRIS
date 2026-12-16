"""Shared SQL evidence policy for the existing local source-scope contract.

This is not user authentication. Omitted scope permits only global sources.
The legacy contract-index compatibility exception remains supported.
"""
from sqlalchemy import and_, false, or_

from app.database.models import SourceChunk, SourceDocument

CONTRACT_TYPES = frozenset({"CONTRACT", "CIM", "ELM", "LMOU"})
SOURCE_TYPES = CONTRACT_TYPES | {"SUPERVISOR_MANUAL", "ARBITRATION"}


def scope_predicate(authorization=None):
    if authorization is None:
        return SourceDocument.organization_id.is_(None)
    if authorization.is_admin and authorization.allow_all_organizations:
        return True
    scopes = []
    if authorization.allow_global_sources:
        scopes.append(SourceDocument.organization_id.is_(None))
    if authorization.allowed_organization_ids:
        scopes.append(SourceDocument.organization_id.in_(sorted(authorization.allowed_organization_ids)))
    return or_(*scopes) if scopes else false()


def processing_predicate():
    completed = and_(
        SourceDocument.processing_status == "completed",
        SourceDocument.processed_sha256.isnot(None),
        or_(SourceDocument.sha256.is_(None),
            SourceDocument.processed_sha256 == SourceDocument.sha256),
    )
    legacy = and_(
        SourceDocument.source_type.in_(sorted(CONTRACT_TYPES)),
        SourceDocument.processing_status == "pending",
        SourceDocument.processed_sha256.is_(None),
        SourceDocument.processing_error.is_(None),
        SourceDocument.sha256.isnot(None),
    )
    return or_(completed, legacy)


def document_state_predicates():
    return (
        SourceDocument.source_type.in_(sorted(SOURCE_TYPES)),
        SourceDocument.is_current.is_(True),
        processing_predicate(),
    )


def document_predicates(authorization=None):
    return (*document_state_predicates(), scope_predicate(authorization))


def evidence_predicates(authorization=None):
    from app.services.vector_search import embedding_compatibility_predicates
    return (*document_predicates(authorization),
            *embedding_compatibility_predicates(),
            SourceChunk.text != "")


def revalidate_saved_authorities(db, authorities):
    """Historical records remain readable, but fresh AI evidence must qualify now."""
    from app.services.relevance_utils import verify_quote_in_chunk
    ids = {item.get("source_chunk_id") for item in authorities if isinstance(item, dict)}
    ids = {value for value in ids if type(value) is int and value > 0}
    if not ids:
        return []
    chunks = db.query(SourceChunk).join(SourceDocument).filter(
        SourceChunk.id.in_(ids), *evidence_predicates()).all()
    by_id = {chunk.id: chunk for chunk in chunks}
    verified = []
    for item in authorities:
        if not isinstance(item, dict):
            continue
        chunk = by_id.get(item.get("source_chunk_id"))
        if chunk is None or not verify_quote_in_chunk(item.get("direct_quote", ""), chunk.text):
            continue
        identity = {"source_document_id": chunk.source_document_id,
                    "source_id": chunk.source_document.source_id,
                    "document_name": chunk.source_document.name,
                    "document_type": chunk.source_document.source_type,
                    "page": chunk.page_number}
        if any(item.get(key) is not None and str(item[key]) != str(value) for key, value in identity.items()):
            continue
        verified.append(item)
    return verified


def lock_current_evidence(db, provenance):
    """Case -> memory -> sorted documents -> sorted chunks, through commit.

    Source writers acquire document before chunk locks and never case locks.
    READ COMMITTED revalidation follows lock acquisition (including waiters).
    """
    document_ids = sorted({row["source_document_id"] for row in provenance})
    chunk_ids = sorted({row["source_chunk_id"] for row in provenance})
    db.query(SourceDocument).filter(SourceDocument.id.in_(document_ids)).order_by(
        SourceDocument.id).with_for_update(read=True).populate_existing().all()
    db.query(SourceChunk).filter(SourceChunk.id.in_(chunk_ids)).order_by(
        SourceChunk.id).with_for_update(read=True).populate_existing().all()
    return db.query(SourceChunk).join(SourceDocument).filter(
        SourceChunk.id.in_(chunk_ids), *evidence_predicates()).populate_existing().all()
