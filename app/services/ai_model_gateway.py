"""Shared AI provider access boundary.

This gateway owns provider-client lifetime, model selection, timeouts,
bounded retries, structured-output parsing, and privacy-safe observability.
It does not own retrieval planning, legal reasoning, or report construction.
"""

from __future__ import annotations

import json
import asyncio
import threading
import time
from types import SimpleNamespace
from functools import partial
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    OpenAI,
    AsyncOpenAI,
    RateLimitError,
)
from pydantic import BaseModel, ValidationError

from app.services.ai_observability import ai_trace_span, current_ai_trace_id
from app.settings import Settings, get_settings
from app.services.ai_execution import (
    AttemptAllowance,
    bounded_gateway_call,
    current_budget,
    current_embedding_allowance,
)


TModel = TypeVar("TModel", bound=BaseModel)

ClientFactory = Callable[[Settings], OpenAI]


class AIGatewayError(Exception):
    """Base classified gateway error. Messages never include prompts or secrets."""

    category = "provider"


class AIProviderError(AIGatewayError):
    def __init__(
        self,
        category: str,
        message: str = "AI provider request failed",
        *,
        retry_count: int = 0,
    ):
        self.category = category
        self.retry_count = retry_count
        self.trace_id = current_ai_trace_id()
        super().__init__(message)


class AttemptAllowanceExhausted(AIProviderError):
    def __init__(self):
        super().__init__("budget_exhausted", "AI attempt allowance exhausted")


class StructuredOutputError(AIGatewayError):
    category = "parse"

    def __init__(self, message: str = "Provider returned invalid structured output"):
        super().__init__(message)


class DeadlineProviderClient:
    """Sync service adapter with cancellable SDK I/O and bounded concurrency.

    Application AI routes run in synchronous worker threads. Each invocation
    owns its async client/loop, so cancellation closes only its own transport.
    The adapter itself is reused by the process gateway.
    """
    def __init__(self, settings):
        self.settings = settings
        self.slots = threading.BoundedSemaphore(settings.ai_max_concurrency)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=partial(self._call, "chat")))
        self.embeddings = SimpleNamespace(create=partial(self._call, "embedding"))

    def _call(self, kind, **request):
        budget = current_budget()
        if not self.slots.acquire(timeout=budget.remaining()):
            raise AIProviderError("budget_exhausted", "AI concurrency wait exhausted the deadline")
        try:
            budget_seconds = budget.remaining()
            timeout = min(float(request["timeout"]), budget_seconds)
            if timeout <= 0:
                raise AIProviderError("budget_exhausted", "AI execution deadline exceeded")

            async def invoke():
                async with AsyncOpenAI(api_key=self.settings.openai_api_key_value(), max_retries=0, timeout=timeout) as client:
                    async with asyncio.timeout(timeout):
                        if kind == "chat":
                            return await client.chat.completions.create(**request)
                        return await client.embeddings.create(**request)
            try:
                return asyncio.run(invoke())
            except TimeoutError:
                category = "budget_exhausted" if budget.remaining() <= 0 else "timeout"
                raise AIProviderError(category, "AI request deadline exceeded") from None
        finally:
            self.slots.release()


def _default_client_factory(settings: Settings):
    return DeadlineProviderClient(settings)


def _is_retriable(exc: BaseException) -> bool:
    if isinstance(exc, AIProviderError):
        return exc.category == "timeout"
    if isinstance(exc, (APIConnectionError, APITimeoutError, RateLimitError)):
        return True
    if isinstance(exc, APIStatusError):
        status = getattr(exc, "status_code", None)
        if status in {408, 409, 429}:
            return True
        if isinstance(status, int) and status >= 500:
            return True
    return False


def classify_provider_error(exc: BaseException) -> AIProviderError:
    if isinstance(exc, AIProviderError):
        return exc
    if isinstance(exc, APITimeoutError):
        return AIProviderError("timeout")
    if isinstance(exc, APIConnectionError):
        return AIProviderError("connection")
    if isinstance(exc, AuthenticationError):
        return AIProviderError("authentication")
    if isinstance(exc, RateLimitError):
        return AIProviderError("rate_limit")
    if isinstance(exc, BadRequestError):
        return AIProviderError("invalid_request")
    if isinstance(exc, APIStatusError):
        return AIProviderError("provider")
    return AIProviderError("provider")


def _usage_tokens(usage: Any) -> tuple[int | None, int | None, int | None]:
    if usage is None:
        return None, None, None
    input_count = getattr(usage, "prompt_tokens", None)
    if input_count is None:
        input_count = getattr(usage, "input_tokens", None)
    output_count = getattr(usage, "completion_tokens", None)
    if output_count is None:
        output_count = getattr(usage, "output_tokens", None)
    total_count = getattr(usage, "total_tokens", None)
    return tuple(value if type(value) is int and value >= 0 else None
                 for value in (input_count, output_count, total_count))


def _embedding_vectors_in_input_order(
    response: Any,
    batch_size: int,
) -> list[list[float]]:
    """Map one provider batch onto input order using a complete 0..n-1 index set."""

    data = list(getattr(response, "data", None) or [])
    if len(data) != batch_size:
        raise StructuredOutputError(
            "Embedding response count did not match input count"
        )
    ordered: dict[int, list[float]] = {}
    for item in data:
        index = getattr(item, "index", None)
        if not isinstance(index, int) or index < 0 or index >= batch_size:
            raise StructuredOutputError(
                "Embedding response contained an invalid index"
            )
        if index in ordered:
            raise StructuredOutputError(
                "Embedding response contained duplicate indices"
            )
        ordered[index] = list(item.embedding)
    if len(ordered) != batch_size:
        raise StructuredOutputError("Embedding response was missing indices")
    return [ordered[index] for index in range(batch_size)]


class AIModelGateway:
    """Provider access for chat completions and embeddings."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: OpenAI | Any | None = None,
        client_factory: ClientFactory | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._injected_client = client
        self._client_factory = client_factory or _default_client_factory
        self._owned_client: OpenAI | Any | None = None
        self._client_lock = threading.Lock()

    @property
    def settings(self) -> Settings:
        return self._settings

    @property
    def client(self) -> Any:
        if self._injected_client is not None:
            return self._injected_client
        owned = self._owned_client
        if owned is not None:
            return owned
        with self._client_lock:
            if self._owned_client is None:
                # OpenAI() stores configuration only; it does not perform I/O.
                self._owned_client = self._client_factory(self._settings)
            return self._owned_client

    def _max_attempts(self, max_retries: int) -> int:
        return max(1, int(max_retries) + 1)

    def _backoff_seconds(self, attempt: int) -> float:
        # attempt is 1-based after a failed try; exponential backoff, no jitter
        # so tests remain deterministic. SDK retries are not stacked on this.
        return self._settings.openai_retry_backoff_seconds * (2 ** (attempt - 1))

    def _cost_capacity(self, model, input_tokens, output_tokens):
        budget = current_budget()
        rates = self.settings.ai_model_prices.get(model)
        if budget.cost_limit is None:
            return output_tokens
        if rates is None:
            raise AIProviderError("budget_exhausted", "Cost limit requires configured model prices")
        remaining = budget.cost_limit - budget.cost_used - input_tokens * rates[0] / 1_000_000
        if remaining <= 0:
            raise AIProviderError("budget_exhausted", "AI cost budget exhausted")
        return min(output_tokens, int(remaining * 1_000_000 / rates[1])) if rates[1] else output_tokens

    def _record_cost(self, span, model, input_tokens, output_tokens, measured):
        rates = self.settings.ai_model_prices.get(model)
        if rates is None:
            span.update(cost_status="unknown")
            return
        cost = (input_tokens * rates[0] + output_tokens * rates[1]) / 1_000_000
        with current_budget().lock:
            current_budget().cost_used += cost
        span.update(estimated_cost_usd=cost, cost_status="calculated" if measured else "estimated")
        if current_budget().cost_limit is not None and current_budget().cost_used > current_budget().cost_limit:
            raise AIProviderError("budget_exhausted", "AI cost budget exhausted")

    def _run_with_retry(
        self,
        operation: Callable[[], Any],
        *,
        max_retries: int,
        estimated_failure_cost: float = 0.0,
        estimated_failure_tokens: int = 0,
        attempt_allowance: AttemptAllowance | None = None,
    ) -> tuple[Any, int]:
        attempts = self._max_attempts(max_retries)
        last_error: BaseException | None = None
        budget = current_budget()
        for attempt in range(1, attempts + 1):
            try:
                with budget.lock:
                    budget.check()
                    if budget.tokens_used + estimated_failure_tokens > budget.token_limit:
                        raise AIProviderError("budget_exhausted", "AI retry token budget exhausted")
                    if budget.cost_limit is not None and budget.cost_used + estimated_failure_cost > budget.cost_limit:
                        raise AIProviderError("budget_exhausted", "AI retry cost budget exhausted")
                    if attempt_allowance is not None and not attempt_allowance.reserve():
                        raise AttemptAllowanceExhausted()
                    budget.attempts_left -= 1
                response = operation()
                return response, attempt - 1
            except Exception as exc:
                last_error = exc
                if not isinstance(exc, AIProviderError) or exc.category != "budget_exhausted":
                    # A failed transport may still have incurred provider work.
                    # Reserve its upper estimate instead of assuming free retries.
                    with budget.lock:
                        budget.cost_used += estimated_failure_cost
                        budget.tokens_used += estimated_failure_tokens
                if budget.remaining() <= 0:
                    raise AIProviderError("budget_exhausted", "AI execution deadline exceeded", retry_count=attempt - 1) from None
                if attempt >= attempts or not _is_retriable(exc):
                    classified = classify_provider_error(exc)
                    classified.retry_count = attempt - 1
                    raise classified from None
                delay = self._backoff_seconds(attempt)
                if delay >= budget.remaining():
                    raise AIProviderError("budget_exhausted", "AI retry budget exhausted") from None
                time.sleep(delay)
        classified = classify_provider_error(
            last_error or RuntimeError("AI provider request failed")
        )
        classified.retry_count = max(0, attempts - 1)
        raise classified

    @bounded_gateway_call
    def complete_json(
        self,
        *,
        messages: Sequence[dict[str, Any]],
        model: str | None = None,
        temperature: float | None = None,
        timeout_seconds: float | None = None,
        response_model: type[TModel] | None = None,
    ) -> dict[str, Any]:
        """Return JSON-object output. Does not log prompts or completions."""

        selected_model = model or self._settings.openai_chat_model
        timeout = (
            self._settings.openai_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        request: dict[str, Any] = {
            "model": selected_model,
            "response_format": {"type": "json_object"},
            "messages": list(messages),
            "timeout": timeout,
        }
        if temperature is not None:
            request["temperature"] = temperature
        # UTF-8 bytes plus framing is a conservative local budget estimate,
        # not measured provider usage or a tokenizer accuracy claim.
        input_estimate = len(json.dumps(list(messages), ensure_ascii=False).encode("utf-8")) + 32 * len(messages)
        remaining_tokens = current_budget().token_limit - current_budget().tokens_used - input_estimate
        if remaining_tokens <= 0:
            raise AIProviderError("budget_exhausted", "AI input token budget exhausted")
        output_capacity = self._cost_capacity(selected_model, input_estimate,
            min(remaining_tokens, current_budget().output_limit - current_budget().output_used))
        if output_capacity <= 0:
            raise AIProviderError("budget_exhausted", "AI output budget exhausted")

        with ai_trace_span(
            "model_invocation",
            model_identifier=selected_model,
            trace_id=current_ai_trace_id(),
        ) as span:
            try:
                response, retry_count = self._run_with_retry(
                    lambda: self.client.chat.completions.create(**{
                        **request,
                        "timeout": min(timeout, current_budget().remaining()),
                        "max_tokens": output_capacity,
                    }),
                    max_retries=self._settings.openai_max_retries,
                    estimated_failure_cost=(
                        (input_estimate * self.settings.ai_model_prices[selected_model][0]
                         + output_capacity * self.settings.ai_model_prices[selected_model][1]) / 1_000_000
                        if selected_model in self.settings.ai_model_prices else 0.0),
                )
            except AIProviderError as exc:
                span.update(
                    retry_count=exc.retry_count,
                    failure_category=exc.category,
                )
                raise
            input_count, output_count, total_count = _usage_tokens(
                getattr(response, "usage", None)
            )
            span.update(
                retry_count=retry_count,
                input_token_count=input_count,
                output_token_count=output_count,
                total_token_count=total_count,
                usage_status="measured" if total_count is not None else "unavailable",
                cost_status="unknown",
            )
            budget = current_budget()
            output_estimate = len(str(getattr(getattr(response.choices[0], "message", None), "content", "") or "").encode("utf-8")) if getattr(response, "choices", None) else 0
            with budget.lock:
                budget.output_used += output_count if output_count is not None else output_estimate
                budget.tokens_used += total_count if total_count is not None else input_estimate + output_estimate
            self._record_cost(span, selected_model,
                input_count if input_count is not None else input_estimate,
                output_count if output_count is not None else output_estimate,
                input_count is not None and output_count is not None)
            if retry_count:
                span.update(usage_status="partial", cost_status="unknown")
            if total_count is None:
                span.update(usage_status="estimated", input_token_count=input_estimate,
                            output_token_count=output_estimate, total_token_count=input_estimate + output_estimate)
            if budget.remaining() <= 0 or budget.output_used > budget.output_limit or budget.tokens_used > budget.token_limit:
                span.update(failure_category="budget_exhausted")
                raise AIProviderError("budget_exhausted", "AI token budget exhausted")
            content = ""
            try:
                content = response.choices[0].message.content or ""
            except Exception as exc:
                span.update(failure_category="parse")
                raise StructuredOutputError from None
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError as exc:
                span.update(failure_category="parse")
                raise StructuredOutputError from None
            if not isinstance(parsed, dict):
                span.update(failure_category="parse")
                raise StructuredOutputError
            if response_model is not None:
                try:
                    parsed = response_model.model_validate(parsed).model_dump()
                except ValidationError as exc:
                    span.update(failure_category="schema")
                    raise StructuredOutputError(
                        "Provider output did not match the requested schema"
                    ) from None
            return parsed

    @bounded_gateway_call
    def create_embeddings(
        self,
        texts: Sequence[str],
        *,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> list[list[float]]:
        """Embed texts in input order. Empty input returns an empty list."""

        if not texts:
            return []
        for text in texts:
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Embedding input must not be empty.")
        selected_model = model or self._settings.openai_embedding_model
        timeout = (
            self._settings.embedding_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        expected_dimensions = self._settings.openai_embedding_dimensions
        batch_size = max(1, self._settings.embedding_batch_size)
        vectors: list[list[float]] = []
        total_retries = 0
        usage_counts = [0, 0, 0]
        usage_known = [True, True, True]

        with ai_trace_span(
            "embedding",
            model_identifier=selected_model,
            embedding_item_count=len(texts),
            trace_id=current_ai_trace_id(),
        ) as span:
            try:
                for start in range(0, len(texts), batch_size):
                    batch = list(texts[start : start + batch_size])

                    input_estimate = sum(len(text.encode("utf-8")) for text in batch)
                    if current_budget().tokens_used + input_estimate > current_budget().token_limit:
                        raise AIProviderError("budget_exhausted", "AI input token budget exhausted")
                    self._cost_capacity(selected_model, input_estimate, 0)

                    def _call(batch=batch):
                        return self.client.embeddings.create(
                            model=selected_model,
                            input=batch,
                            timeout=min(timeout, current_budget().remaining()),
                        )

                    response, retry_count = self._run_with_retry(
                        _call,
                        max_retries=self._settings.embedding_max_retries,
                        estimated_failure_tokens=input_estimate,
                        estimated_failure_cost=(input_estimate * self.settings.ai_model_prices[selected_model][0] / 1_000_000
                            if selected_model in self.settings.ai_model_prices else 0.0),
                        attempt_allowance=current_embedding_allowance(),
                    )
                    total_retries += retry_count
                    counts = _usage_tokens(getattr(response, "usage", None))
                    for index, count in enumerate(counts):
                        usage_known[index] = usage_known[index] and count is not None
                        usage_counts[index] += count or 0
                    with current_budget().lock:
                        current_budget().tokens_used += counts[2] if counts[2] is not None else input_estimate
                    self._record_cost(span, selected_model, counts[0] if counts[0] is not None else input_estimate, 0, counts[0] is not None)
                    if current_budget().remaining() <= 0 or current_budget().tokens_used > current_budget().token_limit:
                        raise AIProviderError("budget_exhausted", "AI token budget exhausted")
                    batch_vectors = _embedding_vectors_in_input_order(
                        response,
                        len(batch),
                    )
                    vectors.extend(batch_vectors)
            except AIProviderError as exc:
                span.update(
                    retry_count=total_retries + exc.retry_count,
                    failure_category=exc.category,
                    embedding_item_count=len(texts),
                    input_token_count=usage_counts[0] if usage_known[0] else None,
                    total_token_count=usage_counts[2] if usage_known[2] else None,
                    usage_status="measured" if all(usage_known[i] for i in (0, 2)) else "unavailable",
                )
                raise
            span.update(
                retry_count=total_retries,
                embedding_item_count=len(texts),
            )
            input_count, output_count, total_count = (
                count if known else None for count, known in zip(usage_counts, usage_known)
            )
            span.update(
                input_token_count=input_count,
                output_token_count=output_count,
                total_token_count=total_count,
                usage_status="measured" if total_count is not None else "unavailable",
                cost_status="unknown",
            )
            rates = self.settings.ai_model_prices.get(selected_model)
            if rates is not None and input_count is not None:
                span.update(estimated_cost_usd=input_count * rates[0] / 1_000_000, cost_status="calculated")
            if total_retries:
                span.update(usage_status="partial", cost_status="unknown")

        for vector in vectors:
            if len(vector) != expected_dimensions:
                raise ValueError("Unexpected embedding dimension.")
        return vectors

    def create_embedding(
        self,
        text: str,
        *,
        timeout_seconds: float | None = None,
    ) -> list[float]:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Embedding input must not be empty.")
        return self.create_embeddings(
            [text],
            timeout_seconds=timeout_seconds,
        )[0]


_GATEWAY: AIModelGateway | None = None
_GATEWAY_LOCK = threading.Lock()


def get_ai_gateway() -> AIModelGateway:
    global _GATEWAY
    existing = _GATEWAY
    if existing is not None:
        return existing
    with _GATEWAY_LOCK:
        if _GATEWAY is None:
            _GATEWAY = AIModelGateway(get_settings())
        return _GATEWAY


def initialize_ai_gateway(
    settings: Settings | None = None,
    *,
    client: Any | None = None,
    client_factory: ClientFactory | None = None,
) -> AIModelGateway:
    """Construct the process gateway and provider client before serving requests.

    ``OpenAI()`` is configuration-only and does not perform a network request.
    """

    global _GATEWAY
    with _GATEWAY_LOCK:
        if _GATEWAY is None:
            _GATEWAY = AIModelGateway(
                settings or get_settings(),
                client=client,
                client_factory=client_factory,
            )
        _GATEWAY.client
        return _GATEWAY


def set_ai_gateway(gateway: AIModelGateway | None) -> AIModelGateway | None:
    """Replace the process gateway. Returns the previous gateway."""

    global _GATEWAY
    with _GATEWAY_LOCK:
        previous = _GATEWAY
        _GATEWAY = gateway
        return previous


def reset_ai_gateway() -> None:
    set_ai_gateway(None)
