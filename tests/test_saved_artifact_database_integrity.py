"""PostgreSQL fail-before tests for official saved-artifact integrity."""

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.database.models import CaseSavedArtifact, GrievanceCase


pytestmark = pytest.mark.integration

VERSION_CONSTRAINT = "uq_case_saved_artifacts_case_type_version"
LATEST_INDEX = "ux_case_saved_artifacts_one_latest_official"


def _case(db):
    case = GrievanceCase(
        case_uuid=str(uuid4()),
        title="Synthetic saved-artifact integrity test",
        user_name="Test Steward",
        local_number="300",
        initial_question="Synthetic database integrity check.",
        known_facts={},
        status="open",
    )
    db.add(case)
    db.flush()
    return case


def _artifact(
    db,
    case,
    *,
    artifact_type="analysis_report",
    version=1,
    latest=False,
):
    now = datetime(2026, 10, 31, 12, 0, 0)

    row = CaseSavedArtifact(
        artifact_uuid=str(uuid4()),
        case_id=case.id,
        case_uuid=case.case_uuid,
        artifact_type=artifact_type,
        title=f"Synthetic {artifact_type} v{version}",
        version_number=version,
        version_label=f"v{version}",
        content_json={"synthetic_integrity_test": True},
        pdf_status="pending",
        printed=False,
        is_latest_official=latest,
        saved_by="Test Steward",
        saved_at=now,
        idempotency_key=None,
        status="official",
        created_at=now,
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


def test_duplicate_artifact_version_same_case_and_type_rejected(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case = _case(db)

    first = _artifact(
        db, case,
        artifact_type="analysis_report",
        version=1,
        latest=False,
    )

    with pytest.raises(IntegrityError) as caught:
        with db.begin_nested():
            _artifact(
                db, case,
                artifact_type="analysis_report",
                version=1,
                latest=False,
            )

    assert _constraint_name(caught.value) == VERSION_CONSTRAINT

    remaining = (
        db.query(CaseSavedArtifact)
        .filter(
            CaseSavedArtifact.case_id == case.id,
            CaseSavedArtifact.artifact_type == "analysis_report",
        )
        .all()
    )

    assert len(remaining) == 1
    assert remaining[0].id == first.id


def test_two_latest_official_artifacts_same_case_and_type_rejected(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case = _case(db)

    first = _artifact(
        db, case,
        artifact_type="grievance_form",
        version=1,
        latest=True,
    )

    with pytest.raises(IntegrityError) as caught:
        with db.begin_nested():
            _artifact(
                db, case,
                artifact_type="grievance_form",
                version=2,
                latest=True,
            )

    assert _constraint_name(caught.value) == LATEST_INDEX

    remaining = (
        db.query(CaseSavedArtifact)
        .filter(
            CaseSavedArtifact.case_id == case.id,
            CaseSavedArtifact.artifact_type == "grievance_form",
            CaseSavedArtifact.is_latest_official.is_(True),
        )
        .all()
    )

    assert len(remaining) == 1
    assert remaining[0].id == first.id


def test_same_version_allowed_for_different_artifact_types(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case = _case(db)

    analysis = _artifact(
        db, case,
        artifact_type="analysis_report",
        version=1,
        latest=True,
    )

    grievance = _artifact(
        db, case,
        artifact_type="grievance_form",
        version=1,
        latest=True,
    )

    assert analysis.id != grievance.id
    assert analysis.case_id == grievance.case_id


def test_same_version_and_type_allowed_in_different_cases(
    postgres_transaction_session,
):
    db = postgres_transaction_session

    first_case = _case(db)
    second_case = _case(db)

    first = _artifact(
        db, first_case,
        artifact_type="analysis_report",
        version=1,
        latest=True,
    )

    second = _artifact(
        db, second_case,
        artifact_type="analysis_report",
        version=1,
        latest=True,
    )

    assert first.id != second.id
    assert first.case_id != second.case_id


def test_historical_artifacts_allowed_with_only_one_latest(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case = _case(db)

    previous = _artifact(
        db, case,
        artifact_type="grievance_form",
        version=1,
        latest=False,
    )

    current = _artifact(
        db, case,
        artifact_type="grievance_form",
        version=2,
        latest=True,
    )

    assert previous.id != current.id
    assert previous.is_latest_official is False
    assert current.is_latest_official is True


def test_history_can_have_zero_latest_and_unknown_source(postgres_transaction_session):
    from sqlalchemy import text

    db = postgres_transaction_session
    case = _case(db)
    for version in (1, 2):
        _artifact(db, case, version=version, latest=False)
    counts = db.execute(text(
        "select count(*), count(*) filter (where is_latest_official), "
        "count(idempotency_key), count(source_report_version_id) "
        "from case_saved_artifacts where case_id=:case_id"
    ), {"case_id": case.id}).one()
    assert tuple(counts) == (2, 0, 0, 0)
