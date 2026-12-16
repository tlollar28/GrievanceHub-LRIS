"""Pure summary and export metadata for immutable case reports."""
from __future__ import annotations
from app.database.models import CaseReportVersion, GrievanceCase

def _normalize_ranked_authorities(ranked_authorities) -> list[dict]:
    if not ranked_authorities:
        return []
    if isinstance(ranked_authorities, list):
        return [item for item in ranked_authorities if isinstance(item, dict)]
    return []


def _format_article_label(authority: dict) -> str:
    doc_type = str(authority.get("document_type") or "").strip().upper()
    article = str(authority.get("article_or_section") or "").strip()
    if not article:
        return doc_type or "Unknown"
    if doc_type:
        return f"{doc_type} {article}"
    return article


def _has_remedy_authority(report_result: dict, ranked_authorities: list[dict]) -> bool:
    for authority in ranked_authorities:
        if authority.get("role") == "remedy_support":
            return True
    report = report_result.get("report") if isinstance(report_result.get("report"), dict) else {}
    remedy_section = report.get("remedy_authority") if isinstance(report, dict) else None
    return bool(remedy_section)


def _has_source_gaps(retrieval_gaps: dict | None) -> bool:
    if not isinstance(retrieval_gaps, dict):
        return False
    return bool(
        retrieval_gaps.get("missing_source_types")
        or retrieval_gaps.get("unindexed_sources_requested")
        or retrieval_gaps.get("authority_topics_unavailable_in_index")
        or retrieval_gaps.get("issues_without_supporting_authority")
        or retrieval_gaps.get("facts_still_needed")
    )


def build_retrieval_gaps_summary(retrieval_gaps: dict | None) -> dict:
    if not isinstance(retrieval_gaps, dict):
        return {
            "has_gaps": False,
            "found_source_types": [],
            "missing_source_types": [],
            "unindexed_sources_requested": [],
        }
    return {
        "has_gaps": _has_source_gaps(retrieval_gaps),
        "found_source_types": list(retrieval_gaps.get("found_source_types") or []),
        "missing_source_types": list(retrieval_gaps.get("missing_source_types") or []),
        "unindexed_sources_requested": list(
            retrieval_gaps.get("unindexed_sources_requested") or []
        ),
    }


def build_report_summary(
    case: GrievanceCase,
    report_result: dict,
    *,
    message_count: int | None = None,
) -> dict:
    ranked_authorities = _normalize_ranked_authorities(
        report_result.get("ranked_authorities")
    )
    retrieval_gaps = report_result.get("retrieval_gaps")
    if not isinstance(retrieval_gaps, dict):
        retrieval_gaps = {}

    issue_analysis = report_result.get("issue_analysis")
    if not isinstance(issue_analysis, dict):
        issue_analysis = {}

    primary_issue = str(
        issue_analysis.get("primary_issue")
        or case.title
        or case.initial_question
    ).strip()

    source_types_found = sorted(
        {
            str(item.get("document_type")).upper()
            for item in ranked_authorities
            if item.get("document_type")
        }
    )

    articles: list[str] = []
    seen_articles: set[str] = set()
    for authority in ranked_authorities:
        label = _format_article_label(authority)
        if label not in seen_articles:
            seen_articles.add(label)
            articles.append(label)

    if message_count is None:
        message_count = len(case.messages or [])

    return {
        "primary_issue": primary_issue,
        "articles": articles,
        "source_types_found": source_types_found,
        "authority_count": len(ranked_authorities),
        "has_remedy_authority": _has_remedy_authority(
            report_result,
            ranked_authorities,
        ),
        "has_source_gaps": _has_source_gaps(retrieval_gaps),
        "message_count": message_count,
    }


def build_export_metadata(case_uuid: str, version_number: int | None) -> dict:
    version_suffix = f"/versions/{version_number}" if version_number else ""
    base = f"/cases/{case_uuid}{version_suffix}/export"
    return {
        "preview_url": f"{base}/preview",
        "html_url": f"{base}/html",
        # Official print requires Save and Print; working-draft PDF needs explicit flag.
        "pdf_url": f"{base}/pdf?working_draft=true",
        "official_print_path": f"/cases/{case_uuid}/reports/save-and-print",
        "working_draft_pdf_requires_flag": True,
        "official_print_requires_save": True,
    }


def serialize_report_version_summary(version: CaseReportVersion | None) -> dict | None:
    if version is None:
        return None
    return {
        "id": version.id,
        "version_number": version.version_number,
        "trigger_message_id": version.trigger_message_id,
        "created_at": version.created_at.isoformat() if version.created_at else None,
        "ranked_authorities": version.ranked_authorities,
        "issue_analysis": version.issue_analysis,
        "evidence_items": version.evidence_items,
        "retrieval_gaps": version.retrieval_gaps,
        "source_coverage_audit": version.source_coverage_audit,
        "report_summary": version.report_summary,
    }
