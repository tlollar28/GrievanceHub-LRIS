
from app.services import authority_ranking_policy
import hashlib
import re

from app.services.relevance_utils import verify_quote_in_chunk


class CitationValidator:
    AUTHORITY_SECTION_KEYS = (
        "key_contract_violations",
        "union_supporting_authority",
        "management_limiting_authority",
        "procedural_requirements",
        "information_rights",
        "timeline_requirements",
        "remedy_authority",
        "background_authority",
    )

    @staticmethod
    def cited_chunk_ids(value):
        """Include IDs in nested report sections, not only ranked authorities."""
        if isinstance(value, dict):
            own = {value["source_chunk_id"]} if type(value.get("source_chunk_id")) is int else set()
            return own.union(*(CitationValidator.cited_chunk_ids(item) for item in value.values()))
        if isinstance(value, list):
            return set().union(*(CitationValidator.cited_chunk_ids(item) for item in value))
        return set()

    @staticmethod
    def official_quotes_match(value, chunks):
        """Resolve every quoted report field to the currently locked evidence."""
        if isinstance(value, list):
            return all(CitationValidator.official_quotes_match(item, chunks) for item in value)
        if not isinstance(value, dict):
            return True
        if value.get("direct_quote"):
            citation = value.get("citation") or value
            matches = []
            for chunk in chunks:
                identity = {"source_chunk_id": chunk.id, "source_document_id": chunk.source_document_id,
                            "source_id": chunk.source_document.source_id,
                            "document_name": chunk.source_document.name,
                            "page": chunk.page_number, "chunk": chunk.chunk_index}
                if citation.get("source_chunk_id") is None and not all(citation.get(k) is not None for k in ("document_name", "page", "chunk")):
                    continue
                if all(citation.get(k) is None or str(citation[k]) == str(v) for k, v in identity.items()):
                    matches.append(chunk)
            if len(matches) != 1 or not verify_quote_in_chunk(value["direct_quote"], matches[0].text):
                return False
        return all(CitationValidator.official_quotes_match(item, chunks) for item in value.values())

    @staticmethod
    def review_provenance(chunks):
        """Capture identities, revisions and labels from retrieved rows before review."""
        result = []
        for chunk in chunks:
            document = chunk.source_document
            label = chunk.section_label or authority_ranking_policy.article_from_text(chunk.text)
            result.append({
                "source_id": document.source_id, "source_document_id": document.id,
                "source_chunk_id": chunk.id, "document_name": document.name,
                "page": chunk.page_number, "chunk": chunk.chunk_index,
                "article_or_section": label, "version": document.version,
                "current": document.is_current, "document_sha256": document.sha256,
                "text_sha256": hashlib.sha256(chunk.text.encode()).hexdigest(),
            })
        return sorted(result, key=lambda row: row["source_chunk_id"])

    @staticmethod
    def official_labels_match(report: dict, ranked: list[dict]) -> bool:
        """Match numeric article and section claims to the identified retrieved authority."""

        by_location = {}
        for source in ranked:
            location = (source.get("document_name"), source.get("page"), source.get("chunk"))
            by_location.setdefault(location, []).append(source)
        for name in (*CitationValidator.AUTHORITY_SECTION_KEYS, "supporting_evidence", "ranked_authorities"):
            for item in report.get(name) or []:
                label = item.get("article_or_section") or ""
                claims = re.findall(r"\b(article|section)\s+(\d+(?:\.\d+)*[a-z]?)", label.casefold())
                if not claims:
                    continue
                cite = item.get("citation") or item
                location = (cite.get("document_name"), cite.get("page"), cite.get("chunk"))
                matches = [source for source in by_location.get(location, [])
                           if all(cite.get(k) is None or str(cite[k]) == str(source.get(k))
                                  for k in ("source_id", "source_document_id", "source_chunk_id"))]
                if len(matches) != 1:
                    return False
                source_label = (matches[0].get("article_or_section") or "").casefold()
                verified = re.findall(r"\b(article|section)\s+(\d+(?:\.\d+)*[a-z]?)", source_label)
                if not set(claims).issubset(verified):
                    return False
        return True

    @staticmethod
    def _find_authority_chunk(
        ranked_authorities: list[dict],
        citation: dict,
    ):
        """Resolve a citation to a ranked chunk without weakening supplied identity."""

        if not all(
            citation.get(field) is not None
            for field in ("document_name", "page", "chunk")
        ):
            return None

        for authority in ranked_authorities:
            if (
                authority.get("document_name") != citation["document_name"]
                or authority.get("page") != citation["page"]
                or authority.get("chunk_index") != citation["chunk"]
            ):
                continue

            chunk = authority.get("chunk")
            if chunk is None:
                continue

            if citation.get("source_id") is not None and (
                authority.get("source_id") is None
                or str(citation["source_id"]) != str(authority["source_id"])
            ):
                continue

            source_document_id = authority.get("source_document_id")
            if source_document_id is None:
                source_document_id = getattr(chunk, "source_document_id", None)
            source_chunk_id = authority.get("source_chunk_id")
            if source_chunk_id is None:
                source_chunk_id = getattr(chunk, "id", None)

            if citation.get("source_document_id") is not None and (
                source_document_id is None
                or str(citation["source_document_id"]) != str(source_document_id)
            ):
                continue
            if citation.get("source_chunk_id") is not None and (
                source_chunk_id is None
                or str(citation["source_chunk_id"]) != str(source_chunk_id)
            ):
                continue
            return chunk

        return None

    @staticmethod
    def _quote_is_grounded(quote: str, chunk) -> bool:
        """Check the complete quote, not just a matching prefix."""

        return verify_quote_in_chunk(quote, getattr(chunk, "text", "") or "")

    @staticmethod
    def validate_report(
        report: dict,
        evidence_items: list[dict],
        ranked_authorities: list[dict] | None = None,
    ) -> dict:
        ranked_authorities = ranked_authorities or []

        evidence_quotes = {
            item.get("direct_quote", "").strip()
            for item in evidence_items
            if item.get("direct_quote")
        }

        validation_notes = []

        if not evidence_items:
            validation_notes.append(
                "No supporting evidence items were extracted."
            )

        for item in evidence_items:
            quote = item.get("direct_quote", "")

            if not quote or not str(quote).strip():
                validation_notes.append(
                    "An evidence item is missing a direct quote."
                )

            if not item.get("document_name"):
                validation_notes.append(
                    "An evidence item is missing a document name."
                )

            if item.get("page") is None:
                validation_notes.append(
                    "An evidence item is missing a page number."
                )

            citation = {
                "document_name": item.get("document_name"),
                "page": item.get("page"),
                "chunk": item.get("chunk"),
                "source_id": item.get("source_id"),
                "source_document_id": item.get("source_document_id"),
                "source_chunk_id": item.get("source_chunk_id"),
            }
            chunk = CitationValidator._find_authority_chunk(
                ranked_authorities, citation
            )
            if chunk is None:
                validation_notes.append(
                    "An evidence item cites a source excerpt that was not retrieved."
                )
            elif quote and not CitationValidator._quote_is_grounded(quote, chunk):
                validation_notes.append(
                    "An evidence item contains a quote not grounded in the source excerpt."
                )

        for section_key in CitationValidator.AUTHORITY_SECTION_KEYS:
            for item in report.get(section_key, []):
                quote = item.get("direct_quote", "")
                citation = item.get("citation") or {}

                if not quote or not str(quote).strip():
                    validation_notes.append(
                        f"An authority item in {section_key} is missing a direct quote."
                    )

                chunk = CitationValidator._find_authority_chunk(
                    ranked_authorities, citation
                )
                if chunk is None:
                    validation_notes.append(
                        f"An authority item in {section_key} cites a source excerpt that was not retrieved."
                    )
                elif quote and not CitationValidator._quote_is_grounded(quote, chunk):
                    validation_notes.append(
                        f"A quote in {section_key} is not grounded in the source excerpt."
                    )

        report["citation_validation"] = {
            "status": "Passed" if not validation_notes else "Needs Review",
            "evidence_items_checked": len(evidence_items),
            "direct_quotes_found": len(evidence_quotes),
            "notes": validation_notes,
            "failure_classes": CitationValidator.classify_failure_notes(
                validation_notes
            ),
        }

        return report

    @staticmethod
    def classify_failure_notes(notes: list[str]) -> list[str]:
        """Map citation validation notes to recovery failure classes."""

        classes: list[str] = []
        for note in notes:
            text = str(note or "")
            lowered = text.casefold()
            if "no supporting evidence" in lowered:
                label = "insufficient_retrieval"
            elif "not grounded in the source excerpt" in lowered:
                label = "citation_quote_mismatch"
            elif "source excerpt that was not retrieved" in lowered:
                label = "citation_unknown_source"
            elif "missing a document name" in lowered:
                label = "citation_unknown_source"
            elif "missing a direct quote" in lowered:
                label = "citation_missing"
            elif "missing a page number" in lowered:
                label = "citation_missing"
            else:
                label = "unsupported_material_claim"
            if label not in classes:
                classes.append(label)
        return classes
