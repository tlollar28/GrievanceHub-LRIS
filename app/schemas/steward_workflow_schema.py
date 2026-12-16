"""HTTP contracts for the mounted steward workflow, without storage ownership."""
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field
from app.schemas.saved_case_schema import ReopenCaseResponse, SavedCaseSummary
from app.schemas.case_step_progression_schema import CaseStepOutcomeRecord, CaseStepStage
from app.schemas.case_workflow_schema import WorkflowStateView


class LifecycleActionAvailability(BaseModel):
    action: Literal["outcome", "appeal", "close", "settle", "archive", "reopen"]
    available: bool
    reason: str


class StewardWorkspaceResponse(BaseModel):
    # The established aggregate includes extension projections. Preserve them;
    # the required navigation/lifecycle boundary is explicitly validated here.
    model_config = ConfigDict(extra="allow")
    case_uuid: str
    title: str | None
    status: str
    message_count: int
    workspace_summary: dict[str, Any]
    case_overview: dict[str, Any]
    lifecycle_actions: list[LifecycleActionAvailability] = Field(default_factory=list)


class LifecycleResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    case: SavedCaseSummary
    action_taken: str
    message: str
    workspace: StewardWorkspaceResponse


class ReopenWorkflowResponse(ReopenCaseResponse):
    # Reuse the service's source/action variants; refine only its workspace shape.
    model_config = ConfigDict(extra="allow")
    workspace: StewardWorkspaceResponse | None


class OutcomeResponse(BaseModel):
    case_uuid: str
    outcome: CaseStepOutcomeRecord
    step: CaseStepStage
    workflow: WorkflowStateView
    case_overview: dict[str, Any]
    workspace: StewardWorkspaceResponse


class CaseMessageResponse(BaseModel):
    id: int
    role: str
    content: str
    metadata: dict[str, Any] | None
    created_at: str | None


class CaseMessagesResponse(BaseModel):
    case_uuid: str
    count: int
    total: int
    limit: int
    offset: int
    order: Literal["oldest_first", "newest_first"]
    has_more: bool
    messages: list[CaseMessageResponse]
