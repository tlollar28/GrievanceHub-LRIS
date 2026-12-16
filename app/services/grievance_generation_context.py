"""Read case-owned context and resolve deterministic official-form input."""
from __future__ import annotations
import logging
from datetime import date
from types import SimpleNamespace
from typing import Any
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from app.database.models import CaseAsset, CaseMessage, CaseReportVersion, GrievanceCase
from app.schemas.grievance_form_draft_schema import (
    GrievanceFormDraftCaseContext,
    GrievanceFormDraftInput,
    GrievanceFormDraftReportContent,
)
from app.services.case_memory_service import CaseMemoryService
from app.services.grievance_form_draft_builder import get_exact_template_field_mappings

logger = logging.getLogger(__name__)


def assemble_authoritative_context(
    db: Session,
    case: GrievanceCase,
    *,
    step_type: str,
    template_id: str,
) -> tuple[dict[str, Any], set[str], CaseReportVersion | None]:
    """Return bounded case-owned context and stable source identifiers."""
    source_ids = {"case", "known_facts", "case_memory"}
    messages = (
        db.query(CaseMessage)
        .filter(CaseMessage.case_id == case.id)
        .order_by(CaseMessage.created_at.desc(), CaseMessage.id.desc())
        .limit(24)
        .all()
    )
    messages.reverse()
    message_rows = []
    for message in messages:
        source_id = f"message:{message.id}"
        source_ids.add(source_id)
        message_rows.append(
            {
                "source_id": source_id,
                "role": message.role,
                "content": message.content,
            }
        )

    loaded_reports = getattr(case, "report_versions", None)
    if isinstance(loaded_reports, list):
        latest_report = max(
            loaded_reports,
            key=lambda report: (
                getattr(report, "version_number", 0),
                getattr(report, "id", 0),
            ),
            default=None,
        )
    else:
        latest_report = (
            db.query(CaseReportVersion)
            .filter(CaseReportVersion.case_id == case.id)
            .order_by(
                CaseReportVersion.version_number.desc(),
                CaseReportVersion.id.desc(),
            )
            .first()
        )
    latest_report = overlay_current_analysis_preview(db, case, latest_report)
    if latest_report is not None:
        from app.services.source_eligibility import revalidate_saved_authorities
        saved = as_list(latest_report.ranked_authorities)
        verified = revalidate_saved_authorities(db, saved)
        if not saved or len(verified) != len(saved):
            # Do not copy stale legal conclusions into a newly generated form.
            # The immutable saved report itself remains untouched/readable.
            latest_report = None
    analysis: dict[str, Any] | None = None
    authorities: list[dict[str, Any]] = []
    if latest_report is not None:
        analysis_source = f"analysis:{latest_report.version_number}"
        source_ids.add(analysis_source)
        for index, authority in enumerate(
            as_list(latest_report.ranked_authorities)
        ):
            if not isinstance(authority, dict):
                continue
            source_id = f"authority:{index + 1}"
            source_ids.add(source_id)
            authorities.append(
                {
                    "source_id": source_id,
                    "document_name": authority.get("document_name"),
                    "document_type": authority.get("document_type"),
                    "article_or_section": authority.get("article_or_section"),
                    "direct_quote": authority.get("direct_quote"),
                    "why_it_matters": authority.get("why_it_matters"),
                }
            )
        analysis = {
            "source_id": analysis_source,
            "version_number": latest_report.version_number,
            "report_data": latest_report.report_data,
            "issue_analysis": latest_report.issue_analysis,
            "evidence_items": latest_report.evidence_items,
            "authorities": authorities,
        }

    assets = (
        db.query(CaseAsset)
        .filter(CaseAsset.case_id == case.id, CaseAsset.status == "active")
        .order_by(CaseAsset.created_at.asc(), CaseAsset.id.asc())
        .all()
    )
    asset_rows = []
    for asset in assets:
        source_id = f"asset:{asset.asset_uuid}"
        source_ids.add(source_id)
        metadata = asset.asset_metadata if isinstance(asset.asset_metadata, dict) else {}
        asset_rows.append(
            {
                "source_id": source_id,
                "filename": asset.original_filename,
                "mime_type": asset.mime_type,
                "summary": metadata.get("summary")
                or metadata.get("extracted_summary")
                or metadata.get("description"),
            }
        )

    mappings = get_exact_template_field_mappings(template_id)
    try:
        case_memory = CaseMemoryService(db).to_ai_foundation(
            case.case_uuid
        )
    except SQLAlchemyError:
        raise
    except Exception:
        logger.warning(
            "grievance_generation_case_memory_unavailable",
            extra={"case_uuid": str(case.case_uuid)},
            exc_info=True,
        )
        case_memory = {}
    context = {
        "case": {
            "source_id": "case",
            "case_uuid": case.case_uuid,
            "case_number": getattr(case, "case_number", None),
            "title": getattr(case, "title", None),
            "initial_question": getattr(case, "initial_question", None),
            "local_number": getattr(case, "local_number", None),
            "status": getattr(case, "status", None),
        },
        "known_facts": {
            "source_id": "known_facts",
            "values": dict(getattr(case, "known_facts", None) or {}),
        },
        "case_memory": {
            "source_id": "case_memory",
            "values": case_memory,
        },
        "conversation": message_rows,
        "case_material": asset_rows,
        "current_analysis": analysis,
        "official_template": {
            "template_id": template_id,
            "step_type": step_type,
            "fields": [
                {
                    "field_id": mapping.field_id,
                    "official_label": mapping.official_label,
                    "protected_never_invent": mapping.protected_never_invent,
                }
                for mapping in mappings
            ],
        },
    }
    return context, source_ids, latest_report


def overlay_current_analysis_preview(
    db: Session,
    case: GrievanceCase,
    latest_report: CaseReportVersion | None,
) -> CaseReportVersion | SimpleNamespace | None:
    """Prefer the latest generated Analysis preview over a missing saved version."""
    try:
        preview = CaseMemoryService(db).current_analysis_preview(case.case_uuid)
    except SQLAlchemyError:
        raise
    except Exception:
        preview = None
    if not isinstance(preview, dict) or not isinstance(preview.get("report_data"), dict):
        return latest_report
    report_data = preview["report_data"]
    snapshot = preview.get("context_snapshot")
    if isinstance(snapshot, dict) and snapshot:
        current_last_message_id = max(
            (int(message.id) for message in (getattr(case, "messages", None) or [])),
            default=None,
        )
        if snapshot.get("last_message_id") != current_last_message_id:
            return latest_report
        if (snapshot.get("known_facts") or {}) != (
            getattr(case, "known_facts", None) or {}
        ):
            return latest_report
    return SimpleNamespace(
        id=getattr(latest_report, "id", None),
        version_number=getattr(latest_report, "version_number", 0) or 0,
        report_data=report_data,
        ranked_authorities=preview.get("ranked_authorities") or [],
        issue_analysis=preview.get("issue_analysis") or {},
        evidence_items=preview.get("evidence_items"),
    )


def build_draft_input(
    db: Session,
    case: GrievanceCase,
    latest_report: CaseReportVersion | None,
    *,
    generated_values: dict[str, str] | None = None,
    step_type: str | None = None,
) -> GrievanceFormDraftInput:
    from app.services.authority_reconciliation import unwrap_report_payload
    from app.services.grievance_fact_resolver import (
        extract_stated_field_values,
        resolve_official_facts,
    )

    case_memory = {}
    try:
        case_memory = CaseMemoryService(db).to_ai_foundation(case.case_uuid)
    except SQLAlchemyError:
        raise
    except Exception:
        case_memory = {}
    structured = {
        "form_date": date.today().strftime("%m/%d/%Y"),
        "steward_name": getattr(case, "user_name", None),
        "local_branch_number": getattr(case, "local_number", None),
    }
    steward_overrides = {
        "branch_grievance_number": getattr(case, "case_number", None),
    }
    report_payload = (
        latest_report.report_data
        if latest_report is not None and isinstance(latest_report.report_data, dict)
        else {}
    )
    nested_report = unwrap_report_payload(report_payload)
    conversation_facts: dict[str, str] = {}
    for text in (
        getattr(case, "initial_question", None),
        *recent_user_texts(db, case),
    ):
        conversation_facts.update(extract_stated_field_values(str(text or "")))
    if conversation_facts:
        meanings = []
        if isinstance(case_memory, dict):
            conversations = case_memory.get("conversations") or {}
            if isinstance(conversations, dict):
                meanings = list(conversations.get("meanings") or [])
            meanings.extend(list(case_memory.get("conversation_meanings") or []))
        meanings.append({"accepted": conversation_facts})
        case_memory = dict(case_memory or {})
        case_memory["conversation_meanings"] = meanings
    resolved = resolve_official_facts(
        structured_fields=structured,
        known_facts=getattr(case, "known_facts", None),
        case_memory=case_memory if isinstance(case_memory, dict) else {},
        steward_overrides=steward_overrides,
        analysis_facts=(
            report_payload.get("known_facts")
            if report_payload.get("known_facts")
            else (
                nested_report.get("limitations", {}).get("known_facts")
                if isinstance(nested_report.get("limitations"), dict)
                else None
            )
        ),
    )
    known_values = dict(resolved.values)
    for field_id in resolved.conflicts:
        known_values.pop(field_id, None)
    if known_values.get("grievant_name") and not known_values.get(
        "grievant_name_or_class"
    ):
        known_values["grievant_name_or_class"] = known_values["grievant_name"]
    spread_datetime_location(known_values)
    if not known_values.get("facts_what_happened"):
        narrative = str(getattr(case, "initial_question", "") or "").strip()
        if narrative:
            known_values["facts_what_happened"] = narrative
    report_content = build_report_content(case, latest_report, known_values)
    overrides = dict(known_values)
    for field_id, value in (generated_values or {}).items():
        if value.strip():
            overrides[field_id] = value.strip()

    return GrievanceFormDraftInput(
        case_context=GrievanceFormDraftCaseContext(
            case_uuid=case.case_uuid,
            case_id=case.id,
            report_version_id=latest_report.id if latest_report else None,
            report_version_number=(
                latest_report.version_number if latest_report else None
            ),
            steward_concern_summary=getattr(case, "initial_question", None),
        ),
        report_content=report_content,
        steward_overrides=overrides,
    )


def recent_user_texts(db: Session, case: GrievanceCase) -> list[str]:
    # Query the same persisted window regardless of ORM relationship load state.
    # Reverse the newest-first selection so later corrections are applied last.
    try:
        messages = (
            db.query(CaseMessage)
            .filter(CaseMessage.case_id == case.id, CaseMessage.role == "user")
            .order_by(CaseMessage.created_at.desc(), CaseMessage.id.desc())
            .limit(12)
            .all()
        )
        if not isinstance(messages, list):
            return []
        return [str(message.content or "") for message in reversed(messages)]
    except SQLAlchemyError:
        raise
    except Exception:
        return []


def spread_datetime_location(values: dict[str, str]) -> None:
    combined = values.get("facts_datetime_location") or ""
    if combined and not values.get("facts_dates") and not values.get("facts_time") and not values.get("facts_location"):
        values["facts_location"] = combined
    if values.get("facts_dates") or values.get("facts_time") or values.get("facts_location"):
        parts = [
            values.get("facts_dates") or "",
            values.get("facts_time") or "",
            values.get("facts_location") or "",
        ]
        if not values.get("facts_datetime_location"):
            values["facts_datetime_location"] = " ".join(
                part for part in parts if part
            ).strip()


def build_report_content(
    case: GrievanceCase,
    latest_report: CaseReportVersion | None,
    known_values: dict[str, str],
) -> GrievanceFormDraftReportContent:
    from app.services.authority_reconciliation import (
        corrective_action_from_report,
        supporting_violation_fields,
        unwrap_report_payload,
    )

    raw_report = (
        latest_report.report_data
        if latest_report is not None and isinstance(latest_report.report_data, dict)
        else {}
    )
    report = unwrap_report_payload(raw_report)
    quick = report.get("quick_assessment")
    quick = quick if isinstance(quick, dict) else {}
    remedy = report.get("recommended_remedy")
    remedy = remedy if isinstance(remedy, dict) else {}
    remedy_statements = string_list(remedy.get("statements"))
    remedy_authorities = string_list(remedy.get("grounding_authorities"))
    mapped = supporting_violation_fields(report)
    grounded_remedy = corrective_action_from_report(report)

    violations: list[str] = []
    for item in as_list(report.get("key_contract_violations")):
        if not isinstance(item, dict):
            continue
        if str(item.get("role") or "").strip().lower() == "management_limiting":
            continue
        label = item.get("article_or_section")
        if isinstance(label, str) and label.strip() and label.strip().lower() not in {
            "unknown",
            "none",
        }:
            violations.append(label.strip())
    if mapped.get("violation_articles_citations"):
        violations = [
            part.strip()
            for part in mapped["violation_articles_citations"].split(";")
            if part.strip()
        ]

    report_known = report.get("limitations")
    report_known = report_known if isinstance(report_known, dict) else {}
    identified_facts = string_list(report_known.get("known_facts"))
    if not identified_facts:
        identified_facts = [
            value
            for key, value in known_values.items()
            if key
            not in {
                "ssn_or_employee_id",
                "employee_id",
                "ein",
                "phone",
                "grievant_phone",
            }
        ][:20]

    return GrievanceFormDraftReportContent(
        grievant_name=known_values.get("grievant_name"),
        grievant_name_or_class=known_values.get("grievant_name_or_class"),
        installation_name=known_values.get("installation_name"),
        installation_station_branch=known_values.get(
            "installation_station_branch"
        ),
        local_branch_number=known_values.get("local_branch_number"),
        job_classification=known_values.get("job_classification"),
        violation_national=known_values.get("violation_national")
        or mapped.get("violation_national")
        or None,
        violation_articles_citations=known_values.get(
            "violation_articles_citations"
        )
        or mapped.get("violation_articles_citations")
        or None,
        violation_local_mou=known_values.get("violation_local_mou")
        or mapped.get("violation_local_mou")
        or None,
        violation_other_grounds=known_values.get("violation_other_grounds")
        or mapped.get("violation_other_grounds")
        or None,
        facts_what_happened=known_values.get("facts_what_happened"),
        facts_datetime_location=known_values.get("facts_datetime_location"),
        facts_dates=known_values.get("facts_dates"),
        facts_time=known_values.get("facts_time"),
        facts_location=known_values.get("facts_location"),
        facts_continued=known_values.get("facts_continued"),
        corrective_action_requested=known_values.get(
            "corrective_action_requested"
        )
        or grounded_remedy
        or None,
        step2_union_rep=known_values.get("step2_union_rep"),
        identified_facts=identified_facts,
        key_violations=violations,
        issue_framing=first_string(
            quick.get("summary"),
            report.get("your_question"),
            getattr(case, "initial_question", None),
        ),
        recommended_remedy=(
            "; ".join(remedy_statements)
            if remedy_statements and remedy_authorities
            else grounded_remedy or None
        ),
        citations_summary="; ".join(violations) or None,
        missing_information_gaps=string_list(
            report_known.get("missing_facts")
        ),
        lmou_indexed=bool(
            known_values.get("violation_local_mou")
            or mapped.get("violation_local_mou")
        ),
    )


def as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("items", "authorities", "ranked_authorities"):
            nested = value.get(key)
            if isinstance(nested, list):
                return nested
    return []


def string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def first_string(*values: Any) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None
