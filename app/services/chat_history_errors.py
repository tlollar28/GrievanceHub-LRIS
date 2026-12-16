"""Shared chat-history errors; public service imports remain compatible."""
class ChatHistoryError(Exception):
    pass


class ChatHistoryNotFoundError(ChatHistoryError):
    pass


class ChatHistoryConflictError(ChatHistoryError):
    def __init__(self, message: str, *, existing_attachment_uuid: str, filename: str):
        super().__init__(message)
        self.existing_attachment_uuid = existing_attachment_uuid
        self.filename = filename


class ChatHistoryValidationError(ChatHistoryError):
    pass
