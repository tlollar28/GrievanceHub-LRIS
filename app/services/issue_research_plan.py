"""Issue research planning: query expansion, keyword context and domain routing.

Consumes discovered issues and dispute facts without acquiring evidence or
making model calls. Relevance scoring remains in relevance_utils.
"""
from typing import Any, Iterable, Mapping
from app.services.relevance_utils import (
    STOPWORDS, _tokenize, _normalize_string_list,
    dispute_concerns_management_revoking_approved_leave,
)
from app.services.issue_discovery import SUPERVISOR_MANUAL_DOMAIN



ISSUE_TYPE_FIELDS = [
    ("legal_issues", "legal"),
    ("remedial_issues", "remedy"),
    ("timeline_issues", "timeline"),
    ("information_rights_issues", "information_rights"),
    ("local_agreement_issues", "local_agreement"),
    ("management_duty_issues", "management_duty"),
]


ISSUE_TYPE_BACKFILL_TEMPLATES: dict[str, list[str]] = {
    "legal": [
        "governing contract rule employee rights union grievance",
        "contract obligation management action bargaining unit",
    ],
    "remedy": [
        "grievance remedy make whole rescind reinstatement",
        "appropriate remedy contract violation",
    ],
    "timeline": [
        "grievance filing deadline time limit days",
        "grievance procedure timeline notice period",
    ],
    "information_rights": [
        "union right to information records documents",
        "employer furnish information written union request",
    ],
    "local_agreement": [
        "local memorandum understanding provision",
    ],
    "management_duty": [
        "supervisor investigation documentation grievance handling",
        "management procedures information handling required records",
    ],
}


SOURCE_TYPE_ISSUE_BACKFILL_TEMPLATES: dict[str, dict[str, list[str]]] = {
    "CONTRACT": {
        "legal": [
            "national agreement contract employee entitlement obligation",
            "contract provision management action bargaining unit rights",
            "national agreement annual leave advance commitment honored",
            "contract approved annual leave entitlement emergency",
        ],
        "remedy": [
            "national agreement grievance remedy make whole appropriate remedy",
            "contract relief violation employee restoration",
        ],
        "timeline": [
            "national agreement grievance filing deadline time limit days",
            "contract grievance procedure timeline notice",
        ],
        "information_rights": [
            "national agreement union information request furnish records",
            "contract union access information collective bargaining",
        ],
    },
    "CIM": {
        "legal": [
            "contract interpretation manual governing rule employee rights",
            "CIM management obligation contract application",
        ],
        "remedy": [
            "CIM grievance remedy make whole rescind reinstatement",
            "contract interpretation appropriate remedy violation",
        ],
        "timeline": [
            "CIM grievance filing deadline time limit procedure",
            "contract interpretation grievance timeline days",
        ],
        "information_rights": [
            "CIM union information request employer furnish",
            "contract interpretation union records access",
        ],
    },
    "ELM": {
        "legal": [
            "employee labor relations manual leave personnel action rule",
            "ELM administrative procedure employee rights obligation",
        ],
        "remedy": [
            "ELM grievance remedy corrective action make whole",
            "employee labor relations manual relief personnel action",
        ],
        "timeline": [
            "ELM grievance filing deadline time limit days",
            "employee labor relations manual procedure timeline",
        ],
        "information_rights": [
            "ELM union information request records access",
            "employee labor relations manual union disclosure",
        ],
    },
    "SUPERVISOR_MANUAL": {
        "management_duty": [
            "supervisor investigation documentation grievance handling procedures",
            "management response union information request required records",
        ],
        "information_rights": [
            "supervisor information request records grievance handling",
        ],
        "legal": [
            "supervisor personnel action documentation investigation duties",
        ],
    },
}


DISPUTE_LEAVE_REVOCATION_BACKFILL: dict[str, dict[str, list[str]]] = {
    "CONTRACT": {
        "legal": [
            "advance commitments annual leave honored except emergency",
            "approved annual leave entitlement management cancel revoke",
            "national agreement annual leave previously approved honored",
        ],
        "remedy": [
            "annual leave commitment violation appropriate remedy",
            "contract advance leave commitment rescind restore",
        ],
    },
    "CIM": {
        "legal": [
            "contract interpretation annual leave approved honored emergency",
            "CIM management cancel previously approved annual leave",
        ],
    },
    "ELM": {
        "legal": [
            "employee labor relations manual annual leave approved canceled",
            "ELM leave cancellation management revoke approved leave",
        ],
    },
}


def collect_decomposed_issues(analysis: dict | None) -> list[dict]:
    if not analysis:
        return []

    issues = []

    for field_name, issue_type in ISSUE_TYPE_FIELDS:
        for index, item in enumerate(analysis.get(field_name) or []):
            if not isinstance(item, dict):
                continue

            issue_name = str(item.get("issue") or "").strip()
            if not issue_name:
                continue

            issue_id = str(item.get("issue_id") or "").strip()
            if not issue_id:
                issue_id = f"{issue_type}_{index + 1}"

            issues.append(
                {
                    "issue_id": issue_id,
                    "issue_type": issue_type,
                    "issue": issue_name,
                    "search_queries": _normalize_string_list(
                        item.get("search_queries", [])
                    ),
                    "legal_synonyms": _normalize_string_list(
                        item.get("legal_synonyms", [])
                    ),
                }
            )

    if not issues:
        primary = str(analysis.get("primary_issue") or "").strip()
        if primary:
            issues.append(
                {
                    "issue_id": "primary_1",
                    "issue_type": "primary",
                    "issue": primary,
                    "search_queries": [],
                    "legal_synonyms": [],
                }
            )

    return issues


def build_dispute_frame_summary(dispute_frame: dict | None) -> str:
    if not dispute_frame or not isinstance(dispute_frame, dict):
        return ""

    lines = []

    summary = str(dispute_frame.get("summary") or "").strip()
    if summary:
        lines.append(f"Dispute summary: {summary}")

    for field_name, label in (
        ("management_actions", "Management actions described"),
        ("employee_actions", "Employee actions described"),
        ("union_concerns", "Union concerns to verify"),
        ("information_sought", "Information or records sought"),
    ):
        items = _normalize_string_list(dispute_frame.get(field_name, []))
        if items:
            lines.append(f"{label}: {'; '.join(items)}")

    return "\n".join(lines)


SAFETY_ISSUE_TOKENS = {
    "unsafe",
    "safety",
    "inspection",
    "hazard",
    "hazardous",
    "equipment",
    "operation",
    "operating",
    "protective",
    "injury",
    "accident",
    "osha",
}


def _append_safety_queries_from_issue_tokens(queries: list[str], issue_text: str) -> None:
    lowered = issue_text.lower()
    if not any(token in lowered for token in SAFETY_ISSUE_TOKENS):
        return

    tokens = [
        word
        for word in _tokenize(issue_text)
        if len(word) >= 4 and word not in STOPWORDS
    ]
    if not tokens:
        return

    content_tokens = [
        word
        for word in tokens
        if word not in SAFETY_ISSUE_TOKENS
    ]
    focus = " ".join(content_tokens[:6] or tokens[:6])

    for word in (content_tokens[:8] or tokens[:8]):
        queries.append(f"{word} safety workplace obligation")
        queries.append(f"unsafe working conditions {word}")

    queries.append(f"workplace safety {focus}")
    queries.append(f"employee safety rights {focus}")
    queries.append(f"contract safety and health {focus}")
    queries.append(f"union safety inspection {focus}")


def build_source_type_backfill_queries(
    issue: dict,
    dispute_frame: dict | None,
    source_type: str,
    question: str = "",
) -> list[str]:
    """Issue-type templates scoped to one indexed source type."""
    issue_type = str(issue.get("issue_type") or "").lower()
    templates = (
        SOURCE_TYPE_ISSUE_BACKFILL_TEMPLATES.get(str(source_type).upper(), {}).get(
            issue_type,
            [],
        )
    )
    if not templates:
        queries = build_issue_type_backfill_queries(issue, dispute_frame)
    else:
        issue_name = str(issue.get("issue") or "").strip()
        queries: list[str] = []
        for template in templates:
            queries.append(template)
            if issue_name:
                queries.append(f"{issue_name} {template}")

        frame_summary = build_dispute_frame_summary(dispute_frame)
        if frame_summary and issue_name:
            queries.append(f"{issue_name} {frame_summary[:80]}")

    if dispute_concerns_management_revoking_approved_leave(dispute_frame, question):
        dispute_templates = (
            DISPUTE_LEAVE_REVOCATION_BACKFILL.get(str(source_type).upper(), {}).get(
                issue_type,
                [],
            )
        )
        for template in dispute_templates:
            queries.append(template)
            issue_name = str(issue.get("issue") or "").strip()
            if issue_name:
                queries.append(f"{issue_name} {template}")

    unique_queries: list[str] = []
    seen: set[str] = set()
    for query in queries:
        cleaned = str(query or "").strip()
        lowered = cleaned.lower()
        if cleaned and lowered not in seen:
            unique_queries.append(cleaned)
            seen.add(lowered)
    return unique_queries


def build_issue_type_backfill_queries(
    issue: dict,
    dispute_frame: dict | None = None,
) -> list[str]:
    """Broader issue-type templates for empty per-issue pools after primary retrieval."""
    issue_type = str(issue.get("issue_type") or "").lower()
    templates = ISSUE_TYPE_BACKFILL_TEMPLATES.get(issue_type, [])
    if not templates:
        return []

    issue_name = str(issue.get("issue") or "").strip()
    queries: list[str] = []

    for template in templates:
        queries.append(template)
        if issue_name:
            queries.append(f"{issue_name} {template}")

    frame_summary = build_dispute_frame_summary(dispute_frame)
    if frame_summary and issue_name:
        queries.append(f"{issue_name} {frame_summary[:80]}")

    unique_queries: list[str] = []
    seen: set[str] = set()
    for query in queries:
        cleaned = str(query or "").strip()
        lowered = cleaned.lower()
        if cleaned and lowered not in seen:
            unique_queries.append(cleaned)
            seen.add(lowered)

    return unique_queries


def build_queries_for_issue(issue: dict, dispute_frame: dict | None) -> list[str]:
    queries = []

    issue_name = str(issue.get("issue") or "").strip()
    if issue_name:
        queries.append(issue_name)

    for query in issue.get("search_queries", []) or []:
        cleaned = str(query or "").strip()
        if cleaned:
            queries.append(cleaned)

    for synonym in issue.get("legal_synonyms", []) or []:
        cleaned = str(synonym or "").strip()
        if cleaned:
            queries.append(cleaned)

    frame_summary = build_dispute_frame_summary(dispute_frame)
    if frame_summary and issue_name:
        queries.append(f"{issue_name} {frame_summary[:120]}")

    issue_text = " ".join(queries)
    _append_safety_queries_from_issue_tokens(queries, issue_text)

    unique_queries = []
    seen = set()

    for query in queries:
        cleaned = str(query or "").strip()
        lowered = cleaned.lower()

        if cleaned and lowered not in seen:
            unique_queries.append(cleaned)
            seen.add(lowered)

    return unique_queries


def extract_issue_keywords_for_issue(
    issue: dict,
    dispute_frame: dict | None = None,
) -> list[str]:
    texts = []

    issue_name = str(issue.get("issue") or "").strip()
    if issue_name:
        texts.append(issue_name)

    for query in issue.get("search_queries", []) or []:
        cleaned = str(query or "").strip()
        if cleaned:
            texts.append(cleaned)

    for synonym in issue.get("legal_synonyms", []) or []:
        cleaned = str(synonym or "").strip()
        if cleaned:
            texts.append(cleaned)

    if dispute_frame:
        for field_name in (
            "summary",
            "management_actions",
            "employee_actions",
            "union_concerns",
            "information_sought",
        ):
            value = dispute_frame.get(field_name)
            if isinstance(value, list):
                texts.extend(str(item).strip() for item in value if str(item).strip())
            else:
                cleaned = str(value or "").strip()
                if cleaned:
                    texts.append(cleaned)

    seen = set()
    keywords = []

    for text in texts:
        for word in _tokenize(text):
            if word not in seen:
                seen.add(word)
                keywords.append(word)

    return keywords[:30]


def extract_issue_keywords(
    question: str,
    analysis: dict | None = None,
    expanded_queries: list[str] | None = None,
) -> list[str]:
    texts = [str(question or "").strip()]

    if analysis:
        primary = str(analysis.get("primary_issue") or "").strip()
        if primary:
            texts.append(primary)

        for category in analysis.get("issue_categories", []):
            cleaned = str(category or "").strip()
            if cleaned:
                texts.append(cleaned)

        for field_name, _issue_type in ISSUE_TYPE_FIELDS:
            for issue in analysis.get(field_name, []):
                if not isinstance(issue, dict):
                    continue

                issue_name = str(issue.get("issue") or "").strip()
                if issue_name:
                    texts.append(issue_name)

                for query in issue.get("search_queries", []):
                    cleaned = str(query or "").strip()
                    if cleaned:
                        texts.append(cleaned)

                for synonym in issue.get("legal_synonyms", []):
                    cleaned = str(synonym or "").strip()
                    if cleaned:
                        texts.append(cleaned)

        dispute_summary = build_dispute_frame_summary(
            analysis.get("dispute_frame")
        )
        if dispute_summary:
            texts.append(dispute_summary)

    if expanded_queries:
        texts.extend(str(q).strip() for q in expanded_queries if str(q).strip())

    seen = set()
    keywords = []

    for text in texts:
        for word in _tokenize(text):
            if word not in seen:
                seen.add(word)
                keywords.append(word)

    return keywords[:30]


def build_issue_context_summary(analysis: dict | None) -> str:
    if not analysis:
        return ""

    lines = []

    dispute_summary = build_dispute_frame_summary(
        analysis.get("dispute_frame")
    )
    if dispute_summary:
        lines.append(dispute_summary)

    primary = str(analysis.get("primary_issue") or "").strip()
    if primary:
        lines.append(f"Primary issue: {primary}")

    categories = analysis.get("issue_categories") or []
    if categories:
        lines.append(f"Issue categories: {', '.join(categories)}")

    label_map = {
        "legal_issues": "Legal issues to research",
        "remedial_issues": "Remedy issues to research",
        "timeline_issues": "Timeline issues to research",
        "information_rights_issues": "Information rights issues to research",
        "local_agreement_issues": "Local agreement issues to research",
    }

    for field_name, label in label_map.items():
        issues = analysis.get(field_name) or []
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            name = str(issue.get("issue") or "").strip()
            if name:
                lines.append(f"{label}: {name}")

    facts = analysis.get("facts_needed") or []
    if facts:
        lines.append(f"Facts still needed: {'; '.join(facts)}")

    return "\n".join(lines)


def management_duty_implicated(analysis: Mapping[str, Any] | None) -> bool:
    if not isinstance(analysis, Mapping):
        return False
    if analysis.get("management_duty_implicated"):
        return True
    issues = analysis.get("management_duty_issues") or []
    if isinstance(issues, list) and issues:
        return True
    discovered = analysis.get("discovered_issues") or []
    if isinstance(discovered, list):
        for item in discovered:
            if not isinstance(item, dict):
                continue
            domains = item.get("implicated_authority_domains") or []
            if SUPERVISOR_MANUAL_DOMAIN in domains:
                return True
            if str(item.get("issue_type") or "") == "management_duty":
                return True
    return False


def orchestrator_domains(
    analysis: Mapping[str, Any] | None,
    indexed_source_types: Iterable[str] | None = None,
) -> tuple[str, ...]:
    """Return retrieval domains to run for Analysis supplementation."""
    indexed = {str(item).upper() for item in (indexed_source_types or [])}
    domains: list[str] = ["contract"]
    if management_duty_implicated(analysis):
        domains.append("supervisor_manual")
    if "ARBITRATION" in indexed:
        domains.append("arbitration")
    return tuple(dict.fromkeys(domains))


def supervisor_manual_query(analysis: Mapping[str, Any] | None, fallback: str) -> str:
    if not isinstance(analysis, Mapping):
        return fallback
    queries: list[str] = []
    for item in analysis.get("management_duty_issues") or []:
        if not isinstance(item, dict):
            continue
        for query in item.get("search_queries") or []:
            cleaned = str(query or "").strip()
            if cleaned:
                queries.append(cleaned)
        issue = str(item.get("issue") or "").strip()
        if issue:
            queries.append(issue)
    if queries:
        return " ".join(dict.fromkeys(queries))[:500]
    return (
        "supervisor investigation documentation grievance handling "
        "management procedures required records"
    )


def information_rights_query(analysis: Mapping[str, Any] | None, fallback: str) -> str:
    if not isinstance(analysis, Mapping):
        return fallback
    queries: list[str] = []
    for item in analysis.get("information_rights_issues") or []:
        if not isinstance(item, dict):
            continue
        for query in item.get("search_queries") or []:
            cleaned = str(query or "").strip()
            if cleaned:
                queries.append(cleaned)
        issue = str(item.get("issue") or "").strip()
        if issue:
            queries.append(issue)
    if queries:
        return " ".join(dict.fromkeys(queries))[:500]
    return (
        "union request for information employer furnish records "
        "written union request relevant information"
    )



ISSUE_LIST_FIELDS = tuple(field for field, _kind in ISSUE_TYPE_FIELDS)


def build_search_queries(
    question: str,
    analysis: dict,
) -> list[str]:
    queries = [str(question or "").strip()]

    primary_issue = str(
        analysis.get("primary_issue") or ""
    ).strip()

    if primary_issue:
        queries.append(primary_issue)

    for category in analysis.get(
        "issue_categories",
        [],
    ):
        cleaned_category = str(category or "").strip()

        if cleaned_category:
            queries.append(cleaned_category)

    for field in ISSUE_LIST_FIELDS:
        for issue in analysis.get(field, []):
            if not isinstance(issue, dict):
                continue

            issue_name = str(
                issue.get("issue") or ""
            ).strip()

            if issue_name:
                queries.append(issue_name)

            for query in issue.get(
                "search_queries",
                [],
            ):
                cleaned_query = str(query or "").strip()

                if cleaned_query:
                    queries.append(cleaned_query)

            for synonym in issue.get(
                "legal_synonyms",
                [],
            ):
                cleaned_synonym = str(synonym or "").strip()

                if cleaned_synonym:
                    queries.append(cleaned_synonym)

    from app.services.issue_discovery import (
        named_provision_numbers,
        sanitize_research_queries,
    )
    from app.services.named_authority import extract_named_provisions

    allowed = named_provision_numbers(
        extract_named_provisions(question)
        + list(analysis.get("explicit_named_provisions") or [])
    )
    return sanitize_research_queries(queries, allowed)
