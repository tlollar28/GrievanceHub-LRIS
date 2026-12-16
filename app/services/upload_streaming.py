"""Bounded application reads shared by upload routes."""
from fastapi import UploadFile
from app.services.media_validation import MediaValidationError

_ASSET_UPLOAD_CHUNK_BYTES = 1024 * 1024  # 1 MiB per read


async def read_upload_within_limit(
    file: UploadFile,
    max_bytes: int,
    *,
    content_length_header: str | None,
    chunk_size: int = _ASSET_UPLOAD_CHUNK_BYTES,
) -> bytes:
    """Read ``file`` in bounded chunks, rejecting as soon as the streamed
    byte count exceeds ``max_bytes``.

    Request Content-Length includes multipart framing, not only this file.
    Count actual file bytes regardless of missing, invalid or oversized headers.
    """
    del content_length_header
    if max_bytes < 0 or chunk_size <= 0:
        raise ValueError("Upload limits must be nonnegative with a positive chunk size.")

    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > max_bytes:
            raise MediaValidationError(
                f"File exceeds maximum size of {max_bytes} bytes."
            )
        chunks.append(chunk)
    return b"".join(chunks)
