"""Internal coverage contract so discovered issues cannot silently disappear.

Disposition names are for pipeline bookkeeping. Steward-facing prose uses the
natural-language phrases below, never the enum values.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Iterable, Mapping

from app.services.issue_discovery import is_placeholder_missing


class ResearchDisposition(str, Enum):
    AUTHORITY_FOUND = "authority_found"
    AUTHORITY_FOUND_BUT_LIMITING = "authority_found_but_limiting"
    AUTHORITY_FOUND_BUT_NOT_APPLICABLE = "authority_found_but_not_applicable"
    INSUFFICIENT_FACTS = "insufficient_facts"
    AUTHORITY_NOT_FOUND_IN_INDEXED_CORPUS = "authority_not_found_in_indexed_corpus"


STEWARD_DISPOSITION_PHRASES = {
    ResearchDisposition.AUTHORITY_FOUND: (
        "Retrieved authority addresses this issue."
    ),
    ResearchDisposition.AUTHORITY_FOUND_BUT_LIMITING: (
        "Retrieved authority limits or qualifies the union's position on this issue."
    ),
    ResearchDisposition.AUTHORITY_FOUND_BUT_NOT_APPLICABLE: (
        "Retrieved authority was reviewed and does not appear applicable to these facts."
    ),
    ResearchDisposition.INSUFFICIENT_FACTS: (
        "Additional facts are needed before this issue can be reliably applied."
    ),
    ResearchDisposition.AUTHORITY_NOT_FOUND_IN_INDEXED_CORPUS: (
        "The indexed sources did not supply reliable authority for this issue."
    ),
}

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
NOT_APPLICABLE_MARKERS = (
    "does not appear applicable",
    "not applicable to these facts",
    "does not govern",
    "not relevant after review",
)

ISSUE_CONCEPT_MARKERS: dict[str, tuple[str, ...]] = {
    "information_request": (
        "information",
        "records",
        "furnish",
        "request",
        "personnel file",
        "documents",
    ),
    "employment_status_separation": (
        "probation",
        "terminat",
        "discharg",
        "removal",
        "separated",
        "employee status",
        "newly converted",
        "grievance procedure",
    ),
    "management_duty": (
        "supervisor",
        "manual",
        "procedure",
        "documentation",
        "investigat",
        "management duty",
    ),
    "discipline": ("discipline", "just cause", "warning", "suspension"),
    "overtime": ("overtime", "extra hours", "penalty overtime"),
    "leave": ("leave", "annual leave", "sick leave", "lwop"),
    "safety": ("safety", "hazard", "unsafe", "injury"),
    "seniority": ("seniority", "senior employee", "junior employee"),
    "assignment": ("assignment", "reassign", "bid"),
    "scheduling": ("schedule", "hours of work", "work week", "reporting time"),
    "attendance": ("attendance", "tardy", "absent", "awol"),
    "representation": ("representation", "steward present", "weingarten"),
    "grievance_processing": (
        "grievance procedure",
        "step 1",
        "grievance meeting",
        "grievance processing",
    ),
    "named_authority": (),
}


def steward_disposition_phrase(disposition: str | ResearchDisposition | None) -> str:
    try:
        key = ResearchDisposition(str(disposition or "").strip())
    except ValueError:
        return ""
    return STEWARD_DISPOSITION_PHRASES[key]


def _item_blob(item: Mapping[str, Any]) -> str:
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
            item.get("union_support"),
            item.get("management_limiting"),
            citation.get("document_type") if isinstance(citation, Mapping) else "",
            item.get("document_type"),
            item.get("role"),
        )
    ).casefold()


def authorities_matching_issue(
    issue: Mapping[str, Any],
    ranked_authorities: Iterable[Mapping[str, Any]] | None,
) -> list[Mapping[str, Any]]:
    issue_type = str(issue.get("issue_type") or "").casefold()
    needles = ISSUE_CONCEPT_MARKERS.get(issue_type, ())
    named = [
        str(item).strip().casefold()
        for item in (issue.get("explicit_named_provisions") or [])
        if str(item).strip()
    ]
    if issue_type == "named_authority":
        named.append(str(issue.get("issue") or "").casefold())
    matched: list[Mapping[str, Any]] = []
    for authority in ranked_authorities or []:
        if not isinstance(authority, Mapping):
            continue
        blob = _item_blob(authority)
        if named and any(label and label in blob for label in named):
            matched.append(authority)
            continue
        if needles and any(needle in blob for needle in needles):
            matched.append(authority)
    return matched


def classify_research_disposition(
    issue: Mapping[str, Any],
    matched_authorities: list[Mapping[str, Any]],
    *,
    analysis_item: Mapping[str, Any] | None = None,
) -> ResearchDisposition:
    analysis_item = analysis_item or {}
    blob = " ".join(
        (
            _item_blob(analysis_item),
            " ".join(_item_blob(item) for item in matched_authorities),
        )
    )
    missing = str(
        analysis_item.get("missing_authority") or issue.get("missing_authority") or ""
    ).strip()
    unresolved = analysis_item.get("unresolved_questions") or issue.get("research_questions") or []
    facts_needed = bool(unresolved) and not matched_authorities

    if any(marker in blob for marker in NOT_APPLICABLE_MARKERS) and matched_authorities:
        return ResearchDisposition.AUTHORITY_FOUND_BUT_NOT_APPLICABLE
    if matched_authorities:
        roles = {str(item.get("role") or "").strip() for item in matched_authorities}
        supporting = bool(roles & SUPPORTING_ROLES)
        limiting = bool(roles & ADVERSE_ROLES)
        if limiting and not supporting:
            return ResearchDisposition.AUTHORITY_FOUND_BUT_LIMITING
        return ResearchDisposition.AUTHORITY_FOUND
    if missing and not is_placeholder_missing(missing):
        return ResearchDisposition.AUTHORITY_NOT_FOUND_IN_INDEXED_CORPUS
    if facts_needed or not str(issue.get("factual_basis") or "").strip():
        if not matched_authorities:
            return ResearchDisposition.AUTHORITY_NOT_FOUND_IN_INDEXED_CORPUS
    if not matched_authorities:
        return ResearchDisposition.AUTHORITY_NOT_FOUND_IN_INDEXED_CORPUS
    return ResearchDisposition.INSUFFICIENT_FACTS


def attach_research_dispositions(
    discovered_issues: Iterable[Mapping[str, Any]] | None,
    ranked_authorities: Iterable[Mapping[str, Any]] | None,
    issue_analyses: Iterable[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Attach an internal disposition to every material discovered issue."""
    analyses = [
        item
        for item in (issue_analyses or [])
        if isinstance(item, Mapping) and str(item.get("issue") or "").strip()
    ]
    by_label = {
        str(item.get("issue") or "").strip().casefold(): item for item in analyses
    }
    coverage: list[dict[str, Any]] = []
    for issue in discovered_issues or []:
        if not isinstance(issue, Mapping):
            continue
        label = str(issue.get("issue") or "").strip()
        if not label:
            continue
        analysis_item = by_label.get(label.casefold())
        matched = authorities_matching_issue(issue, ranked_authorities)
        if not matched and analysis_item:
            matched = authorities_matching_issue(analysis_item, ranked_authorities)
        disposition = classify_research_disposition(
            issue,
            matched,
            analysis_item=analysis_item or {},
        )
        coverage.append(
            {
                "issue_id": str(issue.get("issue_id") or ""),
                "issue_type": str(issue.get("issue_type") or ""),
                "issue": label,
                "disposition": disposition.value,
                "steward_phrase": STEWARD_DISPOSITION_PHRASES[disposition],
                "matched_authority_count": len(matched),
                "fact_basis": list(issue.get("factual_basis") or [])[:6],
            }
        )
    return coverage


def missing_synthesis_issues(
    discovered_issues: Iterable[Mapping[str, Any]] | None,
    issue_analyses: Iterable[Mapping[str, Any]] | None,
) -> list[str]:
    existing = {
        str(item.get("issue") or "").strip().casefold()
        for item in (issue_analyses or [])
        if isinstance(item, Mapping)
    }
    missing: list[str] = []
    for issue in discovered_issues or []:
        if not isinstance(issue, Mapping):
            continue
        label = str(issue.get("issue") or "").strip()
        if label and label.casefold() not in existing:
            missing.append(label)
    return missing


def ensure_issue_analyses_cover_discovered(
    legal_issues: dict[str, Any],
    discovered_issues: Iterable[Mapping[str, Any]] | None,
    coverage: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Backfill any discovered issue that synthesis dropped."""
    cleaned = dict(legal_issues or {})
    existing = [
        dict(item)
        for item in (cleaned.get("issue_analyses") or [])
        if isinstance(item, Mapping) and str(item.get("issue") or "").strip()
    ]
    existing_text = {str(item.get("issue") or "").strip().casefold() for item in existing}
    coverage_by_label = {
        str(item.get("issue") or "").strip().casefold(): item
        for item in (coverage or [])
        if isinstance(item, Mapping)
    }
    for issue in discovered_issues or []:
        if not isinstance(issue, Mapping):
            continue
        label = str(issue.get("issue") or "").strip()
        if not label or label.casefold() in existing_text:
            continue
        record = coverage_by_label.get(label.casefold()) or {}
        existing.append(
            {
                "issue": label,
                "known_facts": list(issue.get("factual_basis") or [])[:6],
                "applicable_authority": "",
                "effect": str(issue.get("why_it_matters") or "").strip(),
                "union_support": "",
                "management_limiting": "",
                "unresolved_questions": list(issue.get("research_questions") or [])[:4],
                "missing_authority": "",
                "practical_consequence": record.get("steward_phrase")
                or STEWARD_DISPOSITION_PHRASES[
                    ResearchDisposition.AUTHORITY_NOT_FOUND_IN_INDEXED_CORPUS
                ],
                "research_disposition": record.get("disposition")
                or ResearchDisposition.AUTHORITY_NOT_FOUND_IN_INDEXED_CORPUS.value,
                "remedy": "",
            }
        )
        existing_text.add(label.casefold())
    cleaned["issue_analyses"] = existing
    cleaned["issue_research_coverage"] = list(coverage or [])
    return cleaned


def silent_omission_count(
    discovered_issues: Iterable[Mapping[str, Any]] | None,
    issue_analyses: Iterable[Mapping[str, Any]] | None,
    coverage: Iterable[Mapping[str, Any]] | None,
    synthesis_text: str = "",
) -> int:
    """Count material issues that vanished before synthesis."""
    labels = [
        str(item.get("issue") or "").strip()
        for item in (discovered_issues or [])
        if isinstance(item, Mapping) and str(item.get("issue") or "").strip()
    ]
    analysis_text = {
        str(item.get("issue") or "").strip().casefold()
        for item in (issue_analyses or [])
        if isinstance(item, Mapping)
    }
    covered = {
        str(item.get("issue") or "").strip().casefold()
        for item in (coverage or [])
        if isinstance(item, Mapping)
    }
    lowered_synthesis = (synthesis_text or "").casefold()
    omitted = 0
    for label in labels:
        key = label.casefold()
        in_analysis = key in analysis_text
        in_coverage = key in covered
        in_prose = key in lowered_synthesis or any(
            token in lowered_synthesis
            for token in key.split()
            if len(token) >= 8
        )
        if not in_analysis or not in_coverage:
            omitted += 1
            continue
        if lowered_synthesis and not in_prose and not in_analysis:
            omitted += 1
    return omitted
