"""Official Save and Print transaction outcomes, verified with PostgreSQL rows.

Replaces MagicMock commit/rollback call-count assertions with what actually
persisted: artifacts, report versions, domain events and timeline rows.
"""

from __future__ import annotations

from unittest.mock import patch
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.database.models import (
    CaseDomainEvent,
    CaseFormDraftRecord,
    CaseReportVersion,
    CaseSavedArtifact,
    CaseTimelineEventRecord,
)
from app.schemas.case_saved_artifact_schema import (
    SaveAndPrintGrievanceRequest,
    SaveAndPrintReportRequest,
)
from app.services.case_saved_artifact_service import (
    CaseSavedArtifactService,
    CaseSavedArtifactValidationError,
)
from app.services.case_service import CaseService

pytestmark = [pytest.mark.integration, pytest.mark.postgres]

PERSISTED = (
    CaseSavedArtifact,
    CaseReportVersion,
    CaseDomainEvent,
    CaseFormDraftRecord,
    CaseTimelineEventRecord,
)


@pytest.fixture
def db(postgres_transaction_session):
    return postgres_transaction_session


@pytest.fixture
def case(db):
    case = CaseService.create_case(
        db,
        question=f"Synthetic official save {uuid4()}",
        user_name="Synthetic Steward",
        local_number="000",
    )
    db.add(
        CaseReportVersion(
            case_id=case.id,
            version_number=1,
            report_data={"report": {"quick_assessment": {"summary": "Synthetic"}}},
            report_summary={"primary_issue": "Synthetic issue", "authority_count": 0},
        )
    )
    db.commit()
    case.review_id = CaseService.review_existing_report(db, case.case_uuid, 1)["preview_id"]
    return case


def row_counts(db, case_id):
    return {
        model.__tablename__: db.execute(
            select(func.count()).select_from(model).where(model.case_id == case_id)
        ).scalar_one()
        for model in PERSISTED
    }


def report_request(case, **overrides):
    values = {"idempotency_key": str(uuid4()), "preview_id": case.review_id, "report_version_number": 1, "grievance_step": "step_1_initial", "prepare_pdf": False}
    values.update(overrides)
    return SaveAndPrintReportRequest(**values)


def grievance_request(**overrides):
    values = {
        "idempotency_key": str(uuid4()),
        "template_id": "official_grievance_worksheet_step_1",
        "grievance_step": "step_1_initial",
        "field_values": {"grievant_name": "Synthetic Worker"},
        "prepare_pdf": False,
    }
    values.update(overrides)
    return SaveAndPrintGrievanceRequest(**values)


@pytest.mark.parametrize("kind", ["report", "grievance"])
def test_failed_workflow_transition_leaves_no_official_save_rows(db, case, kind):
    before = row_counts(db, case.id)
    service = CaseSavedArtifactService(db)
    with patch(
        "app.services.case_workflow_service.CaseWorkflowService.transition",
        side_effect=RuntimeError("synthetic workflow outage"),
    ):
        with pytest.raises(RuntimeError, match="synthetic workflow outage"):
            if kind == "report":
                service.save_and_print_report(case.case_uuid, report_request(case))
            else:
                service.save_and_print_grievance(case.case_uuid, grievance_request())

    db.expire_all()
    assert row_counts(db, case.id) == before


def test_pdf_failure_keeps_the_saved_artifact_and_marks_pdf_failed(db, case):
    with patch(
        "app.services.official_print_service.ReportExportService.export_case_pdf",
        side_effect=RuntimeError("synthetic renderer outage"),
    ):
        result = CaseSavedArtifactService(db).save_and_print_report(
            case.case_uuid, report_request(case, prepare_pdf=True)
        )

    assert result.status == "saved_pdf_failed"
    assert "synthetic" not in (result.pdf_error or "")
    db.expire_all()
    artifacts = db.scalars(
        select(CaseSavedArtifact).where(CaseSavedArtifact.case_id == case.id)
    ).all()
    assert [(a.status, a.pdf_status, a.printed) for a in artifacts] == [("official", "failed", False)]


def test_idempotent_replay_returns_the_original_without_new_rows(db, case):
    service = CaseSavedArtifactService(db)
    first = service.save_and_print_report(case.case_uuid, report_request(case, idempotency_key="replay-1"))
    after_first = row_counts(db, case.id)

    replay = service.save_and_print_report(case.case_uuid, report_request(case, idempotency_key="replay-1"))

    assert replay.status == "idempotent_replay"
    assert replay.artifact.artifact_uuid == first.artifact.artifact_uuid
    db.expire_all()
    assert row_counts(db, case.id) == after_first


@pytest.mark.parametrize(
    ("template_id", "grievance_step"),
    [("step_3_template_deferred", "step_3_arbitration"), ("unknown_official_template", "step_1_initial")],
)
def test_unsupported_grievance_template_writes_nothing(db, case, template_id, grievance_step):
    before = row_counts(db, case.id)
    with pytest.raises(CaseSavedArtifactValidationError, match="Only Step 1 and Step 2"):
        CaseSavedArtifactService(db).save_and_print_grievance(
            case.case_uuid,
            grievance_request(template_id=template_id, grievance_step=grievance_step),
        )
    db.expire_all()
    assert row_counts(db, case.id) == before


def test_consecutive_saves_allocate_next_version_with_one_latest(db, case):
    service = CaseSavedArtifactService(db)
    first = service.save_and_print_report(case.case_uuid, report_request(case, idempotency_key="v-1"))
    second = service.save_and_print_report(case.case_uuid, report_request(case, idempotency_key="v-2"))

    assert (first.artifact.version_number, second.artifact.version_number) == (1, 2)
    db.expire_all()
    latest = db.scalars(
        select(CaseSavedArtifact.version_number).where(
            CaseSavedArtifact.case_id == case.id,
            CaseSavedArtifact.artifact_type == "analysis_report",
            CaseSavedArtifact.is_latest_official.is_(True),
        )
    ).all()
    assert latest == [2]
