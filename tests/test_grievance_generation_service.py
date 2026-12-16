from __future__ import annotations

from app.services import grievance_generation_context

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services.grievance_generation_service import GrievanceGenerationService
from app.services.grievance_template_registry import (
    OFFICIAL_GRIEVANCE_WORKSHEET_STEP_1,
    OFFICIAL_STANDARD_GRIEVANCE_FORM_STEP_2,
)

CASE_UUID = "00000000-0000-4000-8000-000000000741"


def _case(**overrides):
    values = {
        "id": 741,
        "case_uuid": CASE_UUID,
        "case_number": None,
        "title": "Overtime grievance",
        "initial_question": "Management denied overtime on Tour 2.",
        "local_number": "501",
        "user_name": "Steward Ada",
        "status": "open",
        "known_facts": {
            "grievant_name": "Pat Lee",
            "installation_station_branch": "Main Plant",
        },
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_context_assembly_is_case_owned_and_bounded():
    db = MagicMock()
    case = _case()
    messages = [
        SimpleNamespace(id=1, role="user", content="Known case message."),
        SimpleNamespace(id=2, role="assistant", content="Grounded answer."),
    ]
    report = SimpleNamespace(
        version_number=2,
        report_data={"quick_assessment": {"summary": "Overtime dispute."}},
        issue_analysis={"primary_issue": "overtime"},
        evidence_items=[],
        ranked_authorities=[
            {
                "document_name": "National Agreement",
                "document_type": "CONTRACT",
                "article_or_section": "Article 8.5",
                "direct_quote": "Overtime...",
                "why_it_matters": "Governs overtime.",
            }
        ],
    )
    asset = SimpleNamespace(
        id=3,
        asset_uuid="00000000-0000-4000-8000-000000000742",
        original_filename="schedule.pdf",
        mime_type="application/pdf",
        asset_metadata={"summary": "Tour 2 schedule"},
        created_at=None,
    )

    message_query = MagicMock()
    message_query.filter.return_value.order_by.return_value.limit.return_value.all.return_value = (
        messages
    )
    report_query = MagicMock()
    report_query.filter.return_value.order_by.return_value.first.return_value = report
    asset_query = MagicMock()
    asset_query.filter.return_value.order_by.return_value.all.return_value = [asset]
    db.query.side_effect = [message_query, report_query, asset_query]

    with patch(
        "app.services.grievance_generation_context.CaseMemoryService.to_ai_foundation",
        return_value={"identity_and_facts": {"issue": "overtime"}},
    ), patch.object(
        grievance_generation_context,
        'overlay_current_analysis_preview',
        side_effect=lambda _db, _case, latest_report: latest_report,
    ):
        context, source_ids, latest = grievance_generation_context.assemble_authoritative_context(
            db, case,
            step_type="step_1_initial",
            template_id=OFFICIAL_GRIEVANCE_WORKSHEET_STEP_1.template_id,
        )

    assert latest is None  # historical quotation has no resolvable passage identity
    assert report.ranked_authorities[0]["direct_quote"] == "Overtime..."
    assert context["case"]["case_uuid"] == CASE_UUID
    assert context["conversation"][0]["source_id"] == "message:2"
    assert context["case_material"][0]["filename"] == "schedule.pdf"
    assert "stored_path" not in context["case_material"][0]
    assert "authority:1" not in source_ids
    assert "asset:00000000-0000-4000-8000-000000000742" in source_ids


def test_grounded_generation_keeps_unknown_protected_fields_blank():
    case = _case(known_facts={"installation_station_branch": "Main Plant"})
    service = GrievanceGenerationService(
        MagicMock(),
        llm_callable=lambda _system, _user: {
            "field_values": {
                "grievant_name": {
                    "value": "Invented Person",
                    "source_refs": ["case_memory"],
                },
                "form_date": {
                    "value": "2026-08-17",
                    "source_refs": ["case_memory"],
                },
                "facts_what_happened": {
                    "value": "Management denied overtime on Tour 2.",
                    "source_refs": ["known_facts"],
                },
                "violation_articles_citations": {
                    "value": "Article 99",
                    "source_refs": ["known_facts"],
                },
            }
        },
    )
    with (
        patch(
            "app.services.case_repository._get_case_row",
            return_value=case,
        ),
        patch.object(
            grievance_generation_context,
            'assemble_authoritative_context',
            return_value=(
                {"case": {"source_id": "case"}},
                {"case", "known_facts", "case_memory"},
                None,
            ),
        ),
    ):
        draft = service.generate(
            CASE_UUID,
            step_type="step_1_initial",
            template_id=OFFICIAL_GRIEVANCE_WORKSHEET_STEP_1.template_id,
        )

    assert draft.generation_mode == "grounded_ai"
    assert draft.field_values["grievant_name"] == ""
    assert draft.field_values["form_date"] == date.today().strftime("%m/%d/%Y")
    assert draft.field_values["facts_what_happened"] == (
        "Management denied overtime on Tour 2."
    )
    assert draft.field_values["violation_articles_citations"] == ""


def test_known_facts_map_without_fabricating_dates_or_remedy():
    case = _case(
        known_facts={
            "employee_name": "Pat Lee",
            "installation_station_branch": "Main Plant",
            "facts_what_happened": "Management denied overtime.",
        }
    )
    service = GrievanceGenerationService(
        MagicMock(),
        llm_callable=lambda _system, _user: {"field_values": {}},
    )
    with (
        patch(
            "app.services.case_repository._get_case_row",
            return_value=case,
        ),
        patch.object(
            grievance_generation_context,
            'assemble_authoritative_context',
            return_value=(
                {"case": {"source_id": "case"}},
                {"case", "known_facts", "case_memory"},
                None,
            ),
        ),
    ):
        draft = service.generate(
            CASE_UUID,
            step_type="step_2_appeal",
            template_id=OFFICIAL_STANDARD_GRIEVANCE_FORM_STEP_2.template_id,
        )

    assert draft.field_values["grievant_name"] == "Pat Lee"
    assert draft.field_values["form_date"] == date.today().strftime("%m/%d/%Y")
    assert draft.field_values["step1_meeting_datetime"] == ""
    assert draft.field_values["corrective_action_requested"] == ""


def test_union_case_number_populates_official_grievance_number():
    case = _case(case_number="LOCAL-2026-44")
    service = GrievanceGenerationService(
        MagicMock(),
        llm_callable=lambda _system, _user: {"field_values": {}},
    )
    with (
        patch(
            "app.services.case_repository._get_case_row",
            return_value=case,
        ),
        patch.object(
            grievance_generation_context,
            'assemble_authoritative_context',
            return_value=(
                {"case": {"source_id": "case"}},
                {"case", "known_facts", "case_memory"},
                None,
            ),
        ),
    ):
        draft = service.generate(
            CASE_UUID,
            step_type="step_1_initial",
            template_id=OFFICIAL_GRIEVANCE_WORKSHEET_STEP_1.template_id,
        )

    assert draft.field_values["branch_grievance_number"] == "LOCAL-2026-44"


def test_step_3_generation_is_rejected():
    service = GrievanceGenerationService(MagicMock(), llm_callable=lambda _s, _u: {})
    with pytest.raises(ValueError, match="Only Step 1 and Step 2"):
        service.generate(
            CASE_UUID,
            step_type="step_3_appeal",
            template_id="step_3_template_deferred",
        )
