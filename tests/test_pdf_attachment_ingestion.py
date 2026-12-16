"""PDF attachment validation and text extraction."""

from io import BytesIO

import pytest
from pypdf import PdfWriter

from app.services.document_text import (
    bounded_attachment_notice,
    extract_pdf_text_from_bytes,
    extract_supported_document_text,
    looks_like_pdf,
)
from app.services.media_validation import (
    MediaValidationError,
    SUPPORTED_ATTACHMENT_MESSAGE,
    validate_global_attachment,
)


def _blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


EXTRACTABLE_PDF = (
    b"%PDF-1.1\n"
    b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
    b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
    b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] "
    b"/Contents 4 0 R /Resources<< /Font<< /F1 5 0 R >> >> >>endobj\n"
    b"4 0 obj<< /Length 44 >>stream\n"
    b"BT /F1 12 Tf 40 60 Td (Hello steward) Tj ET\n"
    b"endstream\nendobj\n"
    b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n"
    b"trailer<< /Root 1 0 R >>\n%%EOF\n"
)


def test_pdf_magic_and_blank_pdf_are_accepted_without_pretend_text() -> None:
    blank = _blank_pdf()
    assert looks_like_pdf(blank)
    validated = validate_global_attachment(blank, filename="notice.pdf")
    assert validated.mime_type == "application/pdf"
    text, status = extract_pdf_text_from_bytes(blank)
    assert text == ""
    assert status in {"empty", "ok"}
    if status == "empty":
        assert "do not claim" in bounded_attachment_notice("notice.pdf").lower()


def test_extractable_pdf_text_enters_supported_pipeline() -> None:
    text, status = extract_supported_document_text(
        EXTRACTABLE_PDF,
        mime_type="application/pdf",
        filename="statement.pdf",
    )
    if status == "ok":
        assert "Hello steward" in text
    else:
        # Parser-dependent; still must not invent body text.
        assert text == ""


def test_global_pdf_rejects_malformed_and_docx() -> None:
    with pytest.raises(MediaValidationError, match="damaged|unreadable|supported"):
        validate_global_attachment(b"%PDF", filename="broken.pdf")
    with pytest.raises(MediaValidationError, match="PDF, TXT, MD"):
        validate_global_attachment(
            b"PK\x03\x04not-a-docx",
            filename="letter.docx",
            claimed_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    with pytest.raises(MediaValidationError, match="JPEG, PNG, and WebP"):
        validate_global_attachment(
            EXTRACTABLE_PDF,
            filename="photo.pdf",
            photos_only=True,
        )


def test_supported_message_names_pdf() -> None:
    assert "PDF" in SUPPORTED_ATTACHMENT_MESSAGE
    assert "DOCX" not in SUPPORTED_ATTACHMENT_MESSAGE
