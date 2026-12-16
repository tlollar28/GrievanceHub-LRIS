"""Request-local budgets, inherited by nested provider and recovery calls."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
import threading
import time


@dataclass
class ExecutionBudget:
    deadline: float
    output_limit: int
    token_limit: int
    attempts_left: int
    output_used: int = 0
    tokens_used: int = 0
    cost_used: float = 0.0
    cost_limit: float | None = None
    # Serializes attempt reservation and counter updates when worker threads share this budget.
    lock: threading.Lock = field(
        default_factory=threading.Lock,
        repr=False,
        compare=False,
    )

    def remaining(self):
        return max(0.0, self.deadline - time.monotonic())

    def check(self):
        if self.remaining() <= 0 or self.attempts_left <= 0 or self.output_used >= self.output_limit or self.tokens_used >= self.token_limit:
            from app.services.ai_model_gateway import AIProviderError
            raise AIProviderError("budget_exhausted", "AI execution budget exhausted")


@dataclass
class AttemptAllowance:
    limit: int
    used: int = 0
    # Workers outside a shared request scope hold different budget locks, so
    # the allowance serializes its own reservations.
    lock: threading.Lock = field(
        default_factory=threading.Lock,
        repr=False,
        compare=False,
    )

    def reserve(self):
        with self.lock:
            if self.used >= self.limit:
                return False
            self.used += 1
            return True


_budget = ContextVar("ai_execution_budget", default=None)
_embedding_allowance = ContextVar("embedding_attempt_allowance", default=None)


@contextmanager
def execution_scope(settings, *, ingestion=False):
    existing = _budget.get()
    if existing is not None:
        yield existing
        return
    budget = ExecutionBudget(
        time.monotonic() + (settings.ingestion_total_timeout_seconds if ingestion else settings.ai_total_timeout_seconds),
        settings.ai_max_output_tokens,
        settings.ingestion_max_total_tokens if ingestion else settings.ai_max_total_tokens,
        settings.ingestion_max_attempts if ingestion else settings.ai_max_attempts,
        cost_limit=settings.ingestion_max_cost_usd if ingestion else settings.ai_max_cost_usd)

    token = _budget.set(budget)
    try:
        yield budget
    finally:
        _budget.reset(token)


def current_budget():
    return _budget.get()


@contextmanager
def embedding_attempt_allowance(allowance):
    token = _embedding_allowance.set(allowance)
    try:
        yield allowance
    finally:
        _embedding_allowance.reset(token)


def current_embedding_allowance():
    return _embedding_allowance.get()


def bounded_gateway_call(func):
    @wraps(func)
    def wrapped(self, *args, **kwargs):
        with execution_scope(self.settings):
            return func(self, *args, **kwargs)
    return wrapped
