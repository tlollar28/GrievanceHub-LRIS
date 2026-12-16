"""Browser-safe API boundary for the global assistant and Chat History."""

from __future__ import annotations

from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.schemas.assistant_schema import (
    AssistantCaseConversionRequest,
    AssistantCaseConversionResponse,
    AssistantInteractionRequest,
    AssistantInteractionResponse,
    AssistantPriorTurn,
    AssistantTextAttachment,
)
from app.schemas.chat_history_schema import (
    ActiveConversationResponse,
    BulkDeleteRequest,
    BulkDeleteResponse,
    ChatHistorySort,
    GlobalConversationDetail,
    GlobalConversationListResponse,
    GlobalConversationSummary,
    PinCaseRequest,
    PinnedCaseListResponse,
    RestoreConversationsRequest,
    RestoreConversationsResponse,
    StewardSessionResponse,
    UpdateConversationRequest,
)
from app.services.case_conversion_service import CaseConversionService
from app.services.chat_response_contract import MultimodalImage
from app.services.global_assistant_service import GlobalAssistantService
from app.services.global_chat_history_service import (
    ChatHistoryConflictError,
    ChatHistoryError,
    ChatHistoryNotFoundError,
    ChatHistoryValidationError,
    GlobalChatHistoryService,
)
from app.services.document_text import (
    bounded_attachment_notice,
    extract_supported_document_text,
)
from app.services.media_validation import MediaValidationError
from app.services.steward_session import resolve_steward_session


router = APIRouter(prefix="/assistant", tags=["Global Assistant"])


def _ignore_browser_credentials(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    """Keep browser requests unprivileged even if credentials are supplied."""

    del authorization, x_api_key


def _owner_id(
    request: Request,
    response: Response,
    _: None = Depends(_ignore_browser_credentials),
) -> str:
    return resolve_steward_session(request, response).owner_id


def _history(db: Session, owner_id: str) -> GlobalChatHistoryService:
    return GlobalChatHistoryService(db, owner_id)


def _http_history_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ChatHistoryNotFoundError):
        return HTTPException(status_code=404, detail=str(exc) or "Not found.")
    if isinstance(exc, ChatHistoryConflictError):
        return HTTPException(
            status_code=409,
            detail={
                "code": "duplicate_attachment",
                "message": str(exc),
                "existing_attachment_uuid": exc.existing_attachment_uuid,
                "filename": exc.filename,
            },
        )
    if isinstance(exc, (ChatHistoryValidationError, MediaValidationError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=503, detail="The assistant is temporarily unavailable.")


@router.get("/session", response_model=StewardSessionResponse)
def get_steward_session(
    owner_id: str = Depends(_owner_id),
) -> StewardSessionResponse:
    del owner_id
    return StewardSessionResponse()


@router.get("/conversations", response_model=GlobalConversationListResponse)
def list_conversations(
    search: str | None = Query(default=None),
    sort: ChatHistorySort = Query(default="recently_updated"),
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> GlobalConversationListResponse:
    return _history(db, owner_id).list_history(search=search, sort=sort)


@router.get("/conversations/active", response_model=ActiveConversationResponse)
def get_active_conversation(
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> ActiveConversationResponse:
    return _history(db, owner_id).active_payload()


@router.post("/conversations/new", response_model=ActiveConversationResponse)
def start_new_conversation(
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> ActiveConversationResponse:
    history = _history(db, owner_id)
    history.start_new()
    db.commit()
    return history.active_payload()


@router.post("/conversations/discard", response_model=ActiveConversationResponse)
def discard_active_conversation(
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> ActiveConversationResponse:
    history = _history(db, owner_id)
    history.discard_active()
    db.commit()
    return history.active_payload()


@router.get(
    "/conversations/{conversation_uuid}",
    response_model=GlobalConversationDetail,
)
def get_conversation(
    conversation_uuid: str,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> GlobalConversationDetail:
    try:
        return _history(db, owner_id).get_detail(conversation_uuid)
    except ChatHistoryNotFoundError as exc:
        raise _http_history_error(exc) from exc


@router.post(
    "/conversations/{conversation_uuid}/activate",
    response_model=ActiveConversationResponse,
)
def activate_conversation(
    conversation_uuid: str,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> ActiveConversationResponse:
    history = _history(db, owner_id)
    try:
        history.activate(conversation_uuid)
        db.commit()
    except ChatHistoryNotFoundError as exc:
        raise _http_history_error(exc) from exc
    return history.active_payload()


@router.patch(
    "/conversations/{conversation_uuid}",
    response_model=GlobalConversationSummary,
)
def patch_conversation(
    conversation_uuid: str,
    body: UpdateConversationRequest,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> GlobalConversationSummary:
    history = _history(db, owner_id)
    try:
        summary = None
        if body.title is not None:
            summary = history.rename(conversation_uuid, body.title)
        if body.pinned is not None:
            summary = history.set_pinned(conversation_uuid, body.pinned)
        if summary is None:
            summary = history.get_detail(conversation_uuid).conversation
        db.commit()
        return summary
    except ChatHistoryError as exc:
        raise _http_history_error(exc) from exc


@router.post("/conversations/bulk-delete", response_model=BulkDeleteResponse)
def bulk_delete_conversations(
    body: BulkDeleteRequest,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> BulkDeleteResponse:
    result = _history(db, owner_id).soft_delete(
        str(item) for item in body.conversation_uuids
    )
    db.commit()
    return result


@router.post("/conversations/restore", response_model=RestoreConversationsResponse)
def restore_conversations(
    body: RestoreConversationsRequest,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> RestoreConversationsResponse:
    result = _history(db, owner_id).restore(
        str(item) for item in body.conversation_uuids
    )
    db.commit()
    return result


@router.post(
    "/conversations/{conversation_uuid}/attachments",
)
async def upload_conversation_attachment(
    conversation_uuid: str,
    request: Request,
    file: UploadFile = File(...),
    photos_only: bool = Form(False),
    allow_duplicate: bool = Form(False),
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
):
    from app.services.upload_streaming import read_upload_within_limit
    from app.settings import get_settings
    history = _history(db, owner_id)
    try:
        # Ownership is checked again by upload_attachment before persistence.
        history._require_owned(conversation_uuid)
        content = await read_upload_within_limit(
            file, get_settings().global_assistant_max_upload_bytes,
            content_length_header=request.headers.get("content-length"),
        )
        summary = history.upload_attachment(
            conversation_uuid,
            filename=file.filename,
            content=content,
            claimed_type=file.content_type,
            photos_only=photos_only,
            allow_duplicate=allow_duplicate,
        )
    except Exception as exc:
        raise _http_history_error(exc) from exc
    return summary.model_dump(mode="json")


@router.get("/conversations/{conversation_uuid}/attachments/{attachment_uuid}/content")
def get_conversation_attachment_content(
    conversation_uuid: str,
    attachment_uuid: str,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
):
    try:
        content, filename, mime_type = _history(db, owner_id).get_attachment_bytes(
            conversation_uuid,
            attachment_uuid,
        )
    except ChatHistoryNotFoundError as exc:
        raise _http_history_error(exc) from exc
    safe_name = filename.replace('"', "")
    return Response(
        content=content,
        media_type=mime_type,
        headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
        },
    )


@router.delete("/conversations/{conversation_uuid}/attachments/{attachment_uuid}")
def delete_conversation_attachment(
    conversation_uuid: str,
    attachment_uuid: str,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> Response:
    try:
        _history(db, owner_id).delete_attachment(conversation_uuid, attachment_uuid)
    except ChatHistoryNotFoundError as exc:
        raise _http_history_error(exc) from exc
    return Response(status_code=204)


@router.get("/case-pins", response_model=PinnedCaseListResponse)
def list_case_pins(
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> PinnedCaseListResponse:
    return PinnedCaseListResponse(
        case_uuids=[UUID(item) for item in _history(db, owner_id).list_pinned_cases()]
    )


@router.post("/case-pins", response_model=PinnedCaseListResponse)
def set_case_pin(
    body: PinCaseRequest,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> PinnedCaseListResponse:
    try:
        uuids = _history(db, owner_id).set_case_pin(str(body.case_uuid), body.pinned)
    except ChatHistoryNotFoundError as exc:
        raise _http_history_error(exc) from exc
    return PinnedCaseListResponse(case_uuids=[UUID(item) for item in uuids])


@router.post("/interactions", response_model=AssistantInteractionResponse)
def submit_assistant_interaction(
    body: AssistantInteractionRequest,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> AssistantInteractionResponse:
    history = _history(db, owner_id)
    conversation = history.ensure_active()
    if body.conversation_uuid and str(body.conversation_uuid) != conversation.conversation_uuid:
        try:
            conversation = history.activate(str(body.conversation_uuid))
        except ChatHistoryNotFoundError as exc:
            raise _http_history_error(exc) from exc

    stored_text: list[AssistantTextAttachment] = []
    images: list[MultimodalImage] = []
    for stored in history.list_live_attachments(conversation):
        try:
            content = history.read_attachment_content(stored)
        except ChatHistoryNotFoundError:
            continue
        if stored.kind == "image" or stored.mime_type.startswith("image/"):
            images.append(
                MultimodalImage(
                    filename=stored.original_filename,
                    mime_type=stored.mime_type,
                    content=content,
                )
            )
        elif stored.mime_type in {"text/plain", "text/markdown"}:
            try:
                stored_text.append(
                    AssistantTextAttachment(
                        name=stored.original_filename,
                        media_type=stored.mime_type,  # type: ignore[arg-type]
                        text=content.decode("utf-8"),
                    )
                )
            except UnicodeDecodeError:
                continue
        elif stored.mime_type == "application/pdf" or stored.kind == "file":
            extracted, status = extract_supported_document_text(
                content,
                mime_type=stored.mime_type,
                filename=stored.original_filename,
            )
            if extracted:
                stored_text.append(
                    AssistantTextAttachment(
                        name=stored.original_filename,
                        media_type="text/plain",
                        text=extracted,
                    )
                )
            elif status == "empty" and (
                stored.mime_type == "application/pdf"
                or str(stored.original_filename).lower().endswith(".pdf")
            ):
                stored_text.append(
                    AssistantTextAttachment(
                        name=stored.original_filename,
                        media_type="text/plain",
                        text=bounded_attachment_notice(stored.original_filename),
                    )
                )

    prior = body.prior_turns
    if conversation.messages:
        prior = [
            AssistantPriorTurn(role=item.role, content=item.content)  # type: ignore[arg-type]
            for item in conversation.messages[-24:]
            if item.role in {"user", "assistant"}
        ][-12:]

    try:
        result = GlobalAssistantService.answer_general(
            db,
            body.message,
            prior_turns=prior,
            attachments=[*stored_text, *body.attachments],
            current_case_uuid=body.current_case_uuid,
            images=images,
        )
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="The assistant is temporarily unavailable.",
        ) from None

    history.persist_assistant_turn(
        conversation,
        user_content=body.message,
        assistant_content=result.answer,
        assistant_metadata={
            "citations": [item.model_dump(mode="json") for item in result.citations],
            "disclosures": result.disclosures,
            "answer_type": result.answer_type,
            "retrieval_status": result.retrieval_status,
        },
    )
    return result.model_copy(
        update={"conversation_uuid": UUID(conversation.conversation_uuid)}
    )


@router.post(
    "/case-conversions",
    response_model=AssistantCaseConversionResponse,
)
def create_case_from_context(
    body: AssistantCaseConversionRequest,
    db: Session = Depends(get_db),
    owner_id: str = Depends(_owner_id),
) -> AssistantCaseConversionResponse:
    """Persist useful active context after one explicit steward action."""

    try:
        return CaseConversionService.convert(db, body, owner_id=owner_id)
    except ChatHistoryNotFoundError as exc:
        raise _http_history_error(exc) from exc
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="The working context could not be converted into a case.",
        ) from None
