"""Contracts for the transient global AI assistant."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.follow_up_schema import FollowUpCitation


class AssistantPriorTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4_000)


class AssistantTextAttachment(BaseModel):
    """Bounded browser-held text context; durable only after explicit conversion."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=255)
    media_type: Literal["text/plain", "text/markdown"]
    text: str = Field(..., min_length=1, max_length=20_000)


class AssistantInteractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1, max_length=4_000)
    prior_turns: list[AssistantPriorTurn] = Field(
        default_factory=list,
        max_length=12,
    )
    current_case_uuid: UUID | None = None
    attachments: list[AssistantTextAttachment] = Field(
        default_factory=list,
        max_length=8,
    )
    conversation_uuid: UUID | None = None
    source: Literal["manual_ui"] = "manual_ui"

    @model_validator(mode="after")
    def enforce_transient_context_budget(self) -> "AssistantInteractionRequest":
        prior_chars = sum(len(turn.content) for turn in self.prior_turns)
        attachment_chars = sum(len(item.text) for item in self.attachments)
        if prior_chars > 24_000:
            raise ValueError("Prior conversation context is too large.")
        if attachment_chars > 40_000:
            raise ValueError("Temporary attachment context is too large.")
        return self


class AssistantInteractionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    answer_type: str
    citations: list[FollowUpCitation] = Field(default_factory=list)
    disclosures: list[str] = Field(default_factory=list)
    facts_needed: list[str] = Field(default_factory=list)
    retrieval_status: Literal["ok", "empty", "failed", "skipped"]
    retrieval_error: bool = False
    context_mode: Literal["general"] = "general"
    context_label: str = "General answer"
    current_case_uuid: UUID | None = None
    case_context_available: bool = False
    case_context_used: bool = False
    attachments_used: int = 0
    conversation_uuid: UUID | None = None
    images_provided_to_model: int = 0


class AssistantCaseContext(BaseModel):
    """Active browser-held context eligible for automatic case transfer."""

    model_config = ConfigDict(extra="forbid")

    turns: list[AssistantPriorTurn] = Field(
        default_factory=list,
        max_length=40,
    )
    attachments: list[AssistantTextAttachment] = Field(
        default_factory=list,
        max_length=8,
    )
    conversation_uuid: UUID | None = None

    @model_validator(mode="after")
    def enforce_conversion_context_budget(self) -> "AssistantCaseContext":
        if not self.turns and not self.attachments and self.conversation_uuid is None:
            raise ValueError("Active conversation or attachment context is required.")
        if self.conversation_uuid is not None and not self.turns and not self.attachments:
            return self
        if any(not turn.content.strip() for turn in self.turns):
            raise ValueError("Conversation turns cannot be blank.")
        if any(
            not item.name.strip() or not item.text.strip()
            for item in self.attachments
        ):
            raise ValueError("Attachments require a name and text content.")
        turn_chars = sum(len(turn.content) for turn in self.turns)
        attachment_chars = sum(len(item.text) for item in self.attachments)
        if turn_chars > 80_000:
            raise ValueError("Conversation context is too large.")
        if attachment_chars > 40_000:
            raise ValueError("Attachment context is too large.")
        return self


class AssistantCaseConversionRequest(AssistantCaseContext):
    user_name: str | None = Field(default=None, max_length=255)
    local_number: str | None = Field(default=None, max_length=100)
    idempotency_key: UUID
    source: Literal["manual_ui"] = "manual_ui"


class AssistantCaseConversionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_uuid: UUID
    title: str
    created: bool
    transferred_turn_count: int = Field(ge=0)
    promoted_attachment_count: int = Field(ge=0)
    asset_uuids: list[UUID] = Field(default_factory=list)
    source_conversation_uuid: UUID | None = None
