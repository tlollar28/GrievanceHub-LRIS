"""PostgreSQL regression tests for official grievance draft versions."""

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.database.models import (
    CaseFormDraftRecord,
    CaseStep,
    GrievanceCase,
)
from app.services.case_step_progression_persistence_service import (
    CaseStepProgressionPersistenceService,
)


pytestmark = pytest.mark.integration

OFFICIAL_VERSION_INDEX = "ux_case_form_drafts_official_version"


def _case_with_step(db):
    case = GrievanceCase(
        case_uuid=str(uuid4()),
        title="Synthetic official-draft version test",
        user_name="Test Steward",
        local_number="300",
        initial_question="Synthetic draft integrity test.",
        known_facts={},
        status="open",
    )

    db.add(case)
    db.flush()

    CaseStepProgressionPersistenceService(
        db
    ).ensure_case_progression(
        case.case_uuid,
        commit=False,
    )

    step_id = (
        db.query(CaseStep.id)
        .filter(CaseStep.case_id == case.id)
        .scalar()
    )

    assert step_id is not None

    return case, step_id


def _draft(
    db,
    case,
    step_id,
    *,
    version=1,
    official=False,
    template_id="local_300_form_79_1",
):
    row = CaseFormDraftRecord(
        draft_uuid=str(uuid4()),
        case_id=case.id,
        case_uuid=case.case_uuid,
        case_step_id=step_id,
        template_id=template_id,
        template_version="1.0",
        draft_version=version,
        draft_status="ready_for_steward_review",
        validation_status="ready",
        field_values={"grievant_name": "Synthetic Worker"},
        is_official=official,
        idempotency_key=None,
        created_at=datetime(2026, 10, 31, 12, 0, 0),
    )

    db.add(row)
    db.flush()

    return row


def _constraint_name(error):
    return getattr(
        getattr(error.orig, "diag", None),
        "constraint_name",
        None,
    )


def test_duplicate_official_draft_version_rejected(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case, step_id = _case_with_step(db)

    first = _draft(
        db,
        case,
        step_id,
        version=1,
        official=True,
    )

    with pytest.raises(IntegrityError) as caught:
        with db.begin_nested():
            _draft(
                db,
                case,
                step_id,
                version=1,
                official=True,
                template_id="another_official_template",
            )

    assert _constraint_name(caught.value) == OFFICIAL_VERSION_INDEX

    rows = (
        db.query(CaseFormDraftRecord)
        .filter(
            CaseFormDraftRecord.case_id == case.id,
            CaseFormDraftRecord.is_official.is_(True),
        )
        .all()
    )

    assert len(rows) == 1
    assert rows[0].id == first.id


def test_working_drafts_can_share_a_version(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case, step_id = _case_with_step(db)

    first = _draft(
        db, case, step_id,
        version=1,
        official=False,
    )

    second = _draft(
        db, case, step_id,
        version=1,
        official=False,
    )

    assert first.id != second.id


def test_official_and_working_draft_can_share_a_version(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case, step_id = _case_with_step(db)

    working = _draft(
        db, case, step_id,
        version=1,
        official=False,
    )

    official = _draft(
        db, case, step_id,
        version=1,
        official=True,
    )

    assert working.id != official.id


def test_official_draft_versions_can_advance(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case, step_id = _case_with_step(db)

    first = _draft(
        db, case, step_id,
        version=1,
        official=True,
    )

    second = _draft(
        db, case, step_id,
        version=2,
        official=True,
    )

    assert first.id != second.id
    assert second.draft_version == 2


def test_same_official_draft_version_allowed_in_different_cases(
    postgres_transaction_session,
):
    db = postgres_transaction_session

    first_case, first_step = _case_with_step(db)
    second_case, second_step = _case_with_step(db)

    first = _draft(
        db,
        first_case,
        first_step,
        version=1,
        official=True,
    )

    second = _draft(
        db,
        second_case,
        second_step,
        version=1,
        official=True,
    )

    assert first.id != second.id
    assert first.case_id != second.case_id