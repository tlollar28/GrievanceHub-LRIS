from app.schemas.steward_workflow_schema import (StewardWorkspaceResponse, LifecycleResponse, ReopenWorkflowResponse, OutcomeResponse, CaseMessagesResponse)
from app.services import case_outcome_command
from app.services.case_artifact_reader import CaseArtifactReader
from app.services.case_interaction_service import CaseInteractionService
from app.services import case_analysis_preview, case_message_commands, case_workspace_reader
from app.services import case_context_values, case_repository
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.settings import get_settings

from app.database.session import get_db
from app.services.case_contracts import CaseDeletionError, CaseNotFoundError, CaseReportRequiredError, ReportVersionNotFoundError
from app.services.case_contracts import CONVERSATION_HISTORY_DEFAULT_LIMIT
from app.services.case_service import CaseService
from app.services.case_asset_service import (
    CaseAssetCategoryNotExecutableError,
    CaseAssetDuplicateError,
    CaseAssetNotFoundError,
    CaseAssetService,
    CaseAssetValidationError,
)
from app.services.media_validation import MediaValidationError, validate_case_photo
from app.services.case_saved_artifact_service import (
    CaseSavedArtifactNotFoundError,
    CaseSavedArtifactService,
    CaseSavedArtifactClosedError,
    CaseSavedArtifactValidationError,
    ArtifactOperationConflict,
)
from app.services.follow_up_chat_service import FollowUpChatService
from app.services.saved_case_service import SavedCaseService
from app.schemas.saved_case_schema import (
    OpenCaseRequest,
    ReopenCaseRequest,
    SavedCaseStatusFilter,
)
from app.schemas.case_asset_schema import (
    CaseAssetCategory,
    CaseAssetListApiResponse,
    CaseAssetResponseMetadata,
    CaseAssetUploadApiResponse,
)
from app.schemas.case_memory_schema import (
    CaseCloseRequest,
    CaseSettleRequest,
    RecordStepOutcomeRequest,
)
from app.schemas.case_saved_artifact_schema import (
    SaveAndPrintGrievanceRequest,
    SaveAndPrintReportRequest,
)
from app.schemas.case_step_progression_schema import StepType
from app.schemas.case_workspace_action_schema import (
    CaseInteractionRequest,
    CaseInteractionResponse,
    WorkspaceActionRequest,
    WorkspaceActionResponse,
)
from app.services.case_memory_service import CaseMemoryService
from app.services.case_domain_event_service import CaseDomainEventService
from app.services.case_history_context_service import CaseHistoryContextService
from app.services.case_workflow_service import (
    CaseWorkflowConflict,
    CaseWorkflowError,
    CaseWorkflowService,
)
from app.services.case_lifecycle_service import (
    CaseLifecycleService,
    CaseLifecycleTransitionError,
)
from app.services.case_step_progression_errors import (
    CaseStepNotFoundError,
    CaseStepProgressionError,
)
from app.services.case_step_progression_persistence_service import (
    CaseStepProgressionPersistenceService,
)
from app.services.case_workspace_action_service import CaseWorkspaceActionService
from app.services.report_export_service import NoReportVersionError
from app.schemas.case_workflow_schema import WorkflowTransitionInput


router = APIRouter(
    prefix="/cases",
    tags=["Cases"],
)


class CreateCaseRequest(BaseModel):
    question: str = Field(..., min_length=1)
    user_name: str | None = None
    local_number: str | None = None
    known_facts: dict | None = None
    limit_per_source: int = 8


class AddMessageRequest(BaseModel):
    role: Literal["user"]
    content: str = Field(..., min_length=1)
    metadata: dict | None = None
    limit_per_source: int = 8


class UpdateFactsRequest(BaseModel):
    known_facts: dict


class UpdateCaseNumberRequest(BaseModel):
    case_number: str | None = Field(default=None, max_length=120)


class UpdateStatusRequest(BaseModel):
    status: Literal["open", "closed", "settled", "archived"]
    reason: str | None = None


class CompareArtifactsRequest(BaseModel):
    left_artifact_uuid: str | None = None
    right_artifact_uuid: str | None = None
    artifact_type: Literal["analysis_report", "grievance_form"] | None = None
    left_version: int | None = None
    right_version: int | None = None


class RegenerateReportRequest(BaseModel):
    report_version_number: int | None = Field(default=None, ge=1)
    limit_per_source: int = 8


class FollowUpRequest(BaseModel):
    content: str = Field(..., min_length=1)
    report_version: int | None = None


def _serialize_message(message) -> dict:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "metadata": message.message_metadata,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


def _serialize_report_version(version, include_report: bool = True) -> dict:
    payload = {
        "id": version.id,
        "version_number": version.version_number,
        "trigger_message_id": version.trigger_message_id,
        "created_at": version.created_at.isoformat() if version.created_at else None,
        "retrieval_gaps": getattr(version, "retrieval_gaps", None),
        "source_coverage_audit": getattr(version, "source_coverage_audit", None),
        "report_summary": getattr(version, "report_summary", None),
    }
    if include_report:
        payload["report_data"] = version.report_data
        payload["ranked_authorities"] = version.ranked_authorities
        payload["issue_analysis"] = version.issue_analysis
        payload["evidence_items"] = version.evidence_items
    return payload


def _serialize_case_summary(case) -> dict:
    return case_context_values.serialize_case_list_summary(case)


def _serialize_case_detail(case) -> dict:
    versions = sorted(case.report_versions, key=lambda v: v.version_number)
    latest = versions[-1] if versions else None
    return {
        **_serialize_case_summary(case),
        "messages": [_serialize_message(m) for m in sorted(case.messages, key=lambda m: m.created_at)],
        "latest_report": _serialize_report_version(latest) if latest else None,
        "report_versions": [
            _serialize_report_version(v, include_report=False) for v in versions
        ],
    }


@router.post("/")
def create_case(payload: CreateCaseRequest, db: Session = Depends(get_db)):
    case = CaseService.create_case(
        db=db,
        question=payload.question,
        user_name=payload.user_name,
        local_number=payload.local_number,
        known_facts=payload.known_facts,
    )
    # Create the case without automatically generating an analysis report.
    case = case_repository.get_case(db, case.case_uuid)
    return {
        "case": _serialize_case_detail(case),
        "report_version": None,
    }


@router.get("/")
def list_cases(status: str | None = None, db: Session = Depends(get_db)):
    cases = case_repository.list_cases(db, status=status)
    return {
        "count": len(cases),
        "cases": [_serialize_case_summary(case) for case in cases],
    }


@router.get("/saved")
def list_saved_cases(
    status: SavedCaseStatusFilter = "all",
    step: StepType | None = None,
    search: str | None = None,
    order: Literal["newest_first", "oldest_first"] = "newest_first",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return SavedCaseService.list_saved_cases(
        db,
        status_filter=status,
        step_filter=step,
        search=search,
        newest_first=order == "newest_first",
        limit=limit,
        offset=offset,
    ).model_dump(mode="json")


@router.get("/saved/{case_uuid}")
def get_saved_case(case_uuid: str, db: Session = Depends(get_db)):
    try:
        summary = SavedCaseService.get_saved_case(db, case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return summary.model_dump(mode="json")


@router.post("/saved/{case_uuid}/open")
def open_saved_case(
    case_uuid: str,
    payload: OpenCaseRequest | None = None,
    db: Session = Depends(get_db),
):
    try:
        result = SavedCaseService.open_case(
            db,
            case_uuid,
            source=(payload.source if payload else "manual_ui"),
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return result.model_dump(mode="json")


@router.post("/saved/{case_uuid}/reopen", response_model=ReopenWorkflowResponse)
def reopen_saved_case(
    case_uuid: str,
    payload: ReopenCaseRequest | None = None,
    db: Session = Depends(get_db),
):
    try:
        result = SavedCaseService.reopen_case(
            db,
            case_uuid,
            reason=payload.reason if payload else None,
            reopened_by=payload.reopened_by if payload else None,
            source=(payload.source if payload else "manual_ui"),
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return result.model_dump(mode="json")


@router.post("/saved/{case_uuid}/close", response_model=LifecycleResponse)
def close_saved_case(
    case_uuid: str,
    payload: CaseCloseRequest,
    db: Session = Depends(get_db),
):
    try:
        return SavedCaseService.close_case_structured(
            db,
            case_uuid,
            outcome=payload.outcome,
            outcome_notes=payload.outcome_notes,
            resolution_type=payload.resolution_type,
            close_date=payload.close_date,
            closed_by=payload.closed_by,
            final_grievance_step=payload.final_grievance_step,
            supporting_document_refs=payload.supporting_document_refs,
        )
    except CaseLifecycleTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")


@router.post("/saved/{case_uuid}/settle", response_model=LifecycleResponse)
def settle_saved_case(
    case_uuid: str,
    payload: CaseSettleRequest | None = None,
    db: Session = Depends(get_db),
):
    try:
        return SavedCaseService.settle_case(
            db,
            case_uuid,
            settlement_notes=payload.settlement_notes if payload else None,
            settlement_date=payload.settlement_date if payload else None,
            settlement_document_refs=(
                payload.settlement_document_refs if payload else None
            ),
            settlement_amount=payload.settlement_amount if payload else None,
            settled_by=payload.settled_by if payload else None,
        )
    except CaseLifecycleTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")


@router.post("/saved/{case_uuid}/archive", response_model=LifecycleResponse)
def archive_saved_case(
    case_uuid: str,
    payload: UpdateStatusRequest | None = None,
    db: Session = Depends(get_db),
):
    try:
        result = SavedCaseService.archive_case(
            db,
            case_uuid,
            reason=payload.reason if payload else None,
        )
    except CaseLifecycleTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return result


@router.get("/saved/{case_uuid}/timeline")
def get_saved_case_timeline(
    case_uuid: str,
    order: Literal["oldest_first", "newest_first"] = "oldest_first",
    db: Session = Depends(get_db),
):
    try:
        timeline = SavedCaseService.get_case_timeline(
            db,
            case_uuid,
            newest_first=order == "newest_first",
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return timeline.model_dump(mode="json")


@router.get("/saved/{case_uuid}/history")
def get_saved_case_history(
    case_uuid: str,
    order: Literal["oldest_first", "newest_first"] = "oldest_first",
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """Steward-facing Official Case Record (meaningful events + artifact links)."""
    try:
        history = CaseArtifactReader(db).list_steward_case_history(
            case_uuid,
            order=order,
            limit=limit,
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return history.model_dump(mode="json")


@router.get("/{case_uuid}/workspace", response_model=StewardWorkspaceResponse)
def get_case_workspace(case_uuid: str, db: Session = Depends(get_db)):
    try:
        workspace = case_workspace_reader.get_case_workspace(db, case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return workspace


@router.get("/{case_uuid}/memory")
def get_case_memory(case_uuid: str, db: Session = Depends(get_db)):
    """Return a read-only Case Memory snapshot and its derived overview."""
    try:
        service = CaseMemoryService(db)
        row, memory = service.read_snapshot(case_uuid)
        overview = service._overview_from_memory(case_uuid, memory)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return {
        "case_uuid": case_uuid,
        "schema_version": row.schema_version if row is not None else memory["schema_version"],
        "reopen_count": row.reopen_count if row is not None else memory["reopen_count"],
        "memory": memory,
        "overview": overview.model_dump(mode="json"),
        "updated_at": row.updated_at.isoformat() if row is not None and row.updated_at else None,
    }


@router.get("/{case_uuid}/overview")
def get_case_overview(case_uuid: str, db: Session = Depends(get_db)):
    """Auto-maintained Case Overview derived from Case Memory."""
    try:
        overview = CaseMemoryService(db).get_overview(case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return overview.model_dump(mode="json")


@router.get("/{case_uuid}/workflow")
def get_case_workflow(case_uuid: str, db: Session = Depends(get_db)):
    """Explicit grievance workflow state (not inferred solely from artifacts)."""
    try:
        return CaseWorkflowService(db).get_state(case_uuid).model_dump(mode="json")
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")


@router.post("/{case_uuid}/workflow/transitions")
def transition_case_workflow(
    case_uuid: str,
    payload: WorkflowTransitionInput,
    db: Session = Depends(get_db),
):
    try:
        # Terminal workflow transitions must not update Case Memory alone.
        # Nonterminal grievance-step transitions retain the existing workflow API.
        if str(payload.to_state) in {"closed", "settled", "reopened"}:
            target = "open" if str(payload.to_state) == "reopened" else str(payload.to_state)
            CaseLifecycleService(db).transition(
                case_uuid, target, reason=payload.reason,
                actor_id=payload.actor_id,
                source=payload.source_type or "workflow_endpoint",
                grievance_step=payload.grievance_step,
            )
            return CaseWorkflowService(db).get_state(case_uuid).model_dump(mode="json")
        view = CaseWorkflowService(db).transition(
            case_uuid,
            str(payload.to_state),
            reason=payload.reason,
            actor_id=payload.actor_id,
            grievance_step=payload.grievance_step,
            allow_authorized_override=payload.allow_authorized_override,
            source_type=payload.source_type,
            source_uuid=payload.source_uuid,
            metadata=payload.metadata,
            commit=True,
        )
        return view.model_dump(mode="json")
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseWorkflowConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CaseWorkflowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CaseLifecycleTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/{case_uuid}/domain-events")
def list_case_domain_events(
    case_uuid: str,
    limit: int = Query(default=100, ge=1, le=200),
    event_type: str | None = None,
    db: Session = Depends(get_db),
):
    """Internal domain events (not a substitute for Official Case Record)."""
    try:
        events = CaseDomainEventService(db).list_events(
            case_uuid, limit=limit, event_type=event_type
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return {
        "case_uuid": case_uuid,
        "count": len(events),
        "events": [e.model_dump(mode="json") for e in events],
    }


@router.get("/{case_uuid}/history/{event_id}/context")
def jump_to_history_context(
    case_uuid: str,
    event_id: str,
    conversation_window: int = Query(default=8, ge=2, le=20),
    db: Session = Depends(get_db),
):
    """Jump-to-context for an Official Case Record event (read-only)."""
    try:
        context = CaseHistoryContextService(db).jump_to_context(
            case_uuid,
            event_id,
            conversation_window=conversation_window,
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case or event not found")
    return context.model_dump(mode="json")


@router.post("/{case_uuid}/outcomes", response_model=OutcomeResponse)
def record_case_outcome(
    case_uuid: str,
    payload: RecordStepOutcomeRequest,
    db: Session = Depends(get_db),
):
    """Map the outcome command result and domain failures to HTTP."""
    try:
        return case_outcome_command.record_case_outcome(db, case_uuid, payload)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except ValidationError as exc:
        raise HTTPException(
            status_code=422, detail="The outcome type or decision fields are not valid."
        ) from exc
    except (
        CaseLifecycleTransitionError,
        CaseWorkflowError,
        CaseStepNotFoundError,
        CaseStepProgressionError,
    ) as exc:
        # A rule rejected this outcome for the case's current state.
        raise HTTPException(status_code=409, detail=str(exc) or type(exc).__name__) from exc
    except Exception as exc:
        import logging

        logging.getLogger(__name__).exception(
            "case_outcome_operation_failed case_uuid=%s error_class=%s",
            case_uuid, type(exc).__name__,
        )
        raise HTTPException(status_code=500, detail="Case outcome could not be saved.") from exc


@router.post("/{case_uuid}/reports/generate")
def generate_analysis_report(
    case_uuid: str,
    payload: RegenerateReportRequest | None = None,
    db: Session = Depends(get_db),
):
    """Generate or review an analysis preview stored in Case Memory.

    The preview is read-only and does not create an official report version,
    saved artifact, or Official Case Record event.
    """
    if payload and payload.report_version_number is not None:
        try:
            preview = case_analysis_preview.review_existing_report(db, case_uuid, payload.report_version_number)
        except (CaseNotFoundError, ReportVersionNotFoundError) as exc:
            raise HTTPException(status_code=404, detail="Case or report version not found.") from exc
        return {"case_uuid": case_uuid, "status": "completed", "action": "generate_analysis_report",
                "preview": preview, "analysis_preview": preview, "analysis_preview_ready": True,
                "review_mode": "read_only", "editable": False, "official_artifact_created": False}
    service = CaseWorkspaceActionService(db)
    result = service.generate_analysis_report(
        case_uuid,
        limit_per_source=(payload.limit_per_source if payload else 8),
    )
    if result.status == "case_not_found":
        raise HTTPException(status_code=404, detail="Case not found")
    if result.status == "prerequisites_not_met":
        raise HTTPException(status_code=400, detail=result.message)
    body = result.model_dump(mode="json")
    body["review_mode"] = "read_only"
    body["editable"] = False
    body["persisted"] = False
    body["report_version"] = None
    body["preview"] = result.analysis_preview
    return body


@router.post("/{case_uuid}/reports/save-and-print")
def save_and_print_report(
    case_uuid: str,
    payload: SaveAndPrintReportRequest | None = None,
    db: Session = Depends(get_db),
):
    try:
        result = CaseSavedArtifactService(db).save_and_print_report(
            case_uuid,
            payload or SaveAndPrintReportRequest(),
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except ReportVersionNotFoundError:
        raise HTTPException(status_code=404, detail="Report version not found")
    except NoReportVersionError:
        raise HTTPException(status_code=404, detail="No analysis report available")
    except (CaseSavedArtifactClosedError, ArtifactOperationConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CaseSavedArtifactValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result.model_dump(mode="json")


@router.post("/{case_uuid}/grievances/save-and-print")
def save_and_print_grievance(
    case_uuid: str,
    payload: SaveAndPrintGrievanceRequest,
    db: Session = Depends(get_db),
):
    try:
        result = CaseSavedArtifactService(db).save_and_print_grievance(case_uuid, payload)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except (CaseSavedArtifactClosedError, ArtifactOperationConflict) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CaseSavedArtifactValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result.model_dump(mode="json")


@router.get("/{case_uuid}/artifacts")
def list_case_artifacts(
    case_uuid: str,
    artifact_type: Literal["analysis_report", "grievance_form"] | None = None,
    db: Session = Depends(get_db),
):
    try:
        result = CaseArtifactReader(db).list_artifacts(
            case_uuid, artifact_type=artifact_type
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return result.model_dump(mode="json")


@router.get("/{case_uuid}/artifacts/{artifact_uuid}")
def get_case_artifact(
    case_uuid: str,
    artifact_uuid: str,
    db: Session = Depends(get_db),
):
    try:
        result = CaseArtifactReader(db).get_artifact(case_uuid, artifact_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseSavedArtifactNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return result.model_dump(mode="json")


@router.get("/{case_uuid}/artifacts/{artifact_uuid}/pdf")
def get_case_artifact_pdf(
    case_uuid: str,
    artifact_uuid: str,
    download: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    try:
        pdf_bytes, filename = CaseArtifactReader(db).get_artifact_pdf_bytes(
            case_uuid, artifact_uuid, download=download
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseSavedArtifactNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found")
    except CaseSavedArtifactValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    disposition = "attachment" if download else "inline"
    safe_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{safe_name}"'},
    )


@router.post("/{case_uuid}/artifacts/compare")
def compare_case_artifacts(
    case_uuid: str,
    payload: CompareArtifactsRequest,
    db: Session = Depends(get_db),
):
    """Automatically retrieve two official artifact versions for comparison."""
    service = CaseSavedArtifactService(db)
    try:
        if payload.left_artifact_uuid and payload.right_artifact_uuid:
            result = service.compare_artifacts(
                case_uuid,
                payload.left_artifact_uuid,
                payload.right_artifact_uuid,
            )
        elif (
            payload.artifact_type
            and payload.left_version is not None
            and payload.right_version is not None
        ):
            result = service.compare_artifact_versions(
                case_uuid,
                payload.artifact_type,
                payload.left_version,
                payload.right_version,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Provide left_artifact_uuid + right_artifact_uuid, or "
                    "artifact_type + left_version + right_version."
                ),
            )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseSavedArtifactNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found")
    except CaseSavedArtifactValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return result.model_dump(mode="json")


@router.get("/{case_uuid}/assets", response_model=CaseAssetListApiResponse)
def list_case_assets(
    case_uuid: str,
    category: CaseAssetCategory | None = None,
    db: Session = Depends(get_db),
):
    """List active case assets, optionally filtered by category."""
    service = CaseAssetService(db)
    try:
        result = service.list_assets(case_uuid, category=category)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return result.model_dump(mode="json")


async def _read_upload_within_limit(
    file,
    max_bytes,
    *,
    content_length_header,
    chunk_size=1024 * 1024,
):
    # Compatibility adapter for case callers and their established exception contract.
    from app.services.upload_streaming import read_upload_within_limit

    try:
        return await read_upload_within_limit(
            file,
            max_bytes,
            content_length_header=content_length_header,
            chunk_size=chunk_size,
        )
    except MediaValidationError as exc:
        raise CaseAssetValidationError(str(exc)) from exc


@router.post("/{case_uuid}/assets", response_model=CaseAssetUploadApiResponse)
async def upload_case_asset(
    request: Request,
    case_uuid: str,
    file: UploadFile = File(...),
    category: CaseAssetCategory = Form("uploaded_document"),
    uploaded_by: str | None = Form(None),
    source: str = Form("api"),
    photos_only: bool = Form(False),
    allow_duplicate: bool = Form(False),
    db: Session = Depends(get_db),
):
    """Upload a case document. Only ``uploaded_document`` supports direct uploads."""
    service = CaseAssetService(db)
    try:
        content = await _read_upload_within_limit(
            file,
            get_settings().case_asset_max_upload_bytes,
            content_length_header=request.headers.get("content-length"),
        )
        mime_type = file.content_type
        if photos_only:
            validated = validate_case_photo(
                content,
                filename=file.filename,
                claimed_type=file.content_type,
            )
            content = validated.content
            mime_type = validated.mime_type
        result = service.create_asset(
            case_uuid,
            category=category,
            filename=file.filename,
            content=content,
            mime_type=mime_type,
            uploaded_by=uploaded_by,
            source=source,
            allow_duplicate=allow_duplicate,
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseAssetDuplicateError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "duplicate_attachment",
                "message": str(exc),
                "existing_asset_uuid": exc.existing_asset_uuid,
                "filename": exc.filename,
            },
        ) from exc
    except CaseAssetCategoryNotExecutableError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (CaseAssetValidationError, MediaValidationError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result.model_dump(mode="json")


@router.get("/{case_uuid}/assets/{asset_uuid}", response_model=CaseAssetResponseMetadata)
def get_case_asset(
    case_uuid: str,
    asset_uuid: str,
    db: Session = Depends(get_db),
):
    """Return metadata for one case asset (no file body)."""
    service = CaseAssetService(db)
    try:
        asset = service.get_asset(case_uuid, asset_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseAssetNotFoundError:
        raise HTTPException(status_code=404, detail="Case asset not found")
    return asset.model_dump(mode="json")


@router.get("/{case_uuid}/assets/{asset_uuid}/content")
def get_case_asset_content(
    case_uuid: str,
    asset_uuid: str,
    db: Session = Depends(get_db),
):
    """Return the stored file body for an active asset scoped to the case.

    Case UUID scoping is not user authorization. File locations are resolved
    server-side, not supplied by the request.
    """
    service = CaseAssetService(db)
    try:
        payload = service.get_asset_file(case_uuid, asset_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseAssetNotFoundError:
        raise HTTPException(status_code=404, detail="Case asset not found")
    except CaseAssetValidationError:
        raise HTTPException(status_code=404, detail="Case asset not found")
    disposition = "inline" if payload.inline else "attachment"
    return Response(
        content=payload.content,
        media_type=payload.media_type,
        headers={
            "Content-Disposition": (
                f'{disposition}; filename="{payload.filename}"'
            ),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/{case_uuid}/interactions",
    response_model=CaseInteractionResponse,
)
def submit_case_interaction(
    case_uuid: str,
    payload: CaseInteractionRequest,
    db: Session = Depends(get_db),
):
    """Submit a case-scoped conversational request.

    The interaction uses bounded case context and indexed-source retrieval,
    persists the conversation, reports retrieval and Case Memory status, and
    does not create a report or grievance artifact.
    """
    service = CaseInteractionService(db)
    result = service.submit_interaction(case_uuid, payload)
    if result.status == "case_not_found":
        raise HTTPException(status_code=404, detail="Case not found")
    return result.model_dump(mode="json")


@router.post(
    "/{case_uuid}/actions",
    response_model=WorkspaceActionResponse,
)
def execute_case_workspace_action(
    case_uuid: str,
    payload: WorkspaceActionRequest,
    db: Session = Depends(get_db),
):
    """Execute an explicit case-workspace action.

    Supported actions generate an analysis preview, generate an editable
    grievance draft, or execute the existing analysis-refresh compatibility
    operation. Artifact persistence remains separate from preview generation.
    """
    service = CaseWorkspaceActionService(db)
    result = service.execute_action(case_uuid, payload)
    if result.status == "case_not_found":
        raise HTTPException(status_code=404, detail="Case not found")
    return result.model_dump(mode="json")


@router.post("/{case_uuid}/reports/regenerate", status_code=410, deprecated=True)
def regenerate_case_report(
    case_uuid: str,
    payload: RegenerateReportRequest | None = None,
):
    """Retired endpoint; use explicit preview generation and save instead."""
    raise HTTPException(
        status_code=410,
        detail=(
            "This endpoint is retired. Generate a preview with "
            f"POST /cases/{case_uuid}/reports/generate, then save it with "
            f"POST /cases/{case_uuid}/reports/save-and-print."
        ),
    )


@router.delete("/{case_uuid}")
def delete_case(case_uuid: str, db: Session = Depends(get_db)):
    """Permanently delete one case and its case-owned resources."""

    try:
        return CaseService.delete_case(db, case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found") from None
    except CaseDeletionError:
        raise HTTPException(
            status_code=500,
            detail="The case could not be deleted completely.",
        ) from None
    except Exception:
        raise HTTPException(
            status_code=500,
            detail="The case could not be deleted.",
        ) from None


@router.get("/{case_uuid}")
def get_case(case_uuid: str, db: Session = Depends(get_db)):
    try:
        case = case_repository.get_case(db, case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return _serialize_case_detail(case)


@router.patch("/{case_uuid}")
def update_case_number(
    case_uuid: str,
    payload: UpdateCaseNumberRequest,
    db: Session = Depends(get_db),
):
    try:
        case = CaseService.update_case_number(
            db,
            case_uuid,
            payload.case_number,
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return _serialize_case_summary(case)


@router.get("/{case_uuid}/messages", response_model=CaseMessagesResponse)
def list_case_messages(
    case_uuid: str,
    limit: int = CONVERSATION_HISTORY_DEFAULT_LIMIT,
    offset: int = 0,
    order: Literal["oldest_first", "newest_first"] = "oldest_first",
    db: Session = Depends(get_db),
):
    """Paginated conversation history for a single case (case-scoped)."""
    try:
        return case_repository.list_case_messages(
            db,
            case_uuid,
            limit=limit,
            offset=offset,
            newest_first=order == "newest_first",
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")


@router.post("/{case_uuid}/messages")
def add_case_message(
    case_uuid: str,
    payload: AddMessageRequest,
    db: Session = Depends(get_db),
):
    try:
        message = case_message_commands.add_message(
            db=db,
            case_uuid=case_uuid,
            role=payload.role,
            content=payload.content,
            metadata=payload.metadata,
        )
        case = case_repository.get_case(db, case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")

    return {
        "message": _serialize_message(message),
        "report_version": None,
        "case": _serialize_case_detail(case),
        "note": (
            "Message saved. Analysis reports are created only via "
            "POST /cases/{case_uuid}/reports/generate."
        ),
    }


@router.post("/{case_uuid}/followups")
def post_case_followup(
    case_uuid: str,
    payload: FollowUpRequest,
    db: Session = Depends(get_db),
):
    try:
        result = FollowUpChatService.answer_follow_up(
            db=db,
            case_uuid=case_uuid,
            content=payload.content,
            report_version_number=payload.report_version,
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except ReportVersionNotFoundError:
        raise HTTPException(status_code=404, detail="Report version not found")
    except CaseReportRequiredError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return {
        "user_message": case_context_values.serialize_message(result["user_message"]),
        "assistant_message": case_context_values.serialize_message(result["assistant_message"]),
        "answer": result["answer"],
        "answer_type": result["answer_type"],
        "citations": result["citations"],
        "disclosures": result["disclosures"],
        "facts_needed": result["facts_needed"],
        "linked_report_version": result["linked_report_version"],
        "requires_report_regen": result["requires_report_regen"],
        "suggested_actions": result["suggested_actions"],
    }


@router.get("/{case_uuid}/followups")
def list_case_followups(case_uuid: str, db: Session = Depends(get_db)):
    try:
        thread = FollowUpChatService.list_follow_up_thread(db, case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return thread


@router.patch("/{case_uuid}/facts")
def update_case_facts(
    case_uuid: str,
    payload: UpdateFactsRequest,
    db: Session = Depends(get_db),
):
    try:
        case = CaseService.update_known_facts(db, case_uuid, payload.known_facts)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return _serialize_case_summary(case)


@router.patch("/{case_uuid}/status")
def update_case_status(
    case_uuid: str,
    payload: UpdateStatusRequest,
    db: Session = Depends(get_db),
):
    """Compatibility endpoint: delegate to the single transactional owner."""
    try:
        case = CaseLifecycleService(db).transition(
            case_uuid,
            payload.status,
            reason=payload.reason,
            source="legacy_status",
        )
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except CaseLifecycleTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _serialize_case_summary(case)


@router.get("/{case_uuid}/versions")
def list_report_versions(case_uuid: str, db: Session = Depends(get_db)):
    try:
        versions = case_repository.list_report_versions(db, case_uuid)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    return {
        "case_uuid": case_uuid,
        "count": len(versions),
        "versions": [_serialize_report_version(v, include_report=False) for v in versions],
    }


@router.get("/{case_uuid}/versions/{version_number}")
def get_report_version(
    case_uuid: str,
    version_number: int,
    db: Session = Depends(get_db),
):
    try:
        version = case_repository.get_report_version(db, case_uuid, version_number)
    except CaseNotFoundError:
        raise HTTPException(status_code=404, detail="Case not found")
    except ReportVersionNotFoundError:
        raise HTTPException(status_code=404, detail="Report version not found")
    return _serialize_report_version(version)
