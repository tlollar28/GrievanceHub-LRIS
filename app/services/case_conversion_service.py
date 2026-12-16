"""Explicit, idempotent promotion of approved global-assistant context."""

from __future__ import annotations

from app.services import case_message_commands
from app.services import case_repository
from pathlib import Path
from time import perf_counter
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import CASE_ASSET_DIR, PROJECT_ROOT
from app.database.models import GrievanceCase
from app.schemas.assistant_schema import (
    AssistantCaseConversionRequest,
    AssistantCaseConversionResponse,
    AssistantPriorTurn,
)
from app.services.ai_observability import ai_trace_span
from app.services.case_asset_service import CaseAssetService, StagedCaseUpload
from app.services.case_memory_service import CaseMemoryService
from app.services.case_service import CaseService
from app.services.global_chat_history_service import (
    ChatHistoryNotFoundError,
    GlobalChatHistoryService,
)


class CaseConversionService:
    """Convert supplied or stored assistant context after an explicit steward action."""

    @staticmethod
    def _normalize(value: str, *, limit: int) -> str:
        return " ".join(str(value or "").split())[:limit].strip()

    @classmethod
    def _derive_case_text(
        cls,
        request: AssistantCaseConversionRequest,
    ) -> tuple[str, str]:
        """Conservatively extract title/summary without adding unsupported facts."""

        user_text = next(
            (
                turn.content
                for turn in request.turns
                if turn.role == "user" and turn.content.strip()
            ),
            None,
        )
        context_text = user_text or next(
            (turn.content for turn in request.turns if turn.content.strip()),
            None,
        )
        if context_text is None and request.attachments:
            context_text = request.attachments[0].text
        if context_text is None:
            context_text = "New grievance matter"

        summary = cls._normalize(context_text, limit=1_000)
        title = cls._normalize(context_text, limit=80)
        if not title and request.attachments:
            title = cls._normalize(request.attachments[0].name, limit=80)
        return title or "New grievance matter", summary

    @staticmethod
    def _case_uuid(idempotency_key: UUID) -> str:
        return str(
            uuid5(
                NAMESPACE_URL,
                f"grievancehub:assistant-case-conversion:{idempotency_key}",
            )
        )

    @staticmethod
    def _response_for_existing(
        case: GrievanceCase,
        *,
        idempotency_key: str,
    ) -> AssistantCaseConversionResponse:
        messages = [
            message
            for message in case.messages
            if isinstance(message.message_metadata, dict)
            and message.message_metadata.get("context_transfer_id") == idempotency_key
        ]
        assets = [
            asset
            for asset in case.assets
            if isinstance(asset.asset_metadata, dict)
            and asset.asset_metadata.get("context_transfer_id") == idempotency_key
        ]
        return AssistantCaseConversionResponse(
            case_uuid=UUID(case.case_uuid),
            title=case.title,
            created=False,
            transferred_turn_count=len(messages),
            promoted_attachment_count=len(assets),
            asset_uuids=[UUID(asset.asset_uuid) for asset in assets],
        )

    @staticmethod
    def _cleanup_uncommitted_files(stored_paths: list[str]) -> None:
        root = CASE_ASSET_DIR.resolve()
        for stored_path in stored_paths:
            candidate = Path(stored_path)
            if not candidate.is_absolute():
                candidate = PROJECT_ROOT / candidate
            candidate = candidate.resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            candidate.unlink(missing_ok=True)
            try:
                candidate.parent.rmdir()
            except OSError:
                pass

    @classmethod
    def convert(
        cls,
        db: Session,
        request: AssistantCaseConversionRequest,
        *,
        owner_id: str | None = None,
    ) -> AssistantCaseConversionResponse:
        transfer_id = str(request.idempotency_key)
        case_uuid = cls._case_uuid(request.idempotency_key)
        history = None
        source_conversation = None
        if request.conversation_uuid is not None:
            if not owner_id:
                raise ChatHistoryNotFoundError("Conversation not found.")
            history = GlobalChatHistoryService(db, owner_id)
            source_conversation = history._require_owned(str(request.conversation_uuid))
            if not request.turns:
                request.turns = [
                    AssistantPriorTurn(role=message.role, content=message.content)
                    for message in source_conversation.messages
                    if message.role in {"user", "assistant"} and message.content.strip()
                ]
        transferred_turn_count = len(request.turns)
        title, summary = cls._derive_case_text(request)

        with ai_trace_span(
            "case_conversion",
            transferred_turn_count=transferred_turn_count,
            attachment_count=len(request.attachments),
        ) as span:
            existing = case_repository._get_case_row(db, case_uuid)
            if isinstance(existing, GrievanceCase):
                response = cls._response_for_existing(
                    case_repository.get_case(db, case_uuid),
                    idempotency_key=transfer_id,
                )
                span.update(
                    case_uuid=case_uuid,
                    persistence_latency_ms=0.0,
                )
                return response

            started = perf_counter()
            stored_paths: list[str] = []
            asset_uuids: list[UUID] = []
            try:
                # Stage attachment bytes before case creation acquires mutation locks.
                # The case_created event locks the case row and then Case Memory.
                # Keep filesystem and attachment reads outside that locked section.
                asset_service = CaseAssetService(db)
                staged_uploads: list[tuple[StagedCaseUpload, bool]] = []
                for attachment in request.attachments:
                    staged = asset_service.stage_uploaded_document(
                        case_uuid,
                        filename=attachment.name,
                        content=attachment.text.encode("utf-8"),
                        mime_type=attachment.media_type,
                        asset_metadata={
                            "origin": "global_assistant_context",
                            "context_transfer_id": transfer_id,
                        },
                    )
                    stored_paths.append(staged.stored_path)
                    staged_uploads.append((staged, False))

                if source_conversation is not None and history is not None:
                    for stored in history.list_live_attachments(source_conversation):
                        body = history.read_attachment_content(stored)
                        staged = asset_service.stage_uploaded_document(
                            case_uuid,
                            filename=stored.original_filename,
                            content=body,
                            mime_type=stored.mime_type,
                            asset_metadata={
                                "origin": "global_assistant_context",
                                "context_transfer_id": transfer_id,
                                "source_attachment_uuid": stored.attachment_uuid,
                            },
                        )
                        stored_paths.append(staged.stored_path)
                        staged_uploads.append((staged, True))

                # Persist case data and context in one database transaction.
                # Mutation locks remain held until commit or rollback.
                case = CaseService.create_case(
                    db,
                    question=summary,
                    user_name=request.user_name,
                    local_number=request.local_number,
                    title=title,
                    case_uuid=case_uuid,
                    commit=False,
                )

                message_ids: list[int] = []
                for index, turn in enumerate(request.turns):
                    message = case_message_commands.add_message(
                        db,
                        case_uuid,
                        turn.role,
                        turn.content,
                        {
                            "intent": "context_transfer",
                            "source": "global_assistant",
                            "context_transfer_id": transfer_id,
                            "transfer_index": index,
                        },
                        commit=False,
                    )
                    message_ids.append(message.id)

                if message_ids:
                    CaseMemoryService(db).publish_conversation_event(
                        case_uuid,
                        meaning={
                            "problem_discussed": summary,
                            "conclusion_reached": None,
                            "decision_made": {},
                            "unresolved_questions": [],
                            "accepted": [],
                            "rejected": [],
                            "report_resulted": False,
                        },
                        message_ids=message_ids,
                        commit=False,
                    )

                for staged, allow_duplicate in staged_uploads:
                    upload = asset_service.persist_staged_upload(
                        case_uuid,
                        staged,
                        uploaded_by=request.user_name,
                        source=request.source,
                        commit=False,
                        allow_duplicate=allow_duplicate,
                    )
                    asset_uuids.append(UUID(upload.asset.asset_uuid))

                if source_conversation is not None and history is not None:
                    history.mark_converted(source_conversation, case_uuid)
                    history.start_new()

                user_texts = [
                    turn.content
                    for turn in request.turns
                    if turn.role == "user" and turn.content.strip()
                ]
                if user_texts:
                    from app.services.canonical_fact_service import CanonicalFactService

                    CanonicalFactService(db).apply_interaction_facts(
                        case_uuid,
                        conversation_texts=user_texts,
                        commit=False,
                    )

                db.commit()
            except IntegrityError:
                db.rollback()
                cls._cleanup_uncommitted_files(stored_paths)
                winner = case_repository._get_case_row(db, case_uuid)
                if not isinstance(winner, GrievanceCase):
                    raise
                response = cls._response_for_existing(
                    case_repository.get_case(db, case_uuid),
                    idempotency_key=transfer_id,
                )
                span.update(
                    case_uuid=case_uuid,
                    persistence_latency_ms=round(
                        (perf_counter() - started) * 1_000,
                        3,
                    ),
                )
                return response
            except Exception:
                db.rollback()
                cls._cleanup_uncommitted_files(stored_paths)
                raise

            latency_ms = round((perf_counter() - started) * 1_000, 3)
            span.update(
                case_uuid=case_uuid,
                persistence_latency_ms=latency_ms,
            )
            return AssistantCaseConversionResponse(
                case_uuid=UUID(case.case_uuid),
                title=case.title,
                created=True,
                transferred_turn_count=transferred_turn_count,
                promoted_attachment_count=len(asset_uuids),
                asset_uuids=asset_uuids,
                source_conversation_uuid=(
                    UUID(source_conversation.conversation_uuid)
                    if source_conversation is not None
                    else request.conversation_uuid
                ),
            )
