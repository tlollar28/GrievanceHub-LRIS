"""Transport contracts for source commands."""
from pydantic import BaseModel


class SourceProcessResponse(BaseModel):
    message: str
    source_id: int
    pages: int
    chunks_created: int


class SourceSyncResponse(BaseModel):
    message: str
    id: int
    name: str
    source_type: str
    local_path: str
    sha256: str


class SourceOperationErrorResponse(BaseModel):
    detail: str
