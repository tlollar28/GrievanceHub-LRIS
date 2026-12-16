"""Verify migration setup and transaction isolation against PostgreSQL."""

from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.database.models import GrievanceCase


pytestmark = [pytest.mark.integration, pytest.mark.postgres]


def test_postgres_schema_has_applied_migrations(migrated_postgres_engine):
    with migrated_postgres_engine.connect() as connection:
        revision = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()

    assert revision


def test_test_commit_remains_inside_rollback_boundary(
    postgres_transaction_session,
    migrated_postgres_engine,
):
    case_uuid = str(uuid4())

    case = GrievanceCase(
        case_uuid=case_uuid,
        title="Synthetic transaction isolation test",
        initial_question="Verify test transaction isolation.",
        user_name="Test Steward",
        status="open",
    )

    db = postgres_transaction_session
    db.add(case)
    db.commit()

    own_result = db.scalar(
        select(GrievanceCase.id).where(
            GrievanceCase.case_uuid == case_uuid
        )
    )
    assert own_result is not None

    # A separate connection must not see the test's uncommitted row,
    # even after the test session calls commit().
    with Session(migrated_postgres_engine) as observer:
        outside_result = observer.scalar(
            select(GrievanceCase.id).where(
                GrievanceCase.case_uuid == case_uuid
            )
        )

    assert outside_result is None

def test_migrations_preserve_pytest_logging(migrated_postgres_engine, caplog):
    """Migrations must not disconnect pytest from application loggers."""
    import logging

    logger = logging.getLogger("app.services.saved_case_service")
    message = "synthetic migration logging verification"

    with caplog.at_level(logging.WARNING, logger=logger.name):
        logger.warning(message)

    assert any(record.message == message for record in caplog.records)
