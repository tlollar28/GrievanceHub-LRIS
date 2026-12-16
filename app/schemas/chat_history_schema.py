"""Contracts for durable user-owned global assistant Chat History."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.follow_up_schema import FollowUpCitation


ChatHistorySort = Literal[
    "recently_updated",
    "newest_created",
    "oldest",
    "title",
]
ConversationStatus = Literal["active", "archived"]
TitleSource = Literal["fallback", "auto", "manual"]
AttachmentKind = Literal["file", "image"]
AttachmentStatus = Literal["preparing", "uploading", "ready", "failed"]


class StewardSessionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identity_kind: Literal["browser_steward_session"] = "browser_steward_session"
    ready: bool = True


class GlobalAttachmentSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attachment_uuid: UUID
    filename: str
    mime_type: str
    file_size: int
    kind: AttachmentKind
    status: AttachmentStatus = "ready"
    duplicate_of: UUID | None = None


class GlobalConversationMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_uuid: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    citations: list[FollowUpCitation] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=list)
    failed: bool = False


class GlobalConversationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_uuid: UUID
    title: str
    title_source: TitleSource
    preview: str | None = None
    pinned: bool = False
    status: ConversationStatus
    converted_case_uuid: UUID | None = None
    converted_case_id: str | None = None
    created_at: datetime
    updated_at: datetime
    message_count: int = 0
    attachment_count: int = 0


class GlobalConversationListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int
    items: list[GlobalConversationSummary]
    sort: ChatHistorySort = "recently_updated"
    search: str | None = None


class GlobalConversationDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation: GlobalConversationSummary
    messages: list[GlobalConversationMessage]
    attachments: list[GlobalAttachmentSummary]


class ActiveConversationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation: GlobalConversationSummary | None = None
    messages: list[GlobalConversationMessage] = Field(default_factory=list)
    attachments: list[GlobalAttachmentSummary] = Field(default_factory=list)


class RenameConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=1, max_length=120)


class PinConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pinned: bool


class UpdateConversationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=120)
    pinned: bool | None = None


class BulkDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_uuids: list[UUID] = Field(..., min_length=1, max_length=100)


class BulkDeleteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deleted_count: int
    conversation_uuids: list[UUID]


class RestoreConversationsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversation_uuids: list[UUID] = Field(..., min_length=1, max_length=100)


class RestoreConversationsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restored_count: int
    conversation_uuids: list[UUID]


class DuplicateAttachmentError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Literal["duplicate_attachment"] = "duplicate_attachment"
    message: str
    existing_attachment_uuid: UUID
    filename: str


class PinnedCaseListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_uuids: list[UUID]


class PinCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_uuid: UUID
    pinned: bool
