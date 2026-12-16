"""Shared case limits, error identities and terminal-state rule."""

# Bounded AI / workspace continuity limits (scalability: avoid full-history replay).
AI_CONTEXT_RECENT_MESSAGE_LIMIT = 12
AI_CONTEXT_PRIOR_FOLLOWUP_LIMIT = 6
AI_CONTEXT_SOURCE_GROUNDING_LIMIT = 20
AI_CONTEXT_CITATION_LIMIT = 30
AI_CONTEXT_QUOTE_MAX_CHARS = 400
AI_CONTEXT_PRIOR_REPORT_SUMMARY_LIMIT = 3
AI_CONTEXT_DURABLE_SIGNAL_LIMIT = 20
AI_CONTEXT_EVIDENCE_ASSET_LIMIT = 25
AI_CONTEXT_IMPORTANT_DECISION_LIMIT = 15
AI_CONTEXT_TIMELINE_SIGNAL_LIMIT = 15
AI_CONTEXT_RETRIEVED_MESSAGE_LIMIT = 8
AI_CONTEXT_RETRIEVED_ARTIFACT_LIMIT = 6
AI_CONTEXT_RETRIEVED_MEANING_LIMIT = 8
AI_CONTEXT_RELEVANCE_SCAN_MESSAGE_LIMIT = 100
WORKSPACE_TIMELINE_EVENT_LIMIT = 25
CONVERSATION_HISTORY_DEFAULT_LIMIT = 50
CONVERSATION_HISTORY_MAX_LIMIT = 100

# Generic authority section keys in persisted report JSON (not source-type hardcoding).
_REPORT_AUTHORITY_SECTION_KEYS = (
    "key_contract_violations",
    "union_supporting_authority",
    "procedural_requirements",
    "information_rights",
    "timeline_requirements",
    "remedy_authority",
    "management_limiting_authority",
    "background_authority",
)


class CaseTerminalError(Exception):
    """An active case is required for this mutation."""


TERMINAL_CASE_STATUSES = frozenset({"closed", "settled", "archived"})
VALID_CASE_STATUSES = TERMINAL_CASE_STATUSES | {"open"}


def require_active_status(status: str) -> None:
    if status in TERMINAL_CASE_STATUSES:
        raise CaseTerminalError("Reopen the case before making changes.")


class CaseNotFoundError(Exception):
    pass


class ReportVersionNotFoundError(Exception):
    pass


class CaseReportRequiredError(Exception):
    pass


class CaseDeletionError(Exception):
    pass
