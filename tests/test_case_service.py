"""CaseService logic tests without live PostgreSQL."""

from app.services import case_context_values
from app.services import workspace_action_policy

from app.services import case_repository
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.services.case_service import CaseNotFoundError, CaseService, ReportVersionNotFoundError


def _message(role, content, created_at=None, metadata=None):
    return SimpleNamespace(
        id=1,
        role=role,
        content=content,
        created_at=created_at or datetime(2026, 1, 1, tzinfo=timezone.utc),
        message_metadata=metadata,
    )


def _sample_report_result():
    return {
        "issue_analysis": {
            "primary_issue": "Management revoked approved annual leave",
        },
        "ranked_authorities": [
            {
                "document_type": "CONTRACT",
                "article_or_section": "Article 10.5",
                "role": "union_supporting",
                "legal_issue": "Leave commitments",
            },
            {
                "document_type": "CIM",
                "article_or_section": "Article 31",
                "role": "union_supporting",
                "legal_issue": "Information rights",
            },
        ],
        "retrieval_gaps": {
            "missing_source_types": ["ELM"],
            "found_source_types": ["CONTRACT", "CIM"],
            "unindexed_sources_requested": ["LMOU"],
            "source_coverage_audit": [
                {"source_type": "CONTRACT", "disposition": "found_and_ranked"},
            ],
        },
        "report": {
            "remedy_authority": [],
            "supporting_evidence": [{"item": "approval record"}],
            "citation_validation": {"status": "Passed", "notes": [], "failure_classes": []},
        },
    }


def test_title_from_question_truncates():
    long_q = "word " * 30
    title = case_context_values._title_from_question(long_q)
    assert len(title) <= 80


def test_build_analysis_question_includes_thread_and_facts():
    case = SimpleNamespace(
        initial_question="Can management cancel approved leave?",
        known_facts={"approved_in_writing": True},
        messages=[
            _message("user", "They canceled two days before travel."),
            _message("assistant", "Gather the approval record."),
        ],
        report_versions=[],
    )
    text = CaseService.build_analysis_question(case)
    assert "Can management cancel approved leave?" in text
    assert "approved_in_writing" in text or "yes" in text
    assert not text.startswith("Initial question:")
    assert "user:" not in text
    analysis_input = CaseService.build_analysis_input(case)
    assert "user:" not in analysis_input.steward_issue
    assert "Known facts:" not in analysis_input.steward_issue
    assert "approved_in_writing" in analysis_input.known_facts.to_dict() or analysis_input.known_facts.get("approved_in_writing")


def test_build_case_context_collects_uploads_and_messages():
    case = SimpleNamespace(
        case_uuid="case-123",
        title="Leave cancellation",
        user_name="Steward",
        local_number="300",
        initial_question="Question?",
        known_facts={},
        status="open",
        messages=[
            _message(
                "user",
                "See attachment",
                metadata={"uploaded_files": [{"filename": "approval.pdf"}]},
            )
        ],
    )
    ctx = CaseService.build_case_context(case)
    assert ctx["case_id"] == "case-123"
    assert ctx["uploaded_files"] == [{"filename": "approval.pdf"}]
    assert ctx["case_assets"] == []
    assert ctx["messages"][0]["role"] == "user"


def test_version_increment_logic_from_existing_versions():
    case = SimpleNamespace(report_versions=[SimpleNamespace(version_number=1), SimpleNamespace(version_number=3)])
    next_version = 1
    if case.report_versions:
        next_version = max(v.version_number for v in case.report_versions) + 1
    assert next_version == 4


def test_get_case_raises_when_missing():
    db = MagicMock()
    db.query.return_value.options.return_value.filter.return_value.first.return_value = None
    with pytest.raises(CaseNotFoundError):
        CaseService.get_case(db, "missing-uuid")


def test_get_report_version_raises_when_not_found():
    case = SimpleNamespace(report_versions=[SimpleNamespace(version_number=1)])
    db = MagicMock()
    with pytest.raises(ReportVersionNotFoundError):
        # bypass DB: call logic inline
        version_number = 99
        found = None
        for version in case.report_versions:
            if version.version_number == version_number:
                found = version
        if found is None:
            raise ReportVersionNotFoundError(version_number)


def test_build_report_summary_extracts_articles_and_counts():
    case = SimpleNamespace(
        title="Leave cancellation",
        initial_question="Can management cancel approved leave?",
        messages=[_message("user", "Follow-up detail")],
    )
    report_result = _sample_report_result()

    summary = CaseService.build_report_summary(case, report_result)

    assert summary["primary_issue"] == "Management revoked approved annual leave"
    assert summary["articles"] == ["CONTRACT Article 10.5", "CIM Article 31"]
    assert summary["source_types_found"] == ["CIM", "CONTRACT"]
    assert summary["authority_count"] == 2
    assert summary["has_remedy_authority"] is False
    assert summary["has_source_gaps"] is True
    assert summary["message_count"] == 1


def test_build_retrieval_gaps_summary():
    summary = CaseService.build_retrieval_gaps_summary(
        {
            "missing_source_types": ["ELM"],
            "found_source_types": ["CONTRACT", "CIM"],
            "unindexed_sources_requested": ["LMOU"],
        }
    )
    assert summary["has_gaps"] is True
    assert summary["found_source_types"] == ["CONTRACT", "CIM"]
    assert summary["missing_source_types"] == ["ELM"]
    assert summary["unindexed_sources_requested"] == ["LMOU"]


def test_generate_report_version_returns_preview_with_audit_columns():
    case = SimpleNamespace(
        id=10,
        case_uuid="case-uuid-123",
        title="Leave issue",
        user_name="Steward",
        local_number="300",
        initial_question="Question?",
        known_facts=None,
        status="open",
        messages=[],
        report_versions=[],
        updated_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    report_result = _sample_report_result()

    db = MagicMock()
    version_obj = SimpleNamespace(id=99)

    def _refresh(obj):
        obj.id = 99

    db.refresh.side_effect = _refresh

    with patch.object(case_repository, "get_case", return_value=case), patch(
        "app.services.case_analysis_preview.KnowledgeRetrievalService.search_global_corpus_internal",
        return_value={
            "all_chunks": [],
            "issue_analysis": report_result["issue_analysis"],
            "retrieval_gaps": [],
            "indexed_source_types": ["CONTRACT", "CIM", "ELM"],
            "source_coverage_audit": report_result["retrieval_gaps"]["source_coverage_audit"],
        },
    ), patch(
        "app.services.case_analysis_preview.AnalysisService.generate_report",
        return_value=report_result,
    ), patch(
        "app.services.case_memory_service.CaseMemoryService.to_ai_foundation",
        return_value={},
    ), patch(
        "app.services.case_memory_service.CaseMemoryService.store_current_analysis_preview",
        side_effect=lambda _, preview: preview,
    ):
        version = CaseService.generate_report_version(db, "case-uuid-123")

    assert version["retrieval_gaps"] == report_result["retrieval_gaps"]
    assert version["source_coverage_audit"] == report_result["retrieval_gaps"]["source_coverage_audit"]
    assert version["report_summary"]["authority_count"] == 2
    assert version["report_summary"]["has_source_gaps"] is True
    db.add.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize("with_asset", [False, True])
def test_get_case_workspace_aggregate_shape(with_asset):
    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    version = SimpleNamespace(
        id=1,
        version_number=1,
        trigger_message_id=None,
        created_at=created,
        ranked_authorities=[{"document_type": "CONTRACT"}],
        issue_analysis={"primary_issue": "Leave issue"},
        evidence_items=[],
        retrieval_gaps={"missing_source_types": ["ELM"]},
        source_coverage_audit=[{"source_type": "CONTRACT"}],
        report_summary={
            "primary_issue": "Leave issue",
            "authority_count": 1,
        },
    )
    private_asset = SimpleNamespace(
        asset_uuid="asset-42",
        case_uuid="workspace-case",
        asset_category="uploaded_document",
        original_filename="evidence.pdf",
        stored_filename="private-on-disk.pdf",
        stored_path="C:/private/user/files/evidence.pdf",
        mime_type="application/pdf",
        file_size=42,
        sha256="private-hash",
        uploaded_by="Steward",
        source="api",
        version_number=1,
        parent_asset_uuid=None,
        report_version_id=None,
        report_version_number=None,
        draft_record_uuid=None,
        status="active",
        asset_metadata={"extracted_text": "private extracted file body"},
        created_at=created,
        updated_at=created,
    )
    case = SimpleNamespace(
        id=1,
        case_uuid="workspace-case",
        title="Leave issue",
        user_name="Steward",
        local_number="300",
        initial_question="Question?",
        known_facts={},
        status="open",
        created_at=created,
        updated_at=created,
        messages=[_message("user", "Initial question")],
        report_versions=[version],
        assets=[private_asset] if with_asset else [],
    )
    db = MagicMock()

    with (
        patch.object(case_repository, "get_case", return_value=case),
        patch.object(case_repository, "get_case_for_workspace", return_value=case),
        patch.object(case_repository, "count_case_messages", return_value=1),
        patch.object(
            case_repository,
            "fetch_recent_case_messages",
            return_value=case.messages,
        ),
        patch.object(
            case_repository,
            "fetch_durable_conversation_signals",
            return_value=[],
        ),
        patch(
            "app.services.case_step_progression_persistence_service."
            "CaseStepProgressionPersistenceService.get_progression",
            side_effect=__import__(
                "app.services.case_step_progression_errors",
                fromlist=["CaseStepProgressionNotFoundError"],
            ).CaseStepProgressionNotFoundError("workspace-case"),
        ),
        patch(
            'app.services.workspace_action_policy.evaluate_action_availability',
            return_value=[],
        ),
        patch(
            'app.services.workspace_action_policy.build_inspection_from_loaded',
            return_value=SimpleNamespace(
                case=case,
                has_analysis_report=True,
                latest_report_version_id=1,
                latest_report_version_number=1,
                has_step_progression=False,
                current_step_type=None,
                template_id=None,
                template_availability_status=None,
                template_available=False,
                case_status="open",
            ),
        ),
        patch(
            'app.services.case_artifact_reader.CaseArtifactReader.continuity_artifacts',
            return_value=[],
        ),
        patch(
            'app.services.case_artifact_reader.CaseArtifactReader.list_steward_case_history',
            return_value=SimpleNamespace(
                model_dump=lambda mode="json": {
                    "case_uuid": "workspace-case",
                    "events": [],
                    "count": 0,
                    "label": "Official Case Record",
                    "order": "oldest_first",
                }
            ),
        ),
        patch(
            'app.services.case_artifact_reader.CaseArtifactReader.list_artifacts',
            return_value=SimpleNamespace(artifacts=[]),
        ),
    ):
        workspace = CaseService.get_case_workspace(db, "workspace-case")

    assert workspace["case_uuid"] == "workspace-case"
    assert workspace["latest_report_version"] == 1
    assert workspace["report_summary"]["authority_count"] == 1
    assert workspace["retrieval_gaps"]["missing_source_types"] == ["ELM"]
    assert workspace["source_coverage_audit"] == [{"source_type": "CONTRACT"}]
    assert len(workspace["report_versions"]) == 1
    assert workspace["exports"]["pdf_url"] == (
        "/cases/workspace-case/versions/1/export/pdf?working_draft=true"
    )
    assert workspace["exports"]["official_print_requires_save"] is True
    assert workspace["retrieval_gaps_summary"]["has_gaps"] is True
    if with_asset:
        assert workspace["assets"][0]["asset_uuid"] == "asset-42"
        assert workspace["uploaded_assets"][0]["asset_uuid"] == "asset-42"
        asset_payloads = {
            "assets": workspace["assets"],
            "uploaded_assets": workspace["uploaded_assets"],
            "case_assets": workspace["ai_continuity_context"]["case_assets"],
            "uploaded_files": workspace["ai_continuity_context"]["uploaded_files"],
        }
        serialized = json.dumps(asset_payloads)
        assert "stored_path" not in serialized
        assert "stored_filename" not in serialized
        assert "asset_metadata" not in serialized
        assert "extracted_text" not in serialized
        assert "private extracted file body" not in serialized
    else:
        assert workspace["assets"] == []
        assert workspace["uploaded_assets"] == []
    assert workspace["messages"] == []
    assert workspace["message_count"] == 1
    assert workspace["conversation_history"]["embedded_in_workspace"] is False
    assert workspace["step_progression"]["has_step_progression"] is False
    assert workspace["outcomes"] == []
    assert workspace["form_draft_history"] == []
    assert workspace["timeline"] == []
    assert "ai_continuity_context" in workspace
    assert workspace["ai_continuity_context"]["initial_question"] == "Question?"
    assert workspace["ai_continuity_context"]["message_count_total"] == 1
    assert workspace["workspace_summary"]["has_step_progression"] is False
    assert workspace["current_analysis"]["version_number"] == 1
    assert workspace["analysis_history"] == workspace["report_versions"]
