from app.services.relevance_utils import verify_quote_in_chunk


class EvidenceExtractor:
    @staticmethod
    def extract_evidence(
        question: str,
        ranked_authorities: list[dict],
        issue_analysis: dict | None = None,
    ) -> list[dict]:
        # Ranking already produced an exact, chunk-verified quotation and its
        # application. Reusing that grounded result avoids a second model pass
        # that previously re-summarized the same excerpts.
        evidence_items: list[dict] = []
        seen: set[tuple] = set()
        supporting_roles = {
            "union_supporting",
            "procedural_requirement",
            "information_right",
            "remedy_support",
            "timeline_requirement",
        }
        for authority in ranked_authorities:
            if str(authority.get("role") or "") not in supporting_roles:
                continue
            quote = str(authority.get("direct_quote") or "").strip()
            chunk = authority.get("chunk")
            chunk_text = str(getattr(chunk, "text", "") or "")
            if not verify_quote_in_chunk(quote, chunk_text):
                continue
            key = (
                authority.get("source_document_id")
                or authority.get("document_name"),
                authority.get("source_chunk_id")
                or (
                    authority.get("page"),
                    authority.get("chunk_index"),
                ),
                quote,
            )
            if key in seen:
                continue
            seen.add(key)
            evidence_items.append(
                {
                    "source_id": authority.get("source_id"),
                    "source_document_id": authority.get("source_document_id"),
                    "source_chunk_id": authority.get("source_chunk_id"),
                    "article_or_section": authority.get("article_or_section"),
                    "document_name": authority.get("document_name"),
                    "document_type": authority.get("document_type"),
                    "page": authority.get("page"),
                    "chunk": authority.get("chunk_index"),
                    "authority_role": authority.get("role"),
                    "direct_quote": quote,
                    "what_it_supports": authority.get("legal_issue") or "",
                    "how_to_use": authority.get("why_it_matters") or "",
                }
            )
        return evidence_items
