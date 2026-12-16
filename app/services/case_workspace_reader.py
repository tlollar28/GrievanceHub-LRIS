"""Restore case workspace and bounded interaction context on the caller session."""
from __future__ import annotations
from app.services import case_context_values, case_report_metadata, case_repository
import json
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from app.database.models import CaseMessage, GrievanceCase
from app.schemas.case_asset_schema import case_asset_response_payload
from app.services.case_contracts import AI_CONTEXT_RECENT_MESSAGE_LIMIT, AI_CONTEXT_PRIOR_REPORT_SUMMARY_LIMIT, AI_CONTEXT_DURABLE_SIGNAL_LIMIT, AI_CONTEXT_RETRIEVED_MESSAGE_LIMIT, AI_CONTEXT_RETRIEVED_ARTIFACT_LIMIT, AI_CONTEXT_RETRIEVED_MEANING_LIMIT, AI_CONTEXT_RELEVANCE_SCAN_MESSAGE_LIMIT, WORKSPACE_TIMELINE_EVENT_LIMIT, CONVERSATION_HISTORY_DEFAULT_LIMIT, CONVERSATION_HISTORY_MAX_LIMIT

def get_case_workspace(db: Session, case_uuid: str) -> dict:
    """Restore lean case workspace for open/reopen (no full chat transcript)."""
    from app.services.case_step_progression_persistence_service import (
        CaseStepProgressionPersistenceService,
    )
    from app.services.case_step_progression_errors import (
        CaseStepProgressionNotFoundError,
    )
    from app.services import workspace_action_policy

    case = case_repository.get_case_for_workspace(db, case_uuid)
    versions = sorted(case.report_versions, key=lambda v: v.version_number)
    latest = versions[-1] if versions else None

    version_summaries = [
        case_report_metadata.serialize_report_version_summary(version) for version in versions
    ]

    progression_service = CaseStepProgressionPersistenceService(db)
    progression_state = None
    try:
        progression_state = progression_service.get_progression(case_uuid)
    except CaseStepProgressionNotFoundError:
        progression_state = None

    progression_payload = case_context_values._serialize_progression_for_workspace(
        progression_state
    )
    timeline_events = list(progression_payload.get("timeline") or [])
    recent_timeline = timeline_events[-WORKSPACE_TIMELINE_EVENT_LIMIT:]

    # Reuse already-loaded case + progression (avoid get_case + second progression load).
    inspection = workspace_action_policy.build_inspection_from_loaded(
        case, progression_state=progression_state
    )
    available_actions = [
        item.model_dump(mode="json")
        for item in workspace_action_policy.evaluate_action_availability(inspection)
    ]

    message_count = case_repository.count_case_messages(db, case.id)
    recent_for_ai = case_repository.fetch_recent_case_messages(
        db,
        case.id,
        limit=AI_CONTEXT_RECENT_MESSAGE_LIMIT,
    )
    durable_signals = case_repository.fetch_durable_conversation_signals(
        db,
        case.id,
        limit=AI_CONTEXT_DURABLE_SIGNAL_LIMIT,
    )
    # Do not replace the mapped case.messages relationship with a bounded
    # subset. SQLAlchemy would treat missing rows as relationship removals.
    # Pass the window as read-only input to the context builder instead.

    from app.services.case_memory_service import CaseMemoryService
    from app.services.case_artifact_reader import CaseArtifactReader

    # Case Memory is restored first — durable foundation, not chat reconstruction.
    memory_service = CaseMemoryService(db)
    try:
        case_memory_foundation = memory_service.to_ai_foundation(case_uuid)
        case_overview = memory_service.get_overview(case_uuid).model_dump(
            mode="json"
        )
    except SQLAlchemyError:
        raise
    except Exception:
        case_memory_foundation = {
            "restored_from": "unavailable",
            "facts": case.known_facts or {},
            "status": case.status,
            "full_transcript_embedded": False,
            "full_artifact_bodies_embedded": False,
        }
        case_overview = {
            "case_uuid": case_uuid,
            "current_status": case.status or "open",
            "issue": case.initial_question,
            "source": "case_memory",
            "reopen_count": 0,
            "evidence_count": 0,
            "analysis_report_count": 0,
            "official_grievance_count": 0,
            "management_response_count": 0,
            "open_questions": [],
            "outstanding_issues": [],
        }

    artifact_service = CaseArtifactReader(db)
    official_artifacts = artifact_service.continuity_artifacts(case_uuid)
    official_artifact_index = artifact_service.official_artifact_index(case_uuid)
    steward_history = artifact_service.list_steward_case_history(
        case_uuid, order="oldest_first", limit=WORKSPACE_TIMELINE_EVENT_LIMIT
    )

    # For continuity, attach report_versions already loaded on workspace case.
    ai_continuity = case_context_values.build_bounded_ai_context(
        case,
        progression_state=progression_state,
        recent_message_limit=AI_CONTEXT_RECENT_MESSAGE_LIMIT,
        durable_message_signals=durable_signals,
        available_actions=available_actions,
        official_artifacts=official_artifacts,
        official_artifact_index=official_artifact_index,
        recent_messages=recent_for_ai,
        message_count_total=message_count,
    )
    # Reflect true totals, not only the attached recent window.
    ai_continuity["message_count_total"] = message_count
    ai_continuity["case_state"]["known_facts"] = case.known_facts or {}
    ai_continuity["case_memory"] = case_memory_foundation
    ai_continuity["case_memory_restored_first"] = True
    # Prefer durable Case Memory facts when present.
    if case_memory_foundation.get("facts"):
        ai_continuity["known_facts"] = case_memory_foundation["facts"]
        ai_continuity["case_state"]["known_facts"] = case_memory_foundation["facts"]

    workspace_summary = {
        "case_uuid": case.case_uuid,
        "case_number": getattr(case, "case_number", None),
        "title": case.title,
        "status": case.status,
        "has_step_progression": progression_state is not None,
        "workspace_status": (
            progression_state.workspace_status if progression_state else None
        ),
        "current_step_type": (
            progression_state.current_step_type if progression_state else None
        ),
        "latest_report_version": latest.version_number if latest else None,
        "message_count": message_count,
        "asset_count": len(case.assets or []),
        "report_summary": latest.report_summary if latest else None,
    }

    # Public workspace fields are not the internal AI/asset context contract.
    # Keep internal details for server-owned retrieval, but never return
    # storage locations, raw extraction bodies, or arbitrary asset metadata.
    response_assets = [
        case_asset_response_payload(asset)
        for asset in case_context_values.serialize_case_assets(case)
    ]
    response_continuity = {
        **ai_continuity,
        "case_assets": response_assets,
        "uploaded_files": [
            case_asset_response_payload(asset)
            for asset in (ai_continuity.get("uploaded_files") or [])
            if isinstance(asset, dict)
        ],
    }

    workspace = {
        "case_uuid": case.case_uuid,
        "case_number": getattr(case, "case_number", None),
        "title": case.title,
        "user_name": case.user_name,
        "local_number": case.local_number,
        "initial_question": case.initial_question,
        "known_facts": case.known_facts,
        "status": case.status,
        "created_at": case.created_at.isoformat() if case.created_at else None,
        "updated_at": case.updated_at.isoformat() if case.updated_at else None,
        # Full transcript is persisted and retrieved via GET /cases/{uuid}/messages.
        "messages": [],
        "message_count": message_count,
        "conversation_history": {
            "embedded_in_workspace": False,
            "total": message_count,
            "retrieval": {
                "method": "GET",
                "path": f"/cases/{case.case_uuid}/messages",
                "default_limit": CONVERSATION_HISTORY_DEFAULT_LIMIT,
                "max_limit": CONVERSATION_HISTORY_MAX_LIMIT,
            },
        },
        "report_versions": version_summaries,
        "latest_report_version": latest.version_number if latest else None,
        "latest_report": case_report_metadata.serialize_report_version_summary(latest)
        if latest
        else None,
        "current_analysis": case_report_metadata.serialize_report_version_summary(latest)
        if latest
        else None,
        "analysis_history": version_summaries,
        "retrieval_gaps": latest.retrieval_gaps if latest else None,
        "source_coverage_audit": latest.source_coverage_audit if latest else None,
        "report_summary": latest.report_summary if latest else None,
        "retrieval_gaps_summary": case_report_metadata.build_retrieval_gaps_summary(
            latest.retrieval_gaps if latest else None
        ),
        "exports": case_report_metadata.build_export_metadata(
            case.case_uuid,
            latest.version_number if latest else None,
        ),
        "assets": response_assets,
        "uploaded_assets": [
            asset
            for asset in response_assets
            if asset.get("asset_category") == "uploaded_document"
        ],
        "step_progression": progression_payload,
        "grievance_progression": progression_payload,
        "outcomes": progression_payload.get("outcomes") or [],
        "form_draft_history": progression_payload.get("form_draft_history") or [],
        "draft_summaries": progression_payload.get("draft_summaries") or [],
        "timeline": recent_timeline,
        "timeline_total_count": len(timeline_events),
        "case_history": steward_history.model_dump(mode="json"),
        "official_artifacts": [
            item.model_dump(mode="json")
            for item in artifact_service.list_artifacts(case_uuid).artifacts
        ],
        "available_actions": available_actions,
        "workspace_summary": workspace_summary,
        "lifecycle_actions": workspace_action_policy.lifecycle_action_availability(
            str(case.status), progression_state
        ),
        "case_memory": case_memory_foundation,
        "case_overview": case_overview,
        "ai_continuity_context": response_continuity,
        "ai_context_restored": True,
        "restore_action_required": False,
        "case_memory_restored_first": True,
    }
    return workspace


def retrieve_relevant_case_memory(
    db: Session,
    case: GrievanceCase,
    question: str,
    *,
    message_limit: int = AI_CONTEXT_RETRIEVED_MESSAGE_LIMIT,
    artifact_limit: int = AI_CONTEXT_RETRIEVED_ARTIFACT_LIMIT,
    meaning_limit: int = AI_CONTEXT_RETRIEVED_MEANING_LIMIT,
    candidate_messages: list[CaseMessage] | None = None,
) -> dict:
    """Retrieve case memory relevant to the steward question from a bounded scan."""
    from app.services.case_artifact_reader import CaseArtifactReader

    tokens = case_context_values._question_tokens(question)
    lowered = (question or "").lower()
    messages = sorted(
        candidate_messages
        if candidate_messages is not None
        else (getattr(case, "messages", None) or []),
        key=lambda m: m.created_at,
    )
    scored_messages: list[tuple[int, object]] = []
    for message in messages:
        meta = message.message_metadata if isinstance(message.message_metadata, dict) else {}
        blob = f"{message.content or ''} {json.dumps(meta, default=str)}".lower()
        score = sum(1 for token in tokens if token in blob)
        if meta.get("conversational_meaning") and score == 0 and tokens:
            meaning = meta.get("conversational_meaning") or {}
            meaning_blob = json.dumps(meaning, default=str).lower()
            score = sum(1 for token in tokens if token in meaning_blob)
        if score > 0:
            scored_messages.append((score, message))
    scored_messages.sort(key=lambda item: (-item[0], getattr(item[1], "id", 0)))
    retrieved_messages = []
    retrieved_meaning = []
    for _score, message in scored_messages[:message_limit]:
        meta = message.message_metadata if isinstance(message.message_metadata, dict) else {}
        retrieved_messages.append(
            {
                "message_id": message.id,
                "role": message.role,
                "content": case_context_values._truncate_quote(message.content, 280),
                "created_at": message.created_at.isoformat()
                if message.created_at
                else None,
                "conversational_meaning": meta.get("conversational_meaning"),
            }
        )
        if isinstance(meta.get("conversational_meaning"), dict):
            retrieved_meaning.append(meta["conversational_meaning"])
    retrieved_meaning = retrieved_meaning[:meaning_limit]

    artifact_service = CaseArtifactReader(db)
    index = artifact_service.official_artifact_index(case.case_uuid)
    scored_artifacts: list[tuple[int, dict]] = []
    for item in index:
        blob = " ".join(
            str(item.get(key) or "")
            for key in (
                "title",
                "version_label",
                "artifact_type",
                "grievance_step",
                "template_id",
            )
        ).lower()
        score = sum(1 for token in tokens if token in blob)
        if "grievance" in lowered and item.get("artifact_type") == "grievance_form":
            score += 2
        if "report" in lowered and item.get("artifact_type") == "analysis_report":
            score += 2
        if score > 0:
            scored_artifacts.append((score, item))
    scored_artifacts.sort(key=lambda item: (-item[0], item[1].get("version") or 0))
    retrieved_artifacts = [item for _score, item in scored_artifacts[:artifact_limit]]

    versions = sorted(
        getattr(case, "report_versions", None) or [],
        key=lambda v: v.version_number,
    )
    retrieved_versions = []
    for version in versions:
        summary = version.report_summary if isinstance(version.report_summary, dict) else {}
        blob = json.dumps(summary, default=str).lower()
        score = sum(1 for token in tokens if token in blob)
        if score > 0 or (
            tokens
            and any(
                f"v{version.version_number}" in lowered
                or f"version {version.version_number}" in lowered
                for _ in (0,)
            )
        ):
            retrieved_versions.append(
                {
                    "report_version_number": version.version_number,
                    "report_summary": summary,
                    "created_at": version.created_at.isoformat()
                    if version.created_at
                    else None,
                }
            )
    retrieved_versions = retrieved_versions[-AI_CONTEXT_PRIOR_REPORT_SUMMARY_LIMIT:]

    comparison = None
    if any(
        phrase in lowered
        for phrase in (
            "what changed",
            "difference between",
            "diff between",
            "compare",
            "between v",
            "between grievance",
            "between report",
        )
    ):
        artifact_type = (
            "grievance_form" if "grievance" in lowered else "analysis_report"
        )
        typed = [
            item for item in index if item.get("artifact_type") == artifact_type
        ]
        if len(typed) >= 2:
            left = typed[-2]
            right = typed[-1]
            try:
                comparison = artifact_service.compare_artifacts(
                    case.case_uuid,
                    left["artifact_uuid"],
                    right["artifact_uuid"],
                ).model_dump(mode="json")
            except SQLAlchemyError:
                raise
            except Exception:
                comparison = {
                    "left_artifact_uuid": left.get("artifact_uuid"),
                    "right_artifact_uuid": right.get("artifact_uuid"),
                    "artifact_type": artifact_type,
                    "note": "Comparison requested; both versions remain retrievable.",
                }

    return {
        "messages": retrieved_messages,
        "conversational_meaning": retrieved_meaning,
        "official_artifacts": retrieved_artifacts,
        "report_versions": retrieved_versions,
        "comparison": comparison,
        "full_transcript_replayed": False,
        "retrieval_mode": "case_scoped_relevance",
        "query_tokens": sorted(tokens)[:24],
    }


def build_restored_interaction_context(
    db: Session,
    case: GrievanceCase,
    question: str,
) -> dict:
    """Application-owned restored case state consumed by AI interactions.

    Case Memory is loaded first as the durable foundation; retrieval only
    enriches with additional detail.
    """
    from app.services.case_memory_service import CaseMemoryService
    from app.services.case_artifact_reader import CaseArtifactReader
    from app.services.case_step_progression_persistence_service import (
        CaseStepProgressionPersistenceService,
    )
    from app.services.case_step_progression_errors import (
        CaseStepProgressionNotFoundError,
    )

    case_memory_foundation: dict = {}
    try:
        case_memory_foundation = CaseMemoryService(db).to_ai_foundation(
            case.case_uuid
        )
    except SQLAlchemyError:
        raise
    except Exception:
        case_memory_foundation = {
            "restored_from": "unavailable",
            "facts": case.known_facts or {},
            "full_transcript_embedded": False,
        }

    progression_state = None
    try:
        progression_state = CaseStepProgressionPersistenceService(db).get_progression(
            case.case_uuid
        )
    except CaseStepProgressionNotFoundError:
        progression_state = None
    except SQLAlchemyError:
        raise
    except Exception:
        # Optional non-SQL projection errors do not block chat.
        progression_state = None

    try:
        message_candidates = case_repository.fetch_recent_case_messages(
            db,
            case.id,
            limit=AI_CONTEXT_RELEVANCE_SCAN_MESSAGE_LIMIT,
        )
        recent_messages = message_candidates[-AI_CONTEXT_RECENT_MESSAGE_LIMIT:]
        message_count_total = case_repository.count_case_messages(db, case.id)
    except SQLAlchemyError:
        raise
    except Exception:
        message_candidates = []
        recent_messages = []
        message_count_total = 0

    try:
        durable = case_repository.fetch_durable_conversation_signals(db, case.id)
    except SQLAlchemyError:
        raise
    except Exception:
        durable = []

    artifact_service = CaseArtifactReader(db)
    try:
        official_artifacts = artifact_service.continuity_artifacts(case.case_uuid)
        official_artifact_index = artifact_service.official_artifact_index(
            case.case_uuid
        )
    except SQLAlchemyError:
        raise
    except Exception:
        official_artifacts = []
        official_artifact_index = []

    try:
        retrieved = retrieve_relevant_case_memory(
            db,
            case,
            question,
            candidate_messages=message_candidates,
        )
    except SQLAlchemyError:
        raise
    except Exception:
        retrieved = {
            "messages": [],
            "conversational_meaning": [],
            "official_artifacts": [],
            "report_versions": [],
            "comparison": None,
            "full_transcript_replayed": False,
        }
    # Retrieval enriches Case Memory — it does not rebuild understanding.
    retrieved["enriches_case_memory"] = True
    retrieved["rebuilds_understanding"] = False

    package = case_context_values.build_bounded_ai_context(
        case,
        progression_state=progression_state,
        durable_message_signals=durable,
        official_artifacts=official_artifacts,
        official_artifact_index=official_artifact_index,
        retrieved_case_memory=retrieved,
        recent_messages=recent_messages,
        message_count_total=message_count_total,
        include_legacy_upload_metadata=False,
    )
    package["case_memory"] = case_memory_foundation
    package["case_memory_restored_first"] = True
    if case_memory_foundation.get("facts"):
        package["known_facts"] = case_memory_foundation["facts"]
        if isinstance(package.get("case_state"), dict):
            package["case_state"]["known_facts"] = case_memory_foundation["facts"]
    package["ai_context_restored"] = True
    package["restore_action_required"] = False
    package["case_is_system_of_record"] = True
    return package




def inspect_workspace(db: Session, case_uuid: str):
    from app.services.case_step_progression_persistence_service import CaseStepProgressionPersistenceService
    from app.services.case_step_progression_errors import CaseStepProgressionNotFoundError
    from app.services import workspace_action_policy

    case = case_repository.get_case(db, case_uuid)
    progression_state = None
    try:
        progression_state = CaseStepProgressionPersistenceService(db).get_progression(case_uuid)
    except CaseStepProgressionNotFoundError:
        progression_state = None
    return workspace_action_policy.build_inspection_from_loaded(
        case, progression_state=progression_state
    )
