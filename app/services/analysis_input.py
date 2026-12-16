"""Typed analysis input contract.

Keeps steward-facing issue text separate from retrieval queries, structured
facts, and conversation context.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from app.services.case_facts import CanonicalCaseFacts
from app.services.named_authority import NamedProvision, extract_named_provisions


_TRANSCRIPT_PREFIX = re.compile(
    r"^(user|assistant|system|steward)\s*:\s+",
    re.IGNORECASE,
)
_DUMP_MARKERS = (
    "initial question:",
    "known facts:",
    "current analysis summary:",
    "user:",
    "assistant:",
)


@dataclass(frozen=True)
class AnalysisInput:
    steward_issue: str
    known_facts: CanonicalCaseFacts
    conversation_context: str
    retrieval_query: str
    named_provisions: tuple[NamedProvision, ...] = ()
    extra_search_text: str = ""

    def facts_for_analyzer(self) -> list[str]:
        return self.known_facts.to_label_list()


def looks_like_transcript_dump(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False
    if lowered.count("\n") >= 2 and any(marker in lowered for marker in _DUMP_MARKERS):
        return True
    if "known facts: {" in lowered or "known facts:{" in lowered:
        return True
    return False


def sanitize_steward_issue(text: str) -> str:
    cleaned = " ".join(str(text or "").split()).strip()
    cleaned = _TRANSCRIPT_PREFIX.sub("", cleaned).strip()
    if looks_like_transcript_dump(cleaned):
        return ""
    if cleaned.startswith("{") or cleaned.startswith("["):
        return ""
    return cleaned


def compose_steward_issue(
    *,
    initial_question: str | None,
    known_facts: CanonicalCaseFacts,
    user_messages: Sequence[str] = (),
    primary_issue: str | None = None,
) -> str:
    """Concise human-readable case issue. Generated from case facts/context."""
    candidates = [
        sanitize_steward_issue(primary_issue or ""),
        sanitize_steward_issue(initial_question or ""),
    ]
    for message in reversed(list(user_messages)):
        candidates.append(sanitize_steward_issue(message))
        if candidates[-1]:
            break

    issue = next((item for item in candidates if item), "")
    extra_facts: list[str] = []
    haystack = issue.lower()
    for fact in known_facts.values():
        value = fact.strip()
        if not value:
            continue
        if value.lower() in haystack:
            continue
        extra_facts.append(value.rstrip("."))
    if extra_facts and issue:
        joined = "; ".join(extra_facts[:4])
        if not issue.endswith("."):
            issue = f"{issue}."
        return f"{issue} Relevant known facts include {joined}."
    if extra_facts and not issue:
        body = "; ".join(extra_facts)
        return body[0].upper() + body[1:] if body else ""
    return issue


def compose_retrieval_query(
    *,
    steward_issue: str,
    known_facts: CanonicalCaseFacts,
    named_provisions: Sequence[NamedProvision] = (),
    initial_question: str | None = None,
) -> str:
    """Short retrieval query. Not a transcript dump."""
    parts = [steward_issue.strip()] if steward_issue.strip() else []
    root = sanitize_steward_issue(initial_question or "")
    haystack = " ".join(parts).lower()
    if root and root.lower() not in haystack:
        parts.append(root)
    fact_values = known_facts.values()[:6]
    if fact_values:
        parts.append(" ".join(fact_values))
    if named_provisions:
        labels = ", ".join(item.label for item in named_provisions)
        parts.append(f"named provisions: {labels}")
    query = " ".join(part for part in parts if part).strip()
    return query[:1500]


def compose_conversation_context(
    messages: Iterable[Mapping[str, Any] | Any],
    *,
    limit: int = 8,
) -> str:
    rows: list[str] = []
    items = list(messages)
    for message in items[-limit:]:
        if isinstance(message, Mapping):
            role = str(message.get("role") or "").strip()
            content = str(message.get("content") or "").strip()
        else:
            role = str(getattr(message, "role", "") or "").strip()
            content = str(getattr(message, "content", "") or "").strip()
        if not content:
            continue
        rows.append(f"{role}: {content}" if role else content)
    return "\n".join(rows)


def collect_named_provision_text(
    *,
    steward_issue: str,
    conversation_context: str,
    extra_text: str = "",
) -> str:
    return "\n".join(
        part for part in (steward_issue, conversation_context, extra_text) if part
    )


def build_analysis_input(
    *,
    initial_question: str | None,
    known_facts: Any,
    messages: Sequence[Any] = (),
    primary_issue: str | None = None,
    extra_search_text: str = "",
    fact_provenance: str = "known_facts",
) -> AnalysisInput:
    facts = CanonicalCaseFacts.from_any(known_facts, provenance=fact_provenance)
    user_messages = []
    for message in messages:
        role = (
            str(message.get("role") or "")
            if isinstance(message, Mapping)
            else str(getattr(message, "role", "") or "")
        )
        content = (
            str(message.get("content") or "")
            if isinstance(message, Mapping)
            else str(getattr(message, "content", "") or "")
        )
        if role == "user" and content.strip():
            user_messages.append(content.strip())
    steward_issue = compose_steward_issue(
        initial_question=initial_question,
        known_facts=facts,
        user_messages=user_messages,
        primary_issue=primary_issue,
    )
    conversation_context = compose_conversation_context(messages)
    named_source = collect_named_provision_text(
        steward_issue=steward_issue,
        conversation_context=conversation_context,
        extra_text=extra_search_text or (initial_question or ""),
    )
    named_provisions = tuple(extract_named_provisions(named_source))
    retrieval_query = compose_retrieval_query(
        steward_issue=steward_issue,
        known_facts=facts,
        named_provisions=named_provisions,
        initial_question=initial_question,
    )
    # The report question remains the durable steward issue, while retrieval
    # must also reflect the newest steward-supplied case development.
    latest_steward_update = (
        sanitize_steward_issue(user_messages[-1]) if user_messages else ""
    )
    if (
        latest_steward_update
        and latest_steward_update.casefold() not in retrieval_query.casefold()
    ):
        retrieval_query = (
            f"{retrieval_query} Current steward update: {latest_steward_update}"
        ).strip()[:1500]
    return AnalysisInput(
        steward_issue=steward_issue or sanitize_steward_issue(initial_question or "") or "Case issue",
        known_facts=facts,
        conversation_context=conversation_context,
        retrieval_query=retrieval_query or steward_issue,
        named_provisions=named_provisions,
        extra_search_text=extra_search_text,
    )
