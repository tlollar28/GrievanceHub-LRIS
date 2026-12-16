"""Canonical confirmed-fact mutation owner.

Incoming confirmed/accepted facts are validated and normalized before any
row lock is acquired. One transaction then:

1. locks the parent GrievanceCase row (SELECT ... FOR UPDATE)
2. locks the Case Memory row (SELECT ... FOR UPDATE)
3. compares against existing canonical fact state
4. applies the accepted mutation and records explicit conflicts
5. projects GrievanceCase.known_facts from canonical state
6. commits or rolls back as a single unit of work

Transaction ownership
---------------------
``commit=True`` (default): this service owns the transaction. Locks are
acquired inside that transaction and released on commit/rollback.

``commit=False``: the *caller* is the transaction owner. This method runs
the mutation unit inside a SAVEPOINT so a failure rolls back only
canonical memory / known_facts changes. Row locks acquired here remain
held by the caller's outer transaction until that caller commits or
rolls back. Callers MUST NOT perform filesystem, HTTP/network, AI/model,
embedding, or other unbounded I/O until those locks are released.

The allowed composition is:

    begin transaction
    → acquire required DB locks
    → bounded database-only mutation/projection work
    → commit or rollback
    → external/unbounded work outside the locked transaction

This service does not own conversation generation, legal reasoning,
retrieval, grievance drafting, Analysis synthesis, or workflow progression.
It must not call AI/network providers or touch the filesystem while the
case-scoped row locks are held.

Logging emits only aggregate counts and outcomes, never fact values,
steward language, or arbitrary keys, and only after this service has
released locks it owns (``commit=True``).
"""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Iterable, Literal, Mapping

from sqlalchemy.orm import Session

from app.database.models import CaseMemoryRecord, GrievanceCase
from app.services.case_fact_extractor import extract_stated_field_claims
from app.services.case_facts import (
    CanonicalCaseFacts,
    CanonicalFact,
    facts_from_claims,
    looks_like_legal_conclusion,
)

logger = logging.getLogger(__name__)

MutationMode = Literal["merge", "steward_merge", "replace"]
MutationOutcome = Literal["applied", "unchanged", "conflict_recorded"]


class CanonicalFactError(Exception):
    """Typed failure for canonical fact mutation. Messages contain no secrets."""


@dataclass(frozen=True)
class CanonicalFactMutationResult:
    case_uuid: str
    applied: bool
    outcome: MutationOutcome
    facts: dict[str, str]
    unresolved_conflicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    mutated_keys: tuple[str, ...] = ()
    memory: dict[str, Any] = field(default_factory=dict)


class CanonicalFactService:
    """Single authoritative writer for confirmed Case Memory facts."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def apply_confirmed_facts(
        self,
        case_uuid: str,
        facts: Mapping[str, Any] | CanonicalCaseFacts | None,
        *,
        provenance: str = "accepted_conversation",
        source_id: str | None = None,
        confirmation_status: str = "accepted",
        mode: MutationMode = "merge",
        commit: bool = True,
    ) -> CanonicalFactMutationResult:
        incoming = self.prepare_incoming_facts(
            facts,
            provenance=provenance,
            source_id=source_id,
            confirmation_status=confirmation_status,
        )
        return self._mutate_locked(
            case_uuid,
            incoming,
            mode=mode,
            commit=commit,
        )

    def apply_steward_updates(
        self,
        case_uuid: str,
        facts: Mapping[str, Any] | None,
        *,
        source_id: str | None = None,
        commit: bool = True,
    ) -> CanonicalFactMutationResult:
        """Explicit steward-edited values overwrite and resolve conflicts."""
        return self.apply_confirmed_facts(
            case_uuid,
            facts,
            provenance="steward_overwrite",
            source_id=source_id,
            confirmation_status="confirmed",
            mode="steward_merge",
            commit=commit,
        )

    def replace_facts(
        self,
        case_uuid: str,
        facts: Mapping[str, Any] | None,
        *,
        provenance: str = "steward_overwrite",
        source_id: str | None = None,
        commit: bool = True,
    ) -> CanonicalFactMutationResult:
        """Replace the canonical fact bag (PATCH /facts semantics)."""
        return self.apply_confirmed_facts(
            case_uuid,
            facts,
            provenance=provenance,
            source_id=source_id,
            confirmation_status="confirmed",
            mode="replace",
            commit=commit,
        )

    def apply_interaction_facts(
        self,
        case_uuid: str,
        *,
        steward_updates: Mapping[str, Any] | None = None,
        conversation_texts: Iterable[str] | None = None,
        source_id: str | None = None,
        commit: bool = True,
    ) -> CanonicalFactMutationResult:
        """Apply conversation-derived facts then steward overwrites in one transaction.

        Extraction/normalization happens before the Case Memory row lock.
        Competing claims in one message are folded through canonical merge,
        not a pre-canonical dict assignment.
        """
        conversation_bag = CanonicalCaseFacts()
        for text in conversation_texts or ():
            extracted = facts_from_claims(
                extract_stated_field_claims(text),
                source_id=source_id,
            )
            conversation_bag = conversation_bag.merge(
                self.prepare_incoming_facts(
                    extracted,
                    provenance="accepted_conversation",
                    source_id=source_id,
                    confirmation_status="accepted",
                )
            )
        steward_bag = self.prepare_incoming_facts(
            steward_updates,
            provenance="steward_overwrite",
            source_id=source_id,
            confirmation_status="confirmed",
        )
        if not conversation_bag and not steward_bag:
            return CanonicalFactMutationResult(
                case_uuid=case_uuid,
                applied=False,
                outcome="unchanged",
                facts={},
            )
        return self._mutate_locked(
            case_uuid,
            conversation_bag,
            mode="merge",
            commit=commit,
            additional_overwrite=steward_bag if steward_bag else None,
        )

    @staticmethod
    def prepare_incoming_facts(
        facts: Mapping[str, Any] | CanonicalCaseFacts | None,
        *,
        provenance: str,
        source_id: str | None = None,
        confirmation_status: str = "confirmed",
    ) -> CanonicalCaseFacts:
        """Deterministic normalize/filter. Safe to call before acquiring a DB lock.

        Alias keys and incoming unresolved conflicts are canonicalized here.
        Competing values are merged, never assigned through dict.update().
        """
        incoming = CanonicalCaseFacts.from_any(
            facts,
            provenance=provenance,
            confirmation_status=confirmation_status,
            source_id=source_id,
        ).canonicalized()
        cleaned = CanonicalCaseFacts()
        for key, conflict in incoming.unresolved_conflicts.items():
            cleaned.unresolved_conflicts[key] = conflict
        for key, fact in incoming.facts.items():
            value = " ".join(str(fact.value or "").split()).strip()
            if not key or not value:
                continue
            if looks_like_legal_conclusion(value):
                continue
            one = CanonicalCaseFacts(
                facts={
                    key: CanonicalFact(
                        key=key,
                        value=value,
                        provenance=fact.provenance or provenance,
                        confidence=fact.confidence or "stated",
                        source_id=fact.source_id or source_id,
                        confirmation_status=fact.confirmation_status
                        or confirmation_status,
                    )
                }
            )
            cleaned = cleaned.merge(one)
        return cleaned

    def _mutate_locked(
        self,
        case_uuid: str,
        incoming: CanonicalCaseFacts,
        *,
        mode: MutationMode,
        commit: bool,
        additional_overwrite: CanonicalCaseFacts | None = None,
    ) -> CanonicalFactMutationResult:
        """Persistence mutation. Must not perform AI, network, or filesystem work.

        When ``commit=False``, the caller remains the transaction owner and
        keeps any row locks until the outer commit/rollback.
        """
        try:
            if not commit:
                # Flush caller-pending outer work so it sits outside the SAVEPOINT.
                self.db.flush()
                with self.db.begin_nested():
                    return self._apply_locked_mutation(
                        case_uuid,
                        incoming,
                        mode=mode,
                        additional_overwrite=additional_overwrite,
                    )
            result = self._apply_locked_mutation(
                case_uuid,
                incoming,
                mode=mode,
                additional_overwrite=additional_overwrite,
            )
        except Exception:
            if commit:
                self.db.rollback()
            raise
        self.db.commit()
        try:
            _log_mutation_outcome(result)
        except Exception:
            logger.exception(
                "canonical_fact_mutation observability failed after commit"
            )
        return result

    def _apply_locked_mutation(
        self,
        case_uuid: str,
        incoming: CanonicalCaseFacts,
        *,
        mode: MutationMode,
        additional_overwrite: CanonicalCaseFacts | None = None,
    ) -> CanonicalFactMutationResult:
        row, case = self._lock_case_memory_for_mutation(case_uuid)
        memory = self._memory_from_locked_row(row)
        existing = CanonicalCaseFacts.from_memory_identity(
            memory.get("identity_and_facts") if isinstance(memory, dict) else {},
            fallback_facts=memory.get("facts") if isinstance(memory, dict) else {},
        )
        if mode == "replace":
            merged = CanonicalCaseFacts(
                facts=dict(incoming.facts),
                unresolved_conflicts=dict(incoming.unresolved_conflicts),
            ).canonicalized()
        elif mode == "steward_merge":
            merged = existing.merge(incoming, overwrite=True)
        else:
            merged = existing.merge(incoming, overwrite=False)
        if additional_overwrite:
            merged = merged.merge(additional_overwrite, overwrite=True)

        mutated_keys = tuple(
            key
            for key in sorted(
                set(incoming.facts)
                | set((additional_overwrite.facts if additional_overwrite else {}))
            )
            if key in merged.facts
        )
        if (
            merged.to_dict() == existing.to_dict()
            and merged.conflicts_as_stored() == existing.conflicts_as_stored()
            and merged.records_as_stored() == existing.records_as_stored()
        ):
            result = CanonicalFactMutationResult(
                case_uuid=case_uuid,
                applied=False,
                outcome="unchanged",
                facts=existing.to_dict(),
                unresolved_conflicts=existing.conflicts_as_stored(),
                mutated_keys=(),
                memory=memory,
            )
            self.db.flush()
            return result

        memory = self._write_canonical_state(memory, merged)
        self._persist_locked_memory(row, memory)
        self._project_known_facts(case, merged)
        self.db.flush()
        outcome: MutationOutcome = (
            "conflict_recorded"
            if _this_mutation_changed_conflict(existing, merged)
            else "applied"
        )
        return CanonicalFactMutationResult(
            case_uuid=case_uuid,
            applied=True,
            outcome=outcome,
            facts=merged.to_dict(),
            unresolved_conflicts=merged.conflicts_as_stored(),
            mutated_keys=mutated_keys,
            memory=deepcopy(memory),
        )

    def _lock_case_memory_for_mutation(
        self, case_uuid: str
    ) -> tuple[CaseMemoryRecord, GrievanceCase]:
        from app.services.case_memory_service import CaseMemoryService

        case, row = CaseMemoryService(self.db).lock_case_and_memory_for_mutation(
            case_uuid
        )
        from app.services.case_contracts import require_active_status

        require_active_status(case.status)
        return row, case

    def _memory_from_locked_row(self, row: CaseMemoryRecord) -> dict[str, Any]:
        from app.services.case_memory_service import CaseMemoryService

        raw = deepcopy(row.memory_json) if isinstance(row.memory_json, dict) else {}
        return CaseMemoryService(self.db).normalize_memory(raw)

    def _write_canonical_state(
        self,
        memory: dict[str, Any],
        merged: CanonicalCaseFacts,
    ) -> dict[str, Any]:
        from app.services.case_memory_service import CaseMemoryService, _iso, _now

        identity = dict(memory.get("identity_and_facts") or {})
        identity["facts"] = merged.to_dict()
        identity["fact_records"] = merged.records_as_stored()
        conflicts = merged.conflicts_as_stored()
        if conflicts:
            identity["unresolved_fact_conflicts"] = conflicts
        else:
            identity.pop("unresolved_fact_conflicts", None)
        memory["identity_and_facts"] = identity
        memory["facts"] = merged.to_dict()
        memory["last_activity_at"] = _iso(_now())
        CaseMemoryService(self.db)._sync_section_aliases(memory)
        return memory

    def _persist_locked_memory(
        self,
        row: CaseMemoryRecord,
        memory: dict[str, Any],
    ) -> None:
        from app.services.case_memory_service import (
            CASE_MEMORY_SCHEMA,
            CaseMemoryService,
            _now,
        )

        service = CaseMemoryService(self.db)
        memory = service.normalize_memory(memory)
        memory["reopen_count"] = int(row.reopen_count or memory.get("reopen_count") or 0)
        memory = service._refresh_overview(row.case_uuid, memory)
        row.memory_json = memory
        row.schema_version = CASE_MEMORY_SCHEMA
        wf = memory.get("workflow") or {}
        if isinstance(wf, dict) and wf.get("explicit_state"):
            row.workflow_state = str(wf["explicit_state"])
        row.updated_at = _now()

    def _project_known_facts(
        self,
        case: GrievanceCase,
        merged: CanonicalCaseFacts,
    ) -> None:
        from app.services.case_memory_service import _now

        case.known_facts = merged.to_dict()
        case.updated_at = _now()


def _log_mutation_outcome(result: CanonicalFactMutationResult) -> None:
    """Bounded telemetry: counts and outcome only. No keys, values, or prose."""
    logger.info(
        "canonical_fact_mutation outcome=%s applied=%s mutated_count=%s conflict_count=%s",
        result.outcome,
        int(result.applied),
        len(result.mutated_keys),
        len(result.unresolved_conflicts),
    )


def _this_mutation_changed_conflict(
    existing: CanonicalCaseFacts,
    merged: CanonicalCaseFacts,
) -> bool:
    """True when THIS mutation created or changed an unresolved conflict."""
    before = existing.conflicts_as_stored()
    after = merged.conflicts_as_stored()
    for key, payload in after.items():
        if before.get(key) != payload:
            return True
    return False
