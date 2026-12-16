"""Shared recovery value types and constants; no provider or persistence work."""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, TypeVar

class GuardrailStatus(str, Enum):
    VALID = "valid"
    RECOVERABLE = "recoverable"
    NEEDS_CLARIFICATION = "needs_clarification"
    ABSTAIN = "abstain"
    FAILED = "failed"


class RecoveryAction(str, Enum):
    NONE = "none"
    RETRY_RETRIEVAL = "retry_retrieval"
    REFORMULATE_RETRIEVAL = "reformulate_retrieval"
    REGENERATE = "regenerate"
    ASK_FOR_EVIDENCE = "ask_for_evidence"
    RETURN_UNCERTAINTY = "return_uncertainty"
    ABSTAIN = "abstain"


class FailureCategory(str, Enum):
    NONE = "none"
    CITATION_MISSING = "citation_missing"
    CITATION_UNKNOWN_SOURCE = "citation_unknown_source"
    CITATION_QUOTE_MISMATCH = "citation_quote_mismatch"
    CITATION_NOT_SUPPORTIVE = "citation_not_supportive"
    UNSUPPORTED_MATERIAL_CLAIM = "unsupported_material_claim"
    INSUFFICIENT_RETRIEVAL = "insufficient_retrieval"
    CONFLICTING_EVIDENCE = "conflicting_evidence"
    MISSING_CASE_FACT = "missing_case_fact"
    GENERATION_FAILURE = "generation_failure"
    RECOVERY_EXHAUSTED = "recovery_exhausted"
    RETRIEVAL_FAILURE = "retrieval_failure"
    MODEL_INVOCATION_FAILURE = "model_invocation_failure"
    PROVIDER_TIMEOUT = "provider_timeout"
    BUDGET_EXHAUSTED = "budget_exhausted"
    PERSISTENCE_FAILURE = "persistence_failure"
    DOCUMENT_GENERATION_FAILURE = "document_generation_failure"


class AiPath(str, Enum):
    GLOBAL_ASSISTANT = "global_assistant"
    CASE_CHAT = "case_chat"
    ANALYSIS = "analysis"
    GRIEVANCE = "grievance"


MAX_GENERATION_ATTEMPTS = 2


MAX_RETRIEVAL_RECOVERIES = 1


STEWARD_ABSTAIN_MESSAGE = (
    "I don't have enough reliable support in the current case material and "
    "available sources to answer that confidently."
)


STEWARD_ANALYSIS_INSUFFICIENT_MESSAGE = (
    "There is not enough reliable support in the current case material and "
    "available sources to complete an Analysis Report. Add evidence or continue "
    "the conversation, then generate again. The case is unchanged."
)


STEWARD_CLARIFICATION_PREFIX = (
    "I need a bit more case information before I can complete that."
)


MATERIAL_ANSWER_TYPES = frozenset(
    {"fact", "argument", "citation", "remedy", "procedural"}
)


SAFE_DISPOSITION_TYPES = frozenset({"uncertainty", "missing_evidence", "action"})


_MATERIAL_MARKERS = re.compile(
    r"("
    r"article\s+\d+"
    r"|section\s+\d+"
    r"|el-?\d+"
    r"|national agreement"
    r"|arbitration (award|decision|panel)"
    r"|punitive damages"
    r"|double[- ]time"
    r"|the contract (says|requires|prohibits|guarantees)"
    r"|\"[^\"]{12,}\""
    r")",
    re.IGNORECASE,
)


_AMBIGUOUS_QUESTION = re.compile(
    r"^\s*(can they do that|is that allowed|is that legal|what about that|"
    r"can they|is that ok|is that okay)\??\s*$",
    re.IGNORECASE,
)


_DATE_ASK = re.compile(
    r"\b(date of the (management )?action|when (did|was)|what date)\b",
    re.IGNORECASE,
)


_NAME_ASK = re.compile(
    r"\b(grievant'?s?( full)? name|employee'?s? name|who is the grievant)\b",
    re.IGNORECASE,
)


_LOCATION_ASK = re.compile(
    r"\b(where did (it|this) happen|what (facility|location|installation))\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationFinding:
    status: GuardrailStatus
    action: RecoveryAction
    failure_category: FailureCategory
    facts_needed: tuple[str, ...] = ()
    unsupported_feedback: str = ""
    steward_message: str | None = None


@dataclass
class RecoveryResult:
    initial_validation_status: GuardrailStatus
    final_validation_status: GuardrailStatus
    attempt_count: int
    model_call_count: int
    retrieval_call_count: int
    recovery_actions: tuple[str, ...]
    abstained: bool
    clarification_required: bool
    recovery_succeeded: bool
    failure_category: FailureCategory
    recovery_latency_ms: float
    input_token_count: int | None = None
    output_token_count: int | None = None
    total_token_count: int | None = None

    def trace_fields(self) -> dict[str, Any]:
        return {
            "initial_validation_status": self.initial_validation_status.value,
            "final_validation_status": self.final_validation_status.value,
            "validation_status": self.final_validation_status.value,
            "recovery_attempt_count": max(0, self.attempt_count - 1),
            "retry_count": max(0, self.attempt_count - 1),
            "recovery_actions": ",".join(self.recovery_actions) or None,
            "recovery_succeeded": self.recovery_succeeded,
            "abstained": self.abstained,
            "clarification_required": self.clarification_required,
            "failure_category": (
                None
                if self.failure_category is FailureCategory.NONE
                else self.failure_category.value
            ),
            "recovery_latency_ms": round(self.recovery_latency_ms, 3),
            "recovery_outcome": self.final_validation_status.value,
            "input_token_count": self.input_token_count,
            "output_token_count": self.output_token_count,
            "total_token_count": self.total_token_count,
        }


T = TypeVar("T")


GenerateFn = Callable[[dict[str, Any], str | None], T]


ValidateFn = Callable[[T, dict[str, Any]], ValidationFinding]


RetrieveFn = Callable[[dict[str, Any], RecoveryAction, ValidationFinding], dict[str, Any]]


DispositionFn = Callable[[ValidationFinding, T | None, dict[str, Any]], T]


@dataclass
class AttemptBudget:
    max_generation_attempts: int = MAX_GENERATION_ATTEMPTS
    max_retrieval_recoveries: int = MAX_RETRIEVAL_RECOVERIES
    notes: str = field(
        default=(
            "initial generation; at most one retrieval/reformulation cycle; "
            "at most one regenerated candidate"
        )
    )
