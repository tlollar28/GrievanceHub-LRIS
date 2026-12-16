"""Neutral deterministic case-fact extraction.

Depends on ``case_fact_contracts`` and ``case_fact_spans``. It must not import
canonical merge state (``case_facts``) or CanonicalFactService.

Extracted claims are a list, not a dict, so repeated canonical keys remain
visible to CanonicalCaseFacts.merge(). This module does not decide conflict
semantics.

Parser flow:

    original steward text
        → partition_source: every character gets one owner
          (typed scalar / free-text explicit spans stop at a complete
          value plus a real clause terminator; facts narrative owns until
          the next label)
        → classify legal/factual content only inside eligible regions
        → retain factual spans using the shared sentence-boundary policy
        → structured extraction only against unowned text and retained
          facts-narrative
        → ExtractedFactClaim list
        → CanonicalCaseFacts merge

There is no later path that rereads the complete original message or mines
already-consumed scalar field spans. Sentence/period interpretation lives
in ``case_fact_spans``; this module consumes it.
"""

from __future__ import annotations

import re

from app.services.case_fact_contracts import (
    CANONICAL_FACT_KEYS,
    FIELD_ALIASES,
    ExtractedFactClaim,
    canonicalize_field_id,
    legal_conclusion_span_start,
    looks_like_legal_conclusion,
)
from app.services.case_fact_spans import (
    NARRATIVE_KEYS,
    ParsedFactSpan,
    eligible_unlabeled_regions,
    normalize_span,
    partition_source,
    split_sentences,
)

__all__ = (
    "CANONICAL_FACT_KEYS",
    "FIELD_ALIASES",
    "canonicalize_field_id",
    "extract_stated_field_claims",
    "extract_stated_field_values",
)

_PERSON = (
    r"(?P<name>[A-Z][A-Za-z'’\-]+(?:\s+[A-Z][A-Za-z'’\-]+){1,3})"
)
# Do not let classification consume the identity "at <facility>" construction.
_CLASS_VALUE = (
    r"(?P<classification>[A-Za-z][A-Za-z/&\-]{1,40}"
    r"(?:\s+(?!at\b|on\s+Tour\b)[A-Za-z][A-Za-z/&\-]{1,40}){0,4})"
)
_CLASS_STOP = r"(?=\s+at\b|\s+on\s+Tour\b|[.,;]|$)"
# Abbreviation-aware place names share the span module's 1-2 character
# prefix policy (St. Louis, Mt. Pleasant, N. Memphis), not any short word.
_PLACE_WORD = r"[A-Z][A-Za-z'’&\-]*"
_INSTALL_ABBREV_NAME = (
    rf"(?:(?:[A-Z]\.|[A-Z][a-z]\.)\s+)+{_PLACE_WORD}"
    rf"(?:\s+(?:and|&)\s+{_PLACE_WORD}|\s+{_PLACE_WORD})*"
)
_INSTALL_PLAIN_NAME = (
    rf"{_PLACE_WORD}"
    rf"(?:\s+(?:and|&)\s+{_PLACE_WORD}|\s+{_PLACE_WORD})*"
)
_INSTALL_NAME = rf"(?:{_INSTALL_ABBREV_NAME}|{_INSTALL_PLAIN_NAME})"
_INSTALL_TAIL = r"(?=\s+on\s+Tour\b|,|;|\.|$)"

_IDENTITY_IS_AT = re.compile(
    rf"\b{_PERSON}\s+is\s+(?:an?|the)\s+{_CLASS_VALUE}"
    rf"\s+at\s+(?:the\s+)?(?P<installation>{_INSTALL_NAME}){_INSTALL_TAIL}"
)
_IDENTITY_WORKS_AS_AT = re.compile(
    rf"\b{_PERSON}\s+works\s+as\s+(?:(?:an?|the)\s+)?{_CLASS_VALUE}"
    rf"\s+at\s+(?:the\s+)?(?P<installation>{_INSTALL_NAME}){_INSTALL_TAIL}"
)
_IDENTITY_IS = re.compile(
    rf"\b{_PERSON}\s+is\s+(?:an?|the)\s+{_CLASS_VALUE}{_CLASS_STOP}"
)
_IDENTITY_WORKS_AS = re.compile(
    rf"\b{_PERSON}\s+works\s+as\s+(?:(?:an?|the)\s+)?{_CLASS_VALUE}{_CLASS_STOP}"
)
_IDENTITY_APPOSITIVE = re.compile(
    rf"\b{_PERSON},\s+(?:an?|the)\s+{_CLASS_VALUE}"
    rf"(?:\s+at\s+(?:the\s+)?(?P<installation>{_INSTALL_NAME}))?"
    rf"{_CLASS_STOP}"
)
_MONTHS = (
    r"(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December|Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|"
    r"Jul\.?|Aug\.?|Sept?\.?|Oct\.?|Nov\.?|Dec\.?)"
)
_DATE_PATTERN = rf"(?P<date>{_MONTHS}\s+\d{{1,2}},?\s+\d{{4}})"
_SEPARATION_ACTIONS = (
    "terminated",
    "removed",
    "separated",
    "discharged",
    "fired",
)
_SEPARATION_PATTERN = re.compile(
    rf"\b{_PERSON}\s+was\s+(?P<action>{'|'.join(_SEPARATION_ACTIONS)})"
    rf"(?:\s+(?:on\s+)?{_DATE_PATTERN})?",
)
_TOUR_PATTERN = re.compile(r"\bTour\s+(?P<tour>\d+)\b", re.IGNORECASE)
_INSTALLATION_PATTERN = re.compile(
    rf"\bat\s+(?:the\s+)?(?P<installation>{_INSTALL_NAME}){_INSTALL_TAIL}"
)
_NON_PERSON_NAMES = frozenset(
    {
        "the union",
        "the employee",
        "the grievant",
        "management",
        "this is",
    }
)
_CLASSIFICATION_QUALIFIERS = re.compile(
    r"^(?:(?:newly\s+converted|probationary|career|regular|non-career|"
    r"part-time|full-time)\s+)+",
    re.IGNORECASE,
)
_LEGAL_CLAUSE_SPLIT = re.compile(
    r"\s*(?:;|\b(?:and|but|because)\b)\s+",
    re.IGNORECASE,
)
_INCOMPLETE_FACT_PREFIXES = frozenset(
    {
        "management",
        "this",
        "that",
        "it",
        "the grievance",
        "the union",
        "the contract",
        "the employer",
        "the employee",
        "the postal service",
        "postal service",
        "i believe",
        "i think",
        "in my opinion",
    }
)


def _labeled_field_spans(text: str) -> list[ParsedFactSpan]:
    """Labeled/narrative owners from the original message, before sentence split."""
    return [span for span in partition_source(text) if span.kind != "unowned"]


def _is_complete_factual_value(value: str) -> bool:
    cleaned = normalize_span(value)
    if not cleaned or looks_like_legal_conclusion(cleaned):
        return False
    folded = cleaned.casefold()
    if folded in _INCOMPLETE_FACT_PREFIXES:
        return False
    for hedge in ("i believe ", "i think ", "in my opinion "):
        if folded.startswith(hedge):
            rest = folded[len(hedge):].strip(" ,;:-.")
            if not rest or rest in _INCOMPLETE_FACT_PREFIXES:
                return False
    return True


def _split_on_legal_owner(sentence: str) -> list[str]:
    """Keep the maximal factual proposition; drop only the owned legal clause.

    Conjunctions are inspected only relative to the detected legal span. A
    coordinated subject such as ``Management and Smith`` is not split merely
    because a later ``and`` introduces a legal clause.
    """
    legal_at = legal_conclusion_span_start(sentence)
    if legal_at is None:
        return [sentence]
    factual_then_legal: list[str] | None = None
    for separator in _LEGAL_CLAUSE_SPLIT.finditer(sentence):
        if separator.start() >= legal_at:
            continue
        left = sentence[:separator.start()].strip(" ,;:-")
        right = sentence[separator.end():].strip(" ,;:-")
        if _is_complete_factual_value(left) and looks_like_legal_conclusion(right):
            factual_then_legal = [left, right]
    if factual_then_legal:
        return factual_then_legal
    for separator in _LEGAL_CLAUSE_SPLIT.finditer(sentence):
        if separator.start() < legal_at:
            continue
        left = sentence[:separator.start()].strip(" ,;:-")
        right = sentence[separator.end():].strip(" ,;:-")
        if looks_like_legal_conclusion(left) and _is_complete_factual_value(right):
            return [left, right]
    return [sentence]


def _clause_pieces(text: str) -> list[str]:
    pieces: list[str] = []
    for sentence in _candidate_claims(text):
        cleaned = sentence.strip(" ,;:-")
        if not cleaned:
            continue
        if not looks_like_legal_conclusion(cleaned):
            pieces.append(cleaned)
            continue
        if not re.search(r";|\b(?:and|but|because)\b", cleaned, re.IGNORECASE):
            pieces.append(cleaned)
            continue
        pieces.extend(_split_on_legal_owner(cleaned))
    return pieces


def _stitch_kept_clauses(original: str, kept: list[str]) -> str:
    if not kept:
        return ""
    if len(kept) == 1:
        return normalize_span(kept[0])
    cursor = 0
    parts: list[str] = []
    for index, clause in enumerate(kept):
        found = original.find(clause, cursor)
        if found < 0:
            if parts:
                parts.append(". ")
            parts.append(clause)
            continue
        if index == 0:
            parts.append(clause)
        else:
            between = original[cursor:found]
            if looks_like_legal_conclusion(between):
                parts.append("; " if ";" in between else ". ")
            else:
                parts.append(between)
            parts.append(clause)
        cursor = found + len(clause)
    return normalize_span("".join(parts))


def _retain_factual_clauses(text: str, *, keep_all: bool = True) -> str:
    """Keep complete independent factual clauses; drop legal conclusions whole."""
    stripped = normalize_span(text)
    if not stripped:
        return ""
    if not looks_like_legal_conclusion(stripped):
        return stripped
    kept = [piece for piece in _clause_pieces(stripped) if _is_complete_factual_value(piece)]
    if not keep_all:
        kept = kept[:1]
    return _stitch_kept_clauses(stripped, kept)


def _safe_fact_value(raw: str, *, narrative: bool = False) -> str:
    value = normalize_span(raw)
    if not value:
        return ""
    retained = _retain_factual_clauses(value, keep_all=narrative)
    if retained and not looks_like_legal_conclusion(retained) and _is_complete_factual_value(retained):
        return retained
    return ""


def _candidate_claims(text: str) -> list[str]:
    """Unlabeled narrative segmentation. Uses the shared span boundary policy."""
    return split_sentences(text)


def _claim(
    key: str,
    value: str,
    *,
    confirmation_status: str = "accepted",
) -> ExtractedFactClaim | None:
    field_id = canonicalize_field_id(key)
    cleaned = _safe_fact_value(value, narrative=field_id in NARRATIVE_KEYS)
    if field_id == "duty_hours":
        tour = re.fullmatch(r"(?:Tour\s+)?(\d+)", cleaned, flags=re.IGNORECASE)
        if tour:
            cleaned = f"Tour {tour.group(1)}"
    if not field_id or not cleaned:
        return None
    return ExtractedFactClaim(
        key=field_id,
        value=cleaned,
        provenance="accepted_conversation",
        confidence="stated",
        confirmation_status=confirmation_status,
    )


def _append(claims: list[ExtractedFactClaim], item: ExtractedFactClaim | None) -> None:
    if item is None:
        return
    for existing in claims:
        if existing.key == item.key and existing.value.casefold() == item.value.casefold():
            return
    claims.append(item)


def _extract_identity_fields(text: str, claims: list[ExtractedFactClaim]) -> None:
    for pattern in (
        _IDENTITY_IS_AT,
        _IDENTITY_WORKS_AS_AT,
        _IDENTITY_WORKS_AS,
        _IDENTITY_IS,
        _IDENTITY_APPOSITIVE,
    ):
        match = pattern.search(text)
        if match is None:
            continue
        name = " ".join(match.group("name").split()).strip()
        if name.casefold() in _NON_PERSON_NAMES:
            continue
        classification = _CLASSIFICATION_QUALIFIERS.sub(
            "",
            " ".join(match.group("classification").split()).strip(),
        ).strip()
        installation = ""
        if "installation" in match.re.groupindex:
            raw_install = match.group("installation")
            if raw_install:
                installation = " ".join(raw_install.split()).strip()
        _append(claims, _claim("grievant_name", name))
        _append(claims, _claim("job_classification", classification))
        if installation:
            _append(claims, _claim("installation_name", installation))
        break
    if any(item.key == "installation_name" for item in claims):
        return
    install_only = _INSTALLATION_PATTERN.search(text)
    if install_only is not None:
        _append(
            claims,
            _claim(
                "installation_name",
                " ".join(install_only.group("installation").split()).strip(),
            ),
        )


def _extract_separation_and_schedule(
    text: str,
    claims: list[ExtractedFactClaim],
) -> None:
    match = _SEPARATION_PATTERN.search(text)
    if match is not None:
        name = " ".join(match.group("name").split()).strip()
        if name.casefold() not in _NON_PERSON_NAMES:
            _append(claims, _claim("grievant_name", name))
        action = " ".join(match.group("action").split()).strip().casefold()
        _append(claims, _claim("employment_status", action))
        if match.groupdict().get("date"):
            _append(
                claims,
                _claim("facts_dates", " ".join(match.group("date").split()).strip()),
            )
    date_only = re.search(_DATE_PATTERN, text, flags=re.IGNORECASE)
    if date_only is not None:
        _append(
            claims,
            _claim("facts_dates", " ".join(date_only.group("date").split()).strip()),
        )
    tour = _TOUR_PATTERN.search(text)
    if tour is not None:
        _append(claims, _claim("duty_hours", f"Tour {tour.group('tour')}"))


def _extract_unlabeled_from_claim(text: str) -> list[ExtractedFactClaim]:
    """Extract unlabeled identity/schedule spans from retained factual text."""
    claims: list[ExtractedFactClaim] = []
    if not text.strip():
        return claims
    retained = _retain_factual_clauses(text)
    if not retained:
        return claims
    _extract_identity_fields(retained, claims)
    _extract_separation_and_schedule(retained, claims)
    if "probationary" in retained.casefold() and not looks_like_legal_conclusion(retained):
        _append(claims, _claim("employment_status", "probationary"))
    return claims


def extract_stated_field_claims(text: str) -> list[ExtractedFactClaim]:
    """Claim-level extraction. Repeated canonical keys are preserved in order."""
    claims: list[ExtractedFactClaim] = []
    if not text or not str(text).strip():
        return claims
    original = str(text)
    spans = _labeled_field_spans(original)
    for span in spans:
        _append(claims, _claim(span.key or "", original[span.value_start:span.value_end]))
    for region in eligible_unlabeled_regions(original):
        retained = _retain_factual_clauses(region, keep_all=True)
        if not retained:
            continue
        for candidate in _candidate_claims(retained):
            claims.extend(_extract_unlabeled_from_claim(candidate))
    return claims


def extract_stated_field_values(text: str) -> dict[str, str]:
    """Compatibility projection: first value per canonical key."""
    values: dict[str, str] = {}
    for claim in extract_stated_field_claims(text):
        values.setdefault(claim.key, claim.value)
    return values
