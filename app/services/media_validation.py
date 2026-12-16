"""Content-based file and image validation for steward uploads.

Do not trust filename extensions or client Content-Type. Magic bytes are
checked first; supported images are then verified with Pillow.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from app.settings import get_settings

from app.services.document_text import extract_pdf_text_from_bytes, looks_like_pdf

JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
SUPPORTED_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
SUPPORTED_TEXT_TYPES = frozenset({"text/plain", "text/markdown"})
SUPPORTED_DOCUMENT_TYPES = frozenset({"application/pdf"})
SUPPORTED_ATTACHMENT_MESSAGE = (
    "PDF, TXT, MD, JPG, PNG, and WebP are supported."
)
HEIC_BRANDS = frozenset({b"heic", b"heix", b"heif", b"hevc", b"mif1", b"msf1"})


class MediaValidationError(ValueError):
    """User-facing upload rejection."""


@dataclass(frozen=True)
class ValidatedMedia:
    filename: str
    mime_type: str
    kind: str  # "image" | "text" | "file"
    content: bytes
    sha256: str


def safe_filename(filename: str | None) -> str:
    raw = (filename or "upload.bin").strip().replace("\\", "/").split("/")[-1]
    if not raw or raw in {".", ".."}:
        raw = "upload.bin"
    cleaned = "".join(
        character if character.isalnum() or character in ".-_ ()[]" else "_"
        for character in raw
    ).strip(" ._")
    if not cleaned:
        cleaned = "upload.bin"
    if len(cleaned) > 180:
        stem = Path(cleaned).stem[:160]
        suffix = Path(cleaned).suffix[:20]
        cleaned = f"{stem}{suffix}"
    return cleaned


def sniff_image_type(content: bytes) -> str | None:
    if content.startswith(JPEG_MAGIC):
        return "image/jpeg"
    if content.startswith(PNG_MAGIC):
        return "image/png"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if _looks_like_heic(content):
        return "image/heic"
    return None


def _looks_like_heic(content: bytes) -> bool:
    if len(content) < 12:
        return False
    if content[4:8] != b"ftyp":
        return False
    return content[8:12] in HEIC_BRANDS


def _verify_image_with_pillow(content: bytes, mime_type: str) -> None:
    try:
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise MediaValidationError(
            "Image dimensions exceed the supported pixel limit."
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise MediaValidationError("The selected image file is damaged or unreadable.") from exc

    try:
        with Image.open(io.BytesIO(content)) as image:
            image.load()
            detected = (image.format or "").upper()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise MediaValidationError(
            "Image dimensions exceed the supported pixel limit."
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise MediaValidationError("The selected image file is damaged or unreadable.") from exc

    expected = {
        "image/jpeg": {"JPEG"},
        "image/png": {"PNG"},
        "image/webp": {"WEBP"},
    }.get(mime_type, set())
    if expected and detected not in expected:
        raise MediaValidationError(
            "The file contents do not match a supported image type."
        )


def validate_image_bytes(
    content: bytes,
    *,
    filename: str | None,
    claimed_type: str | None = None,
    max_bytes: int | None = None,
) -> ValidatedMedia:
    if max_bytes is None:
        max_bytes = get_settings().global_assistant_image_max_bytes
    if not content:
        raise MediaValidationError("Uploaded file is empty.")
    if len(content) > max_bytes:
        raise MediaValidationError(
            f"Image exceeds maximum size of {max_bytes} bytes."
        )

    sniffed = sniff_image_type(content)
    if sniffed == "image/heic":
        raise MediaValidationError(
            "HEIC/HEIF photos are not supported. Use JPEG, PNG, or WebP."
        )
    if sniffed not in SUPPORTED_IMAGE_TYPES:
        raise MediaValidationError(
            "Only JPEG, PNG, and WebP photos are supported."
        )
    if claimed_type:
        normalized = claimed_type.lower().split(";")[0].strip()
        if normalized in {"image/jpg", "image/pjpeg"}:
            normalized = "image/jpeg"
        if normalized in {"image/heic", "image/heif"}:
            raise MediaValidationError(
                "HEIC/HEIF photos are not supported. Use JPEG, PNG, or WebP."
            )
        if normalized.startswith("image/") and normalized != sniffed:
            raise MediaValidationError(
                "The file extension or type does not match the image contents."
            )

    _verify_image_with_pillow(content, sniffed)
    import hashlib

    return ValidatedMedia(
        filename=safe_filename(filename),
        mime_type=sniffed,
        kind="image",
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
    )


def validate_global_text_bytes(
    content: bytes,
    *,
    filename: str | None,
    claimed_type: str | None = None,
) -> ValidatedMedia:
    if not content:
        raise MediaValidationError("Uploaded file is empty.")
    if len(content) > get_settings().global_assistant_max_text_bytes:
        raise MediaValidationError("Temporary text files must be 20 KB or smaller.")

    name = safe_filename(filename).lower()
    claimed = (claimed_type or "").lower().split(";")[0].strip()
    if name.endswith(".md") or claimed in {"text/markdown", "text/x-markdown"}:
        mime = "text/markdown"
    elif name.endswith(".txt") or claimed in {"text/plain", ""}:
        mime = "text/plain"
    else:
        raise MediaValidationError(SUPPORTED_ATTACHMENT_MESSAGE)

    if sniff_image_type(content) is not None:
        raise MediaValidationError(
            "The file extension or type does not match the file contents."
        )

    try:
        content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MediaValidationError("Text attachments must be valid UTF-8.") from exc

    import hashlib

    return ValidatedMedia(
        filename=safe_filename(filename),
        mime_type=mime,
        kind="text",
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
    )


def validate_global_pdf_bytes(
    content: bytes,
    *,
    filename: str | None,
    claimed_type: str | None = None,
) -> ValidatedMedia:
    if not content:
        raise MediaValidationError("Uploaded file is empty.")
    if len(content) > get_settings().global_assistant_max_upload_bytes:
        raise MediaValidationError(
            f"File exceeds maximum size of {get_settings().global_assistant_max_upload_bytes} bytes."
        )
    name = safe_filename(filename).lower()
    claimed = (claimed_type or "").lower().split(";")[0].strip()
    if claimed and claimed not in {"application/pdf", "application/x-pdf", ""} and not name.endswith(".pdf"):
        raise MediaValidationError(SUPPORTED_ATTACHMENT_MESSAGE)
    if not looks_like_pdf(content):
        raise MediaValidationError(
            "The file contents do not match a supported PDF document."
        )
    _text, status = extract_pdf_text_from_bytes(content)
    if status == "unreadable":
        raise MediaValidationError("The selected PDF is damaged or unreadable.")
    import hashlib

    return ValidatedMedia(
        filename=safe_filename(filename),
        mime_type="application/pdf",
        kind="file",
        content=content,
        sha256=hashlib.sha256(content).hexdigest(),
    )


def validate_global_attachment(
    content: bytes,
    *,
    filename: str | None,
    claimed_type: str | None = None,
    photos_only: bool = False,
) -> ValidatedMedia:
    sniffed = sniff_image_type(content)
    if photos_only or sniffed in SUPPORTED_IMAGE_TYPES or sniffed == "image/heic":
        return validate_image_bytes(
            content,
            filename=filename,
            claimed_type=claimed_type,
        )
    name = safe_filename(filename).lower()
    claimed = (claimed_type or "").lower().split(";")[0].strip()
    if (
        looks_like_pdf(content)
        or claimed in {"application/pdf", "application/x-pdf"}
        or name.endswith(".pdf")
    ):
        return validate_global_pdf_bytes(
            content,
            filename=filename,
            claimed_type=claimed_type,
        )
    if name.endswith(".docx") or claimed in {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/msword",
    }:
        raise MediaValidationError(SUPPORTED_ATTACHMENT_MESSAGE)
    return validate_global_text_bytes(
        content,
        filename=filename,
        claimed_type=claimed_type,
    )


def validate_case_photo(
    content: bytes,
    *,
    filename: str | None,
    claimed_type: str | None = None,
) -> ValidatedMedia:
    return validate_image_bytes(
        content,
        filename=filename,
        claimed_type=claimed_type,
        max_bytes=get_settings().case_asset_max_upload_bytes,
    )
