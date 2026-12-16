"""Neutral canonical-fact contracts and field vocabulary.

This module is the shared dependency for fact extraction and canonical state.
Keep it independent of the extractor, canonical merge/state, and CanonicalFactService.

Ownership:
* canonical field identifiers and aliases
* fact claim / fact record DTOs
* legal-conclusion classification primitives
* key normalization
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


# Representative phrases for compatibility/docs. Classification uses the
# compiled family regex below, not this tuple as a growing exact-string list.
LEGAL_CONCLUSION_MARKERS = (
    "violated",
    "violation of",
    "should be sustained",
    "is grievable",
    "not grievable",
    "management must",
    "the union is entitled",
    "arbitrator would",
)

# Bounded legal-conclusion families. Classification uses these families, not a
# growing list of complete sentences. Bare factual verbs such as "denied" and
# mere mention of an Article (cited, handed a copy) are omitted.
_AUTHORITY_REF = (
    r"(?:article|section|national\s+agreement|the\s+contract|contractual|"
    r"the\s+cba|cba|lmou|elm|cim)\b"
)
_AUTHORITY_MENTION_RE = re.compile(
    r"""
    \b(?:
        article\s+\d+
      | section\s+\d+
      | national\s+agreement
      | the\s+contract
      | the\s+cba
      | \bcba\b
      | \blmou\b
      | \belm\b
      | \bcim\b
      | contractual
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)
_AUTHORITY_DOCUMENT = (
    r"(?:article|section|national\s+agreement|the\s+(?:cba|contract)|lmou|elm|cim)"
)
_NORMATIVE_AUTHORITY_VERBS = (
    r"(?:say[s]?|said|stating|states?|stated|tells?|told|telling|"
    r"directs?|directed|directing|instructs?|instructed|instructing|"
    r"mandates?|mandated|mandating|"
    r"obligates?|obligated|obligating|compels?|compelled|compelling|"
    r"permits?|permitted|permitting|"
    r"allows?|allowed|allowing|"
    r"requires?|required|requiring|"
    r"prohibits?|prohibited|prohibiting|"
    r"forbids?|forbade|forbidden|forbidding|"
    r"authorizes?|authorized|authorizing|orders?|ordered|ordering|"
    r"entitles?|entitled|entitling|"
    r"provides?\s+that|provided\s+that|"
    r"means|meant|meaning)"
)
# Authority as the source of meaning, obligation, permission, or required result.
# Checked before observable-event vocabulary so "provide a copy" cannot override.
_AUTHORITY_NORMATIVE_RE = re.compile(
    rf"""
    (?:
        (?:article|section)\s+\d+\s+{_NORMATIVE_AUTHORITY_VERBS}\b
      | \b{_AUTHORITY_REF}\s+{_NORMATIVE_AUTHORITY_VERBS}\b
      | \b(?:under|per|pursuant\s+to)\s+(?:the\s+)?{_AUTHORITY_REF}
        .{{0,60}}\b(?:must|should|shall|may|needs?\s+to)\b
    )
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)
# Observable reporting/document events involving an authority. Not an
# interpretation of the authority's meaning, obligation, or required result.
_OBSERVABLE_AUTHORITY_EVENT_RE = re.compile(
    rf"""
    \b(?:
        cit(?:e|es|ed|ing)
      | discuss(?:es|ed|ing)?
      | mention(?:s|ed|ing)?
      | refer(?:s|red|ring)?\s+to
      | quot(?:e|es|ed|ing)
      | (?:
            hand(?:s|ed|ing)?
          | gave | give | given
          | provid(?:e|es|ed|ing)
          | receiv(?:e|es|ed|ing)
          | attach(?:es|ed|ing)?
          | enclos(?:e|es|ed|ing)
          | show(?:s|ed|ing|n)?
          | present(?:s|ed|ing)?
        )
        .{{0,80}}?
        (?:
            \bcopy\b
          | \b{_AUTHORITY_DOCUMENT}\b
        )
      | \bcopy\s+of\s+{_AUTHORITY_DOCUMENT}
    )
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)
_LEGAL_CONCLUSION_RE = re.compile(
    rf"""
    (?:
        \bviolat(?:e|es|ed|ing|ion)s?\b
        | \bbreach(?:ed|es|ing)?\b
        | \bcontraven(?:e|es|ed|ing)\b
        | \b(?:in\s+)?violation\s+of\b
        | \bfailed\s+to\s+comply\b
        | \b(?:did|does|do)\s+not\s+comply\b
        | \b(?:is|are|was|were)\s+not\s+in\s+compliance\b
        | \bnot\s+in\s+compliance\b
        | \bnon-?compliant\b
        | \bnon-?compliance\b
        | \bin\s+compliance\s+with\s+{_AUTHORITY_REF}
        | \b(?:act(?:s|ed|ing)?|action)\s+contrary\s+to\b
        | \b(?:is|are|was|were)\s+contrary\s+to\s+{_AUTHORITY_REF}
        | \bcontrary\s+to\s+{_AUTHORITY_REF}
        | \bfail(?:s|ed|ing)?\s+to\s+follow\s+{_AUTHORITY_REF}
        | \b(?:did|does|do)\s+not\s+follow\s+{_AUTHORITY_REF}
        | \b(?:is|are|was|were)\s+required\s+by\s+{_AUTHORITY_REF}
        | \brequired\s+by\s+{_AUTHORITY_REF}
        | \b(?:is|are|was|were)\s+required\s+under\s+{_AUTHORITY_REF}
        | \brequired\s+under\s+{_AUTHORITY_REF}
        | \b(?:article|section)\s+\d+\s+requires?\b
        | \b(?:the\s+contract|national\s+agreement|the\s+cba|cba|lmou|elm|cim)\s+requires?\b
        | \b(?:is|are|was|were)\s+prohibited\s+by\s+{_AUTHORITY_REF}
        | \bprohibited\s+by\s+{_AUTHORITY_REF}
        | \bobligated\s+(?:by|under)\s+{_AUTHORITY_REF}
        | \b(?:had|has|have)\s+(?:a\s+)?right\s+to\b
        | \b(?:is|are|was|were)\s+entitled\b
        | \b(?:the\s+union|grievant|the\s+employee)\s+(?:is|are|was|were)\s+entitled\b
        | \b(?:is|are|was|were)\s+(?:not\s+)?grievable\b
        | \b(?:not\s+)?grievable\b
        | \bshould\s+be\s+(?:sustained|granted|denied)\b
        | \bthe\s+grievance\s+should\b
        | \bmanagement\s+must\b
        | \b(?:should|must)\s+.{{0,80}}{_AUTHORITY_REF}
        | \barbitrator\s+would\b
        | \bcontractual\s+(?:violation|breach|non-?compliance)\b
        | \bthe\s+meaning\s+of\s+{_AUTHORITY_REF}
        | \b{_AUTHORITY_REF}.{{0,60}}\b(?:means|meant|meaning)\b
        | \b(?:means|meant|meaning)\b.{{0,60}}{_AUTHORITY_REF}
        | \b{_AUTHORITY_REF}.{{0,40}}\b(?:appl(?:y|ies|ied|icable))\b
        | \b(?:appl(?:y|ies|ied|icable))\b.{{0,40}}{_AUTHORITY_REF}
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)

FIELD_ALIASES: dict[str, str] = {
    "employee_name": "grievant_name",
    "name_of_grievant": "grievant_name",
    "grievant": "grievant_name",
    "name": "grievant_name",
    "class": "grievant_name_or_class",
    "grievant_or_class": "grievant_name_or_class",
    "employee_id": "ssn_or_employee_id",
    "ein": "ssn_or_employee_id",
    "ssn": "ssn_or_employee_id",
    "craft": "job_classification",
    "classification": "job_classification",
    "phone": "grievant_phone",
    "telephone": "grievant_phone",
    "address": "home_address",
    "seniority": "craft_seniority_date",
    "seniority_date": "craft_seniority_date",
    "installation": "installation_name",
    "station": "installation_station_branch",
    "branch": "installation_station_branch",
    "local": "local_branch_number",
    "local_number": "local_branch_number",
    "veteran": "veteran_status",
    "ns_days": "off_days",
    "off_day": "off_days",
    "status": "employment_status",
    "employee_status": "employment_status",
    "steward": "steward_name",
    "assigned_steward": "steward_name",
    "grievance_number": "branch_grievance_number",
    "local_grievance_number": "branch_grievance_number",
    "facts_date_time_location": "facts_datetime_location",
    "date_location": "facts_datetime_location",
    "date": "facts_dates",
    "dates": "facts_dates",
    "time": "facts_time",
    "location": "facts_location",
    "facts_date": "facts_dates",
    "tour": "duty_hours",
    "duty_hours": "duty_hours",
    "remedy": "corrective_action_requested",
    "corrective_action": "corrective_action_requested",
    "what_happened": "facts_what_happened",
    "facts": "facts_what_happened",
}

CANONICAL_FACT_KEYS: frozenset[str] = frozenset(FIELD_ALIASES.values())


def canonicalize_field_id(key: str) -> str:
    cleaned = str(key or "").strip().lower().replace(" ", "_")
    return FIELD_ALIASES.get(cleaned, cleaned)


def canonical_fact_key(key: str) -> str:
    """Single neutral fact-key normalization rule."""
    return canonicalize_field_id(key)


def legal_conclusion_span_start(text: str) -> int | None:
    """Return a legal-conclusion span start according to classification priority.

    Classification order:
    1. Legal-family or authority-normative structure (obligation, permission,
       meaning, entitlement, required result) -> legal.
    2. Else a clearly observable authority/document event -> factual.
    3. Else an authority mention without an observable event -> fail closed.

    Observable vocabulary must not override normative structure.
    """
    if not text or not str(text).strip():
        return None
    raw = str(text)
    match = _LEGAL_CONCLUSION_RE.search(raw)
    if match:
        return match.start()
    normative = _AUTHORITY_NORMATIVE_RE.search(raw)
    if normative:
        return normative.start()
    authority = _AUTHORITY_MENTION_RE.search(raw)
    if authority is None:
        return None
    if _OBSERVABLE_AUTHORITY_EVENT_RE.search(raw):
        return None
    return authority.start()


def looks_like_legal_conclusion(text: str) -> bool:
    return legal_conclusion_span_start(text) is not None


@dataclass(frozen=True)
class CanonicalFact:
    """One typed case fact with optional provenance."""

    key: str
    value: str
    provenance: str = "known_facts"
    confidence: str = "stated"
    source_id: str | None = None
    confirmation_status: str = "confirmed"

    def as_label(self) -> str:
        if self.key and self.key != self.value:
            return f"{self.key}: {self.value}"
        return self.value

    def with_key(self, key: str) -> "CanonicalFact":
        if key == self.key:
            return self
        return CanonicalFact(
            key=key,
            value=self.value,
            provenance=self.provenance,
            confidence=self.confidence,
            source_id=self.source_id,
            confirmation_status=self.confirmation_status,
        )

    def to_record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "key": self.key,
            "value": self.value,
            "provenance": self.provenance,
            "confidence": self.confidence,
            "confirmation_status": self.confirmation_status,
        }
        if self.source_id:
            record["source_id"] = self.source_id
        return record


@dataclass(frozen=True)
class ExtractedFactClaim:
    """One factual claim from steward text. Keys may repeat across claims."""

    key: str
    value: str
    provenance: str = "accepted_conversation"
    confidence: str = "stated"
    source_id: str | None = None
    confirmation_status: str = "accepted"

    def to_canonical_fact(self) -> CanonicalFact:
        return CanonicalFact(
            key=self.key,
            value=self.value,
            provenance=self.provenance,
            confidence=self.confidence,
            source_id=self.source_id,
            confirmation_status=self.confirmation_status,
        )
