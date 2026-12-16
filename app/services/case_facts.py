"""Canonical case-fact representation and adapters.

Case.known_facts is stored as a dictionary. Downstream services historically
expected list[str] and silently dropped dict-shaped facts. This module is the
single conversion boundary.

Depends on ``case_fact_contracts`` for vocabulary/DTOs. Message parsing lives
in ``case_fact_extractor``. This module must not import the extractor or
CanonicalFactService.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from app.services.case_fact_contracts import (
    CanonicalFact,
    ExtractedFactClaim,
    LEGAL_CONCLUSION_MARKERS,
    canonical_fact_key,
    looks_like_legal_conclusion,
)

__all__ = (
    "CanonicalCaseFacts",
    "CanonicalFact",
    "ExtractedFactClaim",
    "FactConflict",
    "FactConflictCandidate",
    "LEGAL_CONCLUSION_MARKERS",
    "canonical_fact_key",
    "facts_as_label_list",
    "facts_from_claims",
    "looks_like_legal_conclusion",
)


@dataclass(frozen=True)
class FactConflictCandidate:
    """One unresolved competing value for a canonical fact key."""

    value: str
    provenance: str = "case_memory"
    source_id: str | None = None
    confidence: str = "stated"
    confirmation_status: str = "confirmed"
    resolution_state: str = "unresolved"

    def to_stored(self) -> dict[str, Any]:
        stored: dict[str, Any] = {
            "value": self.value,
            "provenance": self.provenance,
            "confidence": self.confidence,
            "confirmation_status": self.confirmation_status,
            "resolution_state": self.resolution_state,
        }
        if self.source_id:
            stored["source_id"] = self.source_id
        return stored

    @classmethod
    def from_fact(cls, fact: CanonicalFact) -> "FactConflictCandidate":
        return cls(
            value=fact.value,
            provenance=fact.provenance,
            source_id=fact.source_id,
            confidence=fact.confidence,
            confirmation_status=fact.confirmation_status,
            resolution_state="unresolved",
        )

    @classmethod
    def from_stored(cls, raw: Any) -> "FactConflictCandidate | None":
        if isinstance(raw, FactConflictCandidate):
            return raw
        if isinstance(raw, CanonicalFact):
            return cls.from_fact(raw)
        if not isinstance(raw, Mapping):
            value = str(raw or "").strip()
            if not value:
                return None
            return cls(value=value)
        value = str(raw.get("value") or "").strip()
        if not value:
            return None
        source = raw.get("source_id")
        return cls(
            value=value,
            provenance=str(raw.get("provenance") or "case_memory"),
            source_id=str(source) if source else None,
            confidence=str(raw.get("confidence") or "stated"),
            confirmation_status=str(raw.get("confirmation_status") or "confirmed"),
            resolution_state=str(raw.get("resolution_state") or "unresolved"),
        )


@dataclass(frozen=True)
class FactConflict:
    """All unresolved competing values for one canonical fact key.

    Earlier stored JSON used a two-sided ``existing`` / ``incoming`` pair.
    ``from_stored`` reconstructs that pair as two candidates. New writes
    persist the full candidate list and keep the two-sided fields as a
    compatibility projection (first retained value vs last competitor).
    """

    existing_value: str = ""
    incoming_value: str = ""
    existing_provenance: str = "case_memory"
    incoming_provenance: str = "accepted_conversation"
    existing_source_id: str | None = None
    incoming_source_id: str | None = None
    existing_confidence: str = "stated"
    incoming_confidence: str = "stated"
    existing_confirmation_status: str = "confirmed"
    incoming_confirmation_status: str = "accepted"
    resolution_state: str = "unresolved"
    candidates: tuple[FactConflictCandidate, ...] = ()

    def __post_init__(self) -> None:
        candidates = tuple(
            item
            for item in (self.candidates or ())
            if isinstance(item, FactConflictCandidate) and item.value.strip()
        )
        if not candidates:
            built: list[FactConflictCandidate] = []
            if self.existing_value.strip():
                built.append(
                    FactConflictCandidate(
                        value=self.existing_value,
                        provenance=self.existing_provenance,
                        source_id=self.existing_source_id,
                        confidence=self.existing_confidence,
                        confirmation_status=self.existing_confirmation_status,
                        resolution_state=self.resolution_state or "unresolved",
                    )
                )
            if self.incoming_value.strip() and not _values_equal(
                self.existing_value, self.incoming_value
            ):
                built.append(
                    FactConflictCandidate(
                        value=self.incoming_value,
                        provenance=self.incoming_provenance,
                        source_id=self.incoming_source_id,
                        confidence=self.incoming_confidence,
                        confirmation_status=self.incoming_confirmation_status,
                        resolution_state=self.resolution_state or "unresolved",
                    )
                )
            candidates = tuple(built)
        object.__setattr__(self, "candidates", candidates)
        if not candidates:
            return
        first = candidates[0]
        last = candidates[-1] if len(candidates) > 1 else candidates[0]
        object.__setattr__(self, "existing_value", first.value)
        object.__setattr__(self, "existing_provenance", first.provenance)
        object.__setattr__(self, "existing_source_id", first.source_id)
        object.__setattr__(self, "existing_confidence", first.confidence)
        object.__setattr__(
            self, "existing_confirmation_status", first.confirmation_status
        )
        if len(candidates) > 1:
            object.__setattr__(self, "incoming_value", last.value)
            object.__setattr__(self, "incoming_provenance", last.provenance)
            object.__setattr__(self, "incoming_source_id", last.source_id)
            object.__setattr__(self, "incoming_confidence", last.confidence)
            object.__setattr__(
                self, "incoming_confirmation_status", last.confirmation_status
            )
        object.__setattr__(
            self,
            "resolution_state",
            first.resolution_state or self.resolution_state or "unresolved",
        )

    def all_values(self) -> tuple[str, ...]:
        if self.candidates:
            return tuple(item.value for item in self.candidates)
        return tuple(
            value
            for value in (self.existing_value, self.incoming_value)
            if str(value or "").strip()
        )

    def to_stored(self) -> dict[str, Any]:
        stored: dict[str, Any] = {
            "existing": self.existing_value,
            "incoming": self.incoming_value,
            "existing_provenance": self.existing_provenance,
            "incoming_provenance": self.incoming_provenance,
            "existing_confidence": self.existing_confidence,
            "incoming_confidence": self.incoming_confidence,
            "existing_confirmation_status": self.existing_confirmation_status,
            "incoming_confirmation_status": self.incoming_confirmation_status,
            "resolution_state": self.resolution_state,
            "candidates": [item.to_stored() for item in self.candidates],
        }
        if self.existing_source_id:
            stored["existing_source_id"] = self.existing_source_id
        if self.incoming_source_id:
            stored["incoming_source_id"] = self.incoming_source_id
        return stored

    @classmethod
    def from_facts(cls, existing: CanonicalFact, incoming: CanonicalFact) -> "FactConflict":
        return cls.from_candidates(
            (FactConflictCandidate.from_fact(existing), FactConflictCandidate.from_fact(incoming)),
            retained_value=existing.value,
        )

    @classmethod
    def from_candidates(
        cls,
        candidates: Iterable[FactConflictCandidate],
        *,
        retained_value: str | None = None,
    ) -> "FactConflict":
        ordered = _coalesce_candidates(candidates, retained_value=retained_value)
        if not ordered:
            return cls()
        return cls(candidates=ordered)

    @classmethod
    def from_stored(cls, raw: Any) -> "FactConflict | None":
        if isinstance(raw, FactConflict):
            parsed = raw
        elif isinstance(raw, tuple) and len(raw) >= 2:
            parsed = cls(existing_value=str(raw[0]), incoming_value=str(raw[1]))
        elif not isinstance(raw, Mapping):
            return None
        else:
            raw_candidates = raw.get("candidates")
            loaded: list[FactConflictCandidate] = []
            if isinstance(raw_candidates, (list, tuple)):
                for item in raw_candidates:
                    parsed_item = FactConflictCandidate.from_stored(item)
                    if parsed_item is not None:
                        loaded.append(parsed_item)
            if loaded:
                parsed = cls(candidates=tuple(loaded))
            else:
                existing_value, existing_meta = _conflict_side(raw, "existing")
                incoming_value, incoming_meta = _conflict_side(raw, "incoming")
                if not existing_value or not incoming_value:
                    return None
                existing_source = (
                    existing_meta.get("source_id")
                    if existing_meta
                    else raw.get("existing_source_id")
                )
                incoming_source = (
                    incoming_meta.get("source_id")
                    if incoming_meta
                    else raw.get("incoming_source_id")
                )
                parsed = cls(
                    existing_value=existing_value,
                    incoming_value=incoming_value,
                    existing_provenance=_side_meta(
                        existing_meta,
                        raw,
                        "provenance",
                        "existing_provenance",
                        "case_memory",
                    ),
                    incoming_provenance=_side_meta(
                        incoming_meta,
                        raw,
                        "provenance",
                        "incoming_provenance",
                        "accepted_conversation",
                    ),
                    existing_source_id=str(existing_source) if existing_source else None,
                    incoming_source_id=str(incoming_source) if incoming_source else None,
                    existing_confidence=_side_meta(
                        existing_meta, raw, "confidence", "existing_confidence", "stated"
                    ),
                    incoming_confidence=_side_meta(
                        incoming_meta, raw, "confidence", "incoming_confidence", "stated"
                    ),
                    existing_confirmation_status=_side_meta(
                        existing_meta,
                        raw,
                        "confirmation_status",
                        "existing_confirmation_status",
                        "confirmed",
                    ),
                    incoming_confirmation_status=_side_meta(
                        incoming_meta,
                        raw,
                        "confirmation_status",
                        "incoming_confirmation_status",
                        "accepted",
                    ),
                    resolution_state=str(raw.get("resolution_state") or "unresolved"),
                )
        if len(parsed.all_values()) < 2:
            return None
        return parsed


@dataclass
class CanonicalCaseFacts:
    """Canonical internal fact bag. Preserves structured keys and values."""

    facts: dict[str, CanonicalFact] = field(default_factory=dict)
    unresolved_conflicts: dict[str, FactConflict] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.facts) or bool(self.unresolved_conflicts)

    def __contains__(self, key: object) -> bool:
        return canonical_fact_key(str(key)) in self.facts

    def get(self, key: str) -> str | None:
        item = self.facts.get(canonical_fact_key(key))
        return item.value if item else None

    def to_dict(self) -> dict[str, str]:
        return {key: item.value for key, item in self.canonicalized().facts.items()}

    def to_label_list(self) -> list[str]:
        """Render retained canonical facts as labels for legacy list consumers."""
        return [item.as_label() for item in self.canonicalized().facts.values() if item.value]

    def values(self) -> list[str]:
        return [item.value for item in self.canonicalized().facts.values() if item.value]

    def canonicalized(self) -> "CanonicalCaseFacts":
        """Rewrite alias keys onto one canonical identity without dropping competitors."""
        return _rekeyed_bag(self)

    def merge(
        self,
        other: "CanonicalCaseFacts",
        *,
        overwrite: bool = False,
    ) -> "CanonicalCaseFacts":
        """Merge another bag without silently dropping conflicts.

        Multi-candidate policy:
        - The retained canonical value is never replaced unless ``overwrite=True``.
        - Every materially distinct unresolved value for a key remains represented.
        - Equivalent duplicate values are coalesced by selecting one entire
          observation; trust metadata is never mixed across observations.
        - Unresolved conflicts already present on ``other`` are unioned into this
          bag, so a conflict discovered while building an incoming batch cannot
          disappear merely because that batch is merged into locked current state.
        - ``overwrite=True`` (explicit steward confirmation) installs the
          incoming fact record even when the normalized value equals the
          existing value, upgrades provenance/confirmation metadata, and
          clears that key's conflict.
        - Alias keys are normalized to the same canonical identity before
          any of the above rules run.
        """
        merged = _rekeyed_bag(self)
        incoming_bag = _rekeyed_bag(other)
        overwritten_keys = set(incoming_bag.facts) if overwrite else set()
        for key, incoming_conflict in incoming_bag.unresolved_conflicts.items():
            if key in overwritten_keys:
                continue
            _adopt_incoming_conflict(merged, key, incoming_conflict)
        for key, incoming in incoming_bag.facts.items():
            existing = merged.facts.get(key)
            if existing is None:
                merged.facts[key] = incoming
                continue
            if overwrite:
                merged.facts[key] = incoming
                merged.unresolved_conflicts.pop(key, None)
                continue
            if _values_equal(existing.value, incoming.value):
                continue
            extra = [FactConflictCandidate.from_fact(incoming)]
            if key in incoming_bag.unresolved_conflicts:
                extra.extend(incoming_bag.unresolved_conflicts[key].candidates)
            _record_competitors(merged, key, existing, extra)
        return merged

    def conflicts_as_stored(self) -> dict[str, dict[str, Any]]:
        stored: dict[str, dict[str, Any]] = {}
        for key, conflict in self.canonicalized().unresolved_conflicts.items():
            parsed = FactConflict.from_stored(conflict)
            if parsed is None:
                continue
            stored[key] = parsed.to_stored()
        return stored

    def records_as_stored(self) -> dict[str, dict[str, Any]]:
        return {key: fact.to_record() for key, fact in self.canonicalized().facts.items()}

    @classmethod
    def from_memory_identity(
        cls,
        identity: Mapping[str, Any] | None,
        *,
        fallback_facts: Any = None,
    ) -> "CanonicalCaseFacts":
        """Load canonical facts from Case Memory identity_and_facts."""
        identity = identity if isinstance(identity, Mapping) else {}
        records = identity.get("fact_records")
        if isinstance(records, Mapping) and records:
            bag = cls.from_any(records, provenance="case_memory")
        else:
            bag = cls.from_any(
                identity.get("facts") if identity.get("facts") is not None else fallback_facts,
                provenance="case_memory",
            )
        raw_conflicts = identity.get("unresolved_fact_conflicts")
        if isinstance(raw_conflicts, Mapping):
            for key, raw in raw_conflicts.items():
                parsed = FactConflict.from_stored(raw)
                if parsed is not None:
                    _adopt_incoming_conflict(bag, canonical_fact_key(str(key)), parsed)
        return bag.canonicalized()

    @classmethod
    def from_any(
        cls,
        value: Any,
        *,
        provenance: str = "known_facts",
        confirmation_status: str = "confirmed",
        source_id: str | None = None,
    ) -> "CanonicalCaseFacts":
        """Normalize dict, list, CanonicalCaseFacts, or None. Do not drop dicts."""
        if value is None:
            return cls()
        if isinstance(value, CanonicalCaseFacts):
            return value.canonicalized()
        if isinstance(value, Mapping):
            bag = cls()
            for raw_key, raw_value in value.items():
                key = str(raw_key or "").strip()
                fact = _fact_from_mapping_value(
                    key,
                    raw_value,
                    provenance=provenance,
                    confirmation_status=confirmation_status,
                    source_id=source_id,
                )
                if fact is None:
                    continue
                fact = fact.with_key(canonical_fact_key(fact.key))
                bag = bag.merge(cls(facts={fact.key: fact}))
            return bag
        if isinstance(value, (list, tuple)):
            bag = cls()
            for index, item in enumerate(value):
                if isinstance(item, Mapping):
                    bag = bag.merge(
                        cls.from_any(
                            item,
                            provenance=provenance,
                            confirmation_status=confirmation_status,
                            source_id=source_id,
                        )
                    )
                    continue
                rendered = str(item or "").strip()
                if not rendered:
                    continue
                if ":" in rendered:
                    key, _, rest = rendered.partition(":")
                    key = canonical_fact_key(key.strip())
                    rest = rest.strip()
                    if key and rest:
                        bag = bag.merge(
                            cls(
                                facts={
                                    key: CanonicalFact(
                                        key=key,
                                        value=rest,
                                        provenance=provenance,
                                        confirmation_status=confirmation_status,
                                        source_id=source_id,
                                    )
                                }
                            )
                        )
                        continue
                generated = f"fact_{index + 1}"
                bag = bag.merge(
                    cls(
                        facts={
                            generated: CanonicalFact(
                                key=generated,
                                value=rendered,
                                provenance=provenance,
                                confirmation_status=confirmation_status,
                                source_id=source_id,
                            )
                        }
                    )
                )
            return bag
        rendered = str(value).strip()
        if not rendered:
            return cls()
        return cls(
            facts={
                "fact": CanonicalFact(
                    key="fact",
                    value=rendered,
                    provenance=provenance,
                    confirmation_status=confirmation_status,
                    source_id=source_id,
                )
            }
        )


def facts_from_claims(
    claims: Iterable[ExtractedFactClaim],
    *,
    source_id: str | None = None,
) -> CanonicalCaseFacts:
    """Fold extracted claims through canonical merge. Duplicate keys are not collapsed first."""
    bag = CanonicalCaseFacts()
    for claim in claims:
        if not claim.key or not str(claim.value or "").strip():
            continue
        fact = claim.to_canonical_fact()
        if source_id and not fact.source_id:
            fact = CanonicalFact(
                key=fact.key,
                value=fact.value,
                provenance=fact.provenance,
                confidence=fact.confidence,
                source_id=source_id,
                confirmation_status=fact.confirmation_status,
            )
        fact = fact.with_key(canonical_fact_key(fact.key))
        bag = bag.merge(CanonicalCaseFacts(facts={fact.key: fact}))
    return bag


def _conflict_side(raw: Mapping[str, Any], side: str) -> tuple[str, Mapping[str, Any] | None]:
    item = raw.get(side)
    if isinstance(item, Mapping):
        return str(item.get("value") or "").strip(), item
    return str(item or "").strip(), None


def _side_meta(
    nested: Mapping[str, Any] | None,
    raw: Mapping[str, Any],
    nested_key: str,
    flat_key: str,
    default: str,
) -> str:
    if nested and nested.get(nested_key):
        return str(nested.get(nested_key) or default)
    return str(raw.get(flat_key) or default)


def _values_equal(left: str, right: str) -> bool:
    return left.strip().casefold() == right.strip().casefold()


def _value_key(value: str) -> str:
    return value.strip().casefold()


# Existing confirmation vocabulary: confirmed is stronger than accepted.
# Existing confidence vocabulary used on conflict candidates: high is stronger
# than stated. Unknown tokens rank below both and never replace a stronger
# observation. Provenance and source_id are identity fields of one observation,
# not independently ranked dimensions.
_CONFIRMATION_PRECEDENCE = {
    "confirmed": 2,
    "accepted": 1,
}
_CONFIDENCE_PRECEDENCE = {
    "high": 2,
    "stated": 1,
}


def _candidate_trust_key(candidate: FactConflictCandidate) -> tuple:
    """Order-independent rank for selecting one entire equivalent observation."""
    confirmation = _CONFIRMATION_PRECEDENCE.get(
        (candidate.confirmation_status or "").casefold(), 0
    )
    confidence = _CONFIDENCE_PRECEDENCE.get(
        (candidate.confidence or "").casefold(), 0
    )
    return (
        confirmation,
        confidence,
        candidate.provenance or "",
        candidate.source_id or "",
        candidate.resolution_state or "",
        candidate.value,
    )


def _merge_candidate_metadata(
    current: FactConflictCandidate,
    incoming: FactConflictCandidate,
) -> FactConflictCandidate:
    """Keep one real observation. Never mix provenance from A with source_id from B."""
    if _candidate_trust_key(incoming) > _candidate_trust_key(current):
        return incoming
    return current


def _coalesce_candidates(
    candidates: Iterable[FactConflictCandidate],
    *,
    retained_value: str | None = None,
) -> tuple[FactConflictCandidate, ...]:
    by_key: dict[str, FactConflictCandidate] = {}
    order: list[str] = []
    for candidate in candidates:
        if candidate is None or not str(candidate.value or "").strip():
            continue
        key = _value_key(candidate.value)
        if key in by_key:
            by_key[key] = _merge_candidate_metadata(by_key[key], candidate)
            continue
        by_key[key] = candidate
        order.append(key)
    if retained_value and _value_key(retained_value) in by_key:
        retained_key = _value_key(retained_value)
        order = [retained_key] + [key for key in order if key != retained_key]
    return tuple(by_key[key] for key in order)


def _rekey_fact(fact: CanonicalFact, key: str) -> CanonicalFact:
    return fact.with_key(key)


def _rekeyed_bag(bag: CanonicalCaseFacts) -> CanonicalCaseFacts:
    out = CanonicalCaseFacts()
    for key, conflict in bag.unresolved_conflicts.items():
        parsed = FactConflict.from_stored(conflict)
        if parsed is None:
            continue
        _adopt_incoming_conflict(out, canonical_fact_key(str(key)), parsed)
    for key, fact in bag.facts.items():
        canon = canonical_fact_key(key)
        incoming = _rekey_fact(fact, canon)
        existing = out.facts.get(canon)
        if existing is None:
            out.facts[canon] = incoming
            continue
        if _values_equal(existing.value, incoming.value):
            continue
        _record_competitors(
            out,
            canon,
            existing,
            [FactConflictCandidate.from_fact(incoming)],
        )
    return out


def _record_competitors(
    merged: CanonicalCaseFacts,
    key: str,
    existing: CanonicalFact,
    extra: Iterable[FactConflictCandidate],
) -> None:
    current = merged.unresolved_conflicts.get(key)
    combined: list[FactConflictCandidate] = [FactConflictCandidate.from_fact(existing)]
    if current is not None:
        combined.extend(current.candidates)
    combined.extend(extra)
    conflict = FactConflict.from_candidates(combined, retained_value=existing.value)
    if len(conflict.all_values()) < 2:
        merged.unresolved_conflicts.pop(key, None)
        return
    merged.unresolved_conflicts[key] = conflict


def _adopt_incoming_conflict(
    merged: CanonicalCaseFacts,
    key: str,
    incoming_conflict: FactConflict,
) -> None:
    retained = merged.facts.get(key)
    retained_value = retained.value if retained is not None else incoming_conflict.existing_value
    current = merged.unresolved_conflicts.get(key)
    combined: list[FactConflictCandidate] = []
    if retained is not None:
        combined.append(FactConflictCandidate.from_fact(retained))
    if current is not None:
        combined.extend(current.candidates)
    combined.extend(incoming_conflict.candidates)
    conflict = FactConflict.from_candidates(combined, retained_value=retained_value)
    if len(conflict.all_values()) < 2:
        return
    merged.unresolved_conflicts[key] = conflict


def _is_fact_record(value: Mapping[str, Any]) -> bool:
    if "value" not in value:
        return False
    return any(
        marker in value
        for marker in ("provenance", "confirmation_status", "confidence", "source_id", "key")
    )


def _fact_from_mapping_value(
    key: str,
    raw_value: Any,
    *,
    provenance: str,
    confirmation_status: str,
    source_id: str | None,
) -> CanonicalFact | None:
    if not key:
        return None
    if isinstance(raw_value, CanonicalFact):
        return raw_value.with_key(canonical_fact_key(raw_value.key or key))
    if isinstance(raw_value, Mapping) and _is_fact_record(raw_value):
        rendered = str(raw_value.get("value") or "").strip()
        if not rendered:
            return None
        raw_source = raw_value.get("source_id") or source_id
        return CanonicalFact(
            key=canonical_fact_key(str(raw_value.get("key") or key).strip() or key),
            value=rendered,
            provenance=str(raw_value.get("provenance") or provenance),
            confidence=str(raw_value.get("confidence") or "stated"),
            confirmation_status=str(
                raw_value.get("confirmation_status") or confirmation_status
            ),
            source_id=str(raw_source) if raw_source else None,
        )
    rendered = _render_fact_value(raw_value)
    if not rendered:
        return None
    return CanonicalFact(
        key=canonical_fact_key(key),
        value=rendered,
        provenance=provenance,
        confirmation_status=confirmation_status,
        source_id=source_id,
    )


def _render_fact_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        parts = []
        for key, inner in value.items():
            rendered = _render_fact_value(inner)
            if rendered:
                parts.append(f"{key}: {rendered}")
        return "; ".join(parts)
    if isinstance(value, (list, tuple)):
        return "; ".join(
            part for part in (_render_fact_value(item) for item in value) if part
        )
    return str(value).strip()


def facts_as_label_list(value: Any) -> list[str]:
    """Legacy adapter. Preserves dict-shaped facts instead of returning []."""
    return CanonicalCaseFacts.from_any(value).to_label_list()
