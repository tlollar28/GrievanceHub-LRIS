import re
from dataclasses import dataclass, field
from typing import Any

from app.retrieval_config import (
    BOILERPLATE_PENALTY,
    DEFAULT_SOURCE_WEIGHT,
    DIRECTION_CONTRADICTION_PENALTY,
    EMBEDDING_FALLBACK_THRESHOLD,
    EMBEDDING_SCORE_WEIGHT,
    KEYWORD_SCORE_WEIGHT,
    MAX_CHUNKS_PER_ISSUE,
    MIN_CHUNKS_PER_ISSUE,
    MIN_COMBINED_RETRIEVAL_SCORE,
    MIN_EMBEDDING_SIMILARITY,
    PROCEDURAL_ONLY_PENALTY,
    SOURCE_TYPE_WEIGHTS,
    SUBSTANTIVE_RULE_BONUS,
    TOPIC_MISMATCH_PENALTY_THRESHOLD,
)

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can",
    "did", "do", "does", "for", "from", "has", "have", "he", "her",
    "his", "how", "i", "if", "in", "is", "it", "its", "me", "my",
    "not", "of", "on", "or", "our", "she", "should", "that", "the",
    "their", "them", "then", "there", "they", "this", "to", "under",
    "was", "we", "were", "what", "when", "where", "which", "who",
    "why", "will", "with", "without", "you", "your",
}

BOILERPLATE_PATTERNS = [
    "table of contents",
    "contents",
    "index",
    "page intentionally left blank",
    "list of articles",
    "article 1 union recognition",
    "article 2 non-discrimination",
    "itables of contents",
]

PROCEDURAL_SIGNAL_TERMS = [
    "article",
    "section",
    "memorandum",
    "mou",
    "elm",
    "grievance",
    "arbitration",
    "just cause",
    "information request",
    "union representative",
    "steward",
    "shall",
    "must",
    "may",
    "right",
    "rights",
    "violation",
    "remedy",
    "probationary",
]


EMPLOYEE_INITIATED_LEAVE_CANCELLATION_SIGNALS = [
    "employee cancel",
    "an employee cancel",
    "can an employee cancel",
    "employee may cancel",
    "employee may request",
    "employee request to cancel",
    "may request cancellation",
    "request cancellation of",
    "requests for annual leave cancellation",
    "request annual leave cancellation",
    "consideration to requests for annual leave cancellation",
    "reasonable consideration to requests for",
    "employee wishes to cancel",
    "employee-initiated cancellation",
    "employee requests cancellation",
]

MANAGEMENT_LEAVE_COMMITMENT_SIGNALS = [
    "advance commitments",
    "must be honored",
    "honored except",
    "approved are entitled",
    "entitled to such annual leave",
    "previously approved annual leave",
]

EMPLOYEE_ENTITLEMENT_RULE_SIGNALS = [
    "are entitled",
    "shall be entitled",
    "entitled to such",
    "except in emergency",
]

MANAGEMENT_REVOCATION_LEAVE_SIGNALS = [
    "management cancel",
    "employer cancel",
    "supervisor cancel",
    "canceled previously approved",
    "cancel previously approved",
    "revoke approved",
    "revoked approved",
    "management revoked",
    "employer revoked",
]

REMEDY_RELIEF_LANGUAGE_SIGNALS = [
    "make whole",
    "make-whole",
    "reinstate",
    "reinstatement",
    "rescind",
    "restore",
    "restoration",
    "compensat",
    "back pay",
    "backpay",
    "expunge",
    "expungement",
    "cease and desist",
    "corrective action",
    "appropriate remedy",
    "remedy shall",
    "relief",
    "reimburse",
    "payment",
    "pay the employee",
    "award",
]

ISSUE_TYPE_QUESTION_SIGNALS: dict[str, list[str]] = {
    "timeline": [
        "untimely",
        "deadline",
        "filing",
        "time limit",
        "timeliness",
        "learned of",
        "first learned",
        "date learned",
        "notice period",
        "waiver",
        "prescribed time",
        "days to file",
        "within days",
        "filed on",
        "when the union",
        "when did the union",
    ],
    "local_agreement": [
        "lmou",
        "local memorandum",
        "local mou",
        "local practice",
        "established local",
        "local agreement",
        "past practice",
        "binding past practice",
        "established practice",
    ],
}

LOCAL_AUTHORITY_DISCLOSURE_SIGNALS = (
    ISSUE_TYPE_QUESTION_SIGNALS["local_agreement"]
)

INVESTIGATORY_REPRESENTATION_QUESTION_SIGNALS = [
    "weingarten",
    "investigatory interview",
    "investigation interview",
    "interrogation",
    "union representative",
    "union rep",
    "steward present",
    "continued questioning",
    "questioned alone",
    "recognized authority",
]

INVESTIGATORY_REPRESENTATION_AUTHORITY_SIGNALS = [
    "weingarten",
    "investigatory interview",
    "union representative",
    "steward",
    "interrogation",
    "representation during",
    "requested a union",
    "requested a steward",
]

TOPIC_CLUSTER_TOKENS: dict[str, list[str]] = {
    "driving": [
        "driving privilege",
        "non-driving duties",
        "vehicle operator",
        "reassign such employee to non-driving",
    ],
    "excessing": [
        "excess",
        "excessed",
        "inverse seniority",
        "losing installation",
    ],
    "higher_level": [
        "higher level",
        "higher-level",
        "detailed to higher",
        "higher level pay",
        "higher level work",
    ],
    "supervisor_bu_work": [
        "supervisor performing",
        "bargaining unit work",
        "section 1.2",
        "work in question is properly assigned",
    ],
    "inspection_service_representation": [
        "inspection service",
    ],
    "casual_combination_assignment": [
        "combination full-time",
        "casual employee",
        "casual employees",
    ],
    "transfer_denial": [
        "transfer request",
        "denial of a transfer",
        "denied a transfer",
    ],
    "past_practice": [
        "past practice",
        "binding past practice",
        "unwritten part of that provision",
    ],
}

MANAGEMENT_ACTION_TERMS = {
    "management",
    "supervisor",
    "employer",
    "postal",
    "service",
    "denied",
    "deny",
    "cancel",
    "cancelled",
    "canceled",
    "revoke",
    "revoked",
    "discipline",
    "disciplined",
    "assign",
    "assigned",
    "direct",
    "directed",
    "require",
    "required",
    "suspend",
    "suspended",
    "terminate",
    "terminated",
    "remove",
    "removed",
    "refuse",
    "refused",
    "fail",
    "failed",
}

EMPLOYEE_ACTION_TERMS = {
    "employee",
    "grievant",
    "request",
    "requested",
    "filed",
    "file",
    "report",
    "reported",
    "absent",
    "leave",
    "worked",
    "refused",
    "declined",
    "appeal",
    "appealed",
    "steward",
    "union",
}

SUBSTANTIVE_SIGNALS = [
    "shall",
    "must",
    "entitled",
    "entitle",
    "prohibited",
    "may not",
    "shall not",
    "will not",
    "required",
    "obligation",
    "right to",
    "rights",
    "just cause",
    "make whole",
    "reimburse",
    "compensat",
]

PROCEDURAL_ONLY_SIGNALS = [
    "file a grievance",
    "grievance procedure",
    "step 1",
    "step 2",
    "step 3",
    "within",
    "days of",
    "business days",
    "time limit",
    "deadline",
    "appeal",
    "arbitration",
    "informal discussion",
    "written grievance",
]

GENERIC_TOPIC_TERMS = {
    "leave",
    "overtime",
    "holiday",
    "pay",
    "schedule",
    "discipline",
    "seniority",
    "grievance",
    "employee",
    "management",
    "annual",
    "sick",
    "contract",
    "manual",
    "local",
}


DIRECTION_GENERIC_TOKENS = GENERIC_TOPIC_TERMS | {
    "employee",
    "management",
    "union",
    "previously",
    "without",
    "explanation",
    "notice",
    "handler",
    "mail",
    "regular",
    "approved",
    "annual",
    "writing",
    "request",
    "information",
    "grievant",
    "supervisor",
    "employer",
    "postal",
    "service",
    "steward",
    "assist",
    "assistance",
    "representation",
    "operational",
    "citing",
    "need",
    "filed",
    "file",
    "report",
    "reported",
    "appeal",
    "appealed",
}


@dataclass
class RetrievedChunk:
    chunk: Any
    best_embedding_distance: float = 1.0
    matched_query_count: int = 0
    keyword_overlap: float = 0.0
    combined_score: float = 0.0
    retrieval_metadata: dict = field(default_factory=dict)


def _tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-zA-Z0-9.']+", (text or "").lower())
    return [
        word
        for word in words
        if len(word) >= 4 and word not in STOPWORDS
    ]


def extract_keywords_from_text(text: str, limit: int = 20) -> list[str]:
    from collections import Counter

    counts = Counter(_tokenize(text))
    return [word for word, _ in counts.most_common(limit)]


def _normalize_string_list(value) -> list[str]:
    if not isinstance(value, list):
        return []

    normalized = []
    seen = set()

    for item in value:
        cleaned = str(item or "").strip()
        lowered = cleaned.lower()

        if cleaned and lowered not in seen:
            normalized.append(cleaned)
            seen.add(lowered)

    return normalized


def _text_has_any(text: str, signals: list[str]) -> bool:
    lowered = (text or "").lower()
    return any(signal in lowered for signal in signals)


def _detect_topic_clusters(text: str) -> set[str]:
    found: set[str] = set()
    lowered = (text or "").lower()
    for cluster, tokens in TOPIC_CLUSTER_TOKENS.items():
        if any(token in lowered for token in tokens):
            found.add(cluster)
    return found


def is_decomposed_issue_in_scope(
    question: str,
    issue: dict,
    primary_issue: str = "",
) -> bool:
    """Timeline/local issues count only when the question raises them."""
    issue_type = str(issue.get("issue_type") or "").lower()
    if issue_type not in {"timeline", "local_agreement"}:
        return True

    signals = ISSUE_TYPE_QUESTION_SIGNALS.get(issue_type, [])
    if not signals:
        return True

    combined = " ".join(
        [
            (question or "").lower(),
            (primary_issue or "").lower(),
        ]
    )
    return any(signal in combined for signal in signals)


def compute_topic_mismatch_penalty(
    chunk_text: str,
    question: str = "",
    primary_issue: str = "",
    dispute_frame: dict | None = None,
) -> float:
    """Conservative penalty when chunk topic cluster clearly mismatches the dispute."""
    context_parts = [question or "", primary_issue or ""]
    if dispute_frame and isinstance(dispute_frame, dict):
        context_parts.append(str(dispute_frame.get("action") or ""))
        context_parts.extend(dispute_frame.get("union_concerns") or [])

    context = " ".join(context_parts).lower()
    chunk_clusters = _detect_topic_clusters(chunk_text or "")
    if not chunk_clusters:
        return 0.0

    penalty = 0.0

    if "driving" in chunk_clusters:
        discipline_context = any(
            term in context
            for term in (
                "discipline",
                "just cause",
                "suspension",
                "discharge",
                "investigation",
            )
        )
        if discipline_context and not _text_has_any(
            context, TOPIC_CLUSTER_TOKENS["driving"]
        ):
            penalty = max(penalty, 1.0)

    if "excessing" in chunk_clusters:
        if _text_has_any(context, TOPIC_CLUSTER_TOKENS["higher_level"]):
            penalty = max(penalty, 1.0)
        temp_context = any(
            term in context
            for term in ("temporary", "section", "reassignment", "overtime opportun")
        )
        if temp_context and "excess" not in context:
            penalty = max(penalty, 1.0)

    if "supervisor_bu_work" in chunk_clusters:
        if _text_has_any(context, INVESTIGATORY_REPRESENTATION_QUESTION_SIGNALS):
            penalty = max(penalty, 1.0)

    if "inspection_service_representation" in chunk_clusters:
        supervisor_question = "supervisor" in context and any(
            term in context
            for term in ("questioned", "misconduct", "discipline", "interview")
        )
        if supervisor_question and "inspection service" not in context:
            penalty = max(penalty, 0.85)

    past_practice_context = _text_has_any(
        context, TOPIC_CLUSTER_TOKENS["past_practice"]
    ) or any(
        term in context
        for term in ("recurring work", "work assignment", "seniority selection")
    )

    if "casual_combination_assignment" in chunk_clusters and past_practice_context:
        if not _text_has_any(
            context, TOPIC_CLUSTER_TOKENS["casual_combination_assignment"]
        ):
            penalty = max(penalty, 1.0)

    if "transfer_denial" in chunk_clusters and past_practice_context:
        if "transfer" not in context:
            penalty = max(penalty, 1.0)

    return penalty


def exceeds_topic_mismatch_threshold(penalty: float) -> bool:
    return penalty >= TOPIC_MISMATCH_PENALTY_THRESHOLD


def compute_unindexed_sources_requested(
    question: str,
    issue_analysis: dict,
    indexed_source_types: set[str] | list[str] | None,
) -> list[str]:
    indexed = {
        str(source_type).upper()
        for source_type in (indexed_source_types or [])
        if str(source_type).strip()
    }
    requested: list[str] = []

    blob = (question or "").lower()
    primary = str((issue_analysis or {}).get("primary_issue") or "").lower()
    combined = f"{blob} {primary}".strip()

    mentions_local = any(
        signal in combined for signal in LOCAL_AUTHORITY_DISCLOSURE_SIGNALS
    )

    if mentions_local and "LMOU" not in indexed:
        requested.append("LMOU")

    return requested


def question_requests_investigatory_representation(question: str) -> bool:
    return _text_has_any(question, INVESTIGATORY_REPRESENTATION_QUESTION_SIGNALS)


def ranked_authorities_cover_investigatory_representation(
    ranked_authorities: list[dict],
) -> bool:
    for authority in ranked_authorities:
        quote = str(authority.get("direct_quote") or "").lower()
        if not quote.strip():
            continue

        if "inspection service" in quote and "supervisor" not in quote:
            continue
        if "supervisor performing" in quote or "bargaining unit work" in quote:
            continue

        if _text_has_any(quote, INVESTIGATORY_REPRESENTATION_AUTHORITY_SIGNALS):
            return True
    return False


def compute_authority_topics_unavailable(
    question: str,
    ranked_authorities: list[dict],
) -> list[str]:
    unavailable: list[str] = []
    if question_requests_investigatory_representation(question):
        if not ranked_authorities_cover_investigatory_representation(
            ranked_authorities
        ):
            unavailable.append("investigatory_union_representation")
    return unavailable


def compute_substantive_score(text: str) -> float:
    lowered = (text or "").lower()
    if not lowered.strip():
        return 0.0

    hits = 0
    for signal in SUBSTANTIVE_SIGNALS:
        if signal in lowered:
            hits += 1

    return min(hits / 4.0, 1.0)


def is_procedural_only_passage(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False

    procedural_hits = sum(
        1 for signal in PROCEDURAL_ONLY_SIGNALS if signal in lowered
    )
    substantive_score = compute_substantive_score(text)

    return procedural_hits >= 2 and substantive_score < 0.25


def _extract_direction_signals(actions: list[str]) -> set[str]:
    signals: set[str] = set()

    for action in actions:
        raw_tokens = re.findall(r"[a-zA-Z0-9']+", (action or "").lower())
        for index in range(len(raw_tokens) - 1):
            left = raw_tokens[index]
            right = raw_tokens[index + 1]
            if left not in DIRECTION_GENERIC_TOKENS and right not in DIRECTION_GENERIC_TOKENS:
                signals.add(f"{left} {right}")

        for token in raw_tokens:
            if (
                len(token) >= 5
                and token not in DIRECTION_GENERIC_TOKENS
                and token not in STOPWORDS
            ):
                signals.add(token)

    return signals


def _frame_action_terms(dispute_frame: dict | None) -> tuple[set[str], set[str]]:
    management_terms = set(MANAGEMENT_ACTION_TERMS)
    employee_terms = set(EMPLOYEE_ACTION_TERMS)

    if not dispute_frame or not isinstance(dispute_frame, dict):
        return management_terms, employee_terms

    management_terms.update(
        _extract_direction_signals(
            _normalize_string_list(dispute_frame.get("management_actions", []))
        )
    )
    employee_terms.update(
        _extract_direction_signals(
            _normalize_string_list(dispute_frame.get("employee_actions", []))
        )
    )

    return management_terms, employee_terms


def _count_direction_signal_hits(lowered: str, terms: set[str]) -> int:
    hits = 0
    for term in terms:
        if " " in term:
            if term in lowered:
                hits += 1
        elif len(term) >= 5 and term in lowered:
            hits += 1
    return hits


def _opposite_direction_verbs(management_terms: set[str], employee_terms: set[str]) -> bool:
    management_verbs = {
        term
        for term in management_terms
        if " " not in term and term in MANAGEMENT_ACTION_TERMS
    }
    employee_verbs = {
        term
        for term in employee_terms
        if " " not in term and term in EMPLOYEE_ACTION_TERMS
    }
    if not management_verbs or not employee_verbs:
        return False
    return not management_verbs.isdisjoint(EMPLOYEE_ACTION_TERMS) or not employee_verbs.isdisjoint(
        MANAGEMENT_ACTION_TERMS
    )


def compute_direction_match_score(text: str, dispute_frame: dict | None) -> float:
    lowered = (text or "").lower()
    if not lowered.strip():
        return 0.0

    management_terms, employee_terms = _frame_action_terms(dispute_frame)

    management_hits = _count_direction_signal_hits(lowered, management_terms)
    employee_hits = _count_direction_signal_hits(lowered, employee_terms)
    total_hits = management_hits + employee_hits

    if total_hits == 0:
        return 0.0

    return max(management_hits, employee_hits) / total_hits


def passage_states_employee_entitlement_rule(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False
    return any(signal in lowered for signal in EMPLOYEE_ENTITLEMENT_RULE_SIGNALS)


def question_mentions_union_information_request(question: str) -> bool:
    lowered = (question or "").lower()
    if not lowered.strip():
        return False
    signals = (
        "information request",
        "union's information",
        "union information",
        "furnish information",
        "records request",
        "requested information",
        "provide information",
        "ignored the union",
        "has not received",
        "nothing back",
        "requested the file",
        "requested records",
    )
    return any(signal in lowered for signal in signals)


def dispute_concerns_management_revoking_approved_leave(
    dispute_frame: dict | None,
    question: str = "",
) -> bool:
    revoke_signals = ("cancel", "revoke", "rescind", "withdraw")
    leave_signals = ("leave", "annual leave", "approved leave", "vacation")

    blobs: list[str] = []
    if dispute_frame and isinstance(dispute_frame, dict):
        blobs.append(str(dispute_frame.get("summary") or ""))
        blobs.extend(_normalize_string_list(dispute_frame.get("management_actions", [])))

    cleaned_question = str(question or "").strip()
    if cleaned_question:
        blobs.append(cleaned_question)

    if not blobs:
        return False

    blob = " ".join(blobs).lower()
    has_revoke = any(signal in blob for signal in revoke_signals)
    has_leave = any(signal in blob for signal in leave_signals)
    return has_revoke and has_leave


def passage_describes_employee_initiated_leave_cancellation(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False

    employee_signal = any(
        signal in lowered for signal in EMPLOYEE_INITIATED_LEAVE_CANCELLATION_SIGNALS
    )
    leave_context = any(
        token in lowered for token in ("leave", "annual leave", "vacation")
    )
    if employee_signal and leave_context:
        return True

    # Q&A format about employee-initiated cancellation without explicit "employee cancel".
    if leave_context and "cancel" in lowered:
        if re.search(r"can an employee.*cancel", lowered):
            return True
        if "under what circumstances" in lowered and "cancel" in lowered:
            return True

    return False


def passage_describes_management_leave_commitment(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False
    return any(signal in lowered for signal in MANAGEMENT_LEAVE_COMMITMENT_SIGNALS)


def compute_actor_action_direction_mismatch(
    text: str,
    dispute_frame: dict | None,
    question: str = "",
) -> float:
    if not dispute_concerns_management_revoking_approved_leave(dispute_frame, question):
        return 0.0
    if passage_describes_employee_initiated_leave_cancellation(text):
        return DIRECTION_CONTRADICTION_PENALTY
    return 0.0


def chunk_fails_actor_direction_gate(
    text: str,
    dispute_frame: dict | None,
    question: str = "",
) -> bool:
    return (
        compute_actor_action_direction_mismatch(text, dispute_frame, question)
        >= DIRECTION_CONTRADICTION_PENALTY
    )


def passage_expresses_remedy_relief(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False
    return any(signal in lowered for signal in REMEDY_RELIEF_LANGUAGE_SIGNALS)


def compute_direction_penalty(
    text: str,
    dispute_frame: dict | None,
    question: str = "",
) -> float:
    actor_mismatch = compute_actor_action_direction_mismatch(
        text,
        dispute_frame,
        question=question,
    )
    if actor_mismatch >= DIRECTION_CONTRADICTION_PENALTY:
        return actor_mismatch

    if (
        passage_states_employee_entitlement_rule(text)
        and dispute_concerns_management_revoking_approved_leave(
            dispute_frame,
            question,
        )
    ):
        return actor_mismatch

    if (
        passage_describes_management_leave_commitment(text)
        and dispute_concerns_management_revoking_approved_leave(
            dispute_frame,
            question,
        )
    ):
        return actor_mismatch

    if not dispute_frame or not isinstance(dispute_frame, dict):
        return 0.0

    lowered = (text or "").lower()
    if not lowered.strip():
        return 0.0

    management_terms, employee_terms = _frame_action_terms(dispute_frame)

    management_hits = _count_direction_signal_hits(lowered, management_terms)
    employee_hits = _count_direction_signal_hits(lowered, employee_terms)

    if management_hits == 0 and employee_hits == 0:
        return 0.0

    frame_management = _normalize_string_list(
        dispute_frame.get("management_actions", [])
    )
    frame_employee = _normalize_string_list(
        dispute_frame.get("employee_actions", [])
    )

    if management_hits > 0 and employee_hits > 0:
        if _opposite_direction_verbs(management_terms, employee_terms):
            return max(actor_mismatch, DIRECTION_CONTRADICTION_PENALTY * 0.5)
        return actor_mismatch

    if frame_management and employee_hits > management_hits:
        return max(actor_mismatch, DIRECTION_CONTRADICTION_PENALTY)

    if frame_employee and management_hits > employee_hits:
        return max(actor_mismatch, DIRECTION_CONTRADICTION_PENALTY)

    return actor_mismatch


def passes_retrieval_gate(
    retrieved: RetrievedChunk,
    combined_score: float,
    dispute_frame: dict | None = None,
    question: str = "",
) -> bool:
    text = retrieved.chunk.text or ""
    if chunk_fails_actor_direction_gate(text, dispute_frame, question):
        return False

    emb = max(0.0, 1.0 - retrieved.best_embedding_distance)
    if combined_score >= MIN_COMBINED_RETRIEVAL_SCORE:
        return True
    if (
        emb >= EMBEDDING_FALLBACK_THRESHOLD
        and retrieved.matched_query_count >= 1
        and not is_boilerplate_chunk(text)
    ):
        return True
    if (
        emb >= MIN_EMBEDDING_SIMILARITY
        and compute_substantive_score(text) >= 0.25
        and not is_boilerplate_chunk(text)
    ):
        return True
    return False


def compute_keyword_overlap_score(text: str, issue_keywords: list[str]) -> float:
    if not issue_keywords:
        return 0.0

    text_lower = (text or "").lower()
    matches = sum(1 for keyword in issue_keywords if keyword in text_lower)
    return matches / len(issue_keywords)


def compute_distinctive_overlap_score(text: str, issue_keywords: list[str]) -> float:
    distinctive = [
        keyword
        for keyword in issue_keywords
        if keyword not in GENERIC_TOPIC_TERMS
    ]

    if not distinctive:
        return compute_keyword_overlap_score(text, issue_keywords)

    text_lower = (text or "").lower()
    matches = sum(1 for keyword in distinctive if keyword in text_lower)
    return matches / len(distinctive)


def is_boilerplate_chunk(text: str) -> bool:
    lowered = (text or "").lower()

    for pattern in BOILERPLATE_PATTERNS:
        if pattern in lowered:
            return True

    if lowered.count("article ") >= 8 and len(lowered) < 2500:
        return True

    return False


def extract_grounded_quote_snippet(
    chunk_text: str,
    issue_keywords: list[str] | None = None,
    max_length: int = 220,
) -> str:
    """Select a grounded quote snippet from chunk text for coverage promotion."""
    text = (chunk_text or "").strip()
    if not text:
        return ""

    sentences = re.split(r"(?<=[.!?])\s+", text)
    keywords = {w.lower() for w in (issue_keywords or []) if len(w) >= 4}
    best = ""
    best_score = -1.0

    for sentence in sentences:
        cleaned = sentence.strip()
        if len(cleaned) < 40:
            continue
        lowered = cleaned.lower()
        score = compute_substantive_score(cleaned)
        if keywords:
            overlap = sum(1 for kw in keywords if kw in lowered)
            score += overlap * 0.15
        if score > best_score:
            best_score = score
            best = cleaned

    if not best:
        best = text[:max_length].strip()

    if len(best) > max_length:
        best = best[:max_length].rstrip() + "..."

    return best if verify_quote_in_chunk(best, text) else text[:max_length].strip()

def normalize_quote(text: str) -> str:
    # Typography only: never delete words, punctuation, or an invented suffix.
    text = (text or "").translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-"}))
    return re.sub(r"\s+", " ", text.strip().casefold())


def verify_quote_in_chunk(quote: str, chunk_text: str) -> bool:
    normalized_quote = normalize_quote(quote)
    normalized_chunk = normalize_quote(chunk_text)

    if not normalized_quote or not normalized_chunk:
        return False

    return normalized_quote in normalized_chunk


def compute_procedural_bonus(text: str, issue_keywords: list[str]) -> float:
    lowered = (text or "").lower()
    bonus = 0.0

    for term in PROCEDURAL_SIGNAL_TERMS:
        if term in lowered:
            bonus += 0.02

    for keyword in issue_keywords:
        if keyword in lowered:
            bonus += 0.05

    if "shall" in lowered:
        bonus += 0.03
    if "must" in lowered:
        bonus += 0.02
    if "grievance" in lowered and "arbitration" in lowered:
        bonus += 0.03

    return min(bonus, 0.35)


def combine_retrieval_score(
    embedding_similarity: float,
    keyword_overlap: float,
    source_type: str,
    is_boilerplate: bool = False,
    procedural_bonus: float = 0.0,
) -> float:
    source_weight = SOURCE_TYPE_WEIGHTS.get(
        (source_type or "").upper(),
        DEFAULT_SOURCE_WEIGHT,
    )
    normalized_source = min(source_weight / 18.0, 1.0)

    keyword_component = min(keyword_overlap + procedural_bonus, 1.0)

    score = (
        EMBEDDING_SCORE_WEIGHT * max(embedding_similarity, 0.0)
        + KEYWORD_SCORE_WEIGHT * keyword_component
        + 0.05 * normalized_source
    )

    if is_boilerplate:
        score -= BOILERPLATE_PENALTY / 100.0

    return max(score, 0.0)


def _score_chunk_core(
    text: str,
    retrieved: RetrievedChunk,
    keywords: list[str],
    dispute_frame: dict | None,
    article_mentions: list[str] | None,
    question: str = "",
) -> tuple[float, float, bool]:
    source_type = (retrieved.chunk.source_document.source_type or "").upper()
    embedding_similarity = max(0.0, 1.0 - retrieved.best_embedding_distance)
    keyword_overlap = compute_distinctive_overlap_score(text, keywords)
    generic_overlap = compute_keyword_overlap_score(text, keywords)
    keyword_overlap = max(keyword_overlap, generic_overlap * 0.5)
    boilerplate = is_boilerplate_chunk(text)
    procedural_bonus = compute_procedural_bonus(text, keywords)

    for mention in article_mentions or []:
        if mention in text.lower():
            keyword_overlap = min(keyword_overlap + 0.08, 1.0)

    score = combine_retrieval_score(
        embedding_similarity=embedding_similarity,
        keyword_overlap=keyword_overlap,
        source_type=source_type,
        is_boilerplate=boilerplate,
        procedural_bonus=procedural_bonus,
    )

    if compute_substantive_score(text) >= 0.25:
        score += SUBSTANTIVE_RULE_BONUS

    if is_procedural_only_passage(text):
        score -= PROCEDURAL_ONLY_PENALTY

    score -= compute_direction_penalty(text, dispute_frame, question=question)
    if chunk_fails_actor_direction_gate(text, dispute_frame, question):
        score = 0.0
    score = max(score, 0.0)

    return score, keyword_overlap, boilerplate


def score_chunk_for_issue(
    retrieved: RetrievedChunk,
    issue_keywords: list[str],
    dispute_frame: dict | None = None,
    issue: dict | None = None,
    article_mentions: list[str] | None = None,
    global_keywords: list[str] | None = None,
    question: str = "",
) -> float:
    chunk = retrieved.chunk
    text = chunk.text or ""

    issue_score, keyword_overlap, boilerplate = _score_chunk_core(
        text,
        retrieved,
        issue_keywords,
        dispute_frame,
        article_mentions,
        question=question,
    )
    score = issue_score

    if global_keywords:
        global_score, global_overlap, _ = _score_chunk_core(
            text,
            retrieved,
            global_keywords,
            dispute_frame,
            article_mentions,
            question=question,
        )
        score = max(issue_score, global_score)
        keyword_overlap = max(keyword_overlap, global_overlap)

    embedding_similarity = max(0.0, 1.0 - retrieved.best_embedding_distance)

    matched_issue_ids = list(
        retrieved.retrieval_metadata.get("matched_issue_ids", [])
    )
    if issue and issue.get("issue_id"):
        issue_id = str(issue["issue_id"])
        if issue_id not in matched_issue_ids:
            matched_issue_ids.append(issue_id)

    retrieved.keyword_overlap = keyword_overlap
    retrieved.combined_score = score
    retrieved.retrieval_metadata = {
        **(retrieved.retrieval_metadata or {}),
        "embedding_similarity": round(embedding_similarity, 4),
        "keyword_overlap": round(keyword_overlap, 4),
        "matched_query_count": retrieved.matched_query_count,
        "is_boilerplate": boilerplate,
        "substantive_score": round(compute_substantive_score(text), 4),
        "direction_penalty": round(
            compute_direction_penalty(text, dispute_frame, question=question),
            4,
        ),
        "matched_issue_ids": matched_issue_ids,
    }

    if issue:
        retrieved.retrieval_metadata["primary_issue_id"] = issue.get("issue_id")

    return score
