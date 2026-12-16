"""Source-span ownership and sentence-boundary policy for fact extraction.

Every character of steward text has exactly one owner before structured
extraction runs. This module identifies source boundaries and delegates
legal-conclusion checks during value validation; it does not extract facts.

Ownership
---------
* Field aliases/vocabulary live in ``case_fact_contracts``.
* This module owns source spans and the single period/sentence-boundary
  policy consumed by the extractor.
* Typed scalar vs narrative vs free-text explicit fields are distinguished
  here so one end-of-message rule is not applied to every explicit field.

Field-boundary contract
-----------------------
A label may begin at message start, line start, or after ``.!?``.
Explicit ``field:`` / ``field=`` may also begin after a semicolon.

A real label is:
* explicit ``alias`` followed by ``:`` or ``=`` and whitespace; or
* compatible ``alias is`` / ``alias was`` at a label position whose
  candidate value is valid for that field.

Value start is the first character after the operator whitespace.

Value end:
* narrative (``facts`` / ``what_happened``): the next real label, or end
  of message. Internal sentences stay in the narrative; legal filtering
  is the extractor's job.
* non-narrative explicit fields: the next real label, newline, carriage
  return, semicolon, or end of message. Sentence punctuation ends a value
  after a recognized complete prefix for typed scalars, or a non-empty
  normalized value for other fields. Internal periods do not end values.
  The remainder returns to unowned (or later-label) ownership.
* compatible is/was: the first clause terminator or the next real label,
  whichever comes first; internal periods do not end values.

For sentence and value splitting, ``is_internal_period`` distinguishes
internal periods from potential terminators. Label positions are evaluated
separately.

Another field may begin only at a later real label position. Alias words
inside an owned value are ordinary text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.services.case_fact_contracts import (
    FIELD_ALIASES,
    canonicalize_field_id,
    looks_like_legal_conclusion,
)

SpanKind = Literal[
    "explicit_field",
    "compatible_prose_field",
    "narrative",
    "unowned",
]

NARRATIVE_KEYS = frozenset({"facts_what_happened"})
TYPED_SCALAR_KEYS = frozenset(
    {
        "steward_name",
        "grievant_name",
        "employment_status",
        "job_classification",
        "installation_station_branch",
        "installation_name",
        "facts_location",
        "facts_time",
        "facts_dates",
        "duty_hours",
        "grievant_phone",
        "home_address",
    }
)

_FIELD_PATTERN_KEYS = sorted(
    set(FIELD_ALIASES) | set(FIELD_ALIASES.values()),
    key=len,
    reverse=True,
)
_ALIAS_ALTERNATION = "|".join(
    re.escape(key).replace(r"\_", r"[_\s]+") for key in _FIELD_PATTERN_KEYS
)
_EXPLICIT_FIELD_RE = re.compile(
    rf"\b({_ALIAS_ALTERNATION})\b\s*[=:]\s+",
    re.IGNORECASE,
)
_PROSE_FIELD_RE = re.compile(
    rf"\b({_ALIAS_ALTERNATION})\b\s+(?:is|was)\s+",
    re.IGNORECASE,
)
_MONTHS = (
    r"(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December|Jan\.?|Feb\.?|Mar\.?|Apr\.?|Jun\.?|"
    r"Jul\.?|Aug\.?|Sept?\.?|Oct\.?|Nov\.?|Dec\.?)"
)
_DATE_PATTERN = rf"{_MONTHS}\s+\d{{1,2}},?\s+\d{{4}}"
_CLAUSE_MARKERS = re.compile(
    r"\b(?:during|because|due|when|after|before|while|that|who|whom|which|"
    r"with|without|in|into|onto|from)\b",
    re.IGNORECASE,
)
_PERSON_NAME_VALUE = re.compile(
    r"^(?:[A-Z]\.\s*)*[A-Z][A-Za-z'’\-]+(?:\s+[A-Z]\.|\s+[A-Z][A-Za-z'’\-]+){0,3}$"
)
_STATUS_VALUE = re.compile(
    r"""^(?:
        newly\s+converted(?:\s+regular(?:\s+employee)?)?
            (?:\s+within(?:\s+the)?\s+probationary\s+period)?
        | probationary(?:\s+employee|\s+period)?
        | career | regular | non-?career | part-time | full-time | converted
        | temporary | permanent | terminated | removed | separated
        | discharged | fired | casual | ptf | pte | mha
    )$""",
    re.IGNORECASE | re.VERBOSE,
)
_CRAFT_VALUE = re.compile(
    r"^(?:an?\s+|the\s+)?[A-Z][A-Za-z/&\-]{1,40}"
    r"(?:\s+[A-Z][A-Za-z/&\-]{1,40}){0,4}$"
)
_PLACE_VALUE = re.compile(
    r"^[A-Z][A-Za-z0-9.'’\-]*(?:\s+[A-Z0-9][A-Za-z0-9.'’\-]*){0,6}$"
)
_TIME_VALUE = re.compile(
    r"^\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)$",
    re.IGNORECASE,
)
_TOUR_VALUE = re.compile(r"^(?:Tour\s+)?\d+$", re.IGNORECASE)
_PHONE_VALUE = re.compile(r"^[\d.\-() ]{7,20}$")
_ADDRESS_HEAD = re.compile(r"^(?:\d+|P\.?O\.?\s+Box)\b", re.IGNORECASE)
_MONTH_ABBREV_TOKEN = re.compile(
    r"\b(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)$",
    re.IGNORECASE,
)
_GEO_PREFIX_TOKEN = re.compile(r"\b(?:St|Mt|Ft|Pt)$")
_ADDRESS_ABBREV_TOKEN = re.compile(
    r"\b(?:Apt|Ste|Blvd|Rd|Ave|Dr|Ln|Ct|Hwy|Bldg|Fl|Rm)$"
)
_UNIT_ABBREV_TOKEN = re.compile(r"\b(?:hrs|hr)$", re.IGNORECASE)
_INITIAL_TOKEN = re.compile(r"\b[A-Z]$")
_TOKEN_RE = re.compile(r"\S+(?:\s+|$)")


@dataclass(frozen=True)
class ParsedFactSpan:
    """Parser-internal source ownership. Not a product API."""

    key: str | None
    start: int
    end: int
    value_start: int
    value_end: int
    kind: SpanKind


def normalize_span(text: str) -> str:
    return " ".join(str(text or "").split()).strip(" ,;:-.")


def _at_label_position(text: str, index: int, *, explicit: bool) -> bool:
    if index <= 0:
        return True
    cursor = index
    while cursor > 0 and text[cursor - 1] in " \t":
        cursor -= 1
    if cursor == 0:
        return True
    previous = text[cursor - 1]
    if previous in "\n\r":
        return True
    if previous in ".!?":
        return True
    return explicit and previous == ";"


def _am_pm_internal_period(text: str, index: int) -> bool:
    if index <= 0 or index + 1 >= len(text):
        return False
    if text[index] != ".":
        return False
    return text[index - 1].lower() in {"a", "p"} and text[index + 1].lower() == "m"


def is_internal_period(text: str, index: int) -> bool:
    """True when ``text[index]`` is an abbreviation/initial/time period, not a stop.

    Positive abbreviation classes, not an exclusion list of ordinary words:
    * ``a.m.`` / ``p.m.`` interior periods;
    * month abbreviations before a day number;
    * single-letter person initials before another name token or packed initial;
    * USPS/location prefixes (``St.``, ``Mt.``, ``Ft.``, ``Pt.``) before a name;
    * address/unit abbreviations (``Apt.``, ``Bldg.``, ``hrs.``) before a continuation.
    """
    if index < 0 or index >= len(text) or text[index] != ".":
        return False
    if _am_pm_internal_period(text, index):
        return True
    before = text[:index]
    rest = text[index + 1:]
    if _MONTH_ABBREV_TOKEN.search(before) and re.match(r"\s+\d", rest):
        return True
    if _INITIAL_TOKEN.search(before) and (
        re.match(r"\s+[A-Z0-9]", rest) or re.match(r"[A-Z]\.", rest)
    ):
        return True
    if _GEO_PREFIX_TOKEN.search(before) and re.match(r"\s+[A-Z0-9]", rest):
        return True
    if _ADDRESS_ABBREV_TOKEN.search(before) and re.match(r"\s+[A-Z0-9]", rest):
        return True
    if _UNIT_ABBREV_TOKEN.search(before) and re.match(r"\s+[a-z]", rest):
        return True
    return False


def split_sentences(text: str) -> list[str]:
    """Split unlabeled/narrative text on real sentence terminators."""
    stripped = str(text or "").strip()
    if not stripped:
        return []
    parts: list[str] = []
    start = 0
    index = 0
    while index < len(stripped):
        char = stripped[index]
        if char in ".!?":
            if char == "." and is_internal_period(stripped, index):
                index += 1
                continue
            end = index + 1
            piece = stripped[start:end].strip()
            if piece:
                parts.append(piece)
            index = end
            while index < len(stripped) and stripped[index] in " \t":
                index += 1
            start = index
            continue
        index += 1
    tail = stripped[start:].strip()
    if tail:
        parts.append(tail)
    return parts or [stripped]


def prose_clause_end(text: str, start: int, limit: int) -> int:
    """End of a compatible is/was value inside ``text[start:limit]``."""
    index = start
    while index < limit:
        char = text[index]
        if char in "\n\r;!?":
            return index
        if char == ".":
            if is_internal_period(text, index):
                index += 1
                continue
            return index
        index += 1
    return limit


def _accepted_prose_value(canonical_key: str, raw: str) -> bool:
    cleaned = normalize_span(raw)
    if not cleaned or looks_like_legal_conclusion(cleaned):
        return False
    if canonical_key in {"steward_name", "grievant_name"}:
        return bool(_PERSON_NAME_VALUE.match(cleaned))
    if canonical_key == "employment_status":
        return bool(_STATUS_VALUE.match(cleaned))
    if canonical_key == "job_classification":
        return bool(_CRAFT_VALUE.match(cleaned)) and not _CLAUSE_MARKERS.search(cleaned)
    if canonical_key in {
        "installation_station_branch",
        "installation_name",
        "facts_location",
    }:
        return bool(_PLACE_VALUE.match(cleaned)) and not _CLAUSE_MARKERS.search(cleaned)
    if canonical_key == "facts_time":
        return bool(_TIME_VALUE.match(cleaned))
    if canonical_key == "facts_dates":
        return bool(re.fullmatch(_DATE_PATTERN, cleaned, flags=re.IGNORECASE))
    if canonical_key == "duty_hours":
        return bool(_TOUR_VALUE.match(cleaned))
    if canonical_key == "grievant_phone":
        return bool(_PHONE_VALUE.match(cleaned))
    if canonical_key == "home_address":
        return bool(_ADDRESS_HEAD.match(cleaned))
    return False


def _has_complete_explicit_value(canonical_key: str, raw: str) -> bool:
    if not normalize_span(raw):
        return False
    if canonical_key not in TYPED_SCALAR_KEYS:
        return True
    for match in _TOKEN_RE.finditer(raw):
        candidate = raw[:match.end()].rstrip()
        if _accepted_prose_value(canonical_key, candidate):
            return True
    return False


def explicit_field_value_end(text: str, start: int, limit: int, canonical_key: str) -> int:
    """End of an explicit non-narrative value inside ``text[start:limit]``."""
    if canonical_key in NARRATIVE_KEYS:
        return limit
    index = start
    while index < limit:
        char = text[index]
        if char in "\n\r;!?":
            if _has_complete_explicit_value(canonical_key, text[start:index]):
                return index
            if char in "\n\r;":
                return index
        elif char == ".":
            if is_internal_period(text, index):
                index += 1
                continue
            if _has_complete_explicit_value(canonical_key, text[start:index]):
                return index
        index += 1
    return limit


def _candidate_labels(text: str) -> list[tuple[int, int, str, bool]]:
    raw: list[tuple[int, int, str, bool]] = []
    for match in _EXPLICIT_FIELD_RE.finditer(text):
        if _at_label_position(text, match.start(), explicit=True):
            raw.append((match.start(), match.end(), match.group(1), True))
    for match in _PROSE_FIELD_RE.finditer(text):
        if _at_label_position(text, match.start(), explicit=False):
            raw.append((match.start(), match.end(), match.group(1), False))
    raw.sort(key=lambda item: item[0])
    return raw


def _resolve_labeled_spans(text: str) -> list[ParsedFactSpan]:
    """Confirm labels from the end so later real fields bound earlier values."""
    raw = _candidate_labels(text)
    confirmed: list[tuple[int, int, str, bool, int]] = []
    next_real_start = len(text)
    for start, label_end, alias, explicit in reversed(raw):
        limit = next_real_start
        canonical = canonicalize_field_id(alias)
        if explicit:
            value_end = explicit_field_value_end(text, label_end, limit, canonical)
            confirmed.append((start, label_end, alias, True, value_end))
            next_real_start = start
            continue
        value_end = prose_clause_end(text, label_end, limit)
        candidate = text[label_end:value_end]
        if _accepted_prose_value(canonical, candidate):
            confirmed.append((start, label_end, alias, False, value_end))
            next_real_start = start
    confirmed.reverse()

    spans: list[ParsedFactSpan] = []
    for index, (start, label_end, alias, explicit, value_end) in enumerate(confirmed):
        next_label = confirmed[index + 1][0] if index + 1 < len(confirmed) else len(text)
        canonical = canonicalize_field_id(alias)
        if explicit:
            value_end = min(value_end, next_label)
            end = value_end
        else:
            end = value_end
        if canonical in NARRATIVE_KEYS:
            kind: SpanKind = "narrative"
            if explicit:
                end = next_label
                value_end = end
        elif explicit:
            kind = "explicit_field"
        else:
            kind = "compatible_prose_field"
        spans.append(
            ParsedFactSpan(
                key=alias,
                start=start,
                end=end,
                value_start=label_end,
                value_end=value_end,
                kind=kind,
            )
        )
    return spans


def partition_source(text: str) -> tuple[ParsedFactSpan, ...]:
    """Cover ``[0, len(text))`` with non-overlapping ownership spans."""
    original = str(text or "")
    if not original:
        return ()
    labeled = _resolve_labeled_spans(original)
    spans: list[ParsedFactSpan] = []
    cursor = 0
    for item in labeled:
        if item.start > cursor:
            spans.append(
                ParsedFactSpan(
                    key=None,
                    start=cursor,
                    end=item.start,
                    value_start=cursor,
                    value_end=item.start,
                    kind="unowned",
                )
            )
        spans.append(item)
        cursor = max(cursor, item.end)
    if cursor < len(original):
        spans.append(
            ParsedFactSpan(
                key=None,
                start=cursor,
                end=len(original),
                value_start=cursor,
                value_end=len(original),
                kind="unowned",
            )
        )
    if not spans:
        spans.append(
            ParsedFactSpan(
                key=None,
                start=0,
                end=len(original),
                value_start=0,
                value_end=len(original),
                kind="unowned",
            )
        )
    return tuple(spans)


def eligible_unlabeled_regions(text: str) -> list[str]:
    """Text that unlabeled extractors may read.

    Consumed explicit and compatible prose field spans are excluded. Narrative
    values are included so dates/tours that belong to the facts narrative can
    be recovered. Remainder after a bounded scalar span is unowned. Legal
    filtering is the caller's responsibility.
    """
    original = str(text or "")
    regions: list[str] = []
    for span in partition_source(original):
        if span.kind == "unowned":
            piece = original[span.start:span.end]
        elif span.kind == "narrative":
            piece = original[span.value_start:span.value_end]
        else:
            continue
        if piece.strip():
            regions.append(piece)
    return regions
