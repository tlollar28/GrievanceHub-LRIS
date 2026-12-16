"""Canonical case conversation commands; report and grievance generation are separate actions.

Fact updates, chat exchange, and metadata enrichment retain their existing durable
transaction boundaries. This owner never allocates an official artifact/version.
"""
from __future__ import annotations

from app.services import case_message_commands
from app.services import case_workspace_reader
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.database.models import CaseMessage
from app.schemas.case_workspace_action_schema import AnalysisUpdateResult, CaseInteractionMessageSummary, CaseInteractionRequest, CaseInteractionResponse, WorkspaceActionAvailability, WorkspaceActionPrerequisite, WorkspaceInteractionPayload, WorkspaceTimelineEventSummary
from app.services.case_contracts import CaseNotFoundError, TERMINAL_CASE_STATUSES
from app.services import workspace_action_policy
from app.services.case_asset_service import CaseAssetService
from app.services.follow_up_chat_service import (
    CHAT_RETRIEVAL_LIMIT_PER_SOURCE,
    FollowUpChatService,
)

CASE_INTERACTION_INTENT = "case_interaction"
CASE_INTERACTION_TRIGGER = "case_interaction"


class CaseInteractionService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self._assets = CaseAssetService(db)

    def submit_interaction(
        self,
        case_uuid: str,
        request: CaseInteractionRequest,
        *,
        limit_per_source: int | None = None,
        llm_callable: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> CaseInteractionResponse:
        """Canonical AI-first case interaction: persist chat + Case Memory.

        Does not automatically generate analysis reports, grievances, or PDFs.
        Steward must explicitly Generate Analysis Report / Generate Grievance.
        ``limit_per_source`` is threaded into conversational indexed retrieval.
        """
        chat_limit = (
            CHAT_RETRIEVAL_LIMIT_PER_SOURCE
            if limit_per_source is None
            else limit_per_source
        )
        interaction = request.to_interaction_payload()
        try:
            inspection = case_workspace_reader.inspect_workspace(self.db, case_uuid)
        except CaseNotFoundError:
            return CaseInteractionResponse(
                case_uuid=case_uuid,
                status="case_not_found",
                message=f"Case not found: {case_uuid}",
                workspace_current=False,
                missing_prerequisites=[
                    WorkspaceActionPrerequisite(
                        code="case_not_found",
                        message=f"No grievance case exists for uuid {case_uuid}.",
                    )
                ],
            )

        available_actions = workspace_action_policy.evaluate_action_availability(inspection)
        if inspection.case_status in TERMINAL_CASE_STATUSES:
            return CaseInteractionResponse(
                case_uuid=case_uuid,
                status="prerequisites_not_met",
                message=(
                    f"Case is {inspection.case_status}. "
                    "Reopen the case before continuing the conversation."
                ),
                workspace_current=False,
                available_actions=available_actions,
                generate_grievance_available=False,
                missing_prerequisites=[
                    WorkspaceActionPrerequisite(
                        code="case_closed_requires_reopen",
                        message=(
                            f"Case is {inspection.case_status}. "
                            "Reopen before submitting a case interaction."
                        ),
                    )
                ],
                prior_report_version_id=inspection.latest_report_version_id,
                prior_report_version_number=inspection.latest_report_version_number,
                current_report_version_id=inspection.latest_report_version_id,
                current_report_version_number=inspection.latest_report_version_number,
            )

        has_text = bool(
            (interaction.message and interaction.message.strip())
            or (interaction.clarification and interaction.clarification.strip())
        )
        has_uploads = bool(interaction.upload_refs)
        has_facts = bool(interaction.fact_updates)
        if not has_text and not has_uploads and not has_facts:
            return CaseInteractionResponse(
                case_uuid=case_uuid,
                status="invalid_request",
                message=(
                    "Interaction requires a message, clarification, fact_updates, "
                    "or upload_refs."
                ),
                workspace_current=False,
                available_actions=available_actions,
                generate_grievance_available=self._generate_grievance_available(
                    available_actions
                ),
                missing_prerequisites=[
                    WorkspaceActionPrerequisite(
                        code="interaction_content_required",
                        message="Provide chat content or context updates.",
                    )
                ],
                prior_report_version_id=inspection.latest_report_version_id,
                prior_report_version_number=inspection.latest_report_version_number,
                current_report_version_id=inspection.latest_report_version_id,
                current_report_version_number=inspection.latest_report_version_number,
            )

        prior_version_id = inspection.latest_report_version_id
        prior_version_number = inspection.latest_report_version_number

        facts_updated = False
        if has_facts or has_text:
            from app.services.canonical_fact_service import CanonicalFactService

            texts = []
            if has_text:
                texts = [
                    interaction.message or "",
                    interaction.clarification or "",
                ]
            result = CanonicalFactService(self.db).apply_interaction_facts(
                case_uuid,
                steward_updates=interaction.fact_updates if has_facts else None,
                conversation_texts=texts,
                commit=True,
            )
            facts_updated = result.applied

        content = self._build_interaction_content(interaction)
        follow_up: dict[str, Any] | None = None
        user_message: CaseMessage | None = None
        assistant_message: CaseMessage | None = None
        ai_response_persisted = False
        retrieval_status: str | None = None
        retrieval_error = False
        memory_update_status = "not_applicable"

        if has_text:
            follow_up = FollowUpChatService.answer_follow_up(
                db=self.db,
                case_uuid=case_uuid,
                content=content,
                report_version_number=interaction.pinned_report_version,
                llm_callable=llm_callable,
                limit_per_source=chat_limit,
                images=self._assets.load_multimodal_images(
                    case_uuid,
                    list(interaction.upload_refs or []),
                ),
            )
            user_message = follow_up["user_message"]
            assistant_message = follow_up["assistant_message"]
            ai_response_persisted = True
            retrieval_status = follow_up.get("retrieval_status")
            retrieval_error = bool(follow_up.get("retrieval_error"))
            memory_update_status = str(
                follow_up.get("case_memory_update_status") or "unknown"
            )
            trigger_metadata = self._enrich_interaction_message_metadata(
                case_uuid,
                user_message,
                interaction,
                facts_updated=facts_updated,
            )
        else:
            # Context-only interaction (facts/assets): persist a steward note.
            # Does not generate analysis reports or Official Case Record events.
            user_message, trigger_metadata = self._persist_context_only_message(
                case_uuid, interaction, facts_updated=facts_updated
            )

        # Ordinary chat must not create Official Case Record noise or reports.
        timeline_summaries: list[WorkspaceTimelineEventSummary] = []

        post_inspection = case_workspace_reader.inspect_workspace(self.db, case_uuid)
        available_actions = workspace_action_policy.evaluate_action_availability(post_inspection)
        generate_available = self._generate_grievance_available(available_actions)

        analysis_update = AnalysisUpdateResult(
            steward_action_label=None,
            interaction_saved=True,
            prior_conversation_preserved=True,
            facts_updated=facts_updated,
            ai_response_persisted=ai_response_persisted,
            case_memory_update_status=memory_update_status,
            prior_report_version_id=prior_version_id,
            prior_report_version_number=prior_version_number,
            new_report_version_id=None,
            new_report_version_number=None,
            is_current_analysis=False,
            older_versions_retained=True,
            trigger_message_id=(
                user_message.id if user_message is not None else None
            ),
            trigger_metadata=trigger_metadata,
            timeline_events=timeline_summaries,
            message=(
                "Conversation saved. "
                + (
                    "Case Memory updated. "
                    if memory_update_status == "updated"
                    else "Case Memory update did not complete. "
                    if memory_update_status in {"projection_failed", "failed"}
                    else ""
                )
                + "No analysis report was generated."
            ),
        )

        ai_answer = None
        answer_type = None
        citations: list[dict[str, Any]] = []
        disclosures: list[str] = []
        facts_needed: list[str] = []
        if follow_up is not None:
            ai_answer = follow_up["answer"]
            answer_type = follow_up["answer_type"]
            citations = list(follow_up.get("citations") or [])
            disclosures = list(follow_up.get("disclosures") or [])
            facts_needed = list(follow_up.get("facts_needed") or [])

        return CaseInteractionResponse(
            case_uuid=case_uuid,
            status="completed",
            message=analysis_update.message,
            workspace_current=True,
            user_message=self._message_summary(user_message),
            assistant_message=self._message_summary(assistant_message),
            ai_answer=ai_answer,
            answer_type=answer_type,
            citations=citations,
            disclosures=disclosures,
            facts_needed=facts_needed,
            retrieval_status=retrieval_status,
            retrieval_error=retrieval_error,
            case_memory_update_status=memory_update_status,
            prior_report_version_id=prior_version_id,
            prior_report_version_number=prior_version_number,
            current_report_version_id=post_inspection.latest_report_version_id,
            current_report_version_number=post_inspection.latest_report_version_number,
            analysis_update=analysis_update,
            available_actions=available_actions,
            generate_grievance_available=generate_available,
            timeline_events=timeline_summaries,
            grievance_draft_created=False,
            generation_snapshot_persisted=False,
            export_attempted=False,
            analysis_versions_created=0,
        )


    @staticmethod
    def _build_interaction_content(interaction: WorkspaceInteractionPayload) -> str:
        parts: list[str] = []
        if interaction.message and interaction.message.strip():
            parts.append(interaction.message.strip())
        if interaction.clarification and interaction.clarification.strip():
            parts.append(f"Clarification: {interaction.clarification.strip()}")
        return "\n\n".join(parts)


    def _enrich_interaction_message_metadata(
        self,
        case_uuid: str,
        user_message: CaseMessage,
        interaction: WorkspaceInteractionPayload,
        *,
        facts_updated: bool,
    ) -> dict:
        """Attach asset/fact/workflow metadata to the persisted steward message."""
        meta = dict(user_message.message_metadata or {})
        meta.update(
            {
                "intent": CASE_INTERACTION_INTENT,
                "trigger": CASE_INTERACTION_TRIGGER,
                "workflow": "ai_first_case_interaction",
                "source": interaction.source,
                "analysis_auto_refreshed": False,
            }
        )
        if interaction.clarification and interaction.clarification.strip():
            meta["clarification"] = interaction.clarification.strip()
        if interaction.upload_refs:
            meta["upload_refs"] = list(interaction.upload_refs)
            resolved = self._assets.resolve_upload_refs_for_context(
                case_uuid,
                list(interaction.upload_refs),
            )
            meta["uploaded_files"] = resolved
            meta["case_asset_uuids"] = [
                item["asset_uuid"] for item in resolved if item.get("asset_uuid")
            ]
        if interaction.fact_updates:
            meta["fact_updates"] = dict(interaction.fact_updates)
            meta["facts_updated"] = facts_updated
        if interaction.pinned_report_version is not None:
            meta["pinned_report_version"] = interaction.pinned_report_version

        user_message.message_metadata = meta
        self.db.add(user_message)
        self.db.commit()
        self.db.refresh(user_message)
        return meta


    def _persist_context_only_message(
        self,
        case_uuid: str,
        interaction: WorkspaceInteractionPayload,
        *,
        facts_updated: bool,
    ) -> tuple[CaseMessage, dict]:
        if facts_updated and interaction.upload_refs:
            content = "Context updated via case interaction (facts and asset refs)."
        elif facts_updated:
            content = "Known facts updated via case interaction."
        else:
            content = "Asset references added via case interaction."

        trigger_metadata: dict = {
            "intent": CASE_INTERACTION_INTENT,
            "trigger": CASE_INTERACTION_TRIGGER,
            "workflow": "ai_first_case_interaction",
            "source": interaction.source,
            "analysis_auto_refreshed": False,
        }
        if interaction.upload_refs:
            trigger_metadata["upload_refs"] = list(interaction.upload_refs)
            resolved = self._assets.resolve_upload_refs_for_context(
                case_uuid, list(interaction.upload_refs)
            )
            trigger_metadata["uploaded_files"] = resolved
            trigger_metadata["case_asset_uuids"] = [
                item["asset_uuid"] for item in resolved if item.get("asset_uuid")
            ]
        if interaction.fact_updates:
            trigger_metadata["fact_updates"] = dict(interaction.fact_updates)
            trigger_metadata["facts_updated"] = facts_updated

        message = case_message_commands.add_message(
            db=self.db,
            case_uuid=case_uuid,
            role="user",
            content=content,
            metadata=trigger_metadata,
        )
        return message, trigger_metadata


    @staticmethod
    def _message_summary(
        message: CaseMessage | None,
    ) -> CaseInteractionMessageSummary | None:
        if message is None:
            return None
        return CaseInteractionMessageSummary(
            id=message.id,
            role=message.role,
            content=message.content,
            metadata=message.message_metadata,
            created_at=message.created_at,
        )


    @staticmethod
    def _generate_grievance_available(
        available_actions: list[WorkspaceActionAvailability],
    ) -> bool:
        for action in available_actions:
            if action.action == "generate_grievance":
                return bool(action.available)
        return False
