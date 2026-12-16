"""Deterministic named-article retrieval obligations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, joinedload

from app.database.models import SourceChunk, SourceDocument
from app.services.providers.base_provider import BaseProvider
from app.services.vector_search import embedding_compatibility_predicates
from app.services.relevance_utils import RetrievedChunk


NAMED_AUTHORITY_SOURCE_TYPES = frozenset({"CONTRACT", "CIM", "ELM", "LMOU"})
_MAX_CHUNKS_PER_PROVISION = 4

_EXPLICIT_ARTICLE_RE = re.compile(
    r"\b(?:article|art\.?)\s+(\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)
_SECTION_RE = re.compile(
    r"\bsection\s+(\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)
_BARE_PROVISION_RE = re.compile(r"\b(\d+\.\d+(?:\.\d+)*)\b")


@dataclass(frozen=True)
class NamedProvision:
    raw: str
    number: str
    label: str
    kind: str = "article"


@dataclass(frozen=True)
class NamedAuthorityHit:
    provision: NamedProvision
    retrieved: RetrievedChunk
    source_type: str


@dataclass
class NamedAuthorityResult:
    hits: list[NamedAuthorityHit]
    gaps: list[dict[str, str]]

    @property
    def found_numbers(self) -> set[str]:
        return {hit.provision.number for hit in self.hits}


def extract_named_provisions(text: str) -> list[NamedProvision]:
    """Detect explicit article/section references. Bare 16.1 only in article context."""
    source = str(text or "")
    if not source.strip():
        return []

    found: dict[str, NamedProvision] = {}

    def _add(number: str, raw: str, kind: str) -> None:
        cleaned = number.strip().strip(".")
        if not cleaned:
            return
        key = cleaned.lower()
        if key in found:
            return
        label = f"Article {cleaned}" if kind == "article" else f"Section {cleaned}"
        found[key] = NamedProvision(
            raw=raw.strip(),
            number=cleaned,
            label=label,
            kind=kind,
        )

    for match in _EXPLICIT_ARTICLE_RE.finditer(source):
        _add(match.group(1), match.group(0), "article")
    for match in _SECTION_RE.finditer(source):
        _add(match.group(1), match.group(0), "section")

    has_article_context = bool(found) or bool(
        re.search(r"\b(?:article|art\.?|articles)\b", source, re.IGNORECASE)
    )
    if has_article_context:
        for match in _BARE_PROVISION_RE.finditer(source):
            _add(match.group(1), match.group(0), "article")

    return list(found.values())


def _text_patterns(provision: NamedProvision) -> list[str]:
    """ILIKE patterns that require article/section context. Never a bare number."""
    number = provision.number
    patterns = [
        f"%article {number}%",
        f"%art. {number}%",
        f"%art {number}%",
        f"%section {number}%",
    ]
    if "." in number:
        major, minor = number.split(".", 1)
        patterns.extend(
            [
                f"%article {major} section {minor}%",
                f"%article {major}, section {minor}%",
                f"%art. {major} section {minor}%",
            ]
        )
    return patterns


def chunk_mentions_provision(
    haystack: str,
    provision: NamedProvision,
    *,
    short_fields: Sequence[str] = (),
) -> bool:
    """True only when the provision is named with article/section context."""
    number = provision.number.lower()
    for raw in short_fields:
        label = str(raw or "").strip().lower()
        if not label:
            continue
        if label == number or label == f"article {number}" or label == f"section {number}":
            return True
        if "." in number:
            major, minor = number.split(".", 1)
            if label == f"article {major}" and any(
                str(other or "").strip().lower() in {minor, f"section {minor}"}
                for other in short_fields
            ):
                return True
    text = str(haystack or "")
    if not text.strip():
        return False
    escaped = re.escape(provision.number)
    if re.search(
        rf"\b(?:article|art\.?|section)\s+{escaped}\b",
        text,
        re.IGNORECASE,
    ):
        return True
    if "." not in provision.number:
        return False
    major, minor = provision.number.split(".", 1)
    return bool(
        re.search(
            rf"\b(?:article|art\.?)\s+{re.escape(major)}\b"
            rf".{{0,400}}\bsection\s+{re.escape(minor)}\b",
            text,
            re.IGNORECASE | re.DOTALL,
        )
    )


def retrieve_named_provisions(
    db: Session,
    provisions: Sequence[NamedProvision],
    authorization,
    *,
    source_types: Iterable[str] = NAMED_AUTHORITY_SOURCE_TYPES,
    limit_per_provision: int = _MAX_CHUNKS_PER_PROVISION,
) -> NamedAuthorityResult:
    """Direct metadata/text retrieval. Does not invent missing provisions."""
    hits: list[NamedAuthorityHit] = []
    gaps: list[dict[str, str]] = []
    if not provisions:
        return NamedAuthorityResult(hits=[], gaps=[])

    eligible_types = [
        str(item).upper()
        for item in source_types
        if str(item).upper() in NAMED_AUTHORITY_SOURCE_TYPES
    ]
    if not eligible_types:
        for provision in provisions:
            gaps.append(
                {
                    "provision": provision.label,
                    "number": provision.number,
                    "reason": "named_provision_not_in_indexed_corpus",
                }
            )
        return NamedAuthorityResult(hits=[], gaps=gaps)

    predicates = BaseProvider._authorization_predicates(authorization)
    processing = and_(
        SourceDocument.is_current.is_(True),
        *embedding_compatibility_predicates(),
        or_(
            and_(
                SourceDocument.processing_status == "completed",
                SourceDocument.processed_sha256.isnot(None),
                or_(
                    SourceDocument.sha256.is_(None),
                    SourceDocument.processed_sha256 == SourceDocument.sha256,
                ),
            ),
            and_(
                SourceDocument.processing_status == "pending",
                SourceDocument.processed_sha256.is_(None),
                SourceDocument.processing_error.is_(None),
                SourceDocument.sha256.isnot(None),
            ),
        ),
    )

    for provision in provisions:
        number = provision.number
        number_lower = number.lower()
        text_filters = [
            SourceChunk.text.ilike(pattern) for pattern in _text_patterns(provision)
        ]
        metadata_filters = []
        if SourceChunk.section_label is not None:
            for pattern in _text_patterns(provision):
                metadata_filters.append(SourceChunk.section_label.ilike(pattern))
            metadata_filters.append(
                SourceChunk.section_label.ilike(f"%article {number}%")
            )
        # JSON metadata is optional; skip if the dialect cannot compare it.
        try:
            metadata_filters.append(
                func.lower(
                    func.coalesce(SourceChunk.chunk_metadata["article"].as_string(), "")
                ).like(f"%{number_lower}%")
            )
            metadata_filters.append(
                func.lower(
                    func.coalesce(SourceChunk.chunk_metadata["section"].as_string(), "")
                ).like(f"%{number_lower}%")
            )
        except Exception:
            pass

        query = (
            db.query(SourceChunk)
            .options(joinedload(SourceChunk.source_document))
            .join(SourceDocument, SourceDocument.id == SourceChunk.source_document_id)
            .filter(
                SourceDocument.source_type.in_(eligible_types),
                processing,
                or_(*(text_filters + metadata_filters)),
            )
        )
        if len(predicates) == 1:
            query = query.filter(predicates[0])
        elif predicates:
            query = query.filter(or_(*predicates))

        try:
            rows = query.limit(max(limit_per_provision * 3, limit_per_provision)).all()
        except Exception:
            fallback = (
                db.query(SourceChunk)
                .options(joinedload(SourceChunk.source_document))
                .join(
                    SourceDocument,
                    SourceDocument.id == SourceChunk.source_document_id,
                )
                .filter(
                    SourceDocument.source_type.in_(eligible_types),
                    processing,
                    or_(*text_filters),
                )
            )
            if len(predicates) == 1:
                fallback = fallback.filter(predicates[0])
            elif predicates:
                fallback = fallback.filter(or_(*predicates))
            rows = fallback.limit(
                max(limit_per_provision * 3, limit_per_provision)
            ).all()
        matched: list[SourceChunk] = []
        for chunk in rows:
            haystack = " ".join(
                [
                    chunk.text or "",
                    chunk.section_label or "",
                    str((chunk.chunk_metadata or {}).get("article") or ""),
                    str((chunk.chunk_metadata or {}).get("section") or ""),
                ]
            )
            metadata = chunk.chunk_metadata if isinstance(chunk.chunk_metadata, dict) else {}
            if not chunk_mentions_provision(
                haystack,
                provision,
                short_fields=(
                    chunk.section_label or "",
                    str(metadata.get("article") or ""),
                    str(metadata.get("section") or ""),
                ),
            ):
                continue
            matched.append(chunk)
            if len(matched) >= limit_per_provision:
                break

        if not matched:
            gaps.append(
                {
                    "provision": provision.label,
                    "number": provision.number,
                    "reason": "named_provision_not_in_indexed_corpus",
                }
            )
            continue

        for chunk in matched:
            retrieved = RetrievedChunk(
                chunk=chunk,
                best_embedding_distance=0.35,
                matched_query_count=1,
                combined_score=0.55,
                retrieval_metadata={
                    "named_authority_obligation": True,
                    "named_provision": provision.label,
                    "retrieval_relationship": "named_authority",
                    "matched_issue_ids": ["named_authority"],
                },
            )
            source_type = str(
                getattr(chunk.source_document, "source_type", "") or ""
            ).upper()
            hits.append(
                NamedAuthorityHit(
                    provision=provision,
                    retrieved=retrieved,
                    source_type=source_type,
                )
            )

    return NamedAuthorityResult(hits=hits, gaps=gaps)


def named_gaps_payload(result: NamedAuthorityResult) -> list[dict[str, Any]]:
    return list(result.gaps)
