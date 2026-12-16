from __future__ import annotations

from io import BytesIO

from pypdf import PdfReader

PDF_MAGIC = b"%PDF"
MAX_EXTRACTED_CHARS = 20_000
NO_TEXT_NOTICE = (
    "This PDF was attached but contains no extractable text. "
    "It may be a scan or image-only file. Do not claim to have read its contents."
)


def looks_like_pdf(content: bytes) -> bool:
    return bool(content) and content.lstrip().startswith(PDF_MAGIC)


def extract_pdf_text_from_bytes(content: bytes) -> tuple[str, str]:
    """Return ``(text, status)`` where status is ok, empty, or unreadable."""
    if not looks_like_pdf(content):
        return "", "unreadable"
    try:
        reader = PdfReader(BytesIO(content))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                return "", "unreadable"
        parts: list[str] = []
        for page in reader.pages:
            parts.append(page.extract_text() or "")
        text = "\n".join(parts).strip()
        if not text:
            return "", "empty"
        if len(text) > MAX_EXTRACTED_CHARS:
            text = text[:MAX_EXTRACTED_CHARS]
        return text, "ok"
    except Exception:
        return "", "unreadable"


def extract_text_attachment_bytes(content: bytes) -> tuple[str, str]:
    try:
        text = content.decode("utf-8").strip()
    except UnicodeDecodeError:
        return "", "unreadable"
    if not text:
        return "", "empty"
    if len(text) > MAX_EXTRACTED_CHARS:
        text = text[:MAX_EXTRACTED_CHARS]
    return text, "ok"


def extract_supported_document_text(
    content: bytes,
    *,
    mime_type: str | None = None,
    filename: str | None = None,
) -> tuple[str, str]:
    """Extract usable text from PDF or UTF-8 text files.

    Images are not OCR'd. Scanned PDFs return status ``empty``.
    """
    claimed = (mime_type or "").lower().split(";")[0].strip()
    name = (filename or "").lower()
    if looks_like_pdf(content) or claimed == "application/pdf" or name.endswith(".pdf"):
        return extract_pdf_text_from_bytes(content)
    if claimed in {"text/plain", "text/markdown"} or name.endswith((".txt", ".md")):
        return extract_text_attachment_bytes(content)
    return "", "empty"


def bounded_attachment_notice(filename: str) -> str:
    safe = (filename or "document.pdf").strip() or "document.pdf"
    return f"{safe}: {NO_TEXT_NOTICE}"
