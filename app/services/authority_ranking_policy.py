"""Deterministic authority admissibility and issue coverage; no provider or transaction ownership."""

import re

from app.retrieval_config import (
    DIRECTION_CONTRADICTION_PENALTY,
    MAX_DISTINCT_REPORT_AUTHORITIES,
    MIN_AUTHORITY_RELEVANCE_SCORE,
    MIN_KEYWORD_OVERLAP_FOR_MANAGEMENT,
    MIN_KEYWORD_OVERLAP_FOR_SUPPORTING,
    MIN_KEYWORD_OVERLAP_RECLASSIFY_BACKGROUND,
    MIN_MANAGEMENT_LIMITING_RELEVANCE_SCORE,
    SOURCE_CONTROL_RANK,
)
from app.database.models import SourceChunk
from app.services.relevance_utils import compute_actor_action_direction_mismatch, compute_direction_penalty, compute_distinctive_overlap_score, compute_topic_mismatch_penalty, exceeds_topic_mismatch_threshold, extract_grounded_quote_snippet, is_boilerplate_chunk, is_decomposed_issue_in_scope, is_procedural_only_passage, dispute_concerns_management_revoking_approved_leave, passage_describes_management_leave_commitment, passage_expresses_remedy_relief, passage_states_employee_entitlement_rule, question_mentions_union_information_request, verify_quote_in_chunk
from app.services.issue_research_plan import collect_decomposed_issues, extract_issue_keywords_for_issue
AUTHORITY_ROLE_PRIORITY = {'union_supporting': 7, 'procedural_requirement': 6, 'information_right': 6, 'remedy_support': 5, 'timeline_requirement': 4, 'management_limiting': 3, 'background_only': 1}

ISSUE_TYPE_DEFAULT_ROLES = {
    "legal": "union_supporting",
    "remedy": "remedy_support",
    "timeline": "timeline_requirement",
    "information_rights": "information_right",
    "management_duty": "procedural_requirement",
    "local_agreement": "background_only",
    "primary": "union_supporting",
}

SUBSTANTIVE_EXPORT_ROLES = {
    "union_supporting",
    "procedural_requirement",
    "information_right",
    "remedy_support",
    "timeline_requirement",
    "management_limiting",
}


def is_just_cause_protection(text: str) -> bool:
    normalized = " ".join(str(text or "").casefold().split())
    if "just cause" not in normalized:
        return False
    return any(
        marker in normalized
        for marker in (
            "no employee may be disciplined",
            "no employee may be discharged",
            "shall not be disciplined",
            "shall not be discharged",
            "only for just cause",
            "except for just cause",
        )
    )


def apply_post_filters(
    ranked: list[dict],
    issue_keywords: list[str],
    dispute_frame: dict | None = None,
    question: str = "",
    primary_issue: str = "",
) -> list[dict]:
    filtered = []

    for item in ranked:
        role = item.get("role", "background_only")
        relevance_score = item.get("relevance_score", 0)
        chunk = item["chunk"]
        quote = item.get("direct_quote", "")
        overlap = compute_distinctive_overlap_score(
            chunk.text or "",
            issue_keywords,
        )
        item["keyword_overlap"] = round(overlap, 4)

        direction_penalty = compute_direction_penalty(
            chunk.text or "",
            dispute_frame,
            question=question,
        )
        item["direction_penalty"] = round(direction_penalty, 4)

        actor_mismatch = compute_actor_action_direction_mismatch(
            chunk.text or "",
            dispute_frame,
            question=question,
        )
        item["actor_action_mismatch"] = round(actor_mismatch, 4)

        topic_mismatch = compute_topic_mismatch_penalty(
            chunk.text or "",
            question=question,
            primary_issue=primary_issue,
            dispute_frame=dispute_frame,
        )
        item["topic_mismatch_penalty"] = round(topic_mismatch, 4)

        if not verify_quote_in_chunk(quote, chunk.text or ""):
            continue

        if direction_penalty >= DIRECTION_CONTRADICTION_PENALTY:
            continue

        if actor_mismatch >= DIRECTION_CONTRADICTION_PENALTY:
            continue

        if exceeds_topic_mismatch_threshold(topic_mismatch):
            continue

        role = item.get("role", "background_only")
        quote_text = quote or chunk.text or ""
        if role == "management_limiting" and is_just_cause_protection(
            quote_text
        ):
            item["role"] = "union_supporting"
            item["authority_type"] = "Union-Supporting"
            role = "union_supporting"
        if role == "remedy_support" and not passage_expresses_remedy_relief(quote_text):
            if is_procedural_only_passage(chunk.text or ""):
                item["role"] = "procedural_requirement"
                item["authority_type"] = "Procedural"
            else:
                item["role"] = "union_supporting"
                item["authority_type"] = "Union-Supporting"
            role = item["role"]

        if role == "management_limiting":
            if relevance_score < MIN_MANAGEMENT_LIMITING_RELEVANCE_SCORE:
                continue
            if overlap < MIN_KEYWORD_OVERLAP_FOR_MANAGEMENT:
                continue
            filtered.append(item)
            continue

        if relevance_score < MIN_AUTHORITY_RELEVANCE_SCORE:
            continue

        if overlap < MIN_KEYWORD_OVERLAP_FOR_SUPPORTING:
            if overlap >= MIN_KEYWORD_OVERLAP_RECLASSIFY_BACKGROUND:
                item["role"] = "background_only"
                item["authority_type"] = "Background"
            else:
                continue

        filtered.append(item)

    return filtered


def exclude_background_when_substantive(ranked: list[dict]) -> list[dict]:
    substantive_count = sum(
        1
        for item in ranked
        if item.get("role") in SUBSTANTIVE_EXPORT_ROLES
    )
    if substantive_count >= 2:
        return [
            item
            for item in ranked
            if item.get("role") != "background_only"
        ]
    return ranked


def ensure_multi_issue_coverage(
    ranked: list[dict],
    decomposed_issues: list[dict],
    chunks: list[SourceChunk],
    question: str = "",
    primary_issue: str = "",
) -> list[dict]:
    gaps = []
    covered_issue_ids = set()

    for item in ranked:
        chunk = item.get("chunk")
        metadata = getattr(chunk, "retrieval_metadata", {}) or {}
        for issue_id in metadata.get("matched_issue_ids", []) or []:
            covered_issue_ids.add(issue_id)

    for chunk in chunks:
        metadata = getattr(chunk, "retrieval_metadata", {}) or {}
        for issue_id in metadata.get("matched_issue_ids", []) or []:
            covered_issue_ids.add(issue_id)

    for issue in decomposed_issues:
        issue_id = issue.get("issue_id")
        if not issue_id:
            continue
        if not is_decomposed_issue_in_scope(
            question,
            issue,
            primary_issue=primary_issue,
        ):
            continue

        has_ranked = any(
            issue_id
            in (
                getattr(item.get("chunk"), "retrieval_metadata", {}) or {}
            ).get("matched_issue_ids", [])
            for item in ranked
        )

        if issue_id not in covered_issue_ids or not has_ranked:
            gaps.append(
                {
                    "issue_id": issue_id,
                    "issue_type": issue.get("issue_type"),
                    "issue": issue.get("issue"),
                    "reason": "no_ranked_authority_for_issue",
                }
            )

    return gaps


def issue_ranked_for_id(ranked: list[dict], issue_id: str) -> bool:
    for item in ranked:
        chunk = item.get("chunk")
        metadata = getattr(chunk, "retrieval_metadata", {}) or {}
        if issue_id in (metadata.get("matched_issue_ids") or []):
            return True
    return False


def chunk_in_ranked(ranked: list[dict], chunk: SourceChunk) -> bool:
    key = (
        chunk.source_document_id,
        chunk.page_number,
        chunk.chunk_index,
    )
    for item in ranked:
        existing = item.get("chunk")
        if not existing:
            continue
        existing_key = (
            existing.source_document_id,
            existing.page_number,
            existing.chunk_index,
        )
        if existing_key == key:
            return True
    return False


def promote_per_issue_coverage_floor(
    ranked: list[dict],
    decomposed_issues: list[dict],
    chunks: list[SourceChunk],
    issue_keywords: list[str],
    dispute_frame: dict | None,
    max_authorities: int,
    question: str = "",
    primary_issue: str = "",
) -> list[dict]:
    """Promote one gated candidate per uncovered issue when post-filters pass."""
    promoted = list(ranked)

    for issue in decomposed_issues:
        issue_id = issue.get("issue_id")
        if not issue_id:
            continue
        if not is_decomposed_issue_in_scope(
            question,
            issue,
            primary_issue=primary_issue,
        ):
            continue
        if issue_ranked_for_id(promoted, issue_id):
            continue

        issue_type = str(issue.get("issue_type") or "").lower()
        default_role = ISSUE_TYPE_DEFAULT_ROLES.get(
            issue_type,
            "union_supporting",
        )
        issue_kws = extract_issue_keywords_for_issue(issue, dispute_frame)
        combined_keywords = list(dict.fromkeys(issue_kws + issue_keywords))

        best_chunk = None
        best_score = -1.0

        for chunk in chunks:
            metadata = getattr(chunk, "retrieval_metadata", {}) or {}
            matched_ids = metadata.get("matched_issue_ids") or []
            if issue_id not in matched_ids:
                continue
            if chunk_in_ranked(promoted, chunk):
                continue
            if is_boilerplate_chunk(chunk.text or ""):
                continue

            mismatch = compute_topic_mismatch_penalty(
                chunk.text or "",
                question=question,
                primary_issue=primary_issue,
                dispute_frame=dispute_frame,
            )
            if exceeds_topic_mismatch_threshold(mismatch):
                continue

            score = float(metadata.get("combined_score") or 0.0)
            if score <= best_score:
                continue
            best_score = score
            best_chunk = chunk

        if best_chunk is None:
            continue

        source = best_chunk.source_document
        quote = extract_grounded_quote_snippet(
            best_chunk.text or "",
            issue_keywords=combined_keywords,
        )
        if not verify_quote_in_chunk(quote, best_chunk.text or ""):
            continue

        relevance_score = int(
            min(
                99,
                max(
                    MIN_AUTHORITY_RELEVANCE_SCORE,
                    round((best_score or 0.0) * 100),
                ),
            )
        )

        candidate = {
            "ref_id": f"PROMOTE_{issue_id}",
            "chunk": best_chunk,
            "source_id": getattr(source, "source_id", None),
            "source_document_id": getattr(best_chunk, "source_document_id", None)
            or getattr(source, "id", None),
            "source_chunk_id": getattr(best_chunk, "id", None),
            "document_name": source.name,
            "document_type": source.source_type,
            "page": best_chunk.page_number,
            "chunk_index": best_chunk.chunk_index,
            "relevance_score": relevance_score,
            "role": default_role,
            "legal_issue": str(issue.get("issue") or ""),
            "article_or_section": article_from_text(
                quote or (best_chunk.text or "")
            ),
            "authority_type": default_role.replace("_", " ").title(),
            "direct_quote": quote,
            "why_it_matters": (
                "Retrieved governing language tied to a decomposed issue "
                "that lacked ranked coverage after initial classification."
            ),
            "retrieval_metadata": getattr(
                best_chunk,
                "retrieval_metadata",
                {},
            )
            or {},
        }

        filtered = apply_post_filters(
            [candidate],
            combined_keywords,
            dispute_frame=dispute_frame,
            question=question,
            primary_issue=primary_issue,
        )
        if not filtered:
            continue

        promoted.append(filtered[0])


    promoted.sort(key=authority_sort_key, reverse=True)

    return promoted[:max_authorities]


def passage_supports_leave_commitment(text: str) -> bool:
    return passage_describes_management_leave_commitment(
        text
    ) or passage_states_employee_entitlement_rule(text)


def ranked_has_contract_leave_commitment(ranked: list[dict]) -> bool:
    for item in ranked:
        if str(item.get("document_type") or "").upper() != "CONTRACT":
            continue
        chunk = item.get("chunk")
        if chunk and passage_supports_leave_commitment(
            chunk.text or ""
        ):
            return True
    return False


def ranked_has_cim_information_authority(ranked: list[dict]) -> bool:
    return ranked_has_information_authority(
        ranked,
        source_types={"CIM"},
    )


def passage_supports_information_rights(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False
    actor = "union" in lowered or "steward" in lowered
    info = any(
        token in lowered
        for token in ("information", "records", "furnish", "personnel file")
    )
    return actor and info


def passage_supports_management_duty(text: str) -> bool:
    lowered = (text or "").lower()
    if not lowered.strip():
        return False
    return any(
        token in lowered
        for token in (
            "investigat",
            "document",
            "grievance",
            "supervisor",
            "information",
            "records",
            "separat",
            "personnel",
        )
    )


def article_from_text(text: str) -> str:
    match = re.search(
        r"Article\s+\d+(?:\.\d+)?(?:[^\n]{0,48}Section\s+[\d.]+)?",
        text or "",
        flags=re.IGNORECASE,
    )
    if not match:
        return "Unknown"
    return " ".join(match.group(0).split())


def ranked_has_information_authority(
    ranked: list[dict],
    source_types: set[str] | None = None,
) -> bool:
    allowed = {item.upper() for item in source_types} if source_types else None
    for item in ranked:
        document_type = str(item.get("document_type") or "").upper()
        if allowed is not None and document_type not in allowed:
            continue
        role = str(item.get("role") or "")
        if role not in {
            "information_right",
            "union_supporting",
            "procedural_requirement",
        }:
            continue
        quote = str(item.get("direct_quote") or "")
        chunk = item.get("chunk")
        text = quote or ((chunk.text if chunk is not None else "") or "")
        if passage_supports_information_rights(text):
            return True
    return False


def promote_pool_candidate(
    ranked: list[dict],
    chunks: list[SourceChunk],
    predicate,
    default_role: str,
    issue_keywords: list[str],
    dispute_frame: dict | None,
    question: str,
    primary_issue: str,
    legal_issue: str,
    why_it_matters: str,
) -> list[dict]:
    if any(predicate(item) for item in ranked):
        return ranked

    best_chunk = None
    best_score = -1.0

    for chunk in chunks:
        if chunk_in_ranked(ranked, chunk):
            continue
        if is_boilerplate_chunk(chunk.text or ""):
            continue
        if not predicate({"chunk": chunk, "document_type": chunk.source_document.source_type}):
            continue

        metadata = getattr(chunk, "retrieval_metadata", {}) or {}
        score = float(metadata.get("combined_score") or 0.0)
        if score <= best_score:
            continue
        best_score = score
        best_chunk = chunk

    if best_chunk is None:
        return ranked

    source = best_chunk.source_document
    quote = extract_grounded_quote_snippet(
        best_chunk.text or "",
        issue_keywords=issue_keywords,
    )
    if not verify_quote_in_chunk(quote, best_chunk.text or ""):
        return ranked

    relevance_score = int(
        min(
            99,
            max(
                MIN_AUTHORITY_RELEVANCE_SCORE,
                round((best_score or 0.0) * 100),
            ),
        )
    )

    candidate = {
        "ref_id": f"PROMOTE_{default_role}",
        "chunk": best_chunk,
        "source_id": getattr(source, "source_id", None),
        "source_document_id": getattr(best_chunk, "source_document_id", None)
        or getattr(source, "id", None),
        "source_chunk_id": getattr(best_chunk, "id", None),
        "document_name": source.name,
        "document_type": source.source_type,
        "page": best_chunk.page_number,
        "chunk_index": best_chunk.chunk_index,
        "relevance_score": relevance_score,
        "role": default_role,
        "legal_issue": legal_issue,
        "article_or_section": article_from_text(
            quote or (best_chunk.text or "")
        ),
        "authority_type": default_role.replace("_", " ").title(),
        "direct_quote": quote,
        "why_it_matters": why_it_matters,
        "retrieval_metadata": getattr(best_chunk, "retrieval_metadata", {}) or {},
    }

    filtered = apply_post_filters(
        [candidate],
        issue_keywords,
        dispute_frame=dispute_frame,
        question=question,
        primary_issue=primary_issue,
    )
    if not filtered:
        return ranked

    promoted = list(ranked)
    promoted.append(filtered[0])
    return promoted


def information_issue_implicated(
    question: str,
    issue_analysis: dict | None = None,
) -> bool:
    if question_mentions_union_information_request(question):
        return True
    analysis = issue_analysis or {}
    categories = {
        str(item).casefold()
        for item in (analysis.get("issue_categories") or [])
        if str(item).strip()
    }
    if "information_request" in categories or "information_rights" in categories:
        return True
    issues = analysis.get("information_rights_issues") or []
    return isinstance(issues, list) and bool(issues)


def ensure_information_rights_authority_mix(
    ranked: list[dict],
    chunks: list[SourceChunk],
    issue_keywords: list[str],
    dispute_frame: dict | None,
    question: str,
    primary_issue: str,
    issue_analysis: dict | None = None,
) -> list[dict]:
    """Promote contract-family information-rights language independently of leave mix."""
    if not information_issue_implicated(question, issue_analysis):
        return ranked
    promoted = list(ranked)
    for item in promoted:
        if str(item.get("document_type") or "").upper() == "SUPERVISOR_MANUAL":
            continue
        if str(item.get("role") or "") not in {"union_supporting", "procedural_requirement"}:
            continue
        quote = str(item.get("direct_quote") or "")
        chunk = item.get("chunk")
        text = quote or ((chunk.text if chunk is not None else "") or "")
        if passage_supports_information_rights(text):
            item["role"] = "information_right"
            item["authority_type"] = "Information Right"
    if ranked_has_information_authority(promoted):
        return promoted
    for source_type in ("CONTRACT", "CIM", "ELM"):
        if ranked_has_information_authority(promoted):
            break
        promoted = promote_pool_candidate(
            promoted,
            chunks,
            lambda item, selected=source_type: (
                str(item.get("document_type") or "").upper() == selected
                and item.get("chunk") is not None
                and passage_supports_information_rights(
                    item["chunk"].text or ""
                )
            ),
            "information_right",
            issue_keywords,
            dispute_frame,
            question,
            primary_issue,
            "Union right to requested information",
            (
                "Retrieved contract-family language on the employer's obligation "
                "to furnish information upon a union request. This issue is "
                "independent of whether a personnel action itself is grievable."
            ),
        )
    return promoted


def ensure_supervisor_manual_management_duty(
    ranked: list[dict],
    chunks: list[SourceChunk],
    issue_keywords: list[str],
    dispute_frame: dict | None,
    question: str,
    primary_issue: str,
    issue_analysis: dict | None = None,
) -> list[dict]:
    """Keep Supervisor Manual evidence as management-duty, not contract language."""
    from app.services.issue_research_plan import management_duty_implicated

    if not management_duty_implicated(issue_analysis):
        return ranked

    promoted = list(ranked)
    found = False
    for item in promoted:
        if str(item.get("document_type") or "").upper() != "SUPERVISOR_MANUAL":
            continue
        chunk = item.get("chunk")
        text = str(item.get("direct_quote") or "") or (
            chunk.text if chunk is not None else ""
        )
        if not passage_supports_management_duty(text):
            continue
        if str(item.get("role") or "background_only") in {
            "background_only",
            "irrelevant",
            "",
        }:
            item["role"] = "procedural_requirement"
            item["authority_type"] = "Management-duty / supervisory guidance"
        found = True
    if found:
        return promoted
    return promote_pool_candidate(
        promoted,
        chunks,
        lambda item: (
            str(item.get("document_type") or "").upper() == "SUPERVISOR_MANUAL"
            and item.get("chunk") is not None
            and passage_supports_management_duty(
                item["chunk"].text or ""
            )
        ),
        "procedural_requirement",
        issue_keywords,
        dispute_frame,
        question,
        primary_issue,
        "Management supervisory procedures",
        (
            "Retrieved supervisory guidance on what management was supposed to do. "
            "This is management-duty evidence, not National Agreement language."
        ),
    )


def ensure_management_revocation_authority_mix(
    ranked: list[dict],
    chunks: list[SourceChunk],
    issue_keywords: list[str],
    dispute_frame: dict | None,
    question: str,
    primary_issue: str,
) -> list[dict]:
    if not dispute_concerns_management_revoking_approved_leave(
        dispute_frame,
        question,
    ):
        return ranked

    promoted = ranked

    if not ranked_has_contract_leave_commitment(promoted):
        promoted = promote_pool_candidate(
            promoted,
            chunks,
            lambda item: (
                str(item.get("document_type") or "").upper() == "CONTRACT"
                and passage_supports_leave_commitment(
                    (item.get("chunk").text or "")
                    if item.get("chunk")
                    else ""
                )
            ),
            "union_supporting",
            issue_keywords,
            dispute_frame,
            question,
            primary_issue,
            "Management honoring previously approved annual leave commitments",
            (
                "Retrieved governing contract language on honoring advance "
                "annual-leave commitments when management revokes or fails "
                "to honor approved leave."
            ),
        )

    promoted = ensure_information_rights_authority_mix(
        promoted,
        chunks,
        issue_keywords,
        dispute_frame,
        question,
        primary_issue,
    )

    promoted.sort(key=authority_sort_key, reverse=True)
    return promoted[:MAX_DISTINCT_REPORT_AUTHORITIES]


def finalize_authorities(
    ranked: list[dict], chunks: list[SourceChunk], *, question: str,
    issue_analysis: dict | None, issue_keywords: list[str], max_authorities: int,
) -> tuple[list[dict], list]:
    """Apply deterministic acceptance, ordering and coverage to proposed authorities."""
    dispute_frame = (issue_analysis or {}).get("dispute_frame")
    primary_issue = str((issue_analysis or {}).get("primary_issue") or "").strip()
    decomposed_issues = collect_decomposed_issues(issue_analysis)
    ranked = apply_post_filters(
        ranked,
        issue_keywords,
        dispute_frame=dispute_frame,
        question=question,
        primary_issue=primary_issue,
    )


    ranked.sort(key=authority_sort_key, reverse=True)

    ranked = promote_per_issue_coverage_floor(
        ranked,
        decomposed_issues,
        chunks,
        issue_keywords,
        dispute_frame,
        max_authorities,
        question=question,
        primary_issue=primary_issue,
    )

    ranked = ensure_management_revocation_authority_mix(
        ranked,
        chunks,
        issue_keywords,
        dispute_frame,
        question,
        primary_issue,
    )
    ranked = ensure_information_rights_authority_mix(
        ranked,
        chunks,
        issue_keywords,
        dispute_frame,
        question,
        primary_issue,
        issue_analysis,
    )
    ranked = ensure_supervisor_manual_management_duty(
        ranked,
        chunks,
        issue_keywords,
        dispute_frame,
        question,
        primary_issue,
        issue_analysis,
    )

    ranked = exclude_background_when_substantive(ranked)

    coverage_gaps = ensure_multi_issue_coverage(
        ranked,
        decomposed_issues,
        chunks,
        question=question,
        primary_issue=primary_issue,
    )

    return ranked[:MAX_DISTINCT_REPORT_AUTHORITIES], coverage_gaps


def authority_sort_key(item: dict) -> tuple:
    """Order by controlling source, role, then relevance."""
    return (
        SOURCE_CONTROL_RANK.get(str(item.get("document_type") or "").upper(), 0),
        AUTHORITY_ROLE_PRIORITY.get(item.get("role", "background_only"), 0),
        item.get("relevance_score", 0),
    )
