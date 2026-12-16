"""Workspace prerequisite projections shared by reads and command admission.

Lifecycle transitions remain owned by CaseLifecycleService; this module only
projects domain state into the existing workspace response contract.
"""
from __future__ import annotations
from dataclasses import dataclass
from app.database.models import GrievanceCase, CaseReportVersion
from app.schemas.case_step_progression_schema import StepType
from app.schemas.case_workspace_action_schema import WorkspaceActionAvailability, WorkspaceActionPrerequisite
from app.services.case_step_progression_rules import get_step_template_availability
from app.services.case_contracts import TERMINAL_CASE_STATUSES
from app.schemas.steward_workflow_schema import LifecycleActionAvailability


def lifecycle_action_availability(case_status: str, progression_state) -> list[dict]:
    """Read-side hints only; locked commands recheck mutation prerequisites."""
    active = case_status == "open"
    step = progression_state.current_step_type if progression_state else "step_1_initial"
    supported = step in {"step_1_initial", "step_2_appeal"}
    existing_step_2 = progression_state and any(
        item.step_type == "step_2_appeal" for item in progression_state.steps
    )
    rules = {
        "outcome": (active and supported, "An open case with a supported current step is required."),
        "appeal": (active and step == "step_1_initial" and not existing_step_2,
                   "An open Step 1 case without an existing Step 2 is required."),
        "close": (active, "Reopen the case before changing its terminal status."),
        "settle": (active, "Reopen the case before changing its terminal status."),
        "archive": (active, "Reopen the case before changing its terminal status."),
        "reopen": (case_status in TERMINAL_CASE_STATUSES, "Only a closed, settled, or archived case can be reopened."),
    }
    return [LifecycleActionAvailability(action=action, available=bool(allowed),
            reason="Available." if allowed else reason).model_dump()
            for action, (allowed, reason) in rules.items()]

@dataclass
class WorkspaceInspection:
    """Internal snapshot of case workspace prerequisites."""

    case: GrievanceCase
    has_analysis_report: bool
    latest_report_version_id: int | None
    latest_report_version_number: int | None
    has_step_progression: bool
    current_step_type: StepType | None
    template_id: str | None
    template_availability_status: str | None
    template_available: bool
    case_status: str



def evaluate_action_availability(
    inspection: WorkspaceInspection,
) -> list[WorkspaceActionAvailability]:
    """Compute availability for workspace actions from case state."""
    return [
        availability_save_and_update(inspection),
        availability_generate_analysis(inspection),
        availability_generate_grievance(inspection),
    ]


def availability_generate_analysis(
    inspection: WorkspaceInspection,
) -> WorkspaceActionAvailability:
    missing: list[WorkspaceActionPrerequisite] = []
    if inspection.case_status in TERMINAL_CASE_STATUSES:
        missing.append(
            WorkspaceActionPrerequisite(
                code="case_closed_requires_reopen",
                message=(
                    f"Case is {inspection.case_status}. "
                    "Reopen before generating an analysis report."
                ),
            )
        )
    available = len(missing) == 0
    return WorkspaceActionAvailability(
        action="generate_analysis_report",
        available=available,
        steward_visible=True,
        reason=(
            "Generate Analysis Report is available from current case context."
            if available
            else "Case must be open or reopened."
        ),
        missing_prerequisites=missing,
        current_step_type=inspection.current_step_type,
        template_id=inspection.template_id,
        template_availability=inspection.template_availability_status,  # type: ignore[arg-type]
    )


def availability_save_and_update(
    inspection: WorkspaceInspection,
) -> WorkspaceActionAvailability:
    """Internal compatibility analysis refresh — not steward-visible."""
    missing: list[WorkspaceActionPrerequisite] = []
    if inspection.case_status in TERMINAL_CASE_STATUSES:
        missing.append(
            WorkspaceActionPrerequisite(
                code="case_closed_requires_reopen",
                message=(
                    f"Case is {inspection.case_status}. Reopen the case before "
                    "continuing case interactions."
                ),
            )
        )
        return WorkspaceActionAvailability(
            action="save_and_update_analysis",
            available=False,
            steward_visible=False,
            reason=f"Case is {inspection.case_status}; reopen required.",
            missing_prerequisites=missing,
            current_step_type=inspection.current_step_type,
            template_id=inspection.template_id,
            template_availability=inspection.template_availability_status,  # type: ignore[arg-type]
        )

    return WorkspaceActionAvailability(
        action="save_and_update_analysis",
        available=True,
        steward_visible=False,
        reason=(
            "Internal/compatibility analysis refresh available. "
            "Steward chat should use POST /cases/{case_uuid}/interactions; "
            "do not render a separate analysis-refresh button."
        ),
        current_step_type=inspection.current_step_type,
        template_id=inspection.template_id,
        template_availability=inspection.template_availability_status,  # type: ignore[arg-type]
    )


def availability_generate_grievance(
    inspection: WorkspaceInspection,
) -> WorkspaceActionAvailability:
    """Generate Grievance: independent of analysis report; Step 1-first drafts OK."""
    missing: list[WorkspaceActionPrerequisite] = []

    if inspection.case_status in TERMINAL_CASE_STATUSES:
        missing.append(
            WorkspaceActionPrerequisite(
                code="case_closed_requires_reopen",
                message=(
                    f"Case is {inspection.case_status}. "
                    "Reopen before generating a grievance."
                ),
            )
        )

    if not inspection.has_step_progression:
        missing.append(
            WorkspaceActionPrerequisite(
                code="step_progression_required",
                message=(
                    "Generate Grievance requires initialized step progression."
                ),
            )
        )

    step_type = inspection.current_step_type
    template_status = inspection.template_availability_status
    fallback_template = (
        get_step_template_availability(step_type)
        if step_type is not None
        else None
    )
    template_id = inspection.template_id or (
        fallback_template.template_id if fallback_template else None
    )

    if step_type not in {"step_1_initial", "step_2_appeal"}:
        missing.append(
            WorkspaceActionPrerequisite(
                code="supported_grievance_step_required",
                message=(
                    "Generate Grievance is supported only for Step 1 and Step 2."
                ),
                details={"step_type": step_type},
            )
        )

    available = len(missing) == 0
    if available:
        reason = (
            "Generate Grievance is available from current case context "
            "(analysis report not required). Editable draft review is supported; "
            "official Step 1 and Step 2 PDF filling is available."
        )
    else:
        reason = "One or more Generate Grievance prerequisites are missing."

    return WorkspaceActionAvailability(
        action="generate_grievance",
        available=available,
        steward_visible=True,
        reason=reason,
        missing_prerequisites=missing,
        current_step_type=step_type,
        template_id=template_id,
        template_availability=template_status,  # type: ignore[arg-type]
    )


def build_inspection_from_loaded(
    case: GrievanceCase,
    *,
    progression_state=None,
) -> WorkspaceInspection:
    """Build inspection from already-loaded case/progression (no extra case load)."""
    versions = sorted(
        getattr(case, "report_versions", None) or [],
        key=lambda v: v.version_number,
    )
    latest: CaseReportVersion | None = versions[-1] if versions else None

    current_step_type: StepType | None = None
    template_id: str | None = None
    template_status: str | None = None
    template_available = False
    has_progression = progression_state is not None

    if progression_state is not None:
        current_step_type = progression_state.current_step_type
        availability = get_step_template_availability(current_step_type)
        template_id = availability.template_id
        template_status = availability.availability_status
        template_available = availability.template_available

    return WorkspaceInspection(
        case=case,
        has_analysis_report=latest is not None,
        latest_report_version_id=latest.id if latest else None,
        latest_report_version_number=latest.version_number if latest else None,
        has_step_progression=has_progression,
        current_step_type=current_step_type,
        template_id=template_id,
        template_availability_status=template_status,
        template_available=template_available,
        case_status=str(case.status or "open"),
    )
