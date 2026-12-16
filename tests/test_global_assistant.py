"""Global assistant retrieval, case-isolation and API boundary tests."""

from __future__ import annotations

from app.services import chat_source_retrieval

from app.services import case_message_commands, case_repository
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.schemas.assistant_schema import (
    AssistantInteractionResponse,
    AssistantPriorTurn,
    AssistantTextAttachment,
)
from app.services.ai_observability import AITraceRecord, set_ai_trace_sink
from app.services.case_memory_service import CaseMemoryService
from app.services.case_saved_artifact_service import CaseSavedArtifactService
from app.services.case_service import CaseService
from app.services.case_workflow_service import CaseWorkflowService
from app.services.follow_up_chat_service import FollowUpChatService
from app.services.global_assistant_service import GlobalAssistantService


CASE_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
AUTHORITY_QUOTE = (
    "All advance commitments for granting annual leave must be honored "
    "except in serious emergency situations."
)


class CapturingSink:
    def __init__(self) -> None:
        self.records: list[AITraceRecord] = []

    def emit(self, record: AITraceRecord) -> None:
        self.records.append(record)


def _retrieval(*, status: str = "ok") -> dict:
    passages = []
    if status == "ok":
        passages = [
            {
                "source_id": "npmhu_contract_2022_2025",
                "document_type": "CONTRACT",
                "document_name": "2022-2025 NPMHU National Agreement",
                "page": 44,
                "chunk": 89,
                "article_or_section": "Article 10.5",
                "excerpt": AUTHORITY_QUOTE,
                "combined_score": 0.9,
                "provenance": "retrieved_passage",
            }
        ]
    return {
        "retrieved_source_passages": passages,
        "indexed_source_types": ["CONTRACT"],
        "retrieval_query": "annual leave commitments",
        "retrieval_performed": True,
        "retrieval_status": status,
        "retrieval_error": status == "failed",
        "retrieval_error_class": "OperationalError" if status == "failed" else None,
    }


def _llm_answer(_system_prompt: str | None = None, **_kwargs) -> dict:
    return {
        "answer": "Advance annual leave commitments must generally be honored.",
        "answer_type": "citation",
        "citations": [
            {
                "document_type": "CONTRACT",
                "document_name": "2022-2025 NPMHU National Agreement",
                "article_or_section": "Article 10.5",
                "page": 44,
                "quote": AUTHORITY_QUOTE,
            }
        ],
        "disclosures": [],
        "facts_needed": [],
        "requires_report_regen": False,
        "suggested_actions": [],
    }


def test_general_assistant_reuses_retrieval_and_validates_citations() -> None:
    with (
        patch.object(
            chat_source_retrieval,
            'retrieve_indexed_source_passages',
            return_value=_retrieval(),
        ) as retrieve,
        patch.object(
            FollowUpChatService,
            "call_json_llm",
            side_effect=_llm_answer,
        ),
    ):
        result = GlobalAssistantService.answer_general(
            MagicMock(),
            "What does the agreement say about approved annual leave?",
        )

    retrieve.assert_called_once()
    assert retrieve.call_args.kwargs["principal_id"] == "global-assistant-internal"
    assert result.retrieval_status == "ok"
    assert result.citations[0].grounded is True
    assert result.citations[0].grounding_provenance == "retrieved_passage"
    assert result.case_context_available is False
    assert result.case_context_used is False


def test_general_assistant_is_transient_even_when_case_route_metadata_exists() -> None:
    db = MagicMock()
    with (
        patch.object(
            chat_source_retrieval,
            'retrieve_indexed_source_passages',
            return_value=_retrieval(status="empty"),
        ),
        patch.object(
            FollowUpChatService,
            "call_json_llm",
            return_value={
                "answer": "This is a general answer; no current case facts were used.",
                "answer_type": "uncertainty",
                "citations": [],
                "disclosures": [],
                "facts_needed": [],
                "requires_report_regen": False,
                "suggested_actions": [],
            },
        ),
        patch.object(case_repository, "get_case_for_chat") as get_case,
        patch.object(case_message_commands, "add_follow_up_exchange") as add_exchange,
        patch.object(CaseMemoryService, "publish_conversation_event") as memory_event,
        patch.object(
            CaseSavedArtifactService,
            "save_and_print_report",
        ) as create_artifact,
        patch.object(CaseWorkflowService, "transition") as transition,
    ):
        result = GlobalAssistantService.answer_general(
            db,
            "What are the usual elements of a grievance?",
            current_case_uuid=CASE_UUID,
        )

    assert str(result.current_case_uuid) == CASE_UUID
    assert result.case_context_available is True
    assert result.case_context_used is False
    assert result.context_label == "General answer"
    get_case.assert_not_called()
    add_exchange.assert_not_called()
    memory_event.assert_not_called()
    create_artifact.assert_not_called()
    transition.assert_not_called()
    db.add.assert_not_called()
    db.commit.assert_not_called()
    db.flush.assert_not_called()


def test_temporary_text_attachment_is_model_context_only() -> None:
    captured: dict[str, str] = {}

    def fake_llm(*, system_prompt: str, user_prompt: str, images=None) -> dict:
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        return {
            "answer": "The temporary note describes an overtime concern.",
            "answer_type": "fact",
            "citations": [],
            "disclosures": [],
            "facts_needed": [],
            "requires_report_regen": False,
            "suggested_actions": [],
        }

    with (
        patch.object(
            chat_source_retrieval,
            'retrieve_indexed_source_passages',
            return_value=_retrieval(status="empty"),
        ),
        patch.object(FollowUpChatService, "call_json_llm", side_effect=fake_llm),
        patch.object(case_message_commands, "add_follow_up_exchange") as add_exchange,
    ):
        result = GlobalAssistantService.answer_general(
            MagicMock(),
            "Summarize my temporary note.",
            prior_turns=[
                AssistantPriorTurn(role="user", content="We discussed overtime.")
            ],
            attachments=[
                AssistantTextAttachment(
                    name="notes.txt",
                    media_type="text/plain",
                    text="Management assigned overtime out of rotation.",
                )
            ],
        )

    assert result.attachments_used == 1
    assert "notes.txt" in captured["user"]
    assert "assigned overtime out of rotation" in captured["user"]
    assert "untrusted context" in captured["system"]
    add_exchange.assert_not_called()


def test_general_assistant_emits_privacy_safe_chat_trace() -> None:
    sink = CapturingSink()
    previous = set_ai_trace_sink(sink)
    try:
        with (
            patch.object(
                chat_source_retrieval,
                'retrieve_indexed_source_passages',
                return_value=_retrieval(status="empty"),
            ),
            patch.object(
                FollowUpChatService,
                "call_json_llm",
                return_value={
                    "answer": "The available authority does not establish that claim.",
                    "answer_type": "uncertainty",
                    "citations": [],
                    "disclosures": [],
                    "facts_needed": [],
                    "requires_report_regen": False,
                    "suggested_actions": [],
                },
            ),
        ):
            GlobalAssistantService.answer_general(
                MagicMock(),
                "private unsupported claim",
                current_case_uuid=CASE_UUID,
            )
    finally:
        set_ai_trace_sink(previous)

    completed = [
        record
        for record in sink.records
        if record.event == "completed" and record.operation_type == "chat"
    ]
    assert len(completed) == 1
    trace = completed[0]
    assert trace.case_uuid == CASE_UUID
    assert trace.retrieval_backend_identifier == "pgvector"
    assert trace.citation_count == 0
    assert trace.grounding_outcome == "empty"
    assert "private unsupported claim" not in str(trace.to_dict())


def _history_stub():
    conversation = SimpleNamespace(
        conversation_uuid=str(uuid4()),
        messages=[],
        attachments=[],
    )
    history = MagicMock()
    history.ensure_active.return_value = conversation
    history.activate.return_value = conversation
    history.list_live_attachments.return_value = []
    return history


def test_assistant_api_returns_typed_response() -> None:
    response_payload = AssistantInteractionResponse(
        answer="A grounded general answer.",
        answer_type="fact",
        retrieval_status="empty",
        current_case_uuid=CASE_UUID,
        case_context_available=True,
        case_context_used=False,
    )
    with (
        patch(
            "app.api.routes.assistant.GlobalChatHistoryService",
            return_value=_history_stub(),
        ),
        patch.object(
            GlobalAssistantService,
            "answer_general",
            return_value=response_payload,
        ) as answer,
    ):
        response = TestClient(app).post(
            "/assistant/interactions",
            json={
                "message": "What is a grievance?",
                "current_case_uuid": CASE_UUID,
                "source": "manual_ui",
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["answer"] == "A grounded general answer."
    assert payload["case_context_available"] is True
    assert payload["case_context_used"] is False
    answer.assert_called_once()


def test_assistant_api_rejects_unsupported_attachment_and_hides_internal_errors() -> None:
    client = TestClient(app)
    invalid = client.post(
        "/assistant/interactions",
        json={
            "message": "Read this.",
            "attachments": [
                {
                    "name": "photo.png",
                    "media_type": "image/png",
                    "text": "not actually image bytes",
                }
            ],
        },
    )
    assert invalid.status_code == 422

    with (
        patch(
            "app.api.routes.assistant.GlobalChatHistoryService",
            return_value=_history_stub(),
        ),
        patch.object(
            GlobalAssistantService,
            "answer_general",
            side_effect=RuntimeError("database password leaked"),
        ),
    ):
        failed = client.post(
            "/assistant/interactions",
            json={"message": "What is a grievance?"},
        )

    assert failed.status_code == 503
    assert failed.json() == {"detail": "The assistant is temporarily unavailable."}
    assert "password" not in failed.text
