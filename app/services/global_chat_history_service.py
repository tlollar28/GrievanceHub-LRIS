"""Durable user-owned global assistant Chat History.

Conversations are scoped exclusively to a server-issued steward session
hash. Client-supplied owner identifiers are never accepted. Records are
not Case Memory and are not used by Analysis unless the steward later
creates a case through the canonical conversion path.
"""

from __future__ import annotations

from app.services.utc_time import storage_now
import logging
from datetime import datetime
from pathlib import Path
from typing import Iterable
from uuid import UUID, uuid4

from sqlalchemy.orm import Session, selectinload

from app.settings import get_settings
from app.config import GLOBAL_ASSISTANT_ASSET_DIR, PROJECT_ROOT
from app.database.models import (
    GlobalAssistantAttachment,
    GlobalAssistantConversation,
    GlobalAssistantMessage,
    GrievanceCase,
    StewardCasePin,
)
from app.schemas.chat_history_schema import (
    ActiveConversationResponse,
    BulkDeleteResponse,
    ChatHistorySort,
    GlobalAttachmentSummary,
    GlobalConversationDetail,
    GlobalConversationListResponse,
    GlobalConversationMessage,
    GlobalConversationSummary,
    RestoreConversationsResponse,
)
from app.schemas.follow_up_schema import FollowUpCitation
from app.services.media_validation import (
    MediaValidationError,
    ValidatedMedia,
    validate_global_attachment,
)

logger = logging.getLogger(__name__)


from app.services.chat_history_errors import (
    ChatHistoryError, ChatHistoryNotFoundError, ChatHistoryConflictError, ChatHistoryValidationError,
)
from app.services.assistant_attachment_storage import AssistantAttachmentStorage


def derive_fallback_title(text: str) -> str:
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return "New conversation"
    if len(cleaned) <= 72:
        return cleaned
    truncated = cleaned[:69].rsplit(" ", 1)[0].strip()
    return f"{truncated or cleaned[:69]}…"


def _now() -> datetime:
    return storage_now()


class GlobalChatHistoryService:
    def __init__(self, db: Session, owner_id: str):
        if not owner_id or len(owner_id) < 32:
            raise ChatHistoryValidationError("A steward session is required.")
        self.db = db
        self.owner_id = owner_id

    def _owned_query(self):
        return self.db.query(GlobalAssistantConversation).filter(
            GlobalAssistantConversation.owner_id == self.owner_id,
        )

    def _require_owned(
        self,
        conversation_uuid: str,
        *,
        include_deleted: bool = False,
    ) -> GlobalAssistantConversation:
        query = self._owned_query().filter(
            GlobalAssistantConversation.conversation_uuid == conversation_uuid,
        )
        if not include_deleted:
            query = query.filter(GlobalAssistantConversation.deleted_at.is_(None))
        row = query.first()
        if row is None:
            raise ChatHistoryNotFoundError("Conversation not found.")
        return row

    def get_active(self) -> GlobalAssistantConversation | None:
        return (
            self._owned_query()
            .options(
                selectinload(GlobalAssistantConversation.messages),
                selectinload(GlobalAssistantConversation.attachments),
            )
            .filter(
                GlobalAssistantConversation.status == "active",
                GlobalAssistantConversation.deleted_at.is_(None),
            )
            .one_or_none()
        )

    def ensure_active(self) -> GlobalAssistantConversation:
        existing = self.get_active()
        if existing is not None:
            return existing
        return self._create_active()

    def _create_active(self) -> GlobalAssistantConversation:
        now = _now()
        row = GlobalAssistantConversation(
            conversation_uuid=str(uuid4()),
            owner_id=self.owner_id,
            title="New conversation",
            title_source="fallback",
            preview_text=None,
            pinned=False,
            status="active",
            created_at=now,
            updated_at=now,
        )
        self.db.add(row)
        self.db.flush()
        return row

    def start_new(self) -> GlobalAssistantConversation:
        current = self.get_active()
        if current is not None:
            if self._has_content(current):
                current.status = "archived"
                current.updated_at = _now()
            else:
                current.updated_at = _now()
                self.db.flush()
                return current
        return self._create_active()

    def activate(self, conversation_uuid: str) -> GlobalAssistantConversation:
        target = self._require_owned(conversation_uuid)
        current = self.get_active()
        if current is not None and current.conversation_uuid != target.conversation_uuid:
            if self._has_content(current):
                current.status = "archived"
            else:
                current.status = "archived"
                current.deleted_at = _now()
            current.updated_at = _now()
        target.status = "active"
        target.updated_at = _now()
        self.db.flush()
        return target

    def discard_active(self) -> None:
        current = self.get_active()
        if current is None:
            return
        current.status = "archived"
        current.deleted_at = _now()
        current.updated_at = _now()
        self._create_active()
        self.db.flush()

    def list_history(
        self,
        *,
        search: str | None = None,
        sort: ChatHistorySort = "recently_updated",
    ) -> GlobalConversationListResponse:
        query = (
            self._owned_query()
            .options(
                selectinload(GlobalAssistantConversation.messages),
                selectinload(GlobalAssistantConversation.attachments),
            )
            .filter(GlobalAssistantConversation.deleted_at.is_(None))
        )
        # History shows conversations that have content or a converted case.
        rows = [
            row
            for row in query.all()
            if self._has_content(row) or row.converted_case_uuid
        ]
        needle = (search or "").strip().lower()
        if needle:
            rows = [
                row
                for row in rows
                if needle in (row.title or "").lower()
                or needle in (row.preview_text or "").lower()
            ]

        def sort_key(row: GlobalAssistantConversation):
            if sort == "newest_created":
                return (not row.pinned, -(row.created_at.timestamp()))
            if sort == "oldest":
                return (not row.pinned, row.created_at.timestamp())
            if sort == "title":
                return (not row.pinned, (row.title or "").lower())
            return (not row.pinned, -(row.updated_at.timestamp()))

        rows.sort(key=sort_key)
        items = [self._summary(row) for row in rows]
        return GlobalConversationListResponse(
            count=len(items),
            items=items,
            sort=sort,
            search=search.strip() if search and search.strip() else None,
        )

    def get_detail(self, conversation_uuid: str) -> GlobalConversationDetail:
        row = self._require_owned(conversation_uuid)
        self.db.refresh(row)
        row = (
            self._owned_query()
            .options(
                selectinload(GlobalAssistantConversation.messages),
                selectinload(GlobalAssistantConversation.attachments),
            )
            .filter(
                GlobalAssistantConversation.conversation_uuid == conversation_uuid,
            )
            .one()
        )
        return GlobalConversationDetail(
            conversation=self._summary(row),
            messages=self._messages(row),
            attachments=self._attachments(row),
        )

    def active_payload(self) -> ActiveConversationResponse:
        row = self.get_active()
        if row is None:
            return ActiveConversationResponse()
        return ActiveConversationResponse(
            conversation=self._summary(row),
            messages=self._messages(row),
            attachments=self._attachments(row),
        )

    def rename(self, conversation_uuid: str, title: str) -> GlobalConversationSummary:
        row = self._require_owned(conversation_uuid)
        cleaned = " ".join(title.split()).strip()
        if not cleaned:
            raise ChatHistoryValidationError("A conversation title is required.")
        row.title = cleaned[:120]
        row.title_source = "manual"
        row.updated_at = _now()
        self.db.flush()
        return self._summary(row)

    def set_pinned(self, conversation_uuid: str, pinned: bool) -> GlobalConversationSummary:
        row = self._require_owned(conversation_uuid)
        row.pinned = bool(pinned)
        row.updated_at = _now()
        self.db.flush()
        return self._summary(row)

    def soft_delete(self, conversation_uuids: Iterable[str]) -> BulkDeleteResponse:
        deleted: list[UUID] = []
        for raw in conversation_uuids:
            try:
                row = self._require_owned(str(raw))
            except ChatHistoryNotFoundError:
                continue
            was_active = row.status == "active"
            row.deleted_at = _now()
            row.status = "archived"
            row.updated_at = _now()
            deleted.append(UUID(row.conversation_uuid))
            if was_active:
                self._create_active()
        self.db.flush()
        return BulkDeleteResponse(deleted_count=len(deleted), conversation_uuids=deleted)

    def restore(self, conversation_uuids: Iterable[str]) -> RestoreConversationsResponse:
        restored: list[UUID] = []
        for raw in conversation_uuids:
            row = (
                self._owned_query()
                .filter(
                    GlobalAssistantConversation.conversation_uuid == str(raw),
                    GlobalAssistantConversation.deleted_at.is_not(None),
                )
                .first()
            )
            if row is None:
                continue
            row.deleted_at = None
            if row.status == "active":
                row.status = "archived"
            row.updated_at = _now()
            restored.append(UUID(row.conversation_uuid))
        self.db.flush()
        return RestoreConversationsResponse(
            restored_count=len(restored),
            conversation_uuids=restored,
        )

    def add_message(
        self,
        conversation: GlobalAssistantConversation,
        *,
        role: str,
        content: str,
        metadata: dict | None = None,
        commit: bool = False,
    ) -> GlobalAssistantMessage:
        now = _now()
        message = GlobalAssistantMessage(
            message_uuid=str(uuid4()),
            conversation_id=conversation.id,
            role=role,
            content=content,
            message_metadata=metadata,
            created_at=now,
        )
        self.db.add(message)
        if (
            role == "user"
            and conversation.title_source != "manual"
            and (
                conversation.title_source == "fallback"
                and conversation.title in {"New conversation", ""}
            )
        ):
            conversation.title = derive_fallback_title(content)
            conversation.title_source = "fallback"
        conversation.preview_text = " ".join(content.split())[:240] or conversation.preview_text
        conversation.updated_at = now
        if commit:
            self.db.commit()
        else:
            self.db.flush()
        return message

    def persist_assistant_turn(
        self,
        conversation: GlobalAssistantConversation,
        *,
        user_content: str,
        assistant_content: str,
        assistant_metadata: dict | None = None,
    ) -> None:
        self.add_message(conversation, role="user", content=user_content)
        self.add_message(
            conversation,
            role="assistant",
            content=assistant_content,
            metadata=assistant_metadata,
        )
        self.db.commit()

    def mark_converted(self, conversation: GlobalAssistantConversation, case_uuid: str) -> None:
        conversation.converted_case_uuid = case_uuid
        conversation.status = "archived"
        conversation.updated_at = _now()
        self.db.flush()

    def upload_attachment(
        self,
        conversation_uuid: str,
        *,
        filename: str | None,
        content: bytes,
        claimed_type: str | None,
        photos_only: bool = False,
        allow_duplicate: bool = False,
    ) -> GlobalAttachmentSummary:
        conversation = self._require_owned(conversation_uuid)
        active = (
            self.db.query(GlobalAssistantAttachment)
            .filter(
                GlobalAssistantAttachment.conversation_id == conversation.id,
                GlobalAssistantAttachment.deleted_at.is_(None),
            )
            .all()
        )
        if len(active) >= get_settings().global_assistant_max_attachments:
            raise ChatHistoryValidationError(
                f"Up to {get_settings().global_assistant_max_attachments} files can be attached."
            )
        try:
            validated = validate_global_attachment(
                content,
                filename=filename,
                claimed_type=claimed_type,
                photos_only=photos_only,
            )
        except MediaValidationError as exc:
            raise ChatHistoryValidationError(str(exc)) from exc

        existing = next(
            (item for item in active if item.sha256 == validated.sha256),
            None,
        )
        if existing is not None and not allow_duplicate:
            raise ChatHistoryConflictError(
                "This file is already attached to the conversation.",
                existing_attachment_uuid=existing.attachment_uuid,
                filename=existing.original_filename,
            )

        stored = self._store_file(conversation, validated)
        conversation.updated_at = _now()
        self.db.commit()
        self.db.refresh(stored)
        return self._attachment_summary(stored)

    def get_attachment_bytes(
        self,
        conversation_uuid: str,
        attachment_uuid: str,
    ) -> tuple[bytes, str, str]:
        conversation = self._require_owned(conversation_uuid)
        row = (
            self.db.query(GlobalAssistantAttachment)
            .filter(
                GlobalAssistantAttachment.conversation_id == conversation.id,
                GlobalAssistantAttachment.attachment_uuid == attachment_uuid,
                GlobalAssistantAttachment.deleted_at.is_(None),
            )
            .first()
        )
        if row is None:
            raise ChatHistoryNotFoundError("Attachment not found.")
        path = self._resolve_attachment_path(row)
        return path.read_bytes(), row.original_filename, row.mime_type

    def delete_attachment(self, conversation_uuid: str, attachment_uuid: str) -> None:
        conversation = self._require_owned(conversation_uuid)
        row = (
            self.db.query(GlobalAssistantAttachment)
            .filter(
                GlobalAssistantAttachment.conversation_id == conversation.id,
                GlobalAssistantAttachment.attachment_uuid == attachment_uuid,
                GlobalAssistantAttachment.deleted_at.is_(None),
            )
            .first()
        )
        if row is None:
            raise ChatHistoryNotFoundError("Attachment not found.")
        row.deleted_at = _now()
        conversation.updated_at = _now()
        self.db.commit()

    def list_live_attachments(
        self,
        conversation: GlobalAssistantConversation,
    ) -> list[GlobalAssistantAttachment]:
        return (
            self.db.query(GlobalAssistantAttachment)
            .filter(
                GlobalAssistantAttachment.conversation_id == conversation.id,
                GlobalAssistantAttachment.deleted_at.is_(None),
            )
            .all()
        )

    def read_attachment_content(self, row: GlobalAssistantAttachment) -> bytes:
        return self._resolve_attachment_path(row).read_bytes()

    def list_pinned_cases(self) -> list[str]:
        rows = (
            self.db.query(StewardCasePin)
            .filter(StewardCasePin.owner_id == self.owner_id)
            .order_by(StewardCasePin.created_at.desc())
            .all()
        )
        return [row.case_uuid for row in rows]

    def set_case_pin(self, case_uuid: str, pinned: bool) -> list[str]:
        existing = (
            self.db.query(StewardCasePin)
            .filter(
                StewardCasePin.owner_id == self.owner_id,
                StewardCasePin.case_uuid == case_uuid,
            )
            .first()
        )
        if pinned and existing is None:
            case = (
                self.db.query(GrievanceCase)
                .filter(GrievanceCase.case_uuid == case_uuid)
                .first()
            )
            if case is None:
                raise ChatHistoryNotFoundError("Case not found.")
            self.db.add(
                StewardCasePin(
                    owner_id=self.owner_id,
                    case_uuid=case_uuid,
                    created_at=_now(),
                )
            )
        if not pinned and existing is not None:
            self.db.delete(existing)
        self.db.commit()
        return self.list_pinned_cases()

    def _has_content(self, row: GlobalAssistantConversation) -> bool:
        message_count = (
            self.db.query(GlobalAssistantMessage.id)
            .filter(GlobalAssistantMessage.conversation_id == row.id)
            .count()
        )
        if message_count:
            return True
        attachment_count = (
            self.db.query(GlobalAssistantAttachment.id)
            .filter(
                GlobalAssistantAttachment.conversation_id == row.id,
                GlobalAssistantAttachment.deleted_at.is_(None),
            )
            .count()
        )
        return attachment_count > 0

    def _converted_case_id(self, case_uuid: str | None) -> str | None:
        if not case_uuid:
            return None
        case = (
            self.db.query(GrievanceCase)
            .filter(GrievanceCase.case_uuid == case_uuid)
            .first()
        )
        if case is None:
            return None
        return str(case.id)

    def _summary(self, row: GlobalAssistantConversation) -> GlobalConversationSummary:
        live_attachments = [
            item for item in (row.attachments or []) if item.deleted_at is None
        ]
        return GlobalConversationSummary(
            conversation_uuid=UUID(row.conversation_uuid),
            title=row.title,
            title_source=row.title_source if row.title_source in {"fallback", "auto", "manual"} else "fallback",
            preview=row.preview_text,
            pinned=bool(row.pinned),
            status="active" if row.status == "active" else "archived",
            converted_case_uuid=UUID(row.converted_case_uuid) if row.converted_case_uuid else None,
            converted_case_id=self._converted_case_id(row.converted_case_uuid),
            created_at=row.created_at,
            updated_at=row.updated_at,
            message_count=len(row.messages or []),
            attachment_count=len(live_attachments),
        )

    @staticmethod
    def _messages(row: GlobalAssistantConversation) -> list[GlobalConversationMessage]:
        items: list[GlobalConversationMessage] = []
        for message in row.messages or []:
            metadata = message.message_metadata if isinstance(message.message_metadata, dict) else {}
            citations_raw = metadata.get("citations") or []
            citations: list[FollowUpCitation] = []
            for item in citations_raw:
                if isinstance(item, dict):
                    try:
                        citations.append(FollowUpCitation.model_validate(item))
                    except Exception:
                        continue
            items.append(
                GlobalConversationMessage(
                    message_uuid=UUID(message.message_uuid),
                    role="assistant" if message.role == "assistant" else "user",
                    content=message.content,
                    created_at=message.created_at,
                    citations=citations,
                    disclosures=[
                        str(item)
                        for item in (metadata.get("disclosures") or [])
                        if str(item).strip()
                    ],
                    failed=bool(metadata.get("failed")),
                )
            )
        return items

    def _attachments(self, row: GlobalAssistantConversation) -> list[GlobalAttachmentSummary]:
        return [
            self._attachment_summary(item)
            for item in (row.attachments or [])
            if item.deleted_at is None
        ]

    @staticmethod
    def _attachment_summary(row: GlobalAssistantAttachment) -> GlobalAttachmentSummary:
        return GlobalAttachmentSummary(
            attachment_uuid=UUID(row.attachment_uuid),
            filename=row.original_filename,
            mime_type=row.mime_type,
            file_size=row.file_size,
            kind="image" if row.kind == "image" else "file",
            status="ready",
        )

    def _store_file(
        self,
        conversation: GlobalAssistantConversation,
        validated: ValidatedMedia,
    ) -> GlobalAssistantAttachment:
        attachment_uuid = str(uuid4())
        stored_filename, relative = self._storage().write(
            conversation.conversation_uuid, attachment_uuid, validated,
        )
        row = GlobalAssistantAttachment(
            attachment_uuid=attachment_uuid,
            conversation_id=conversation.id,
            original_filename=validated.filename,
            stored_filename=stored_filename,
            stored_path=relative,
            mime_type=validated.mime_type,
            file_size=len(validated.content),
            sha256=validated.sha256,
            kind=validated.kind if validated.kind in {"image", "text"} else "file",
            status="ready",
            created_at=_now(),
        )
        if row.kind == "text":
            row.kind = "file"
        self.db.add(row)
        self.db.flush()
        return row

    def _storage(self) -> AssistantAttachmentStorage:
        return AssistantAttachmentStorage(GLOBAL_ASSISTANT_ASSET_DIR, PROJECT_ROOT, self.owner_id)

    @staticmethod
    def _relative_storage_path(absolute: Path) -> str:
        return AssistantAttachmentStorage(GLOBAL_ASSISTANT_ASSET_DIR, PROJECT_ROOT, "").relative_path(absolute)

    def _resolve_attachment_path(self, row: GlobalAssistantAttachment) -> Path:
        return self._storage().resolve(
            row.conversation.conversation_uuid if row.conversation is not None else None,
            row.stored_filename,
        )

    @staticmethod
    def _assert_inside_root(path: Path) -> None:
        AssistantAttachmentStorage(GLOBAL_ASSISTANT_ASSET_DIR, PROJECT_ROOT, "").assert_inside_root(path)
