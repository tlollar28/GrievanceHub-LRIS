"""Pure reference normalization and report grouping keys.

These keys group report references; they never establish physical source identity,
quote eligibility, or provenance. Grounding remains owned by citation validation.
"""
from __future__ import annotations

import re
from typing import Any

_PLACEHOLDER_VALUES = frozenset({"", "n/a", "na", "unknown", "none", "null"})

_DOCUMENT_TYPE_LABELS = {
    "CONTRACT": "National Agreement",
    "CIM": "CIM",
    "ELM": "ELM",
    "LMOU": "LMOU",
}

_PLACEHOLDER_PATTERN = re.compile(
    r"\b(unknown|n/a|none|null|section unknown)\b",
    re.IGNORECASE,
)

def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in _PLACEHOLDER_VALUES:
        return None
    return text


def normalize_quote(text: str | None) -> str:
    if not text:
        return ""
    collapsed = re.sub(r"\s+", " ", str(text).strip())
    return collapsed.lower()


def format_document_title(document_name: str | None, document_type: str | None = None) -> str | None:
    name = _clean(document_name)
    doc_type = _clean(document_type)
    if not name:
        return _DOCUMENT_TYPE_LABELS.get(doc_type or "", doc_type)

    upper_name = name.upper()
    if doc_type:
        type_upper = doc_type.upper()
        redundant_suffixes = (
            f" ({type_upper})",
            f" ({doc_type})",
            f" — {type_upper}",
            f" - {type_upper}",
        )
        for suffix in redundant_suffixes:
            if name.endswith(suffix):
                name = name[: -len(suffix)].strip()
                break

        if type_upper == "CIM" and "CIM" in upper_name:
            return name
        if type_upper == "CONTRACT" and ("NATIONAL AGREEMENT" in upper_name or "NPMHU" in upper_name):
            return name
        if type_upper == "ELM" and upper_name.startswith("ELM"):
            return name

    return name


def authority_identity_key(item: dict[str, Any]) -> tuple[str, ...]:
    citation = item.get("citation") or {}
    quote = normalize_quote(item.get("direct_quote"))
    return (
        (format_document_title(citation.get("document_name"), citation.get("document_type")) or "").lower(),
        (_clean(item.get("article_or_section") or citation.get("article_or_section")) or "").lower(),
        str(citation.get("page") if citation.get("page") is not None else "").lower(),
        quote,
    )


def authority_location_key(item: dict[str, Any]) -> tuple[str, ...]:
    citation = item.get("citation") or {}
    return (
        (format_document_title(citation.get("document_name"), citation.get("document_type")) or "").lower(),
        (_clean(item.get("article_or_section") or citation.get("article_or_section")) or "").lower(),
    )


def normalize_article_section_label(text: str | None) -> str | None:
    """Normalize article/section labels and remove redundant duplication."""
    raw = _clean(text)
    if not raw:
        return None

    article_match = re.search(r"article\s+([\d.]+)", raw, re.IGNORECASE)
    section_match = re.search(r"section\s+([\d.]+)", raw, re.IGNORECASE)
    article_num = article_match.group(1) if article_match else None
    section_num = section_match.group(1) if section_match else None

    if article_num and section_num:
        if article_num == section_num:
            return f"Article {article_num}"
        return f"Article {article_num}, Section {section_num}"

    if article_num:
        return f"Article {article_num}"
    if section_num:
        return f"Section {section_num}"

    if _PLACEHOLDER_PATTERN.search(raw):
        return None
    return raw
