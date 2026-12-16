"""Privacy-safe, best-effort tracing for GrievanceHub AI operations."""

from __future__ import annotations

import contextvars
import hashlib
import inspect
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import wraps
from time import perf_counter
from typing import Any, Callable, Mapping, Protocol, TypeVar
from uuid import uuid4


logger = logging.getLogger(__name__)

AI_OPERATION_TYPES = frozenset(
    {
        "chat",
        "retrieval",
        "analysis_generation",
        "grievance_generation",
        "model_invocation",
    "evaluation",
    "case_conversion",
    "case_deletion",
    "embedding",
}
)


@dataclass(frozen=True)
class AITraceRecord:
    """Allowlisted trace fields; raw prompts, answers, and evidence cannot fit."""

    event: str
    trace_id: str
    span_id: str
    parent_span_id: str | None
    operation_type: str
    timestamp: str
    status: str
    case_uuid: str | None = None
    model_identifier: str | None = None
    retrieval_backend_identifier: str | None = None
    shadow_backend_identifier: str | None = None
    query_fingerprint: str | None = None
    retrieval_latency_ms: float | None = None
    shadow_latency_ms: float | None = None
    model_latency_ms: float | None = None
    total_latency_ms: float | None = None
    retrieved_chunk_count: int | None = None
    shadow_result_count: int | None = None
    eligible_candidate_count: int | None = None
    retrieval_limit: int | None = None
    shadow_overlap_metric: float | None = None
    shadow_divergence_category: str | None = None
    shadow_sync_status: str | None = None
    shadow_failure_category: str | None = None
    citation_count: int | None = None
    grounding_outcome: str | None = None
    evaluation_outcome: str | None = None
    retry_count: int = 0
    recovery_outcome: str | None = None
    validation_status: str | None = None
    initial_validation_status: str | None = None
    final_validation_status: str | None = None
    recovery_attempt_count: int | None = None
    recovery_actions: str | None = None
    recovery_succeeded: bool | None = None
    abstained: bool | None = None
    clarification_required: bool | None = None
    recovery_latency_ms: float | None = None
    input_token_count: int | None = None
    output_token_count: int | None = None
    total_token_count: int | None = None
    estimated_cost_usd: float | None = None
    usage_status: str = "unavailable"
    cost_status: str = "unknown"
    transferred_turn_count: int | None = None
    attachment_count: int | None = None
    persistence_latency_ms: float | None = None
    failure_category: str | None = None
    embedding_item_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in asdict(self).items()
            if value is not None
        }


_UPDATE_FIELDS = frozenset(AITraceRecord.__dataclass_fields__) - {
    "event",
    "trace_id",
    "span_id",
    "parent_span_id",
    "operation_type",
    "timestamp",
    "status",
}


class AITraceSink(Protocol):
    def emit(self, record: AITraceRecord) -> None:
        """Emit one already-sanitized trace record."""


class LoggingAITraceSink:
    """Default application-owned sink, ready to be replaced by an OTel adapter."""

    def emit(self, record: AITraceRecord) -> None:
        logger.info(
            "ai_trace %s",
            json.dumps(record.to_dict(), sort_keys=True, separators=(",", ":")),
        )


_trace_id_context: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ai_trace_id",
    default=None,
)
_span_id_context: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ai_span_id",
    default=None,
)
_span_object_context: contextvars.ContextVar[AITraceSpan | None] = contextvars.ContextVar(
    "ai_trace_span",
    default=None,
)
_sink: AITraceSink = LoggingAITraceSink()


def set_ai_trace_sink(sink: AITraceSink) -> AITraceSink:
    """Replace the sink and return the previous sink (primarily for tests)."""

    global _sink
    previous = _sink
    _sink = sink
    return previous


def current_ai_trace_id() -> str | None:
    return _trace_id_context.get()


def current_ai_span() -> AITraceSpan | None:
    return _span_object_context.get()


def fingerprint_text(value: str) -> str:
    """Return a non-reversible correlation fingerprint for sensitive text."""

    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:16]


def _safe_emit(record: AITraceRecord) -> None:
    try:
        _sink.emit(record)
    except Exception:
        # Observability is deliberately fail-open for steward workflows.
        return


class AITraceSpan:
    """Context manager that emits sanitized start/completion/failure records."""

    def __init__(
        self,
        operation_type: str,
        *,
        trace_id: str | None = None,
        **fields: Any,
    ) -> None:
        if operation_type not in AI_OPERATION_TYPES:
            raise ValueError(f"Unsupported AI operation type: {operation_type}")
        unknown = set(fields) - _UPDATE_FIELDS
        if unknown:
            raise TypeError(f"Unsupported AI trace fields: {sorted(unknown)}")
        self.operation_type = operation_type
        self.trace_id = trace_id or current_ai_trace_id() or str(uuid4())
        self.span_id = str(uuid4())
        self.parent_span_id = _span_id_context.get()
        self._fields = dict(fields)
        self._started = perf_counter()
        self._trace_token: contextvars.Token[str | None] | None = None
        self._span_token: contextvars.Token[str | None] | None = None
        self._span_object_token: contextvars.Token[AITraceSpan | None] | None = None

    @property
    def elapsed_ms(self) -> float:
        return (perf_counter() - self._started) * 1000

    def update(self, **fields: Any) -> None:
        unknown = set(fields) - _UPDATE_FIELDS
        if unknown:
            raise TypeError(f"Unsupported AI trace fields: {sorted(unknown)}")
        self._fields.update(fields)

    def _record(self, event: str, status: str) -> AITraceRecord:
        payload = {
            **self._fields,
            "event": event,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "operation_type": self.operation_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "status": status,
        }
        return AITraceRecord(**payload)

    def __enter__(self) -> "AITraceSpan":
        self._trace_token = _trace_id_context.set(self.trace_id)
        self._span_token = _span_id_context.set(self.span_id)
        self._span_object_token = _span_object_context.set(self)
        _safe_emit(self._record("started", "started"))
        return self

    def __exit__(self, exc_type, exc, _traceback) -> bool:
        elapsed = round(self.elapsed_ms, 3)
        self._fields["total_latency_ms"] = elapsed
        if self.operation_type == "retrieval":
            self._fields.setdefault("retrieval_latency_ms", elapsed)
        elif self.operation_type == "model_invocation":
            self._fields.setdefault("model_latency_ms", elapsed)
        elif self.operation_type == "embedding":
            self._fields.setdefault("model_latency_ms", elapsed)
        if exc is None:
            _safe_emit(self._record("completed", "success"))
        else:
            self._fields.setdefault("failure_category", type(exc).__name__)
            _safe_emit(self._record("failed", "failure"))
        if self._span_token is not None:
            _span_id_context.reset(self._span_token)
        if self._trace_token is not None:
            _trace_id_context.reset(self._trace_token)
        if self._span_object_token is not None:
            _span_object_context.reset(self._span_object_token)
        return False


def ai_trace_span(
    operation_type: str,
    *,
    trace_id: str | None = None,
    **fields: Any,
) -> AITraceSpan:
    return AITraceSpan(operation_type, trace_id=trace_id, **fields)


F = TypeVar("F", bound=Callable[..., Any])


def trace_ai_operation(
    operation_type: str,
    *,
    case_uuid_arg: str | None = None,
    static_fields: Mapping[str, Any] | None = None,
    result_mapper: Callable[[Any], Mapping[str, Any]] | None = None,
) -> Callable[[F], F]:
    """Decorate an operation without changing its return value or exceptions."""

    def decorator(func: F) -> F:
        signature = inspect.signature(func)

        @wraps(func)
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            fields = dict(static_fields or {})
            if case_uuid_arg:
                try:
                    bound = signature.bind_partial(*args, **kwargs)
                    case_uuid = bound.arguments.get(case_uuid_arg)
                    if case_uuid is not None:
                        fields["case_uuid"] = str(case_uuid)
                except Exception:
                    pass
            from app.services.ai_execution import execution_scope
            from app.settings import get_settings
            with execution_scope(get_settings()), ai_trace_span(operation_type, **fields) as span:
                result = func(*args, **kwargs)
                if result_mapper is not None:
                    try:
                        span.update(**dict(result_mapper(result)))
                    except Exception:
                        # Mapping trace metadata is also best-effort.
                        pass
                return result

        return wrapped  # type: ignore[return-value]

    return decorator
