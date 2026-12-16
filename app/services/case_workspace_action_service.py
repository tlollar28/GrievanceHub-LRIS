"""Explicit workspace generation actions and the legacy analysis-refresh command.

Generate operations return temporary previews. Official persistence belongs to
CaseSavedArtifactService. Normal conversation is owned by CaseInteractionService.
"""

from __future__ import annotations

from app.services import case_analysis_preview, case_message_commands
from app.services import case_workspace_reader

from sqlalchemy.orm import Session

from app.database.models import CaseMessage
from app.schemas.case_step_progression_schema import (
    CaseTimelineEvent,
    CaseTimelineEventReferences,
    StepType,
)
from app.schemas.case_workspace_action_schema import AnalysisUpdateResult, GrievanceGenerationResult, WorkspaceActionPrerequisite, WorkspaceActionRequest, WorkspaceActionResponse, WorkspaceActionType, WorkspaceInteractionPayload, WorkspaceTimelineEventSummary
from app.services.case_contracts import CaseNotFoundError, TERMINAL_CASE_STATUSES
from app.services import workspace_action_policy
from app.services.case_asset_service import CaseAssetService
from app.services.case_step_progression_persistence_service import (
    CaseStepProgressionPersistenceService,
)
from app.services.case_step_progression_errors import (
    CaseStepNotFoundError,
    CaseStepProgressionNotFoundError,
)
from app.services.case_step_progression_rules import get_step_template_availability
from app.services.grievance_generation_service import GrievanceGenerationService
from app.services.grievance_pdf_export_service import GrievancePdfExportService
from app.services.grievance_template_registry import get_grievance_template_by_id

# Internal compatibility markers (not steward UI button labels).
INTERNAL_SAVE_AND_UPDATE_ACTION = "save_and_update_analysis"
UPDATE_ANALYSIS_INTENT = "update_analysis"  # compatibility metadata
UPDATE_ANALYSIS_TRIGGER = "update_analysis"  # compatibility metadata


class CaseWorkspaceActionService:
    """Orchestration boundary for explicit Generate actions.

    - ``generate_analysis_report``: temporary analysis preview
    - ``generate_grievance``: temporary editable grievance draft
    - ``save_and_update_analysis``: internal/compatibility analysis refresh
    """


    def __init__(self, db: Session) -> None:
        self.db = db
        self._progression = CaseStepProgressionPersistenceService(db)
        self._assets = CaseAssetService(db)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def execute_action(
        self,
        case_uuid: str,
        request: WorkspaceActionRequest,
    ) -> WorkspaceActionResponse:
        """Validate and dispatch generation or compatibility refresh actions."""
        if request.action == "save_and_update_analysis":
            return self.save_and_update_analysis(case_uuid, request.interaction)
        if request.action == "generate_analysis_report":
            return self.generate_analysis_report(case_uuid, request.interaction)
        if request.action == "generate_grievance":
            return self.generate_grievance(case_uuid, request.interaction)
        return WorkspaceActionResponse(
            case_uuid=case_uuid,
            action=request.action,
            status="invalid_request",
            message=f"Unsupported workspace action: {request.action}",
            missing_prerequisites=[
                WorkspaceActionPrerequisite(
                    code="action_not_implemented_in_w1",
                    message=f"Unknown action '{request.action}'.",
                )
            ],
            interaction_accepted_for_later_phases=request.interaction is not None,
        )


    def generate_analysis_report(
        self,
        case_uuid: str,
        interaction: WorkspaceInteractionPayload | None = None,
        *,
        limit_per_source: int = 8,
    ) -> WorkspaceActionResponse:
        """Generate a temporary analysis preview for steward review.

        Successful generation stores a server-owned preview in Case Memory.
        It does not create an official report version, saved artifact, or
        Official Case Record event; those are created by the Save workflow.
        """
        try:
            inspection = case_workspace_reader.inspect_workspace(self.db, case_uuid)
        except CaseNotFoundError:
            return self._case_not_found_response(
                case_uuid, "generate_analysis_report", interaction
            )

        available_actions = workspace_action_policy.evaluate_action_availability(inspection)
        if inspection.case_status in TERMINAL_CASE_STATUSES:
            return WorkspaceActionResponse(
                case_uuid=case_uuid,
                action="generate_analysis_report",
                status="prerequisites_not_met",
                message=(
                    f"Case is {inspection.case_status}. "
                    "Reopen before generating an analysis report."
                ),
                steward_action_label="Generate Analysis Report",
                available_actions=available_actions,
                missing_prerequisites=[
                    WorkspaceActionPrerequisite(
                        code="case_closed_requires_reopen",
                        message=f"Case is {inspection.case_status}.",
                    )
                ],
                prior_report_version_id=inspection.latest_report_version_id,
                prior_report_version_number=inspection.latest_report_version_number,
                current_report_version_id=inspection.latest_report_version_id,
                current_report_version_number=inspection.latest_report_version_number,
            )

        prior_version_id = inspection.latest_report_version_id
        prior_version_number = inspection.latest_report_version_number
        preview = case_analysis_preview.build_analysis_report_preview(
            self.db,
            case_uuid,
            limit_per_source=limit_per_source,
        )
        analysis_update = AnalysisUpdateResult(
            steward_action_label="Generate Analysis Report",
            interaction_saved=False,
            prior_conversation_preserved=True,
            facts_updated=False,
            ai_response_persisted=False,
            prior_report_version_id=prior_version_id,
            prior_report_version_number=prior_version_number,
            new_report_version_id=None,
            new_report_version_number=None,
            is_current_analysis=False,
            older_versions_retained=True,
            message=(
                "Temporary analysis preview ready for read-only review. "
                "Save creates the next Analysis Report version and artifact. "
                "Cancel discards this preview with no version, artifact, or "
                "Official Case Record event."
            ),
        )
        return WorkspaceActionResponse(
            case_uuid=case_uuid,
            action="generate_analysis_report",
            status="completed",
            message=analysis_update.message,
            steward_action_label="Generate Analysis Report",
            available_actions=available_actions,
            prior_report_version_id=prior_version_id,
            prior_report_version_number=prior_version_number,
            current_report_version_id=prior_version_id,
            current_report_version_number=prior_version_number,
            analysis_update=analysis_update,
            analysis_preview_ready=True,
            analysis_editable=False,
            analysis_preview=preview,
            official_artifact_created=False,
            interaction_accepted_for_later_phases=interaction is not None,
        )

    def save_and_update_analysis(
        self,
        case_uuid: str,
        interaction: WorkspaceInteractionPayload | None = None,
        *,
        limit_per_source: int = 8,
    ) -> WorkspaceActionResponse:
        """Compatibility analysis refresh (internal; not a steward UI button).

        Prefer explicit ``generate_analysis_report`` / POST /reports/generate.
        Reuses the same ``generate_report_version`` primitive — no duplicate pipeline.
        """
        try:
            inspection = case_workspace_reader.inspect_workspace(self.db, case_uuid)
        except CaseNotFoundError:
            return self._case_not_found_response(
                case_uuid, "save_and_update_analysis", interaction
            )

        available_actions = workspace_action_policy.evaluate_action_availability(inspection)
        save_availability = next(
            a for a in available_actions if a.action == "save_and_update_analysis"
        )

        if not save_availability.available:
            return WorkspaceActionResponse(
                case_uuid=case_uuid,
                action="save_and_update_analysis",
                status="prerequisites_not_met",
                message=save_availability.reason
                or "Analysis refresh prerequisites not met.",
                steward_action_label=None,
                available_actions=available_actions,
                missing_prerequisites=list(save_availability.missing_prerequisites),
                prior_report_version_id=inspection.latest_report_version_id,
                prior_report_version_number=inspection.latest_report_version_number,
                analysis_update=AnalysisUpdateResult(
                    message=(
                        "Analysis refresh blocked: case must be open or reopened."
                    ),
                ),
                interaction_accepted_for_later_phases=interaction is not None,
            )

        prior_version_id = inspection.latest_report_version_id
        prior_version_number = inspection.latest_report_version_number

        trigger_message, interaction_saved, facts_updated, trigger_metadata = (
            self._persist_interaction(case_uuid, interaction)
        )

        timeline_summaries: list[WorkspaceTimelineEventSummary] = []
        if interaction_saved or facts_updated:
            context_event = self._append_timeline_safe(
                case_uuid,
                event_type="context_saved",
                title="Context saved",
                step_type=inspection.current_step_type,
                details="Steward context saved via compatibility analysis refresh.",
                references=CaseTimelineEventReferences(
                    follow_up_message_ids=(
                        [trigger_message.id] if trigger_message is not None else []
                    ),
                    upload_refs=list(interaction.upload_refs) if interaction else [],
                ),
            )
            if context_event is not None:
                timeline_summaries.append(
                    self._timeline_summary(
                        context_event,
                        report_version_id=None,
                        report_version_number=None,
                    )
                )

        preview = case_analysis_preview.generate_report_version(
            db=self.db, case_uuid=case_uuid, limit_per_source=limit_per_source,
        )

        analysis_update = AnalysisUpdateResult(
            steward_action_label=None,
            interaction_saved=interaction_saved,
            prior_conversation_preserved=True,
            facts_updated=facts_updated,
            ai_response_persisted=False,
            prior_report_version_id=prior_version_id,
            prior_report_version_number=prior_version_number,
            new_report_version_id=None,
            new_report_version_number=None,
            is_current_analysis=False,
            older_versions_retained=True,
            trigger_message_id=(
                trigger_message.id if trigger_message is not None else None
            ),
            trigger_metadata=trigger_metadata,
            timeline_events=timeline_summaries,
            message="Temporary analysis refreshed. Review and Save to create an official version.",
        )

        return WorkspaceActionResponse(
            case_uuid=case_uuid,
            action="save_and_update_analysis",
            status="completed",
            message=analysis_update.message,
            steward_action_label=None,
            available_actions=available_actions,
            prior_report_version_id=prior_version_id,
            prior_report_version_number=prior_version_number,
            current_report_version_id=prior_version_id,
            current_report_version_number=prior_version_number,
            analysis_update=analysis_update,
            analysis_preview=preview,
            analysis_preview_ready=True,
            grievance_generation=None,
            timeline_events=timeline_summaries,
            interaction_accepted_for_later_phases=interaction is not None,
        )

    def generate_grievance(
        self,
        case_uuid: str,
        interaction: WorkspaceInteractionPayload | None = None,
    ) -> WorkspaceActionResponse:
        """Generate an editable grievance draft preview from current case context.

        Does not create an official artifact until the steward Saves.
        Step 1 and Step 2 values are built against their registered official
        AcroForm templates for review/edit and Save / Save and Print.
        """
        try:
            inspection = case_workspace_reader.inspect_workspace(self.db, case_uuid)
        except CaseNotFoundError:
            return self._case_not_found_response(
                case_uuid, "generate_grievance", interaction
            )

        available_actions = workspace_action_policy.evaluate_action_availability(inspection)
        gen_availability = next(
            a for a in available_actions if a.action == "generate_grievance"
        )
        if not gen_availability.available:
            return WorkspaceActionResponse(
                case_uuid=case_uuid,
                action="generate_grievance",
                status="prerequisites_not_met",
                message=gen_availability.reason
                or "Generate Grievance prerequisites not met.",
                steward_action_label="Generate Grievance",
                available_actions=available_actions,
                missing_prerequisites=list(gen_availability.missing_prerequisites),
                prior_report_version_id=inspection.latest_report_version_id,
                prior_report_version_number=inspection.latest_report_version_number,
                current_report_version_id=inspection.latest_report_version_id,
                current_report_version_number=inspection.latest_report_version_number,
                grievance_generation=GrievanceGenerationResult(
                    step_type=inspection.current_step_type,
                    template_id=inspection.template_id,
                    draft_created=False,
                    editable=True,
                    official_artifact_created=False,
                    message=gen_availability.reason
                    or "Generate Grievance prerequisites not met.",
                ),
            )

        step_type = inspection.current_step_type or "step_1_initial"
        template_id = inspection.template_id
        if template_id is None and step_type in {"step_1_initial", "step_2_appeal"}:
            template_id = get_step_template_availability(step_type).template_id

        if (
            template_id is None
            or step_type not in {"step_1_initial", "step_2_appeal"}
        ):
            return WorkspaceActionResponse(
                case_uuid=case_uuid,
                action="generate_grievance",
                status="prerequisites_not_met",
                message="Only Step 1 and Step 2 grievance generation is supported.",
                steward_action_label="Generate Grievance",
                available_actions=available_actions,
                missing_prerequisites=[
                    WorkspaceActionPrerequisite(
                        code="supported_grievance_step_required",
                        message=(
                            "Generate Grievance is available only for Step 1 "
                            "and Step 2."
                        ),
                    )
                ],
                grievance_generation=GrievanceGenerationResult(
                    step_type=inspection.current_step_type,
                    template_id=template_id,
                    draft_created=False,
                    editable=False,
                    official_artifact_created=False,
                    message="Only Step 1 and Step 2 grievance generation is supported.",
                ),
            )

        template_id = GrievancePdfExportService.resolve_template_id(template_id)
        generated = GrievanceGenerationService(self.db).generate(
            case_uuid,
            step_type=step_type,
            template_id=template_id,
        )
        return WorkspaceActionResponse(
            case_uuid=case_uuid,
            action="generate_grievance",
            status="completed",
            message=(
                "Temporary editable grievance draft ready for review. "
                "Save creates the first grievance artifact/version. "
                "Cancel discards this draft with no artifact, version, or "
                "Official Case Record event."
            ),
            steward_action_label="Generate Grievance",
            available_actions=available_actions,
            prior_report_version_id=inspection.latest_report_version_id,
            prior_report_version_number=inspection.latest_report_version_number,
            current_report_version_id=inspection.latest_report_version_id,
            current_report_version_number=inspection.latest_report_version_number,
            grievance_draft_created=True,
            grievance_generation=GrievanceGenerationResult(
                step_type=generated.step_type,  # type: ignore[arg-type]
                template_id=generated.template_id,
                template_version=get_grievance_template_by_id(generated.template_id).template_version,
                draft_status=generated.draft_status,
                editable=True,
                field_values=generated.field_values,
                generation_mode=generated.generation_mode,
                context_sources=list(generated.context_sources),
                official_artifact_created=False,
                draft_created=True,
                message=(
                    "Temporary editable draft only — not persisted until Save."
                ),
            ),
            interaction_accepted_for_later_phases=interaction is not None,
        )


    # ------------------------------------------------------------------
    # Interaction helpers
    # ------------------------------------------------------------------

    def _merge_fact_updates(
        self,
        case_uuid: str,
        interaction: WorkspaceInteractionPayload,
    ) -> bool:
        if not interaction.fact_updates:
            return False
        from app.services.canonical_fact_service import CanonicalFactService

        result = CanonicalFactService(self.db).apply_steward_updates(
            case_uuid,
            interaction.fact_updates,
            commit=True,
        )
        return result.applied


    # ------------------------------------------------------------------
    # Compatibility interaction persistence (save_and_update_analysis)
    # ------------------------------------------------------------------

    def _persist_interaction(
        self,
        case_uuid: str,
        interaction: WorkspaceInteractionPayload | None,
    ) -> tuple[CaseMessage | None, bool, bool, dict | None]:
        """Persist optional interaction for compatibility analysis refresh."""
        if interaction is None:
            return None, False, False, None

        has_text = bool(
            (interaction.message and interaction.message.strip())
            or (interaction.clarification and interaction.clarification.strip())
        )
        has_uploads = bool(interaction.upload_refs)
        has_facts = bool(interaction.fact_updates)

        if not has_text and not has_uploads and not has_facts:
            return None, False, False, None

        facts_updated = False
        if has_facts and interaction.fact_updates is not None:
            facts_updated = self._merge_fact_updates(case_uuid, interaction)

        content_parts: list[str] = []
        if interaction.message and interaction.message.strip():
            content_parts.append(interaction.message.strip())
        if interaction.clarification and interaction.clarification.strip():
            content_parts.append(
                f"Clarification: {interaction.clarification.strip()}"
            )
        if not content_parts:
            if has_facts and has_uploads:
                content_parts.append(
                    "Context updated via compatibility analysis refresh "
                    "(facts and upload refs)."
                )
            elif has_facts:
                content_parts.append(
                    "Known facts updated via compatibility analysis refresh."
                )
            else:
                content_parts.append(
                    "Upload references added via compatibility analysis refresh."
                )

        trigger_metadata: dict = {
            "intent": UPDATE_ANALYSIS_INTENT,
            "action": INTERNAL_SAVE_AND_UPDATE_ACTION,
            "source": interaction.source,
            "trigger": UPDATE_ANALYSIS_TRIGGER,
            "compatibility_path": True,
        }
        if interaction.clarification and interaction.clarification.strip():
            trigger_metadata["clarification"] = interaction.clarification.strip()
        if interaction.upload_refs:
            trigger_metadata["upload_refs"] = list(interaction.upload_refs)
            resolved = self._assets.resolve_upload_refs_for_context(
                case_uuid, list(interaction.upload_refs)
            )
            trigger_metadata["uploaded_files"] = resolved
            trigger_metadata["case_asset_uuids"] = [
                item["asset_uuid"]
                for item in resolved
                if item.get("asset_uuid")
            ]
        if interaction.fact_updates:
            trigger_metadata["fact_updates"] = dict(interaction.fact_updates)
        if interaction.pinned_report_version is not None:
            trigger_metadata["pinned_report_version"] = (
                interaction.pinned_report_version
            )

        message = case_message_commands.add_message(
            db=self.db,
            case_uuid=case_uuid,
            role="user",
            content="\n\n".join(content_parts),
            metadata=trigger_metadata,
        )
        return message, True, facts_updated, trigger_metadata

    def _append_timeline_safe(
        self,
        case_uuid: str,
        *,
        event_type: str,
        title: str,
        step_type: StepType | None,
        details: str | None,
        references: CaseTimelineEventReferences,
    ) -> CaseTimelineEvent | None:
        """Append a timeline event; return None if the case or step is missing."""
        try:
            return self._progression.add_timeline_event(
                case_uuid,
                event_type=event_type,  # type: ignore[arg-type]
                title=title,
                step_type=step_type,
                details=details,
                references=references,
            )
        except (CaseStepProgressionNotFoundError, CaseStepNotFoundError):
            return None

    @staticmethod
    def _timeline_summary(
        event: CaseTimelineEvent,
        *,
        report_version_id: int | None,
        report_version_number: int | None,
    ) -> WorkspaceTimelineEventSummary:
        return WorkspaceTimelineEventSummary(
            event_id=event.event_id,
            event_type=event.event_type,
            title=event.title,
            event_timestamp=event.event_timestamp,
            report_version_id=report_version_id
            or event.references.report_version_id,
            report_version_number=report_version_number
            or event.references.report_version_number,
        )


    @staticmethod
    def _case_not_found_response(
        case_uuid: str,
        action: WorkspaceActionType,
        interaction: WorkspaceInteractionPayload | None,
    ) -> WorkspaceActionResponse:
        return WorkspaceActionResponse(
            case_uuid=case_uuid,
            action=action,
            status="case_not_found",
            message=f"Case not found: {case_uuid}",
            steward_action_label=(
                "Generate Grievance"
                if action == "generate_grievance"
                else "Generate Analysis Report"
                if action == "generate_analysis_report"
                else None
            ),
            missing_prerequisites=[
                WorkspaceActionPrerequisite(
                    code="case_not_found",
                    message=f"No grievance case exists for uuid {case_uuid}.",
                )
            ],
            interaction_accepted_for_later_phases=interaction is not None,
        )
