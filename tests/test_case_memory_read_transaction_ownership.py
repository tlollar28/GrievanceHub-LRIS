"""Regression: reading a legacy case cannot commit a caller's pending edits.

SQLite is deliberately local to this test. No PostgreSQL or restored database
connection is used, even when the project's DATABASE_URL is configured.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api.routes.cases import get_case_memory
from app.database.models import CaseMemoryRecord, GrievanceCase
from app.services.case_memory_service import CASE_MEMORY_SCHEMA, CaseMemoryService
from app.services.case_workflow_service import CaseWorkflowService


@pytest.fixture
def local_case_db(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'memory_read.db'}")
    # These two tables have all the columns needed for the read regression.
    # Do not create the project's complete schema or connect to PostgreSQL.
    GrievanceCase.__table__.create(engine)
    CaseMemoryRecord.__table__.create(engine)
    Session = sessionmaker(bind=engine, autoflush=True)
    case_uuid = str(uuid4())
    with Session() as db:
        db.add(
            GrievanceCase(
                case_uuid=case_uuid,
                title="Original title",
                initial_question="Was approved leave canceled?",
                known_facts={"leave_approved": True},
                status="open",
            )
        )
        db.commit()
    yield Session, case_uuid
    engine.dispose()


@pytest.mark.parametrize(
    "read_view",
    [
        lambda db, uuid: CaseMemoryService(db).get_overview(uuid),
        lambda db, uuid: CaseMemoryService(db).to_ai_foundation(uuid),
        lambda db, uuid: CaseMemoryService(db).current_analysis_preview(uuid),
        lambda db, uuid: CaseWorkflowService(db).get_state(uuid),
        lambda db, uuid: get_case_memory(uuid, db),
    ],
    ids=["overview", "ai-foundation", "analysis-preview", "workflow", "memory-endpoint"],
)
def test_missing_memory_read_never_commits_or_flushes_pending_case_edits(
    local_case_db, read_view
):
    Session, case_uuid = local_case_db
    with Session() as db:
        case = db.scalar(select(GrievanceCase).where(GrievanceCase.case_uuid == case_uuid))
        assert case is not None
        case.title = "An unrelated unsaved edit"
        read_view(db, case_uuid)
        assert case in db.dirty  # the read did not commit or autoflush the edit
        with db.no_autoflush:
            assert db.query(CaseMemoryRecord).count() == 0

        # A different session must see only the original committed state.
        with Session() as observer:
            untouched = observer.scalar(
                select(GrievanceCase).where(GrievanceCase.case_uuid == case_uuid)
            )
            assert untouched is not None
            assert untouched.title == "Original title"
            assert observer.query(CaseMemoryRecord).count() == 0
        db.rollback()


def test_existing_memory_read_does_not_rewrite_normalized_json(local_case_db):
    Session, case_uuid = local_case_db
    with Session() as db:
        case = db.scalar(select(GrievanceCase).where(GrievanceCase.case_uuid == case_uuid))
        assert case is not None
        raw = {"schema_version": CASE_MEMORY_SCHEMA, "status": "open"}
        db.add(
            CaseMemoryRecord(
                case_id=case.id,
                case_uuid=case_uuid,
                schema_version=CASE_MEMORY_SCHEMA,
                memory_json=raw,
                workflow_state="case_open",
                reopen_count=0,
            )
        )
        db.commit()
    with Session() as db:
        service = CaseMemoryService(db)
        result = service.read(case_uuid)
        assert "identity_and_facts" in result  # normalized for display
        assert not db.dirty
        stored = db.scalar(
            select(CaseMemoryRecord).where(CaseMemoryRecord.case_uuid == case_uuid)
        )
        assert stored is not None
        assert stored.memory_json == raw  # no persistent whole-document rewrite


def test_explicit_ensure_still_creates_durable_missing_memory(local_case_db):
    Session, case_uuid = local_case_db
    with Session() as db:
        row = CaseMemoryService(db).ensure(case_uuid, commit=True)
        assert row.case_uuid == case_uuid
    with Session() as observer:
        row = observer.scalar(
            select(CaseMemoryRecord).where(CaseMemoryRecord.case_uuid == case_uuid)
        )
        assert row is not None
        assert row.memory_json["identity_and_facts"]["facts"] == {
            "leave_approved": True
        }
