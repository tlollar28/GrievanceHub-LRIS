"""Fact-driven issue discovery for Analysis research.

Discovers reasonably implicated research issues from steward facts without
requiring the steward to name Articles. Does not decide the grievance or
hard-code contract article numbers into product logic.

Generic concept detection is allowed. Predetermined Article answers are not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from app.services.case_facts import CanonicalCaseFacts
from app.services.named_authority import NamedProvision, extract_named_provisions


CONTRACT_FAMILY_DOMAINS = ("contract_family",)
SUPERVISOR_MANUAL_DOMAIN = "supervisor_manual"
ARBITRATION_DOMAIN = "arbitration"

PLACEHOLDER_MISSING = frozenset(
    {
        "",
        "none",
        "none found",
        "n/a",
        "na",
        "null",
        "not found",
        "not applicable",
        "no authority",
        "no missing authority",
    }
)

_ARTICLE_LITERAL_RE = re.compile(
    r"\b(?:article|art\.?)\s+(\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)
_SECTION_LITERAL_RE = re.compile(
    r"\bsection\s+(\d+(?:\.\d+)*)\b",
    re.IGNORECASE,
)
_BARE_PROVISION_RE = re.compile(r"\b(\d+\.\d+(?:\.\d+)*)\b")

_EMPLOYMENT_ACTION_SIGNALS = (
    "terminat",
    "discharg",
    "removal",
    "removed",
    "fired",
    "separated",
    "separation",
)
_EMPLOYMENT_STATUS_SIGNALS = (
    "probation",
    "newly converted",
    "converted regular",
    "employee status",
    "career status",
)
_EMPLOYEE_CONTEXT_SIGNALS = (
    "employee",
    "grievant",
    "mail handler",
    "carrier",
    "clerk",
    "steward",
    "union",
)
_INFORMATION_SIGNALS = (
    "requested information",
    "information request",
    "request for information",
    "requested the file",
    "requested records",
    "requested documents",
    "union information",
    "personnel file",
    "written request for",
)
_NONRESPONSE_SIGNALS = (
    "has not received",
    "no response",
    "nothing back",
    "did not provide",
    "failed to provide",
    "ignored the request",
    "never responded",
)
_CORE_MANAGEMENT_DUTY_SIGNALS = (
    "investigat",
    "documentation",
    "document the",
    "grievance handling",
    "supervisor",
    "supervisory",
    "separation procedure",
    "information handling",
    "management procedure",
    "did not follow",
    "failed to follow",
    "required to",
)
_DISCIPLINE_SIGNALS = (
    "discipline",
    "just cause",
    "letter of warning",
    "suspension",
    "corrective action",
)
_OVERTIME_SIGNALS = (
    "overtime",
    "penalty overtime",
    "overtime list",
    "extra hours",
    "ot desired",
)
_LEAVE_SIGNALS = (
    "annual leave",
    "sick leave",
    "lwop",
    "leave without pay",
    "approved leave",
    "leave cancelled",
    "leave canceled",
    "leave denied",
    "leave request",
    "fmla",
)
_SAFETY_SIGNALS = (
    "unsafe",
    "safety hazard",
    "workplace safety",
    "injury",
    "accident",
    "hazardous",
    "protective equipment",
)
_SENIORITY_SIGNALS = (
    "seniority",
    "senior employee",
    "junior employee",
    "seniority roster",
    "seniority list",
)
_ASSIGNMENT_SIGNALS = (
    "duty assignment",
    "work assignment",
    "reassigned",
    "reassignment",
    "bid assignment",
    "job assignment",
)
_SCHEDULING_SIGNALS = (
    "schedule change",
    "hours of work",
    "starting time",
    "reporting time",
    "work week",
    "non-scheduled day",
)
_ATTENDANCE_SIGNALS = (
    "attendance",
    "tardy",
    "awol",
    "absent without",
    "attendance review",
    "unscheduled absence",
)
_REPRESENTATION_SIGNALS = (
    "representation rights",
    "union representation",
    "steward present",
    "weingarten",
    "right to a steward",
    "denied a steward",
)
_GRIEVANCE_PROCESS_SIGNALS = (
    "grievance meeting",
    "step 1 meeting",
    "refused to meet",
    "grievance not scheduled",
    "grievance processing",
    "failed to issue a decision",
    "untimely grievance response",
)


@dataclass(frozen=True)
class DiscoveredIssue:
    issue_id: str
    issue_type: str
    issue: str
    factual_basis: tuple[str, ...] = ()
    research_questions: tuple[str, ...] = ()
    implicated_authority_domains: tuple[str, ...] = CONTRACT_FAMILY_DOMAINS
    explicit_named_provisions: tuple[str, ...] = ()
    confidence: str = "medium"
    search_queries: tuple[str, ...] = ()
    legal_synonyms: tuple[str, ...] = ()
    why_it_matters: str = ""

    def as_analyzer_issue(self) -> dict[str, Any]:
        return {
            "issue_id": self.issue_id,
            "issue": self.issue,
            "why_it_matters": self.why_it_matters,
            "search_queries": list(self.search_queries),
            "legal_synonyms": list(self.legal_synonyms),
            "factual_basis": list(self.factual_basis),
            "research_questions": list(self.research_questions),
            "implicated_authority_domains": list(self.implicated_authority_domains),
            "explicit_named_provisions": list(self.explicit_named_provisions),
            "confidence": self.confidence,
            "issue_type": self.issue_type,
        }


@dataclass
class IssueDiscoveryResult:
    issues: list[DiscoveredIssue] = field(default_factory=list)
    management_duty_implicated: bool = False
    named_provisions: list[NamedProvision] = field(default_factory=list)

    def issue_types(self) -> set[str]:
        return {item.issue_type for item in self.issues}


def _corpus(*parts: Any) -> str:
    texts: list[str] = []
    for part in parts:
        if part is None:
            continue
        if isinstance(part, CanonicalCaseFacts):
            texts.extend(part.to_label_list())
            texts.extend(part.to_dict().keys())
            continue
        if isinstance(part, Mapping):
            texts.extend(f"{key} {value}" for key, value in part.items())
            continue
        if isinstance(part, (list, tuple, set)):
            texts.extend(str(item) for item in part)
            continue
        texts.append(str(part))
    return " ".join(texts).casefold()


def _contains_any(haystack: str, signals: Iterable[str]) -> bool:
    return any(signal in haystack for signal in signals)


def _factual_hits(facts: CanonicalCaseFacts, question: str, signals: Iterable[str]) -> list[str]:
    hits: list[str] = []
    for label in facts.to_label_list():
        lowered = label.casefold()
        if any(signal in lowered for signal in signals):
            hits.append(label)
    if not hits and _contains_any(question.casefold(), signals):
        cleaned = question.strip()
        if cleaned:
            hits.append(cleaned)
    return hits[:6]


def is_placeholder_missing(value: Any) -> bool:
    cleaned = str(value or "").strip().casefold()
    return cleaned in PLACEHOLDER_MISSING


def named_provision_numbers(named_provisions: Iterable[Any] | None) -> set[str]:
    numbers: set[str] = set()
    for item in named_provisions or []:
        if isinstance(item, NamedProvision):
            numbers.add(item.number.casefold())
            continue
        if isinstance(item, Mapping):
            number = str(item.get("number") or "").strip()
            if number:
                numbers.add(number.casefold())
            label = str(item.get("label") or item.get("raw") or "")
            for match in _ARTICLE_LITERAL_RE.finditer(label):
                numbers.add(match.group(1).casefold())
            continue
        text = str(item or "")
        for match in _ARTICLE_LITERAL_RE.finditer(text):
            numbers.add(match.group(1).casefold())
        number = text.strip()
        if re.fullmatch(r"\d+(?:\.\d+)*", number):
            numbers.add(number.casefold())
    numbers.discard("")
    return numbers


def strip_unjustified_article_literals(
    text: str,
    allowed_numbers: Iterable[str] | None = None,
) -> str:
    """Remove unlabeled Article/section numbers the steward did not name.

    Bare numeric quantities (hours, dates, amounts) are left intact. A query
    that is only a dotted provision number is dropped unless named.
    """
    allowed = {str(item).strip().casefold() for item in (allowed_numbers or []) if str(item).strip()}
    source = str(text or "").strip()
    if not source:
        return ""
    if _BARE_PROVISION_RE.fullmatch(source) and source.casefold() not in allowed:
        return ""

    def _keep(match: re.Match[str]) -> str:
        number = match.group(1).casefold()
        return match.group(0) if number in allowed else ""

    cleaned = _ARTICLE_LITERAL_RE.sub(_keep, source)
    cleaned = _SECTION_LITERAL_RE.sub(_keep, cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,;:-")
    return cleaned.strip()


def sanitize_research_queries(
    queries: Iterable[str],
    allowed_numbers: Iterable[str] | None = None,
) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for query in queries:
        cleaned = strip_unjustified_article_literals(str(query or "").strip(), allowed_numbers)
        lowered = cleaned.casefold()
        if cleaned and lowered not in seen:
            unique.append(cleaned)
            seen.add(lowered)
    return unique


def _add_issue(
    issues: list[DiscoveredIssue],
    *,
    issue_id: str,
    issue_type: str,
    issue: str,
    factual_basis: Iterable[str],
    research_questions: Iterable[str],
    search_queries: Iterable[str],
    legal_synonyms: Iterable[str],
    why_it_matters: str,
    domains: tuple[str, ...] = CONTRACT_FAMILY_DOMAINS,
    named_labels: tuple[str, ...] = (),
    allowed_numbers: Iterable[str] | None = None,
) -> None:
    if any(item.issue_id == issue_id for item in issues):
        return
    issues.append(
        DiscoveredIssue(
            issue_id=issue_id,
            issue_type=issue_type,
            issue=issue,
            factual_basis=tuple(item for item in factual_basis if str(item).strip()),
            research_questions=tuple(research_questions),
            implicated_authority_domains=domains,
            explicit_named_provisions=named_labels,
            search_queries=tuple(
                sanitize_research_queries(search_queries, allowed_numbers)
            ),
            legal_synonyms=tuple(legal_synonyms),
            why_it_matters=why_it_matters,
        )
    )


def _has_employment_separation(haystack: str) -> bool:
    """True only for personnel actions, not casual uses of 'probation'."""
    if _contains_any(haystack, _EMPLOYMENT_ACTION_SIGNALS):
        return True
    if not _contains_any(haystack, _EMPLOYMENT_STATUS_SIGNALS):
        return False
    return _contains_any(haystack, _EMPLOYEE_CONTEXT_SIGNALS) and _contains_any(
        haystack,
        _EMPLOYMENT_ACTION_SIGNALS + ("grievance procedure", "separated from", "during probation"),
    )


def discover_issues(
    question: str,
    known_facts: Any = None,
    *,
    named_provisions: Iterable[NamedProvision] | None = None,
    conversation_context: str = "",
) -> IssueDiscoveryResult:
    facts = CanonicalCaseFacts.from_any(known_facts)
    haystack = _corpus(question, facts, conversation_context, facts.to_dict())
    provisions = list(named_provisions or [])
    if not provisions:
        provisions = extract_named_provisions(
            "\n".join(part for part in (question, conversation_context) if part)
        )
    named_labels = tuple(item.label for item in provisions)
    allowed_numbers = named_provision_numbers(provisions)
    issues: list[DiscoveredIssue] = []

    if _has_employment_separation(haystack):
        status_focus = _contains_any(haystack, _EMPLOYMENT_STATUS_SIGNALS)
        basis = _factual_hits(
            facts,
            question,
            _EMPLOYMENT_ACTION_SIGNALS + _EMPLOYMENT_STATUS_SIGNALS,
        )
        if status_focus:
            research_questions = (
                "What contractual or employment-status rules govern a separation "
                "during a probationary or newly converted period?",
                "What facts about employee status and timing still need to be confirmed?",
            )
            search_queries = (
                "employee status removal discharge grievance access contractual rights",
                "probationary employee termination grievance procedure employee status",
                "newly converted regular separation contractual rights",
            )
            synonyms = (
                "employment status separation",
                "probationary separation",
                "discharge during probation",
            )
            why = (
                "The facts describe a separation involving probationary or newly "
                "converted status. Research should identify any controlling or "
                "limiting language on grievability without treating that finding "
                "as the end of other independent issues."
            )
        else:
            research_questions = (
                "What contractual rules govern this reported separation or removal?",
                "What facts about employee status and timing still need to be confirmed?",
            )
            search_queries = (
                "employee removal discharge termination grievance procedure",
                "contractual rights after separation or removal",
            )
            synonyms = ("removal", "discharge", "employee status")
            why = (
                "The facts describe a separation or removal. Research should identify "
                "governing or limiting language from the indexed corpus rather than "
                "assuming a predetermined provision."
            )
        _add_issue(
            issues,
            issue_id="discovered_separation_1",
            issue_type="employment_status_separation",
            issue=(
                "Whether the employee's status and the reported separation "
                "are subject to the grievance procedure"
            ),
            factual_basis=basis,
            research_questions=research_questions,
            search_queries=search_queries,
            legal_synonyms=synonyms,
            why_it_matters=why,
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _INFORMATION_SIGNALS) or (
        _contains_any(haystack, ("union requested", "steward requested"))
        and _contains_any(haystack, _NONRESPONSE_SIGNALS + ("information", "records", "documents", "file"))
    ):
        basis = _factual_hits(
            facts,
            question,
            _INFORMATION_SIGNALS + _NONRESPONSE_SIGNALS,
        )
        _add_issue(
            issues,
            issue_id="discovered_information_1",
            issue_type="information_request",
            issue=(
                "Whether the union has an independent right to requested "
                "information about the action"
            ),
            factual_basis=basis,
            research_questions=(
                "What contractual provisions govern union access to relevant information?",
                "What interpretive or related employment-manual authority applies?",
                "Was information requested, and did management respond?",
            ),
            search_queries=(
                "union right to relevant information requested from management",
                "employer furnish information written union request personnel records",
                "steward information request relevant to grievance",
            ),
            legal_synonyms=(
                "information request",
                "union records access",
                "furnish information",
            ),
            why_it_matters=(
                "The facts describe a union information or records request. "
                "That issue is independent of whether any underlying personnel "
                "action itself is grievable."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    management_duty = _contains_any(haystack, _CORE_MANAGEMENT_DUTY_SIGNALS)
    if not management_duty and any(
        item.issue_type == "information_request" for item in issues
    ):
        management_duty = _contains_any(haystack, _NONRESPONSE_SIGNALS)
    if management_duty:
        basis = _factual_hits(
            facts,
            question,
            _CORE_MANAGEMENT_DUTY_SIGNALS + _NONRESPONSE_SIGNALS,
        )
        _add_issue(
            issues,
            issue_id="discovered_management_duty_1",
            issue_type="management_duty",
            issue=(
                "Whether management followed required supervisory procedures "
                "for investigation, documentation, information handling, or the "
                "reported personnel action"
            ),
            factual_basis=basis,
            research_questions=(
                "What supervisory or management-procedure guidance required management to do?",
                "What do the known facts show management actually did?",
            ),
            search_queries=(
                "supervisor investigation documentation grievance handling procedures",
                "management response to union information request required records",
                "supervisory responsibilities personnel action documentation",
            ),
            legal_synonyms=(
                "supervisory procedure",
                "management duty",
                "required documentation",
            ),
            why_it_matters=(
                "The facts reasonably implicate what management was supposed to do. "
                "Supervisory guidance is management-duty evidence, not National "
                "Agreement language."
            ),
            domains=(SUPERVISOR_MANUAL_DOMAIN,),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _DISCIPLINE_SIGNALS) and not any(
        item.issue_type == "employment_status_separation" for item in issues
    ):
        _add_issue(
            issues,
            issue_id="discovered_discipline_1",
            issue_type="discipline",
            issue="Whether any disciplinary or just-cause standards are implicated",
            factual_basis=_factual_hits(facts, question, _DISCIPLINE_SIGNALS),
            research_questions=(
                "What disciplinary standards, if any, apply to the reported action?",
            ),
            search_queries=(
                "just cause discipline removal warning suspension contractual standard",
            ),
            legal_synonyms=("discipline", "just cause"),
            why_it_matters=(
                "The facts mention discipline. Research should identify any "
                "applicable standards without assuming a violation."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _OVERTIME_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_overtime_1",
            issue_type="overtime",
            issue="Whether overtime or extra-hour assignment rules are implicated",
            factual_basis=_factual_hits(facts, question, _OVERTIME_SIGNALS),
            research_questions=(
                "What contractual rules govern overtime or extra-hour assignments?",
                "What related assignment or scheduling authority may apply?",
            ),
            search_queries=(
                "overtime assignment extra hours contractual rights",
                "overtime desired list assignment obligations",
            ),
            legal_synonyms=("overtime", "extra hours"),
            why_it_matters=(
                "The facts describe an overtime or extra-hour dispute. Retrieval "
                "must identify the governing provisions from the indexed corpus."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _LEAVE_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_leave_1",
            issue_type="leave",
            issue="Whether leave-granting, cancellation, or leave-selection rules are implicated",
            factual_basis=_factual_hits(facts, question, _LEAVE_SIGNALS),
            research_questions=(
                "What contractual or manual rules govern the reported leave action?",
            ),
            search_queries=(
                "annual leave sick leave approved leave contractual entitlement",
                "leave cancellation emergency commitment honored",
            ),
            legal_synonyms=("leave", "annual leave"),
            why_it_matters=(
                "The facts describe a leave-related dispute. Research should retrieve "
                "leave authority rather than assuming a predetermined article."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _SAFETY_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_safety_1",
            issue_type="safety",
            issue="Whether workplace safety or management safety responsibilities are implicated",
            factual_basis=_factual_hits(facts, question, _SAFETY_SIGNALS),
            research_questions=(
                "What contractual safety or health rules may apply?",
                "What management safety procedures should be verified?",
            ),
            search_queries=(
                "workplace safety health employee rights unsafe conditions",
                "management safety responsibilities hazard inspection",
            ),
            legal_synonyms=("safety", "unsafe working conditions"),
            why_it_matters=(
                "The facts describe a safety issue. Safety rules and management "
                "safety duties should be researched separately."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )
        if not any(item.issue_type == "management_duty" for item in issues):
            _add_issue(
                issues,
                issue_id="discovered_management_duty_1",
                issue_type="management_duty",
                issue="Whether management followed required safety or supervisory procedures",
                factual_basis=_factual_hits(facts, question, _SAFETY_SIGNALS + _CORE_MANAGEMENT_DUTY_SIGNALS),
                research_questions=(
                    "What supervisory safety or management-procedure guidance applies?",
                ),
                search_queries=(
                    "supervisor safety responsibilities hazard inspection documentation",
                ),
                legal_synonyms=("supervisory safety duty", "management duty"),
                why_it_matters=(
                    "Safety facts reasonably implicate what management was supposed to do."
                ),
                domains=(SUPERVISOR_MANUAL_DOMAIN,),
                named_labels=named_labels,
                allowed_numbers=allowed_numbers,
            )

    if _contains_any(haystack, _SENIORITY_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_seniority_1",
            issue_type="seniority",
            issue="Whether seniority rules are implicated by the reported assignment or selection",
            factual_basis=_factual_hits(facts, question, _SENIORITY_SIGNALS),
            research_questions=(
                "What seniority or assignment-selection rules may apply?",
            ),
            search_queries=(
                "seniority assignment selection roster contractual rights",
            ),
            legal_synonyms=("seniority", "senior employee"),
            why_it_matters=(
                "The facts mention seniority. Research should retrieve seniority "
                "authority from the indexed corpus."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _ASSIGNMENT_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_assignment_1",
            issue_type="assignment",
            issue="Whether duty-assignment or reassignment rules are implicated",
            factual_basis=_factual_hits(facts, question, _ASSIGNMENT_SIGNALS),
            research_questions=(
                "What contractual assignment or reassignment rules may apply?",
            ),
            search_queries=(
                "duty assignment reassignment bid contractual rights",
            ),
            legal_synonyms=("assignment", "reassignment"),
            why_it_matters=(
                "The facts describe an assignment dispute. Retrieval determines "
                "the governing provisions."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _SCHEDULING_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_scheduling_1",
            issue_type="scheduling",
            issue="Whether hours-of-work or schedule-change rules are implicated",
            factual_basis=_factual_hits(facts, question, _SCHEDULING_SIGNALS),
            research_questions=(
                "What contractual scheduling or hours-of-work rules may apply?",
            ),
            search_queries=(
                "hours of work schedule change reporting time contractual rights",
            ),
            legal_synonyms=("schedule", "hours of work"),
            why_it_matters=(
                "The facts describe a scheduling dispute. Research should retrieve "
                "hours-of-work authority rather than assuming a provision."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _ATTENDANCE_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_attendance_1",
            issue_type="attendance",
            issue="Whether attendance rules or related discipline standards are implicated",
            factual_basis=_factual_hits(facts, question, _ATTENDANCE_SIGNALS),
            research_questions=(
                "What attendance or related disciplinary standards may apply?",
            ),
            search_queries=(
                "attendance tardiness absence disciplinary standard contractual rules",
            ),
            legal_synonyms=("attendance", "unscheduled absence"),
            why_it_matters=(
                "The facts describe an attendance issue. Research should identify "
                "applicable standards from the corpus."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _REPRESENTATION_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_representation_1",
            issue_type="representation",
            issue="Whether union representation rights during the reported interaction are implicated",
            factual_basis=_factual_hits(facts, question, _REPRESENTATION_SIGNALS),
            research_questions=(
                "What representation or steward-presence rules may apply?",
            ),
            search_queries=(
                "union representation steward presence investigatory interview rights",
            ),
            legal_synonyms=("representation", "steward presence"),
            why_it_matters=(
                "The facts mention representation rights. Retrieval must locate "
                "any applicable authority in the indexed corpus."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    if _contains_any(haystack, _GRIEVANCE_PROCESS_SIGNALS):
        _add_issue(
            issues,
            issue_id="discovered_grievance_process_1",
            issue_type="grievance_processing",
            issue="Whether grievance-processing or meeting-procedure rules are implicated",
            factual_basis=_factual_hits(facts, question, _GRIEVANCE_PROCESS_SIGNALS),
            research_questions=(
                "What grievance-procedure rules govern meetings, responses, or processing?",
            ),
            search_queries=(
                "grievance procedure meeting response decision contractual process",
            ),
            legal_synonyms=("grievance processing", "step meeting"),
            why_it_matters=(
                "The facts describe grievance processing. Research should retrieve "
                "procedure authority independently of the underlying merits."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    for provision in provisions:
        _add_issue(
            issues,
            issue_id=f"discovered_named_{provision.number.replace('.', '_')}",
            issue_type="named_authority",
            issue=f"Applicability of {provision.label}",
            factual_basis=(provision.label,),
            research_questions=(
                f"Does the indexed corpus contain reliable text for {provision.label}?",
                f"If found, does {provision.label} appear applicable to these facts?",
            ),
            search_queries=(provision.label,),
            legal_synonyms=(provision.number, provision.label),
            why_it_matters=(
                "The steward explicitly named this provision, so it is a mandatory "
                "retrieval obligation even if it later appears inapplicable."
            ),
            named_labels=named_labels,
            allowed_numbers=allowed_numbers,
        )

    return IssueDiscoveryResult(
        issues=issues,
        management_duty_implicated=any(
            SUPERVISOR_MANUAL_DOMAIN in item.implicated_authority_domains
            for item in issues
        ),
        named_provisions=provisions,
    )


def collect_generated_queries(
    question: str,
    known_facts: Any = None,
    *,
    conversation_context: str = "",
) -> dict[str, Any]:
    """Return discovered issues and the concept-based queries they generate."""
    discovery = discover_issues(
        question,
        known_facts,
        conversation_context=conversation_context,
    )
    queries: list[str] = []
    by_issue: dict[str, list[str]] = {}
    for issue in discovery.issues:
        issue_queries = list(issue.search_queries) + list(issue.research_questions)
        by_issue[issue.issue_type] = issue_queries
        queries.extend(issue.search_queries)
    return {
        "issue_types": sorted(discovery.issue_types()),
        "management_duty_implicated": discovery.management_duty_implicated,
        "named_provisions": [item.label for item in discovery.named_provisions],
        "queries": sanitize_research_queries(
            queries,
            named_provision_numbers(discovery.named_provisions),
        ),
        "queries_by_issue": by_issue,
        "issues": [issue.as_analyzer_issue() for issue in discovery.issues],
    }


_ANALYZER_FIELD_BY_TYPE = {
    "employment_status_separation": "legal_issues",
    "discipline": "legal_issues",
    "overtime": "legal_issues",
    "leave": "legal_issues",
    "safety": "legal_issues",
    "seniority": "legal_issues",
    "assignment": "legal_issues",
    "scheduling": "legal_issues",
    "attendance": "legal_issues",
    "representation": "legal_issues",
    "grievance_processing": "legal_issues",
    "named_authority": "legal_issues",
    "information_request": "information_rights_issues",
    "management_duty": "management_duty_issues",
}


def merge_into_analysis(
    analysis: dict[str, Any] | None,
    discovery: IssueDiscoveryResult,
) -> dict[str, Any]:
    """Idempotently merge discovered issues into a LegalIssueAnalyzer payload."""
    merged = dict(analysis or {})
    for field in (
        "legal_issues",
        "remedial_issues",
        "timeline_issues",
        "information_rights_issues",
        "local_agreement_issues",
        "management_duty_issues",
    ):
        current = merged.get(field)
        merged[field] = list(current) if isinstance(current, list) else []

    allowed_numbers = named_provision_numbers(discovery.named_provisions)
    existing_ids = {
        str(item.get("issue_id") or "")
        for field in (
            "legal_issues",
            "information_rights_issues",
            "management_duty_issues",
            "remedial_issues",
            "timeline_issues",
            "local_agreement_issues",
        )
        for item in merged.get(field) or []
        if isinstance(item, dict)
    }
    existing_text = {
        str(item.get("issue") or "").strip().casefold()
        for field in (
            "legal_issues",
            "information_rights_issues",
            "management_duty_issues",
        )
        for item in merged.get(field) or []
        if isinstance(item, dict)
    }

    for field in (
        "legal_issues",
        "information_rights_issues",
        "management_duty_issues",
        "remedial_issues",
        "timeline_issues",
        "local_agreement_issues",
    ):
        cleaned_items = []
        for item in merged.get(field) or []:
            if not isinstance(item, dict):
                continue
            updated = dict(item)
            updated["search_queries"] = sanitize_research_queries(
                updated.get("search_queries") or [],
                allowed_numbers,
            )
            cleaned_items.append(updated)
        merged[field] = cleaned_items

    categories = [
        str(item).strip()
        for item in (merged.get("issue_categories") or [])
        if str(item).strip()
    ]
    for issue in discovery.issues:
        field = _ANALYZER_FIELD_BY_TYPE.get(issue.issue_type, "legal_issues")
        if issue.issue_id in existing_ids:
            continue
        if issue.issue.strip().casefold() in existing_text:
            continue
        merged.setdefault(field, []).append(issue.as_analyzer_issue())
        existing_ids.add(issue.issue_id)
        existing_text.add(issue.issue.strip().casefold())
        if issue.issue_type not in categories:
            categories.append(issue.issue_type)
    merged["issue_categories"] = categories
    merged["discovered_issues"] = [issue.as_analyzer_issue() for issue in discovery.issues]
    merged["management_duty_implicated"] = discovery.management_duty_implicated
    corpus = _corpus(
        merged.get("primary_issue"),
        merged.get("known_facts"),
        *(item.factual_basis for item in discovery.issues),
    )
    if "leave" not in corpus and "lwop" not in corpus:
        merged["issue_categories"] = [
            item
            for item in merged["issue_categories"]
            if "leave" not in str(item).casefold()
        ]
        legal_issues = [
            item
            for item in merged.get("legal_issues") or []
            if not (
                isinstance(item, dict)
                and "leave" in str(item.get("issue") or "").casefold()
                and "information" not in str(item.get("issue") or "").casefold()
            )
        ]
        merged["legal_issues"] = legal_issues
    if discovery.named_provisions and not merged.get("explicit_named_provisions"):
        merged["explicit_named_provisions"] = [
            {"label": item.label, "number": item.number, "kind": item.kind}
            for item in discovery.named_provisions
        ]
    possible = [
        str(item).strip().upper()
        for item in (merged.get("possible_sources") or [])
        if str(item).strip()
    ]
    if discovery.issues and "CONTRACT" not in possible:
        possible.extend(["CONTRACT", "CIM", "ELM", "LMOU"])
    if discovery.management_duty_implicated and "SUPERVISOR_MANUAL" not in possible:
        possible.append("SUPERVISOR_MANUAL")
    merged["possible_sources"] = list(dict.fromkeys(possible))
    return merged
