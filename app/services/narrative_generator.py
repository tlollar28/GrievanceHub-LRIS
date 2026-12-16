"""Grounded narrative sections for GrievanceHub Analysis Reports."""

from __future__ import annotations

from app.retrieval_config import MIN_KEY_AUTHORITY_RELEVANCE_SCORE


class NarrativeGenerator:
    PROVENANCE_NAME = "narrative_generator"

    @staticmethod
    def _provenance(inputs: list[str], authority_keys: list[str] | None = None) -> dict:
        return {
            "generator": NarrativeGenerator.PROVENANCE_NAME,
            "inputs": inputs,
            "authority_keys": authority_keys or [],
        }

    @staticmethod
    def _authority_key(item: dict) -> str:
        citation = item.get("citation") or {}
        return "|".join(
            [
                str(item.get("article_or_section", "")),
                str(citation.get("document_name", item.get("document_name", ""))),
                str(citation.get("page", item.get("page", ""))),
                str(citation.get("chunk", item.get("chunk", ""))),
            ]
        )

    @staticmethod
    def _format_cited_authority(item: dict) -> str:
        citation = item.get("citation") or {}
        doc = citation.get("document_name") or item.get("document_name") or "Source"
        section = item.get("article_or_section") or "Section unknown"
        page = citation.get("page") if citation.get("page") is not None else item.get("page")
        page_part = f", p. {page}" if page is not None else ""
        return f"{section} ({doc}{page_part})"

    @staticmethod
    def compute_confidence(
        ranked_authorities: list[dict],
        retrieval_gaps: dict | None,
        citation_status: str | None,
    ) -> str:
        retrieval_gaps = retrieval_gaps or {}
        strong = [
            a
            for a in ranked_authorities
            if (a.get("relevance_score") or 0) >= MIN_KEY_AUTHORITY_RELEVANCE_SCORE
        ]
        missing_sources = retrieval_gaps.get("missing_source_types") or []
        unresolved = retrieval_gaps.get("issues_without_supporting_authority") or []

        if citation_status == "Needs Review":
            return "Low"

        if strong and not missing_sources and not unresolved:
            return "High"

        if strong or ranked_authorities:
            return "Medium"

        return "Low"

    @staticmethod
    def build_quick_assessment(
        question: str,
        legal_issues: dict,
        authority_groups: dict[str, list[dict]],
        evidence_items: list[dict],
        known_facts: list[str] | None,
        retrieval_gaps: dict | None,
    ) -> dict:
        known_facts = known_facts or []
        retrieval_gaps = retrieval_gaps or {}
        key_roles = (
            "union_supporting",
            "procedural_requirement",
            "information_right",
            "timeline_requirement",
            "remedy_support",
        )
        cited_items: list[dict] = []
        for role in key_roles:
            cited_items.extend(authority_groups.get(role, [])[:3])

        cited_labels = [
            NarrativeGenerator._format_cited_authority(item) for item in cited_items[:6]
        ]

        primary = (legal_issues.get("primary_issue") or "").strip()
        summary_parts = []
        if primary:
            summary_parts.append(primary)
        elif question.strip():
            summary_parts.append(question.strip())

        if cited_labels:
            summary_parts.append(
                "Retrieved authorities include: " + "; ".join(cited_labels[:4]) + "."
            )
        elif not sum(len(authority_groups.get(r, [])) for r in key_roles):
            summary_parts.append(
                "The current research did not identify sufficiently reliable "
                "authority supporting a union theory on that point."
            )

        summary = " ".join(
            part if part.endswith((".", "!", "?")) else f"{part}."
            for part in summary_parts
            if str(part).strip()
        )

        grievability = legal_issues.get("grievability") or ""
        if str(grievability).strip().casefold() == "not enough information":
            grievability = ""

        why_bits = []
        if known_facts:
            why_bits.append(
                "Stated facts considered: " + "; ".join(known_facts[:5]) + "."
            )
        if retrieval_gaps and retrieval_gaps.get("missing_source_types"):
            labels = [
                {
                    "CONTRACT": "the National Agreement",
                    "CIM": "the Contract Interpretation Manual",
                    "ELM": "the Employee and Labor Relations Manual",
                    "LMOU": "the local memorandum of understanding",
                }.get(str(source_type).upper(), str(source_type))
                for source_type in retrieval_gaps["missing_source_types"]
            ]
            why_bits.append(
                "No authorities were retrieved from: " + ", ".join(labels) + "."
            )
        for topic in retrieval_gaps.get("authority_topics_unavailable_in_index") or []:
            if topic == "investigatory_union_representation":
                why_bits.append(
                    "Investigatory union-representation authority was requested but "
                    "not found in indexed CONTRACT/CIM/ELM sources."
                )
        for source in retrieval_gaps.get("unindexed_sources_requested") or []:
            why_bits.append(
                f"{source} was referenced but is not currently indexed."
            )

        from app.services.authority_reconciliation import sanitize_steward_text

        citation_status = None
        confidence = NarrativeGenerator.compute_confidence(
            ranked_authorities=[
                item
                for role_items in authority_groups.values()
                for item in role_items
            ],
            retrieval_gaps=retrieval_gaps,
            citation_status=citation_status,
        )

        return {
            "summary": sanitize_steward_text(summary),
            "grievability": grievability,
            "confidence": confidence,
            "why": sanitize_steward_text(" ".join(why_bits)),
            "cited_authorities": cited_labels,
            "provenance": NarrativeGenerator._provenance(
                ["question", "legal_issues", "authority_groups", "evidence_items"],
                [NarrativeGenerator._authority_key(i) for i in cited_items],
            ),
        }

    @staticmethod
    def build_grievance_framework(
        dispute_frame: str,
        legal_issues: dict,
        likely_violations: list[dict] | None,
        issue_analysis: dict | None = None,
        authority_groups: dict[str, list[dict]] | None = None,
        known_facts: list[str] | None = None,
        retrieval_gaps: dict | None = None,
    ) -> str:
        from app.services.dispute_frame import (
            contains_python_dict_syntax,
            dispute_frame_to_sentence,
        )

        issue_analysis = issue_analysis or {}
        authority_groups = authority_groups or {}
        retrieval_gaps = retrieval_gaps or {}
        known_facts = known_facts or []

        frame = dispute_frame_to_sentence(issue_analysis.get("dispute_frame"))
        if not frame:
            frame = (dispute_frame or legal_issues.get("primary_issue") or "").strip()
        if contains_python_dict_syntax(frame):
            frame = dispute_frame_to_sentence(issue_analysis.get("dispute_frame"))

        paragraphs: list[str] = []
        if frame:
            paragraphs.append(frame)

        fact_bits = [str(item).strip() for item in known_facts if str(item).strip()]
        if fact_bits:
            paragraphs.append(
                "Stated facts bearing on this analysis include: "
                + "; ".join(fact_bits[:8])
                + "."
            )

        issue_analyses = [
            item
            for item in (legal_issues.get("issue_analyses") or [])
            if isinstance(item, dict) and str(item.get("issue") or "").strip()
        ]
        if issue_analyses:
            for item in issue_analyses:
                parts = [str(item.get("issue") or "").strip().rstrip(".") + "."]
                facts = [
                    str(fact).strip()
                    for fact in (item.get("known_facts") or [])
                    if str(fact).strip()
                ]
                if facts:
                    parts.append("Relevant facts: " + "; ".join(facts[:4]) + ".")
                authority = str(item.get("applicable_authority") or "").strip()
                effect = str(item.get("effect") or "").strip()
                if authority:
                    parts.append(f"Retrieved authority: {authority.rstrip('.')}.")
                if effect:
                    parts.append(effect if effect.endswith(".") else effect + ".")
                union = str(item.get("union_support") or "").strip()
                limiting = str(item.get("management_limiting") or "").strip()
                if union:
                    parts.append(f"Union-supporting language: {union.rstrip('.')}.")
                if limiting:
                    parts.append(
                        "Management-limiting language, which is not a union "
                        f"violation: {limiting.rstrip('.')}."
                    )
                unresolved = [
                    str(q).strip()
                    for q in (item.get("unresolved_questions") or [])
                    if str(q).strip()
                ]
                if unresolved:
                    parts.append(
                        "Unresolved factual questions: " + "; ".join(unresolved[:4]) + "."
                    )
                missing = str(item.get("missing_authority") or "").strip()
                from app.services.issue_discovery import is_placeholder_missing

                if missing and not is_placeholder_missing(missing):
                    parts.append(
                        "The indexed sources did not supply "
                        f"{missing.rstrip('.')} for this issue."
                    )
                consequence = str(item.get("practical_consequence") or "").strip()
                if consequence:
                    parts.append(
                        consequence if consequence.endswith(".") else consequence + "."
                    )
                remedy = str(item.get("remedy") or "").strip()
                if remedy:
                    parts.append(f"Grounded remedy discussion: {remedy.rstrip('.')}.")
                paragraphs.append(" ".join(part for part in parts if part))
        else:
            primary = (legal_issues.get("primary_issue") or "").strip()
            if primary and primary.lower() != (frame or "").lower():
                paragraphs.append(
                    f"The primary legal issue identified from retrieved authority is {primary.rstrip('.')}."
                )
            violation_bits = []
            for violation in likely_violations or legal_issues.get("likely_violations") or []:
                if not isinstance(violation, dict):
                    continue
                section = str(violation.get("article_or_section") or "").strip()
                issue = str(
                    violation.get("issue") or violation.get("why_relevant") or ""
                ).strip()
                if section and issue:
                    violation_bits.append(f"{section}: {issue}")
                elif section:
                    violation_bits.append(section)
                elif issue:
                    violation_bits.append(issue)
            if violation_bits:
                paragraphs.append(
                    "Contract provisions flagged for review from retrieved authority only: "
                    + "; ".join(violation_bits[:6])
                    + "."
                )
            else:
                paragraphs.append(
                    "No specific contract section was flagged as a likely violation "
                    "from the retrieved authorities alone."
                )

            union_items = authority_groups.get("union_supporting") or []
            limiting_items = authority_groups.get("management_limiting") or []
            info_items = authority_groups.get("information_right") or []
            if union_items:
                labels = [
                    NarrativeGenerator._format_cited_authority(item)
                    for item in union_items[:3]
                ]
                paragraphs.append(
                    "Union-supporting authority retrieved includes: "
                    + "; ".join(labels)
                    + "."
                )
            if limiting_items:
                labels = [
                    NarrativeGenerator._format_cited_authority(item)
                    for item in limiting_items[:3]
                ]
                paragraphs.append(
                    "Management-limiting authority must be addressed separately "
                    "and is not a union violation: "
                    + "; ".join(labels)
                    + "."
                )
            if info_items:
                labels = [
                    NarrativeGenerator._format_cited_authority(item)
                    for item in info_items[:3]
                ]
                paragraphs.append(
                    "The information-request issue is analyzed separately. "
                    "Retrieved information-rights authority includes: "
                    + "; ".join(labels)
                    + "."
                )

        named_gaps = [
            str(gap.get("issue") or gap.get("provision") or "").strip()
            for gap in (
                retrieval_gaps.get("named_authority_gaps")
                if isinstance(retrieval_gaps.get("named_authority_gaps"), list)
                else []
            )
            if isinstance(gap, dict)
        ]
        if not named_gaps:
            named_gaps = [
                str(gap.get("issue") or "").strip()
                for gap in (
                    retrieval_gaps.get("issues_without_supporting_authority") or []
                    if isinstance(
                        retrieval_gaps.get("issues_without_supporting_authority"),
                        list,
                    )
                    else []
                )
                if isinstance(gap, dict)
                and str(gap.get("issue_type") or "") == "named_authority"
            ]
        if named_gaps:
            paragraphs.append(
                "The following explicitly named provisions were not located in "
                "the indexed corpus and were not fabricated: "
                + "; ".join(named_gaps[:8])
                + "."
            )

        missing_facts = [
            str(item).strip()
            for item in (legal_issues.get("missing_facts") or [])
            if str(item).strip()
        ]
        if missing_facts:
            paragraphs.append(
                "Facts still needed: " + "; ".join(missing_facts[:6]) + "."
            )

        from app.services.authority_reconciliation import sanitize_steward_text

        text = sanitize_steward_text(" ".join(paragraphs).strip())
        if contains_python_dict_syntax(text):
            text = frame or (legal_issues.get("primary_issue") or "")
        return text

    @staticmethod
    def build_recommended_remedy(
        legal_issues: dict,
        authority_groups: dict[str, list[dict]],
        evidence_items: list[dict],
    ) -> dict:
        remedy_items = authority_groups.get("remedy_support") or []
        statements: list[str] = []
        grounding: list[str] = []

        for item in remedy_items:
            label = NarrativeGenerator._format_cited_authority(item)
            quote = (item.get("direct_quote") or "").strip()
            why = (item.get("why_relevant") or item.get("why_it_matters") or "").strip()
            if quote:
                statements.append(
                    f"Request remedy supported by {label}: \"{quote[:240]}\""
                    + (f" — {why}" if why else "")
                )
            elif why:
                statements.append(f"Request remedy supported by {label}: {why}")
            else:
                statements.append(
                    f"Request any remedy expressly supported by {label} if facts confirm a violation."
                )
            grounding.append(label)

        insufficient_notice = None
        if not statements:
            insufficient_notice = (
                "A recommended remedy cannot be determined yet because no supporting "
                "remedy language was identified in the available sources. Do not assume "
                "a specific make-whole amount or other remedy until governing language "
                "and facts support it."
            )
            missing = legal_issues.get("missing_facts") or []
            if missing:
                insufficient_notice += " Confirm: " + "; ".join(missing[:4]) + "."

        return {
            "statements": statements,
            "grounding_authorities": grounding,
            "insufficient_notice": insufficient_notice,
            "provenance": NarrativeGenerator._provenance(
                ["remedy_support authorities", "legal_issues.missing_facts"],
                [NarrativeGenerator._authority_key(i) for i in remedy_items],
            ),
        }

    @staticmethod
    def build_strategic_tips(
        legal_issues: dict,
        authority_groups: dict[str, list[dict]],
        issue_analysis: dict | None,
        retrieval_gaps: dict | None,
    ) -> list[dict]:
        tips: list[dict] = []
        seen_titles: set[str] = set()

        def add_tip(title: str, text: str, keys: list[str]) -> None:
            key = title.strip().lower()
            if not text.strip() or key in seen_titles:
                return
            seen_titles.add(key)
            tips.append(
                {
                    "title": title,
                    "text": text,
                    "provenance": NarrativeGenerator._provenance(
                        ["authority_groups", "issue_analysis"],
                        keys,
                    ),
                }
            )

        for item in authority_groups.get("information_right", [])[:2]:
            label = NarrativeGenerator._format_cited_authority(item)
            quote = (item.get("direct_quote") or "").strip()
            add_tip(
                f"Information request — {item.get('article_or_section', 'Provision')}",
                (
                    f"Use {label} to request documents management relied on. "
                    + (f"Key language: \"{quote[:200]}\"." if quote else "")
                ).strip(),
                [NarrativeGenerator._authority_key(item)],
            )

        for item in authority_groups.get("timeline_requirement", [])[:2]:
            label = NarrativeGenerator._format_cited_authority(item)
            quote = (item.get("direct_quote") or "").strip()
            add_tip(
                f"Timeline — {item.get('article_or_section', 'Deadline')}",
                (
                    f"Verify filing and response deadlines using {label}. "
                    + (f"\"{quote[:200]}\"." if quote else "")
                ).strip(),
                [NarrativeGenerator._authority_key(item)],
            )

        for item in authority_groups.get("procedural_requirement", [])[:2]:
            label = NarrativeGenerator._format_cited_authority(item)
            why = (item.get("why_relevant") or "").strip()
            add_tip(
                f"Procedure — {item.get('article_or_section', 'Step')}",
                f"Follow grievance steps supported by {label}. {why}".strip(),
                [NarrativeGenerator._authority_key(item)],
            )

        for item in authority_groups.get("management_limiting", [])[:1]:
            label = NarrativeGenerator._format_cited_authority(item)
            quote = (item.get("direct_quote") or "").strip()
            add_tip(
                "Management-limiting language",
                (
                    f"Address {label} separately; do not treat it as a union violation. "
                    + (f"\"{quote[:200]}\"." if quote else "")
                ).strip(),
                [NarrativeGenerator._authority_key(item)],
            )

        retrieval_gaps = retrieval_gaps or {}
        missing_types = retrieval_gaps.get("missing_source_types") or []
        source_labels = {
            "CONTRACT": "National Agreement",
            "CIM": "Contract Interpretation Manual",
            "ELM": "Employee and Labor Relations Manual",
            "LMOU": "local memorandum of understanding",
        }
        for source_type in missing_types:
            label = source_labels.get(str(source_type).upper(), str(source_type))
            add_tip(
                f"Review {label} language",
                (
                    "Issue analysis suggested reviewing this source, but no matching "
                    f"{label} excerpt was retained for this report. Locate the governing "
                    "language before finalizing arguments."
                ),
                [],
            )

        for issue in (retrieval_gaps.get("issues_without_supporting_authority") or [])[:2]:
            add_tip(
                "Unresolved research issue",
                f"No retrieved authority directly supported: {issue}. Narrow the question or add local sources if they apply.",
                [],
            )

        if issue_analysis:
            for fact in issue_analysis.get("facts_needed") or []:
                add_tip(
                    "Confirm missing fact",
                    f"Obtain and document: {fact}",
                    [],
                )
                if len(tips) >= 8:
                    break

        for secondary in legal_issues.get("secondary_issues") or []:
            add_tip(
                "Secondary issue",
                f"Track related issue in the grievance record: {secondary}",
                [],
            )
            if len(tips) >= 8:
                break

        return tips[:8]

    @staticmethod
    def build_source_references(
        ranked_authorities: list[dict],
        issue_analysis: dict | None,
        retrieval_gaps: dict | None,
    ) -> dict:
        issue_analysis = issue_analysis or {}
        retrieval_gaps = retrieval_gaps or {}

        by_type: dict[str, set[str]] = {}
        for authority in ranked_authorities:
            source_type = str(authority.get("document_type") or "").upper()
            if not source_type:
                continue
            by_type.setdefault(source_type, set()).add(
                str(authority.get("document_name") or "").strip()
            )

        found = [
            {
                "source_type": source_type,
                "document_names": sorted(names - {""}),
                "authority_count": sum(
                    1
                    for a in ranked_authorities
                    if str(a.get("document_type") or "").upper() == source_type
                ),
            }
            for source_type, names in sorted(by_type.items())
        ]

        not_found: list[dict] = []
        for source_type in retrieval_gaps.get("missing_source_types") or []:
            not_found.append(
                {
                    "source_type": source_type,
                    "issue": issue_analysis.get("primary_issue") or "",
                    "reason": "Issue analysis flagged this source type but no authority was ranked.",
                }
            )

        for issue in retrieval_gaps.get("issues_without_supporting_authority") or []:
            not_found.append(
                {
                    "source_type": None,
                    "issue": issue,
                    "reason": "No ranked authority matched this research issue.",
                }
            )

        for source in retrieval_gaps.get("unindexed_sources_requested") or []:
            not_found.append(
                {
                    "source_type": source,
                    "issue": issue_analysis.get("primary_issue") or "",
                    "reason": (
                        "This source type was referenced but is not currently "
                        "indexed — local provisions cannot be retrieved until ingested."
                    ),
                }
            )

        for topic in retrieval_gaps.get("authority_topics_unavailable_in_index") or []:
            not_found.append(
                {
                    "source_type": None,
                    "issue": topic.replace("_", " "),
                    "reason": (
                        "Requested authority topic was not found in currently "
                        "indexed CONTRACT/CIM/ELM sources."
                    ),
                }
            )

        return {
            "found": found,
            "not_found": not_found,
            "provenance": NarrativeGenerator._provenance(
                ["ranked_authorities", "issue_analysis", "retrieval_gaps"],
                [],
            ),
        }

    @staticmethod
    def build_limitations(
        legal_issues: dict,
        issue_analysis: dict | None,
        retrieval_gaps: dict | None,
        known_facts: list[str] | None,
    ) -> dict:
        issue_analysis = issue_analysis or {}
        retrieval_gaps = retrieval_gaps or {}
        known_facts = known_facts or []

        missing_facts = list(legal_issues.get("missing_facts") or [])
        evidence_needed: list[str] = []
        from app.services.analysis_insufficiency import looks_like_evidence

        remaining_facts: list[str] = []
        for fact in missing_facts:
            cleaned = str(fact or "").strip()
            if not cleaned:
                continue
            if looks_like_evidence(cleaned):
                if cleaned not in evidence_needed:
                    evidence_needed.append(cleaned)
            elif cleaned not in remaining_facts:
                remaining_facts.append(cleaned)
        for fact in issue_analysis.get("facts_needed") or []:
            cleaned = str(fact or "").strip()
            if not cleaned:
                continue
            if looks_like_evidence(cleaned):
                if cleaned not in evidence_needed:
                    evidence_needed.append(cleaned)
            elif cleaned not in remaining_facts:
                remaining_facts.append(cleaned)

        priority_caveats: list[str] = []
        for source in retrieval_gaps.get("unindexed_sources_requested") or []:
            priority_caveats.append(
                f"{source} / local memorandum language was referenced in the "
                "question but is not currently indexed in GrievanceHub — "
                "local provisions cannot be retrieved until ingested, and "
                "national CONTRACT/CIM sources may not fully resolve local issues."
            )
        for topic in retrieval_gaps.get("authority_topics_unavailable_in_index") or []:
            if topic == "investigatory_union_representation":
                priority_caveats.append(
                    "Steward representation at investigatory interviews "
                    "(Weingarten-type rights) was requested, but no governing "
                    "excerpt was found in currently indexed CONTRACT/CIM/ELM "
                    "sources. Do not treat unrelated provisions as substitutes."
                )
            else:
                priority_caveats.append(
                    f"The requested authority topic '{topic.replace('_', ' ')}' "
                    "was not found in currently indexed sources."
                )

        caveats = priority_caveats + [
            "This report is a research starting point, not legal advice or a final grievance decision.",
            "Arguments must tie to grounded quotes and verified case facts.",
        ]
        if retrieval_gaps.get("missing_source_types"):
            labels = [
                {
                    "CONTRACT": "the National Agreement",
                    "CIM": "the Contract Interpretation Manual",
                    "ELM": "the Employee and Labor Relations Manual",
                    "LMOU": "the local memorandum of understanding",
                }.get(str(source_type).upper(), str(source_type))
                for source_type in retrieval_gaps["missing_source_types"]
            ]
            caveats.append(
                "No governing passage was retained from: " + ", ".join(labels) + "."
            )
        for record in legal_issues.get("issue_research_coverage") or []:
            if not isinstance(record, dict):
                continue
            disposition = str(record.get("disposition") or "")
            phrase = str(record.get("steward_phrase") or "").strip()
            issue = str(record.get("issue") or "").strip()
            if disposition == "authority_not_found_in_indexed_corpus" and phrase:
                if issue:
                    caveats.append(f"{phrase} Researched issue: {issue}.")
                else:
                    caveats.append(phrase)

        return {
            "missing_facts": remaining_facts,
            "evidence_needed": evidence_needed,
            "retrieval_gaps": retrieval_gaps,
            "known_facts": known_facts,
            "caveats": caveats,
            "provenance": NarrativeGenerator._provenance(
                ["legal_issues", "issue_analysis", "retrieval_gaps", "known_facts"],
                [],
            ),
        }
