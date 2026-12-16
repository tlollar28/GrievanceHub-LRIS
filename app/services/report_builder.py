from datetime import datetime, timezone

from app.retrieval_config import (
    MIN_KEY_AUTHORITY_RELEVANCE_SCORE,
    REPORT_BRAND,
    REPORT_TITLE,
)
from app.schemas.report_schema import GrievanceHubReport
from app.services.narrative_generator import NarrativeGenerator


class ReportBuilder:
    KEY_CONTRACT_ROLES = {
        "union_supporting",
        "procedural_requirement",
        "information_right",
        "timeline_requirement",
    }

    ROLE_TITLES = {
        "union_supporting": "Union-Supporting Authority",
        "procedural_requirement": "Procedural Requirement",
        "information_right": "Information Right",
        "remedy_support": "Remedy Support",
        "timeline_requirement": "Timeline Requirement",
        "management_limiting": "Management-Limiting Authority",
        "background_only": "Background Authority",
    }

    MATCHING_TEMPLATES_NOTICE = (
        "Grievance template matching is not yet available. "
        "Templates will be suggested in a future release once template storage is connected."
    )

    @staticmethod
    def _normalize_role(authority: dict) -> str:
        role = str(authority.get("role") or "").strip().lower()

        if role:
            return role

        authority_type = str(authority.get("authority_type") or "").strip().lower()

        legacy_map = {
            "union-supporting": "union_supporting",
            "union supporting": "union_supporting",
            "procedural": "procedural_requirement",
            "information right": "information_right",
            "remedy": "remedy_support",
            "timeline": "timeline_requirement",
            "management-limiting": "management_limiting",
            "management limiting": "management_limiting",
            "management-adverse": "management_limiting",
            "management adverse": "management_limiting",
            "background": "background_only",
            "weak": "background_only",
        }

        return legacy_map.get(authority_type, "background_only")

    @staticmethod
    def _authority_to_report_item(authority: dict) -> dict:
        role = ReportBuilder._normalize_role(authority)
        from app.services.authority_reconciliation import natural_authority_role

        metadata = authority.get("retrieval_metadata") or authority.get("authority_metadata") or {}
        evidence_role = (
            authority.get("evidence_role")
            or metadata.get("evidence_role")
        )
        source_document_id = authority.get("source_document_id")
        if source_document_id is None:
            chunk = authority.get("chunk")
            source_document_id = getattr(chunk, "source_document_id", None)
        source_chunk_id = authority.get("source_chunk_id")
        if source_chunk_id is None:
            chunk = authority.get("chunk")
            source_chunk_id = getattr(chunk, "id", None)

        return {
            "article_or_section": authority.get("article_or_section", "Unknown"),
            "issue": authority.get("legal_issue", ""),
            "role": role,
            "role_title": ReportBuilder.ROLE_TITLES.get(
                role,
                "Background Authority",
            ),
            "why_relevant": authority.get("why_it_matters", ""),
            "direct_quote": authority.get("direct_quote", ""),
            "relevance_score": authority.get("relevance_score"),
            "keyword_overlap": authority.get("keyword_overlap"),
            "citation": {
                "document_name": authority.get("document_name", ""),
                "document_type": authority.get("document_type", ""),
                "page": authority.get("page"),
                "chunk": authority.get("chunk_index"),
                "source_id": authority.get("source_id"),
                "source_document_id": source_document_id,
                "source_chunk_id": source_chunk_id,
                "authority_role": natural_authority_role(
                    role=role,
                    evidence_role=evidence_role,
                    document_type=authority.get("document_type"),
                ),
            },
            "provenance": {
                "generator": "report_builder",
                "inputs": ["ranked_authorities"],
                "authority_keys": [
                    "|".join(
                        [
                            str(authority.get("article_or_section", "")),
                            str(authority.get("document_name", "")),
                            str(authority.get("page", "")),
                            str(authority.get("chunk_index", "")),
                        ]
                    )
                ],
            },
        }

    @staticmethod
    def _deduplicate(items: list[dict]) -> list[dict]:
        seen = set()
        unique = []

        for item in items:
            citation = item.get("citation", {})

            key = (
                str(item.get("article_or_section", "")).strip().lower(),
                str(item.get("direct_quote", "")).strip().lower(),
                str(citation.get("document_name", "")).strip().lower(),
                citation.get("page"),
                citation.get("chunk"),
            )

            if key in seen:
                continue

            seen.add(key)
            unique.append(item)

        return unique

    @staticmethod
    def _group_authorities(ranked_authorities: list[dict]) -> dict[str, list[dict]]:
        groups = {
            "union_supporting": [],
            "procedural_requirement": [],
            "information_right": [],
            "remedy_support": [],
            "timeline_requirement": [],
            "management_limiting": [],
            "background_only": [],
        }

        for authority in ranked_authorities:
            role = ReportBuilder._normalize_role(authority)

            if role == "irrelevant":
                continue

            if role not in groups:
                role = "background_only"

            groups[role].append(
                ReportBuilder._authority_to_report_item(authority)
            )

        for role, items in groups.items():
            groups[role] = ReportBuilder._deduplicate(items)

        return groups

    @staticmethod
    def _build_key_contract_issues(groups: dict[str, list[dict]]) -> list[dict]:
        key_items = []

        for role in ReportBuilder.KEY_CONTRACT_ROLES:
            for item in groups.get(role, []):
                score = item.get("relevance_score") or 0
                if score >= MIN_KEY_AUTHORITY_RELEVANCE_SCORE:
                    key_items.append(item)

        return ReportBuilder._deduplicate(key_items)

    @staticmethod
    def _public_authority_item(item: dict) -> dict:
        """Omit ranker diagnostics from steward-facing report items."""
        public = dict(item)
        public.pop("relevance_score", None)
        public.pop("keyword_overlap", None)
        public.pop("provenance", None)
        return public

    @staticmethod
    def _steward_text(value: object) -> str:
        text = " ".join(str(value or "").split()).strip()
        lowered = text.casefold()
        if (
            "analyze this issue on its own authority" in lowered
            or "mandatory retrieval obligation" in lowered
            or "does the indexed corpus contain" in lowered
        ):
            return ""
        text = text.replace("steward-named ", "")
        text = text.replace("the steward explicitly named this provision", "")
        return " ".join(text.split()).strip(" .")

    @staticmethod
    def _string_list(value: object) -> list[str]:
        raw = value if isinstance(value, list) else [value]
        result: list[str] = []
        for item in raw:
            cleaned = ReportBuilder._steward_text(item)
            if cleaned and cleaned not in result:
                result.append(cleaned)
        return result

    @staticmethod
    def _research_finding(disposition: object) -> str:
        return {
            "authority_found": "Relevant indexed authority was identified.",
            "authority_found_but_limiting": (
                "The indexed authority identified for this issue is limiting or adverse."
            ),
            "authority_found_but_not_applicable": (
                "Indexed authority was reviewed but does not clearly apply to the known facts."
            ),
            "insufficient_facts": (
                "More facts are needed before the authority can be applied reliably."
            ),
            "authority_not_found_in_indexed_corpus": (
                "No governing authority for this issue was found in the indexed sources."
            ),
        }.get(str(disposition or ""), "")

    @staticmethod
    def _build_detailed_issues(
        legal_issues: dict,
        ranked_authorities: list[dict],
        known_facts: list[str],
    ) -> list[dict]:
        analyses = [
            item
            for item in (legal_issues.get("issue_analyses") or [])
            if isinstance(item, dict)
        ]
        if not analyses:
            analyses = [
                {
                    "issue": legal_issues.get("primary_issue") or "Case assessment",
                    "known_facts": known_facts,
                    "unresolved_questions": legal_issues.get("missing_facts") or [],
                }
            ]

        detailed: list[dict] = []
        for index, analysis in enumerate(analyses):
            heading = ReportBuilder._steward_text(
                analysis.get("issue") or f"Issue {index + 1}"
            )
            if not heading:
                continue
            authority_labels = ReportBuilder._string_list(
                analysis.get("applicable_authority")
            )
            heading_tokens = {
                token
                for token in heading.casefold().split()
                if len(token) >= 5
            }
            for authority in ranked_authorities:
                authority_issue = str(authority.get("legal_issue") or "").casefold()
                if heading_tokens and not any(
                    token in authority_issue for token in heading_tokens
                ):
                    continue
                article = ReportBuilder._steward_text(
                    authority.get("article_or_section")
                )
                document = ReportBuilder._steward_text(authority.get("document_name"))
                label = f"{article} — {document}".strip(" —")
                if label and label not in authority_labels:
                    authority_labels.append(label)

            unresolved = [
                item
                for item in ReportBuilder._string_list(
                    analysis.get("unresolved_questions")
                )
                if not any(
                    phrase in item.casefold()
                    for phrase in (
                        "indexed corpus",
                        "research query",
                        "retrieve",
                        "mandatory",
                    )
                )
            ]
            relevant_facts = ReportBuilder._string_list(
                analysis.get("known_facts")
            )
            if not relevant_facts and index == 0:
                relevant_facts = ReportBuilder._string_list(known_facts)
            application = ReportBuilder._steward_text(analysis.get("effect"))
            consequence = ReportBuilder._steward_text(
                analysis.get("practical_consequence")
            )
            if consequence and consequence.casefold() not in application.casefold():
                application = " ".join(part for part in (application, consequence) if part)

            detailed.append(
                {
                    "heading": heading,
                    "issue": heading,
                    "relevant_facts": relevant_facts,
                    "governing_authorities": authority_labels,
                    "application_to_facts": application,
                    "union_position": ReportBuilder._steward_text(
                        analysis.get("union_support")
                    ),
                    "management_limiting_authority": ReportBuilder._string_list(
                        analysis.get("management_limiting")
                    ),
                    "unresolved_facts": unresolved,
                    "research_finding": ReportBuilder._research_finding(
                        analysis.get("research_disposition")
                    ),
                }
            )
        return detailed

    @staticmethod
    def _citation_index(authority_groups: dict[str, list[dict]]) -> list[dict]:
        citations: list[dict] = []
        seen: set[tuple] = set()
        for role in (
            "union_supporting",
            "procedural_requirement",
            "information_right",
            "timeline_requirement",
            "remedy_support",
            "management_limiting",
            "background_only",
        ):
            for item in authority_groups.get(role, []):
                citation = item.get("citation") or {}
                key = (
                    citation.get("source_document_id")
                    or str(citation.get("document_name") or "").casefold(),
                    citation.get("source_chunk_id")
                    or (
                        citation.get("page"),
                        citation.get("chunk"),
                    ),
                    str(item.get("article_or_section") or "").casefold(),
                )
                if key in seen:
                    continue
                seen.add(key)
                citations.append(ReportBuilder._public_authority_item(item))
        return citations

    @staticmethod
    def _concise_grievance_framework(
        dispute_frame: str,
        legal_issues: dict,
        question: str,
    ) -> str:
        issue_labels = ReportBuilder._string_list(
            [
                item.get("issue")
                for item in (legal_issues.get("issue_analyses") or [])
                if isinstance(item, dict)
            ]
        )
        if not issue_labels:
            issue_labels = ReportBuilder._string_list(
                [
                    legal_issues.get("primary_issue"),
                    *(legal_issues.get("secondary_issues") or []),
                ]
            )
        frame = ReportBuilder._steward_text(dispute_frame or question)
        parts = []
        if frame:
            parts.append(f"Case framework: {frame}")
        if issue_labels:
            parts.append(
                "Issue statement: Determine whether the known management actions "
                "violated the governing authority for "
                + "; ".join(issue_labels[:8])
                + "."
            )
        return " ".join(parts)

    @staticmethod
    def _relevant_templates(issue_analysis: dict | None) -> list:
        from app.services.authority_reconciliation import relevant_grievance_templates

        issue_analysis = issue_analysis or {}
        types = list(issue_analysis.get("issue_categories") or [])
        for item in issue_analysis.get("discovered_issues") or []:
            if isinstance(item, dict) and item.get("issue_type"):
                types.append(str(item["issue_type"]))
        return relevant_grievance_templates([], types)

    @staticmethod
    def _dispute_frame(issue_analysis: dict | None, question: str) -> str:
        from app.services.dispute_frame import dispute_frame_to_sentence

        issue_analysis = issue_analysis or {}
        sentence = dispute_frame_to_sentence(issue_analysis.get("dispute_frame"))
        if sentence:
            return sentence
        primary = str(issue_analysis.get("primary_issue") or "").strip()
        if primary and not primary.startswith("{") and "'actor'" not in primary:
            return primary
        cleaned = str(question or "").strip()
        if cleaned.startswith("{") or "'actor'" in cleaned:
            return ""
        return cleaned

    @staticmethod
    def build_report(
        question: str,
        legal_issues: dict,
        evidence_items: list[dict],
        ranked_authorities: list[dict],
        case_context: dict | None = None,
        issue_analysis: dict | None = None,
        known_facts: list[str] | None = None,
        retrieval_gaps: dict | None = None,
    ) -> dict:
        authority_groups = ReportBuilder._group_authorities(ranked_authorities)
        case_context = case_context or {}
        known_facts = known_facts or []
        retrieval_gaps = retrieval_gaps or {}
        from app.services.issue_coverage import (
            attach_research_dispositions,
            ensure_issue_analyses_cover_discovered,
        )

        legal_issues = ensure_issue_analyses_cover_discovered(
            dict(legal_issues or {}),
            (issue_analysis or {}).get("discovered_issues"),
            attach_research_dispositions(
                (issue_analysis or {}).get("discovered_issues"),
                ranked_authorities,
                (legal_issues or {}).get("issue_analyses"),
            ),
        )
        dispute_frame = ReportBuilder._dispute_frame(issue_analysis, question)

        selected_source_types = sorted(
            {
                str(item.get("document_type", "")).upper()
                for item in ranked_authorities
                if item.get("document_type")
            }
        )

        key_contract_issues = ReportBuilder._build_key_contract_issues(authority_groups)

        quick_assessment = NarrativeGenerator.build_quick_assessment(
            question=question,
            legal_issues=legal_issues,
            authority_groups=authority_groups,
            evidence_items=evidence_items,
            known_facts=known_facts,
            retrieval_gaps=retrieval_gaps,
        )

        recommended_remedy = NarrativeGenerator.build_recommended_remedy(
            legal_issues=legal_issues,
            authority_groups=authority_groups,
            evidence_items=evidence_items,
        )

        strategic_tips = NarrativeGenerator.build_strategic_tips(
            legal_issues=legal_issues,
            authority_groups=authority_groups,
            issue_analysis=issue_analysis,
            retrieval_gaps=retrieval_gaps,
        )

        limitations = NarrativeGenerator.build_limitations(
            legal_issues=legal_issues,
            issue_analysis=issue_analysis,
            retrieval_gaps=retrieval_gaps,
            known_facts=known_facts,
        )
        evidence_to_gather = list(limitations.pop("evidence_needed", None) or [])

        source_references = NarrativeGenerator.build_source_references(
            ranked_authorities=ranked_authorities,
            issue_analysis=issue_analysis,
            retrieval_gaps=retrieval_gaps,
        )

        grievance_framework = ReportBuilder._concise_grievance_framework(
            dispute_frame,
            legal_issues,
            question,
        )

        report_payload = {
            "report_title": REPORT_TITLE,
            "brand": REPORT_BRAND,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "case_information": {
                "case_id": case_context.get("case_id"),
                "internal_case_uuid": case_context.get("internal_case_uuid"),
                "case_title": case_context.get("case_title"),
                "user_name": case_context.get("user_name"),
                "local_number": case_context.get("local_number"),
            },
            "research_draft_notice": (
                "This analysis is a research starting point. Review its citations "
                "and factual assumptions; GrievanceHub assists but does not replace "
                "professional or union judgment."
            ),
            "your_question": (
                str(case_context.get("steward_issue") or "").strip()
                or question
            ),
            "quick_assessment": quick_assessment,
            "secondary_issues": legal_issues.get("secondary_issues") or [],
            "key_contract_violations": [
                ReportBuilder._public_authority_item(item) for item in key_contract_issues
            ],
            "union_supporting_authority": [
                ReportBuilder._public_authority_item(item)
                for item in authority_groups["union_supporting"]
            ],
            "procedural_requirements": [
                ReportBuilder._public_authority_item(item)
                for item in authority_groups["procedural_requirement"]
            ],
            "information_rights": [
                ReportBuilder._public_authority_item(item)
                for item in authority_groups["information_right"]
            ],
            "timeline_requirements": [
                ReportBuilder._public_authority_item(item)
                for item in authority_groups["timeline_requirement"]
            ],
            "remedy_authority": [
                ReportBuilder._public_authority_item(item)
                for item in authority_groups["remedy_support"]
            ],
            "management_limiting_authority": [
                ReportBuilder._public_authority_item(item)
                for item in authority_groups["management_limiting"]
            ],
            "background_authority": [
                ReportBuilder._public_authority_item(item)
                for item in authority_groups["background_only"]
            ],
            "supporting_evidence": evidence_items,
            "recommended_remedy": recommended_remedy,
            "detailed_analysis": {
                "grievance_framework": grievance_framework,
                "issues": ReportBuilder._build_detailed_issues(
                    legal_issues,
                    ranked_authorities,
                    known_facts,
                ),
                "evidence_to_gather": evidence_to_gather,
                "strategic_tips": [
                    {
                        key: value
                        for key, value in tip.items()
                        if key != "provenance"
                    }
                    if isinstance(tip, dict)
                    else tip
                    for tip in strategic_tips
                ],
            },
            "matching_grievance_templates": ReportBuilder._relevant_templates(
                issue_analysis
            ),
            "matching_grievance_templates_notice": ReportBuilder.MATCHING_TEMPLATES_NOTICE,
            "limitations": limitations,
            "source_references": source_references,
            "supporting_authority_citations": ReportBuilder._citation_index(
                authority_groups
            ),
            "source_summary": {
                "selected_source_types": selected_source_types,
                "ranked_authorities_count": len(ranked_authorities),
                "evidence_items_count": len(evidence_items),
                "union_supporting_count": len(authority_groups["union_supporting"]),
                "procedural_requirement_count": len(
                    authority_groups["procedural_requirement"]
                ),
                "information_right_count": len(authority_groups["information_right"]),
                "remedy_support_count": len(authority_groups["remedy_support"]),
                "timeline_requirement_count": len(
                    authority_groups["timeline_requirement"]
                ),
                "management_limiting_count": len(
                    authority_groups["management_limiting"]
                ),
            },
        }

        validated = GrievanceHubReport.model_validate(report_payload)
        return validated.model_dump(mode="json", exclude_none=True)
