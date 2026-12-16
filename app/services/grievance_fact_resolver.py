"""Canonical official-form fact resolver.

Safety principle:
KNOWN + SUPPORTED → fill
UNKNOWN → blank
CONFLICTED → do not guess
NEVER INVENT

Assistant speculation is not an authoritative case fact.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from app.services.case_fact_extractor import (
    FIELD_ALIASES,
    canonicalize_field_id,
    extract_stated_field_claims,
    extract_stated_field_values,
)
from app.services.case_facts import CanonicalCaseFacts, CanonicalFact, facts_from_claims

# Compatibility re-exports: extraction lives in case_fact_extractor.
__all__ = (
    "FIELD_ALIASES",
    "PROTECTED_FIELDS",
    "ResolvedOfficialFacts",
    "canonicalize_field_id",
    "extract_stated_field_values",
    "resolve_official_facts",
)

PROTECTED_FIELDS = frozenset(
    {
        "ssn_or_employee_id",
        "employee_id",
        "ein",
        "grievant_phone",
        "phone",
        "home_address",
        "city",
        "state",
        "zip",
        "craft_seniority_date",
        "service_seniority_date",
        "installation_phone_office",
        "union_rep_phone_office",
        "union_rep_phone_other",
        "form_date",
        "branch_grievance_number",
        "usps_number",
    }
)

@dataclass
class ResolvedOfficialFacts:
    values: dict[str, str] = field(default_factory=dict)
    provenance: dict[str, str] = field(default_factory=dict)
    conflicts: dict[str, tuple[str, str]] = field(default_factory=dict)

    def get(self, field_id: str) -> str | None:
        value = self.values.get(field_id)
        if field_id in self.conflicts:
            return None
        return value or None


def _bag_from_mapping(value: Any, provenance: str) -> CanonicalCaseFacts:
    if not isinstance(value, Mapping):
        return CanonicalCaseFacts.from_any(value, provenance=provenance)
    canonical: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        field_id = canonicalize_field_id(str(raw_key))
        rendered = CanonicalCaseFacts.from_any(
            {field_id: raw_value},
            provenance=provenance,
        )
        canonical.update(rendered.to_dict())
    return CanonicalCaseFacts.from_any(canonical, provenance=provenance)


def _memory_facts(case_memory: Mapping[str, Any] | None) -> CanonicalCaseFacts:
    if not isinstance(case_memory, Mapping):
        return CanonicalCaseFacts()
    identity = case_memory.get("identity_and_facts")
    identity = identity if isinstance(identity, Mapping) else {}
    bag = CanonicalCaseFacts.from_memory_identity(
        identity,
        fallback_facts=case_memory.get("facts") or {},
    )
    extras = {
        "steward_name": identity.get("assigned_steward") or case_memory.get("assigned_steward"),
        "grievant_name": identity.get("employee") or case_memory.get("employee"),
    }
    local = (
        identity.get("local_branch_number")
        or identity.get("local_number")
        or case_memory.get("local_branch_number")
        or case_memory.get("local_number")
    )
    if local:
        extras["local_branch_number"] = local
    return bag.merge(_bag_from_mapping(extras, "case_memory"))


def _accepted_conversation_facts(case_memory: Mapping[str, Any] | None) -> CanonicalCaseFacts:
    if not isinstance(case_memory, Mapping):
        return CanonicalCaseFacts()
    bag = CanonicalCaseFacts()
    conversations = case_memory.get("conversations") or {}
    nested_meanings = (
        conversations.get("meanings")
        if isinstance(conversations, Mapping)
        else None
    )
    meanings = nested_meanings or case_memory.get("conversation_meanings") or []
    for entry in meanings:
        if not isinstance(entry, Mapping):
            continue
        meaning = entry.get("meaning") if isinstance(entry.get("meaning"), Mapping) else entry
        accepted = meaning.get("accepted") or []
        if isinstance(accepted, Mapping):
            bag = bag.merge(_bag_from_mapping(accepted, "accepted_conversation"))
        elif isinstance(accepted, list):
            for item in accepted:
                if isinstance(item, Mapping):
                    bag = bag.merge(_bag_from_mapping(item, "accepted_conversation"))
                    continue
                bag = bag.merge(
                    facts_from_claims(extract_stated_field_claims(str(item or "")))
                )
    return bag


def resolve_official_facts(
    *,
    structured_fields: Mapping[str, Any] | None = None,
    known_facts: Any = None,
    case_memory: Mapping[str, Any] | None = None,
    steward_overrides: Mapping[str, Any] | None = None,
    analysis_facts: Any = None,
) -> ResolvedOfficialFacts:
    """Deterministic precedence for official grievance fields.

    explicit steward-edited structured value
    > confirmed canonical Case Memory fact
    > structured known fact
    > supported accepted conversation fact
    > analysis-supported fact
    > otherwise blank
    """
    layers: list[tuple[str, CanonicalCaseFacts]] = [
        ("analysis", CanonicalCaseFacts.from_any(analysis_facts, provenance="analysis")),
        ("accepted_conversation", _accepted_conversation_facts(case_memory)),
        ("known_facts", CanonicalCaseFacts.from_any(known_facts, provenance="known_facts")),
        ("case_memory", _memory_facts(case_memory)),
        ("structured", _bag_from_mapping(structured_fields, "structured")),
        ("steward_override", _bag_from_mapping(steward_overrides, "steward_override")),
    ]

    values: dict[str, CanonicalFact] = {}
    conflicts: dict[str, tuple[str, str]] = {}
    for provenance, bag in layers:
        for key, incoming in bag.facts.items():
            field_id = canonicalize_field_id(key)
            existing = values.get(field_id)
            if existing is None:
                values[field_id] = CanonicalFact(
                    key=field_id,
                    value=incoming.value,
                    provenance=provenance,
                    confidence=incoming.confidence,
                )
                continue
            if existing.value.strip().lower() == incoming.value.strip().lower():
                continue
            if field_id in PROTECTED_FIELDS and provenance != "steward_override":
                conflicts[field_id] = (existing.value, incoming.value)
                continue
            if provenance in {
                "steward_override",
                "structured",
                "case_memory",
                "known_facts",
            }:
                values[field_id] = CanonicalFact(
                    key=field_id,
                    value=incoming.value,
                    provenance=provenance,
                    confidence=incoming.confidence,
                )
                conflicts.pop(field_id, None)
                continue
            conflicts[field_id] = (existing.value, incoming.value)

    resolved_values = {
        key: fact.value
        for key, fact in values.items()
        if key not in conflicts and fact.value
    }
    provenance = {
        key: fact.provenance
        for key, fact in values.items()
        if key in resolved_values
    }
    return ResolvedOfficialFacts(
        values=resolved_values,
        provenance=provenance,
        conflicts=conflicts,
    )
