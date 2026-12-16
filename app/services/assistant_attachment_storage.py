"""Owner-scoped assistant attachment bytes; no session or transaction methods."""
from pathlib import Path
from uuid import UUID
from app.services.chat_history_errors import ChatHistoryNotFoundError, ChatHistoryValidationError
from app.services.media_validation import ValidatedMedia, safe_filename


class AssistantAttachmentStorage:
    def __init__(self, root: Path, project_root: Path, owner_id: str):
        self.root = root
        self.project_root = project_root
        self.owner_id = owner_id

    def assert_inside_root(self, path: Path) -> None:
        try:
            path.resolve().relative_to(self.root.resolve())
        except ValueError as exc:
            raise ChatHistoryValidationError("Invalid attachment storage path.") from exc

    def relative_path(self, absolute: Path) -> str:
        try:
            return str(absolute.relative_to(self.project_root))
        except ValueError:
            return str(absolute)

    def write(self, conversation_uuid: str, attachment_uuid: str, validated: ValidatedMedia) -> tuple[str, str]:
        try:
            UUID(conversation_uuid)
            UUID(attachment_uuid)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ChatHistoryValidationError("Invalid attachment identifier.") from exc
        stored_filename = f"{attachment_uuid}_{safe_filename(validated.filename)}"
        directory = self.root / self.owner_id[:16] / conversation_uuid
        self.assert_inside_root(directory)
        absolute = (directory / stored_filename).resolve()
        self.assert_inside_root(absolute)
        directory.mkdir(parents=True, exist_ok=True)
        try:
            absolute.write_bytes(validated.content)
        except OSError:
            self.assert_inside_root(absolute)
            absolute.unlink(missing_ok=True)
            raise
        return stored_filename, self.relative_path(absolute)

    def resolve(self, conversation_uuid: str | None, stored_filename: str) -> Path:
        root = self.root.resolve()
        owner_dir = (self.root / self.owner_id[:16]).resolve()
        conversation_dir = (owner_dir / conversation_uuid if conversation_uuid is not None else owner_dir).resolve()
        stored_name = Path(stored_filename.replace("\\", "/")).name
        candidate = (conversation_dir / stored_name).resolve()
        try:
            candidate.relative_to(root)
            candidate.relative_to(conversation_dir)
        except ValueError as exc:
            raise ChatHistoryNotFoundError("Attachment not found.") from exc
        if not candidate.is_file():
            raise ChatHistoryNotFoundError("Attachment not found.")
        return candidate
