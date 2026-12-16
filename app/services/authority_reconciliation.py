"""Authority-family reconciliation and steward-facing sanitization.

Keeps CONTRACT/CIM/ELM/LMOU as one research family with distinct citations,
treats Supervisor Manuals as management-duty evidence, and treats arbitration
as persuasive only. Does not invent article numbers or legal conclusions.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from app.services.issue_coverage import (
    attach_research_dispositions,
    authorities_matching_issue,
    ensure_issue_analyses_cover_discovered,
    steward_disposition_phrase,
)
from app.services.issue_discovery import is_placeholder_missing


SUPPORTING_ROLES = frozenset(
    {
        "union_supporting",
        "information_right",
        "procedural_requirement",
        "timeline_requirement",
        "remedy_support",
    }
)
ADVERSE_ROLES = frozenset({"management_limiting"})
CONTRACT_FAMILY_TYPES = frozenset({"CONTRACT", "CIM", "ELM", "LMOU"})
AUTHORITY_ROLE_LABELS = {
    "union_supporting": "Union-supporting authority",
    "information_right": "Information-rights authority",
    "procedural_requirement": "Procedural requirement",
    "timeline_requirement": "Timeline requirement",
    "remedy_support": "Remedy authority",
    "management_limiting": "Management-limiting authority",
    "background_only": "Background authority",
    "contract_controlling": "Controlling contractual language",
    "contract_interpretation": "Contract interpretation",
    "employment_labor_rule": "Employment and labor rule",
    "local_contract_provision": "Local contractual authority",
    "supervisory_guidance_non_controlling": "Management-duty / supervisory guidance",
    "persuasive_arbitration_support": "Persuasive arbitration (not controlling)",
}
SOURCE_TYPE_ROLE_LABELS = {
    "CONTRACT": "Controlling contractual language",
    "CIM": "Contract interpretation",
    "ELM": "Employment and labor rule",
    "LMOU": "Local contractual authority",
    "SUPERVISOR_MANUAL": "Management-duty / supervisory guidance",
    "ARBITRATION": "Persuasive arbitration (not controlling)",
}

_INFORMATION_MARKERS = (
    "information",
    "records",
    "furnish",
    "request",
    "personnel file",
    "documents",
)
_PROBATION_MARKERS = (
    "probation",
    "grievance procedure",
    "may be separated",
    "employee status",
    "newly converted",
)
_LEAVE_MARKERS = ("leave", "annual leave", "sick leave", "lwop")
_LIMITING_THEORY_MARKERS = (
    "shall not be permitted access",
    "not be permitted access to the grievance procedure",
    "not entitled to file a grievance",
    "cannot contest their termination",
    "limitations on grievability",
    "limits on grievance rights",
    "these probationary employees shall not",
)
_FORBIDDEN_STEWARD_PHRASES = (
    "grievability: not enough information",
    "support: high",
    "support: medium",
    "support: low",
    "cited passage(s)",
    "this assessment uses only",
    "authority gap:",
    "relevance gates",
    "retrieval gates",
    "no union-supporting or procedural authorities met the relevance gates",
    "contractagent",
    "supervisormanualagent",
    "arbitrationagent",
    "query_hash",
    "relevance_score",
    "keyword_overlap",
    "authority_found_but_limiting",
    "authority_found_but_not_applicable",
    "authority_not_found_in_indexed_corpus",
    "research_disposition",
)


def natural_authority_role(
    *,
    role: str | None = None,
    evidence_role: str | None = None,
    document_type: str | None = None,
) -> str:
    for key in (evidence_role, role):
        cleaned = str(key or "").strip()
        if cleaned in AUTHORITY_ROLE_LABELS:
            return AUTHORITY_ROLE_LABELS[cleaned]
    source_type = str(document_type or "").strip().upper()
    if source_type in SOURCE_TYPE_ROLE_LABELS:
        return SOURCE_TYPE_ROLE_LABELS[source_type]
    return "Authority"


def _item_text(item: Mapping[str, Any]) -> str:
    citation = item.get("citation") if isinstance(item.get("citation"), Mapping) else {}
    return " ".join(
        str(part or "")
        for part in (
            item.get("issue"),
            item.get("legal_issue"),
            item.get("article_or_section"),
            item.get("why_relevant"),
            item.get("why_it_matters"),
            item.get("direct_quote"),
            item.get("effect"),
            item.get("applicable_authority"),
            citation.get("document_type") if isinstance(citation, Mapping) else "",
            item.get("document_type"),
        )
    ).casefold()


def _looks_like_information(text: str) -> bool:
    return any(marker in text for marker in _INFORMATION_MARKERS)


def _looks_like_probation_limit(text: str) -> bool:
    return any(marker in text for marker in _PROBATION_MARKERS)


def prevent_unsupported_cross_issue_inference(legal_issues: dict[str, Any]) -> dict[str, Any]:
    """Strip inferences that a probation/grievability limit defeats information rights."""
    cleaned = dict(legal_issues or {})
    analyses = []
    for item in cleaned.get("issue_analyses") or []:
        if not isinstance(item, dict):
            continue
        issue = dict(item)
        blob = _item_text(issue)
        missing = str(issue.get("missing_authority") or "").strip()
        if is_placeholder_missing(missing):
            issue["missing_authority"] = ""
        effect = str(issue.get("effect") or "")
        consequence = str(issue.get("practical_consequence") or "")
        if _looks_like_information(blob) and _looks_like_probation_limit(
            f"{effect} {consequence} {issue.get('management_limiting') or ''}"
        ):
            authority = str(issue.get("applicable_authority") or "").casefold()
            union = str(issue.get("union_support") or "").casefold()
            has_info_authority = _looks_like_information(f"{authority} {union}")
            if not has_info_authority:
                issue["effect"] = (
                    "A limitation on grieving the separation does not, by itself, "
                    "determine whether the union may obtain requested information. "
                    "That conclusion requires authority addressing information rights."
                )
                issue["practical_consequence"] = (
                    "Keep the information-request issue separate from the "
                    "employment-status or grievability issue until information-rights "
                    "authority is identified."
                )
                issue["management_limiting"] = str(issue.get("management_limiting") or "")
        analyses.append(issue)
    cleaned["issue_analyses"] = analyses
    return cleaned


def seed_issue_analyses(
    legal_issues: dict[str, Any],
    discovered_issues: list[Mapping[str, Any]] | None,
    ranked_authorities: list[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    """Ensure each discovered issue remains a distinct analysis track."""
    cleaned = prevent_unsupported_cross_issue_inference(legal_issues)
    existing = [
        item
        for item in (cleaned.get("issue_analyses") or [])
        if isinstance(item, dict) and str(item.get("issue") or "").strip()
    ]
    existing_text = {str(item.get("issue") or "").strip().casefold() for item in existing}
    ranked = [item for item in (ranked_authorities or []) if isinstance(item, Mapping)]

    def authorities_for(issue: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        return authorities_matching_issue(issue, ranked)

    for issue in discovered_issues or []:
        if not isinstance(issue, Mapping):
            continue
        label = str(issue.get("issue") or "").strip()
        if not label or label.casefold() in existing_text:
            continue
        matched = authorities_for(issue)
        supporting = [
            item
            for item in matched
            if str(item.get("role") or "") in SUPPORTING_ROLES
        ]
        limiting = [
            item
            for item in matched
            if str(item.get("role") or "") in ADVERSE_ROLES
        ]
        source_type_matched = [
            item
            for item in matched
            if str(item.get("document_type") or "").upper() == "SUPERVISOR_MANUAL"
        ]
        if str(issue.get("issue_type") or "") == "management_duty":
            supporting = supporting or source_type_matched
        applicable = supporting or limiting or matched
        first = applicable[0] if applicable else {}
        article = str(first.get("article_or_section") or "").strip()
        doc = str(first.get("document_name") or "").strip()
        existing.append(
            {
                "issue": label,
                "known_facts": list(issue.get("factual_basis") or [])[:6],
                "applicable_authority": (
                    f"{article} ({doc})".strip(" ()") if article or doc else ""
                ),
                "effect": str(issue.get("why_it_matters") or "").strip(),
                "union_support": (
                    str(supporting[0].get("direct_quote") or "").strip()
                    if supporting
                    else ""
                ),
                "management_limiting": (
                    str(limiting[0].get("direct_quote") or "").strip()
                    if limiting
                    else ""
                ),
                "unresolved_questions": list(issue.get("research_questions") or [])[:4],
                "missing_authority": "",
                "practical_consequence": "",
                "remedy": "",
            }
        )
        existing_text.add(label.casefold())
    coverage = attach_research_dispositions(
        discovered_issues,
        ranked,
        existing,
    )
    coverage_by_label = {
        str(item.get("issue") or "").strip().casefold(): item for item in coverage
    }
    for item in existing:
        record = coverage_by_label.get(str(item.get("issue") or "").strip().casefold())
        if not record:
            continue
        item["research_disposition"] = record.get("disposition")
        phrase = steward_disposition_phrase(record.get("disposition"))
        if phrase and is_placeholder_missing(item.get("applicable_authority")):
            current = str(item.get("practical_consequence") or "").strip()
            if phrase not in current:
                item["practical_consequence"] = (
                    f"{current} {phrase}".strip() if current else phrase
                )
    cleaned["issue_analyses"] = existing
    cleaned = ensure_issue_analyses_cover_discovered(
        cleaned,
        discovered_issues,
        coverage,
    )
    secondary = [
        str(item).strip()
        for item in (cleaned.get("secondary_issues") or [])
        if str(item).strip()
    ]
    primary = str(cleaned.get("primary_issue") or "").strip()
    for issue in discovered_issues or []:
        if not isinstance(issue, Mapping):
            continue
        label = str(issue.get("issue") or "").strip()
        if not label or label.casefold() == primary.casefold():
            continue
        if label not in secondary:
            secondary.append(label)
    cleaned["secondary_issues"] = secondary[:8]
    return prevent_unsupported_cross_issue_inference(cleaned)


def unwrap_report_payload(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the steward report dict from AnalysisService wrapper or nested report."""
    if not isinstance(payload, Mapping):
        return {}
    nested = payload.get("report")
    if isinstance(nested, Mapping) and (
        nested.get("quick_assessment")
        or nested.get("your_question")
        or nested.get("key_contract_violations") is not None
        or nested.get("detailed_analysis")
        or nested.get("information_rights") is not None
        or nested.get("union_supporting_authority") is not None
        or nested.get("management_limiting_authority") is not None
        or nested.get("procedural_requirements") is not None
    ):
        return dict(nested)
    if payload.get("quick_assessment") or payload.get("your_question"):
        return dict(payload)
    return dict(payload)


def _iter_report_authorities(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key in (
        "key_contract_violations",
        "union_supporting_authority",
        "procedural_requirements",
        "information_rights",
        "timeline_requirements",
        "remedy_authority",
        "management_limiting_authority",
        "background_authority",
        "supporting_evidence",
    ):
        for item in report.get(key) or []:
            if isinstance(item, dict):
                items.append(item)
    return items


def _looks_like_adverse_limitation(item: Mapping[str, Any]) -> bool:
    blob = " ".join(
        [
            str(item.get("role") or ""),
            str(item.get("issue") or ""),
            str(item.get("what_it_supports") or ""),
            str(item.get("direct_quote") or ""),
            str(item.get("why_relevant") or ""),
            str(item.get("why_it_matters") or ""),
        ]
    ).casefold()
    return any(marker in blob for marker in _LIMITING_THEORY_MARKERS)


def supporting_violation_fields(report: Mapping[str, Any] | None) -> dict[str, str]:
    """Map grounded supporting theories onto official grievance violation fields.

    Adverse/management-limiting authority is never treated as an article violated.
    Supervisor Manual and arbitration are not National Agreement violations.
    """
    report = unwrap_report_payload(report)
    articles: list[str] = []
    national: list[str] = []
    other: list[str] = []
    lmou: list[str] = []
    seen: set[str] = set()

    for item in _iter_report_authorities(report):
        role = str(item.get("role") or "").strip().lower()
        if role in ADVERSE_ROLES:
            continue
        if _looks_like_adverse_limitation(item):
            continue
        if role and role not in SUPPORTING_ROLES and role != "background_only":
            continue
        if role == "background_only":
            continue
        citation = item.get("citation") if isinstance(item.get("citation"), Mapping) else {}
        document_type = str(
            citation.get("document_type") or item.get("document_type") or ""
        ).upper()
        article = str(item.get("article_or_section") or "").strip()
        if article.casefold() in {"unknown", "none", ""}:
            article = ""
        issue = str(item.get("issue") or item.get("what_it_supports") or "").strip()
        key = f"{document_type}|{article}|{issue}".casefold()
        if key in seen:
            continue
        seen.add(key)
        if document_type in {"ARBITRATION"}:
            continue
        if document_type == "SUPERVISOR_MANUAL":
            label = article or "supervisory guidance"
            other.append(f"Management-duty / supervisory guidance — {label}")
            continue
        if document_type == "LMOU":
            if article:
                lmou.append(article)
            continue
        if document_type in {"CONTRACT", "CIM"} and article:
            articles.append(article)
            if issue:
                national.append(f"{article}: {issue}")
            elif document_type == "CONTRACT":
                national.append(article)
            continue
        if document_type == "ELM":
            other.append(article or issue or "ELM")
            continue
        if article and document_type in CONTRACT_FAMILY_TYPES:
            articles.append(article)

    unique_articles = list(dict.fromkeys(articles))
    return {
        "violation_articles_citations": "; ".join(unique_articles),
        "violation_national": "; ".join(dict.fromkeys(national)) or "; ".join(unique_articles),
        "violation_other_grounds": "; ".join(dict.fromkeys(other)),
        "violation_local_mou": "; ".join(dict.fromkeys(lmou)),
    }


def corrective_action_from_report(report: Mapping[str, Any] | None) -> str:
    report = unwrap_report_payload(report)
    remedy = report.get("recommended_remedy")
    remedy = remedy if isinstance(remedy, Mapping) else {}
    statements = [
        str(item).strip()
        for item in (remedy.get("statements") or [])
        if str(item).strip()
    ]
    authorities = [
        str(item).strip()
        for item in (remedy.get("grounding_authorities") or [])
        if str(item).strip()
    ]
    if statements and authorities:
        return " ".join(statements)
    return ""


def relevant_grievance_templates(
    candidates: list[Any] | None,
    discovered_issue_types: Iterable[str] | None,
) -> list[Any]:
    """Keep only templates whose subject matches discovered issue types."""
    types = {str(item).casefold() for item in (discovered_issue_types or []) if str(item).strip()}
    if not candidates:
        return []
    relevant: list[Any] = []
    leave_ok = any("leave" in item for item in types)
    for item in candidates:
        label = ""
        if isinstance(item, str):
            label = item
        elif isinstance(item, Mapping):
            for key in ("title", "name", "pattern_name", "template_name", "label"):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    label = value
                    break
        lowered = label.casefold()
        if not lowered:
            continue
        if any(marker in lowered for marker in _LEAVE_MARKERS) and not leave_ok:
            continue
        relevant.append(item)
    return relevant


def steward_text_has_forbidden_diagnostics(text: str) -> bool:
    lowered = (text or "").casefold()
    return any(phrase in lowered for phrase in _FORBIDDEN_STEWARD_PHRASES)


def sanitize_steward_text(text: str) -> str:
    cleaned = str(text or "")
    replacements = (
        (
            "No union-supporting or procedural authorities met the relevance gates.",
            "The current research did not identify sufficiently reliable authority supporting that theory.",
        ),
        ("relevance gates", "available sources"),
        ("retrieval gates", "available sources"),
        ("1 cited passage(s) are included in this report.", ""),
        ("cited passage(s) are included in this report.", ""),
        ("This assessment uses only the steward question, stated facts, retained sources, and cited passages — not assumed violations.", ""),
        ("Authority gap: the indexed corpus did not supply None.", ""),
        ("Authority gap: the indexed corpus did not supply none.", ""),
    )
    for old, new in replacements:
        cleaned = cleaned.replace(old, new)
    while "  " in cleaned:
        cleaned = cleaned.replace("  ", " ")
    return cleaned.strip()


# Description safeguards classify wording in an already retained citation.
# They do not grant a passage remedy_support status or bypass quote validation.
_QUOTE_REMEDY_TERMS = (
    "compensation",
    "make whole",
    "make-whole",
    "remedy",
    "reinstate",
    "rescind",
    "replacement leave",
)


_COMMITMENT_RULE_MARKERS = (
    "advance commitments",
    "must be honored",
    "honored except",
)


def quote_supports_remedy_description(quote: str | None) -> bool:
    lowered = (quote or "").lower()
    return any(term in lowered for term in _QUOTE_REMEDY_TERMS)


def quote_states_commitment_obligation(quote: str | None) -> bool:
    lowered = (quote or "").lower()
    return any(marker in lowered for marker in _COMMITMENT_RULE_MARKERS)
