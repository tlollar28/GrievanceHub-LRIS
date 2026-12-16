"""Build grievance model prompts and admit only grounded, non-protected proposals."""
from __future__ import annotations
import json
import re
from typing import Any

_MODEL_ELIGIBLE_FIELDS = frozenset(
    {
        "facts_what_happened",
        "facts_datetime_location",
        "facts_continued",
    }
)

LEGAL_FIELDS = frozenset(
    {
        "violation_national",
        "violation_articles_citations",
        "violation_other_grounds",
    }
)


def system_prompt() -> str:
    return (
        "You draft values for an official union grievance form. Use only the "
        "authoritative case context provided. Never invent names, IDs, dates, "
        "locations, supervisors, management statements, disciplinary facts, "
        "procedural dates, contract provisions, or remedies. Unknown values "
        "must remain blank. Use grounded authority only; do not infer an "
        "article or remedy. Distinguish case facts from concise union advocacy. "
        "Return JSON only. Each proposed field must include source_refs naming "
        "the supplied source_id values that support it. Omit unsupported fields."
    )


def user_prompt(context: dict[str, Any]) -> str:
    return (
        "Generate concise official-form-appropriate values only for these "
        "narrative fields when supported: "
        f"{', '.join(sorted(_MODEL_ELIGIBLE_FIELDS))}. "
        "Do not return protected identity, personnel, signature, or date fields. "
        "Contract-violation fields require at least one authority:* source_ref. "
        "Return exactly: "
        '{"field_values":{"field_id":{"value":"text","source_refs":["source_id"]}}}.'
        "\n\nAUTHORITATIVE_CONTEXT:\n"
        + json.dumps(context, ensure_ascii=False, default=str)
    )


def validated_model_values(
    payload: dict[str, Any],
    *,
    mappings: list[Any],
    source_ids: set[str],
    source_context: dict | None = None,
) -> dict[str, str]:
    mapping_by_id = {mapping.field_id: mapping for mapping in mappings}
    raw_fields = payload.get("field_values")
    if not isinstance(raw_fields, dict):
        raise ValueError("Grievance model response is missing field_values.")

    accepted: dict[str, str] = {}
    for field_id, raw in raw_fields.items():
        if field_id not in _MODEL_ELIGIBLE_FIELDS:
            continue
        mapping = mapping_by_id.get(field_id)
        if mapping is None or mapping.protected_never_invent:
            continue
        if not isinstance(raw, dict):
            continue
        value = raw.get("value")
        refs = raw.get("source_refs")
        if not isinstance(value, str) or not value.strip():
            continue
        if not isinstance(refs, list):
            continue
        cleaned_refs = {
            str(ref).strip()
            for ref in refs
            if str(ref).strip() in source_ids
        }
        if not cleaned_refs:
            continue
        # Facts may quote evidence, but a valid reference alone does not
        # authenticate extra wording appended to the quoted passage.
        quotes = re.findall(r'["“]([^"”]+)["”]', value)
        if quotes:
            from app.services.relevance_utils import verify_quote_in_chunk

            def source_texts(node):
                if isinstance(node, dict):
                    if node.get("source_id") in cleaned_refs:
                        yield from strings(node)
                    else:
                        for child in node.values():
                            yield from source_texts(child)
                elif isinstance(node, list):
                    for child in node:
                        yield from source_texts(child)

            def strings(node):
                if isinstance(node, str):
                    yield node
                elif isinstance(node, dict):
                    for child in node.values():
                        yield from strings(child)
                elif isinstance(node, list):
                    for child in node:
                        yield from strings(child)

            passages = list(source_texts(source_context or {}))
            if any(not any(verify_quote_in_chunk(quote, passage) for passage in passages) for quote in quotes):
                continue
        if field_id in LEGAL_FIELDS and not any(
            ref.startswith("authority:") for ref in cleaned_refs
        ):
            continue
        accepted[field_id] = value.strip()
    return accepted
