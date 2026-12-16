"""Source command failures, retaining the legacy mapping interface for callers.

Codes and safe messages are domain-owned. Transport adapters must never expose
legacy diagnostic dictionaries, which can contain local paths or provider text.
No transaction is opened, committed, or rolled back here.
"""
from enum import Enum


class SourceFailureCode(str, Enum):
    NOT_FOUND = "not_found"
    NOT_READY = "not_ready"
    PROCESSING_FAILED = "processing_failed"


class SourceOperationFailure(dict):
    """Typed failure compatible with existing scripts inspecting ``error``."""

    def __init__(self, diagnostic: dict, code: SourceFailureCode, public_message: str):
        super().__init__(diagnostic)
        self.code = code
        self.public_message = public_message
