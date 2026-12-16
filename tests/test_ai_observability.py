from types import SimpleNamespace

import pytest

from tests.ai_fakes import install_openai_client
from app.services.ai_observability import (
    AITraceRecord,
    ai_trace_span,
    fingerprint_text,
    set_ai_trace_sink,
)
from app.services.follow_up_chat_service import FollowUpChatService


class CapturingSink:
    def __init__(self):
        self.records: list[AITraceRecord] = []

    def emit(self, record: AITraceRecord) -> None:
        self.records.append(record)


class FailingSink:
    def emit(self, _record: AITraceRecord) -> None:
        raise RuntimeError("telemetry unavailable")


def test_trace_metadata_correlates_nested_operations_without_sensitive_content():
    sink = CapturingSink()
    previous = set_ai_trace_sink(sink)
    try:
        with ai_trace_span("chat", case_uuid="synthetic-case") as parent:
            with ai_trace_span(
                "retrieval",
                retrieval_backend_identifier="pgvector",
                query_fingerprint=fingerprint_text("private steward question"),
            ) as child:
                child.update(retrieved_chunk_count=3, grounding_outcome="success")
    finally:
        set_ai_trace_sink(previous)

    completed = [record for record in sink.records if record.event == "completed"]
    assert len(completed) == 2
    retrieval = next(
        record for record in completed if record.operation_type == "retrieval"
    )
    assert retrieval.trace_id == parent.trace_id
    assert retrieval.parent_span_id == parent.span_id
    assert retrieval.retrieved_chunk_count == 3
    payload = retrieval.to_dict()
    forbidden = {
        "prompt",
        "question",
        "response",
        "conversation",
        "evidence_content",
        "generated_report",
        "personal_identifier",
    }
    assert forbidden.isdisjoint(payload)
    assert "private steward question" not in str(payload)


def test_trace_contract_rejects_unallowlisted_sensitive_fields():
    with pytest.raises(TypeError, match="Unsupported AI trace fields"):
        ai_trace_span("chat", prompt="raw private prompt")


def test_instrumentation_failure_does_not_change_model_result(monkeypatch):
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='{"answer":"Safe answer","citations":[]}'
                )
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=11,
            completion_tokens=4,
            total_tokens=15,
        ),
    )
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **_kwargs: response)
        )
    )
    install_openai_client(client)

    previous = set_ai_trace_sink(FailingSink())
    try:
        result = FollowUpChatService.call_llm("private question", {"known_facts": {}})
    finally:
        set_ai_trace_sink(previous)

    assert result == {"answer": "Safe answer", "citations": []}


def test_model_trace_captures_usage_when_client_exposes_it(monkeypatch):
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='{"answer":"Safe answer","citations":[]}'
                )
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=11,
            completion_tokens=4,
            total_tokens=15,
        ),
    )
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **_kwargs: response)
        )
    )
    install_openai_client(client)
    sink = CapturingSink()
    previous = set_ai_trace_sink(sink)
    try:
        FollowUpChatService.call_llm("private question", {"known_facts": {}})
    finally:
        set_ai_trace_sink(previous)

    completed = next(record for record in sink.records if record.event == "completed")
    assert completed.model_identifier == "gpt-4o-mini"
    assert completed.input_token_count == 11
    assert completed.output_token_count == 4
    assert completed.total_token_count == 15
