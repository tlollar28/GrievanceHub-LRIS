"""Generic named-constraint helpers for expected uniqueness races.

This module is not idempotency-specific. Request idempotency indexes and
Case Memory uniqueness are different concepts; both may use the same
libpq diagnostic extraction when a SAVEPOINT insert hits a named unique
constraint.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

CASE_MEMORIES_CASE_ID_KEY = "case_memories_case_id_key"
CASE_MEMORIES_CASE_UUID_KEY = "case_memories_case_uuid_key"


def violated_constraint_name(exc: IntegrityError) -> str | None:
    """Best-effort extraction of the violated constraint/index name.

    Reads psycopg's libpq diagnostics (``orig.diag.constraint_name``), which
    is populated for unique-violation errors. Returns ``None`` when the
    underlying driver does not expose it, so callers degrade to treating the
    conflict as unrecognized (and re-raise) rather than guessing.
    """
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def is_named_constraint_conflict(
    exc: IntegrityError, *expected_constraint_names: str
) -> bool:
    """Return True only if ``exc`` violated one of the named constraints."""
    name = violated_constraint_name(exc)
    return name is not None and name in expected_constraint_names
