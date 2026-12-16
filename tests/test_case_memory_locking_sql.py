"""Case Memory locking, verified from the SQL PostgreSQL actually receives.

These replace source-text checks (``inspect.getsource`` looking for
``with_for_update``) with observable behaviour: the statements a mutation or
read sends, in order, with their bound case identifiers.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.schemas.case_domain_event_schema import CaseDomainEventRecord
from app.services.canonical_fact_service import CanonicalFactService
from app.services.case_memory_service import CaseMemoryService
from app.services.case_service import CaseService

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


@pytest.fixture
def db(postgres_transaction_session):
    return postgres_transaction_session


@pytest.fixture
def case_uuid(db):
    case = CaseService.create_case(
        db,
        question="Synthetic locking case: supervisor changed the posted schedule.",
        user_name="Synthetic Steward",
        local_number="000",
        commit=False,
    )
    CaseMemoryService(db).ensure(case.case_uuid, commit=False)
    db.flush()
    return case.case_uuid


@contextmanager
def captured_sql(db):
    """Record (statement, parameters) for everything this session executes."""
    statements: list[tuple[str, object]] = []
    connection = db.connection()

    def _record(_conn, _cursor, statement, parameters, _context, _executemany):
        statements.append((" ".join(statement.split()).upper(), parameters))

    event.listen(connection, "before_cursor_execute", _record)
    try:
        yield statements
    finally:
        event.remove(connection, "before_cursor_execute", _record)


def _row_locks(statements):
    return [(sql, params) for sql, params in statements if "FOR UPDATE" in sql]


def _first_index(statements, predicate):
    return next((i for i, (sql, _p) in enumerate(statements) if predicate(sql)), None)


def _binds(params, value):
    if isinstance(params, dict):
        return value in params.values()
    return value in tuple(params or ())


def test_mutation_lock_takes_case_row_then_memory_row_for_that_case_only(db, case_uuid):
    with captured_sql(db) as statements:
        CaseMemoryService(db).load_for_update(case_uuid)

    locks = _row_locks(statements)
    assert len(locks) == 2, locks
    (case_sql, case_params), (memory_sql, memory_params) = locks
    assert "FROM GRIEVANCE_CASES" in case_sql
    assert "FROM CASE_MEMORIES" in memory_sql
    # Row locks are scoped to this case, not to a table or a process.
    assert _binds(case_params, case_uuid)
    assert _binds(memory_params, case_uuid)


@pytest.mark.parametrize(
    "mutation",
    ["domain_event_projection", "analysis_preview", "canonical_facts"],
)
def test_case_memory_writes_happen_only_after_case_then_memory_locks(db, case_uuid, mutation):
    memory = CaseMemoryService(db)
    with captured_sql(db) as statements:
        if mutation == "domain_event_projection":
            memory.apply_event(
                CaseDomainEventRecord(
                    event_id=str(uuid4()),
                    case_uuid=case_uuid,
                    event_type="case_created",
                    occurred_at=datetime(2026, 1, 2),
                    metadata={"issue": "Synthetic schedule change"},
                ),
                commit=False,
            )
        elif mutation == "analysis_preview":
            memory.store_current_analysis_preview(
                case_uuid,
                {"support_status": "valid", "report_data": {"report": {"summary": "x"}}},
                commit=False,
            )
        else:
            CanonicalFactService(db).apply_confirmed_facts(
                case_uuid, {"job_classification": "Clerk"}, commit=False
            )
        db.flush()

    case_lock = _first_index(
        statements, lambda s: "FROM GRIEVANCE_CASES" in s and "FOR UPDATE" in s
    )
    memory_lock = _first_index(
        statements, lambda s: "FROM CASE_MEMORIES" in s and "FOR UPDATE" in s
    )
    memory_write = _first_index(statements, lambda s: s.startswith("UPDATE CASE_MEMORIES"))
    assert memory_write is not None, "the mutation must persist Case Memory"
    assert case_lock is not None and memory_lock is not None
    assert case_lock < memory_lock < memory_write


@pytest.mark.parametrize("reader", ["read", "read_snapshot", "get_overview", "to_ai_foundation"])
def test_read_only_case_memory_paths_take_no_locks_and_write_nothing(db, case_uuid, reader):
    with captured_sql(db) as statements:
        getattr(CaseMemoryService(db), reader)(case_uuid)

    assert statements, "the reader should query the database"
    for sql, _params in statements:
        assert "FOR UPDATE" not in sql
        assert not sql.startswith(("INSERT", "UPDATE", "DELETE"))


def test_caller_owned_canonical_mutation_runs_inside_a_savepoint(db, case_uuid):
    with captured_sql(db) as statements:
        CanonicalFactService(db).apply_confirmed_facts(
            case_uuid, {"job_classification": "Clerk"}, commit=False
        )

    savepoint = _first_index(statements, lambda s: s.startswith("SAVEPOINT"))
    released = _first_index(statements, lambda s: s.startswith("RELEASE SAVEPOINT"))
    write = _first_index(statements, lambda s: s.startswith("UPDATE CASE_MEMORIES"))
    assert savepoint is not None and write is not None and released is not None
    assert savepoint < write < released
    # The caller still owns the outer transaction: nothing was committed.
    assert not any(sql.startswith("COMMIT") for sql, _p in statements)
