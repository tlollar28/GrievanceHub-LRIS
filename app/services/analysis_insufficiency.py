"""Steward-facing Analysis insufficiency copy.

Internal retrieval identifiers stay in evaluation/trace objects. This module
translates them into useful questions, evidence requests, and authority-status
language derived from the current case.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

INTERNAL_DIAGNOSTIC_IDS = (
    "missing_source_types",
    "issues_without_supporting_authority",
    "facts_still_needed",
    "found_source_types",
    "unindexed_sources_requested",
    "authority_topics_unavailable_in_index",
    "source_coverage_audit",
)

_SOURCE_LABELS = {
    "CONTRACT": "the National Agreement",
    "CIM": "the Contract Interpretation Manual",
    "ELM": "the Employee and Labor Relations Manual",
    "LMOU": "the local memorandum of understanding",
    "HANDBOOK": "an applicable handbook",
    "MANUAL": "an applicable manual",
}

_STOPWORDS = {
    "the",
    "a",
    "an",
    "of",
    "and",
    "or",
    "to",
    "for",
    "in",
    "on",
    "was",
    "were",
    "is",
    "be",
    "this",
    "that",
    "with",
    "from",
    "what",
    "when",
    "where",
    "why",
    "who",
    "how",
    "did",
    "does",
    "still",
    "needed",
    "please",
    "provide",
    "confirm",
}

_EVIDENCE_HINTS = (
    "notice",
    "document",
    "letter",
    "email",
    "e-mail",
    "record",
    "statement",
    "form",
    "file",
    "posting",
    "timesheet",
    "time card",
    "clock ring",
    "attendance",
    "seniority",
    "correspondence",
    "pdf",
    "photo",
    "screenshot",
    "write-up",
    "write up",
    "warning",
    "proposal",
    "decision letter",
    "ps form",
    "low",
    "letter of warning",
    "emergency placement",
    "witness",
)

_DATE_RE = re.compile(
    r"\b(20\d{2}|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?|"
    r"january|february|march|april|may|june|july|august|september|"
    r"october|november|december|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday)\b",
    re.IGNORECASE,
)

# Generic slots fire only when the current case text makes them relevant.
_CASE_SLOTS: tuple[dict[str, Any], ...] = (
    {
        "id": "management_reason",
        "kind": "information",
        "triggers": (
            "walked out",
            "walkout",
            "removed",
            "sent home",
            "emergency placement",
            "suspended",
            "discipline",
            "fired",
            "removed from the floor",
        ),
        "known": (
            "reason",
            "because",
            "stated that",
            "said that",
            "management said",
            "management told",
            "for alleged",
        ),
        "text": "What reason did management give for the action?",
    },
    {
        "id": "discipline_issued",
        "kind": "information",
        "triggers": (
            "walked out",
            "walkout",
            "removed",
            "sent home",
            "discipline",
            "suspended",
            "emergency placement",
        ),
        "known": (
            "letter of warning",
            "low",
            "suspension",
            "emergency placement",
            "removal",
            "14-day",
            "7-day",
            "notice of discipline",
            "no discipline",
            "not issued",
        ),
        "text": "Was written discipline, emergency placement, or a suspension issued?",
    },
    {
        "id": "incident_date",
        "kind": "information",
        "triggers": (
            "walked out",
            "incident",
            "discipline",
            "removed",
            "overtime",
            "leave",
            "denied",
        ),
        "known_fn": "date",
        "text": "On what date did the incident or management action occur?",
    },
    {
        "id": "location",
        "kind": "information",
        "triggers": (
            "walked out",
            "incident",
            "removed",
            "installation",
            "facility",
            "station",
        ),
        "known": (
            "installation",
            "facility",
            "station",
            "post office",
            "plant",
            "workroom",
            "location",
        ),
        "text": "Where did this happen (installation, station, or work area)?",
    },
    {
        "id": "events_before",
        "kind": "information",
        "triggers": (
            "walked out",
            "walkout",
            "removed",
            "sent home",
            "emergency placement",
        ),
        "known": (
            "immediately before",
            "just before",
            "prior to the",
            "leading up",
            "argument",
            "discussion with",
        ),
        "text": "What happened immediately before the management action?",
    },
    {
        "id": "prior_discipline",
        "kind": "information",
        "triggers": (
            "discipline",
            "suspended",
            "removal",
            "letter of warning",
            "walked out",
        ),
        "known": (
            "prior discipline",
            "previous discipline",
            "past record",
            "no prior",
            "clean record",
            "last chance",
        ),
        "text": "Is there relevant prior discipline on the employee's record?",
    },
    {
        "id": "discipline_notice",
        "kind": "evidence",
        "triggers": (
            "discipline",
            "letter of warning",
            "suspended",
            "emergency placement",
            "walked out",
            "removal",
        ),
        "known": (
            "discipline notice",
            "letter of warning",
            "notice of discipline",
            "emergency placement notice",
        ),
        "text": "Upload the discipline notice, letter of warning, or placement paperwork.",
    },
    {
        "id": "witness_statements",
        "kind": "evidence",
        "triggers": (
            "walked out",
            "argument",
            "witness",
            "altercation",
            "removed",
        ),
        "known": (
            "witness statement",
            "witness statements",
            "coworker statement",
        ),
        "text": "Upload any witness statements or notes from people who saw the incident.",
    },
)


def source_type_label(source_type: str) -> str:
    key = str(source_type or "").strip().upper()
    return _SOURCE_LABELS.get(key, key.replace("_", " ").title() or "an approved source")


def contains_internal_diagnostic_id(text: str) -> bool:
    blob = str(text or "")
    return any(identifier in blob for identifier in INTERNAL_DIAGNOSTIC_IDS)


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in _normalize(text).split()
        if len(token) >= 4 and token not in _STOPWORDS
    }


def _flatten_known(value: Any, acc: list[str]) -> None:
    if value is None:
        return
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned:
            acc.append(cleaned)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (str, int, float)) and str(item).strip():
                acc.append(f"{key}: {item}")
            else:
                _flatten_known(item, acc)
        return
    if isinstance(value, (list, tuple, set)):
        for item in value:
            _flatten_known(item, acc)


def collect_known_corpus(
    *,
    known_facts: Any = None,
    case_memory: dict | None = None,
    messages: Iterable[dict] | None = None,
    assets: Iterable[dict] | None = None,
    initial_question: str | None = None,
    case_title: str | None = None,
) -> str:
    parts: list[str] = []
    if initial_question:
        parts.append(str(initial_question))
    if case_title:
        parts.append(str(case_title))
    _flatten_known(known_facts, parts)
    if isinstance(case_memory, dict):
        _flatten_known(case_memory.get("facts"), parts)
        _flatten_known(case_memory.get("identity_and_facts"), parts)
        _flatten_known(case_memory.get("conversation_meanings"), parts)
        _flatten_known(case_memory.get("conversation_summaries"), parts)
        _flatten_known(case_memory.get("evidence_summaries"), parts)
        _flatten_known(case_memory.get("resolved_questions"), parts)
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        content = _clean(message.get("content"))
        if content:
            parts.append(content)
    for asset in assets or []:
        if not isinstance(asset, dict):
            continue
        for key in (
            "original_filename",
            "filename",
            "title",
            "display_name",
            "extracted_text",
            "text_preview",
            "summary",
            "category",
            "asset_category",
        ):
            value = _clean(asset.get(key))
            if value:
                parts.append(value)
    return "\n".join(parts)


def already_known(needed: str, known_corpus: str) -> bool:
    needed_text = _clean(needed)
    if not needed_text or not known_corpus:
        return False
    needed_norm = _normalize(needed_text)
    known_norm = _normalize(known_corpus)
    if len(needed_norm) >= 8 and needed_norm in known_norm:
        return True
    tokens = _tokens(needed_text)
    if not tokens:
        return False
    hits = sum(1 for token in tokens if token in known_norm)
    if hits == 0:
        return False
    return hits >= min(2, len(tokens)) or hits / len(tokens) >= 0.6


def looks_like_evidence(text: str) -> bool:
    lowered = text.lower()
    return any(hint in lowered for hint in _EVIDENCE_HINTS)


def evidence_already_present(needed: str, known_corpus: str, assets: Iterable[dict] | None) -> bool:
    if already_known(needed, known_corpus):
        return True
    needed_tokens = _tokens(needed)
    for asset in assets or []:
        if not isinstance(asset, dict):
            continue
        haystack = " ".join(
            _clean(asset.get(key))
            for key in ("original_filename", "filename", "title", "display_name", "category")
        )
        if already_known(needed, haystack):
            return True
        if needed_tokens and _tokens(haystack) & needed_tokens:
            return True
    return False


def _date_known(known_corpus: str) -> bool:
    return bool(_DATE_RE.search(known_corpus or ""))


def _slot_known(slot: dict[str, Any], known_corpus: str) -> bool:
    if slot.get("known_fn") == "date":
        return _date_known(known_corpus)
    markers = tuple(slot.get("known") or ())
    lowered = known_corpus.lower()
    return any(marker in lowered for marker in markers)


def _case_text_matches(triggers: Iterable[str], case_text: str) -> bool:
    lowered = case_text.lower()
    return any(trigger in lowered for trigger in triggers)


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = _clean(item)
        if not cleaned:
            continue
        key = _normalize(cleaned)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def _candidate_facts(issue_analysis: dict | None, legal_issues: dict | None) -> list[str]:
    analysis = issue_analysis or {}
    issues = legal_issues or {}
    values: list[str] = []
    for item in analysis.get("facts_needed") or []:
        values.append(_clean(item))
    for item in issues.get("missing_facts") or []:
        values.append(_clean(item))
    for item in analysis.get("information_sought") or []:
        values.append(_clean(item))
    frame = analysis.get("dispute_frame")
    if isinstance(frame, dict):
        for key in ("facts_needed", "unknowns"):
            for item in frame.get(key) or []:
                values.append(_clean(item))
    return _unique(values)


def authority_status_message(retrieval_gaps: dict | None) -> str | None:
    gaps = retrieval_gaps or {}
    missing_types = [source_type_label(item) for item in (gaps.get("missing_source_types") or [])]
    unindexed = [source_type_label(item) for item in (gaps.get("unindexed_sources_requested") or [])]
    topics = [
        str(topic).replace("_", " ").strip()
        for topic in (gaps.get("authority_topics_unavailable_in_index") or [])
        if str(topic).strip()
    ]
    unsupported_issues = [
        _clean(item) for item in (gaps.get("issues_without_supporting_authority") or []) if _clean(item)
    ]
    if not (missing_types or unindexed or topics or unsupported_issues):
        return None

    message = (
        "The case facts are available, but GrievanceHub has not identified enough "
        "reliable supporting authority to generate a grounded Analysis Report."
    )
    for identifier in INTERNAL_DIAGNOSTIC_IDS:
        message = message.replace(identifier, "")
    return message.strip()


def build_steward_insufficiency(
    *,
    issue_analysis: dict | None = None,
    retrieval_gaps: dict | None = None,
    known_facts: Any = None,
    case_memory: dict | None = None,
    messages: Iterable[dict] | None = None,
    assets: Iterable[dict] | None = None,
    initial_question: str | None = None,
    case_title: str | None = None,
    legal_issues: dict | None = None,
) -> dict[str, Any]:
    """Build steward-visible insufficiency content from actual case context."""

    known_corpus = collect_known_corpus(
        known_facts=known_facts,
        case_memory=case_memory,
        messages=messages,
        assets=assets,
        initial_question=initial_question,
        case_title=case_title,
    )
    case_text = known_corpus
    information: list[str] = []
    evidence: list[str] = []

    for item in _candidate_facts(issue_analysis, legal_issues):
        if looks_like_evidence(item):
            if not evidence_already_present(item, known_corpus, assets):
                evidence.append(item)
        elif not already_known(item, known_corpus):
            information.append(item)

    authority_gap = authority_status_message(retrieval_gaps)
    authority_only = bool(authority_gap) and not information and not evidence

    if not authority_only:
        for slot in _CASE_SLOTS:
            if not _case_text_matches(slot["triggers"], case_text):
                continue
            if _slot_known(slot, known_corpus):
                continue
            text = slot["text"]
            if already_known(text, known_corpus):
                continue
            if slot["kind"] == "evidence":
                if not evidence_already_present(text, known_corpus, assets):
                    evidence.append(text)
            else:
                information.append(text)

    information = _unique(information)
    evidence = _unique(evidence)
    if authority_gap and not information and not evidence:
        authority_only = True
        authority_status = authority_gap
    elif authority_gap and (information or evidence):
        authority_only = False
        authority_status = (
            "GrievanceHub also has not identified enough reliable supporting authority yet."
        )
    else:
        authority_status = authority_gap

    sections: dict[str, Any] = {
        "heading": "More information needed",
        "valid_report": False,
        "summary": (
            "There isn't enough information yet to generate a reliable Analysis Report."
        ),
        "information_still_needed": information,
        "evidence_that_would_help": evidence,
        "authority_status": authority_status,
        "next_steps": (
            "Add the missing information in Ask the AI or upload supporting material, "
            "then generate the Analysis Report again."
        ),
    }
    if authority_only:
        sections["summary"] = (
            "The case facts are available, but GrievanceHub has not identified enough "
            "reliable supporting authority to generate a grounded Analysis Report."
        )
        sections["next_steps"] = ""
    elif not information and not evidence and not authority_status:
        sections["next_steps"] = (
            "Add the missing information in Ask the AI or upload supporting material, "
            "then generate the Analysis Report again."
        )
    return sections


def unindexed_actionable(retrieval_gaps: dict | None) -> bool:
    gaps = retrieval_gaps or {}
    return bool(gaps.get("unindexed_sources_requested"))


def steward_visible_text(payload: dict[str, Any] | None) -> str:
    payload = payload or {}
    chunks = [
        payload.get("heading"),
        payload.get("summary"),
        payload.get("authority_status"),
        payload.get("next_steps"),
        *(payload.get("information_still_needed") or []),
        *(payload.get("evidence_that_would_help") or []),
    ]
    return "\n".join(_clean(item) for item in chunks if _clean(item))
