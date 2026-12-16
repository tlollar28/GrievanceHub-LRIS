"""Pure required/protected-field validation over authoritative mapping values."""
from __future__ import annotations
from app.schemas.grievance_form_draft_schema import (
    DraftFieldValue, DraftValidationResult, MissingRequiredField, ProtectedNeverInventWarning,
)

def _normalize_value(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _validate_draft_fields(
    fields: dict[str, DraftFieldValue],
) -> DraftValidationResult:
    missing_required: list[MissingRequiredField] = []
    protected_warnings: list[ProtectedNeverInventWarning] = []

    for field in fields.values():
        mapping = field.mapping
        has_value = _normalize_value(field.value) is not None

        if mapping.protected_never_invent and not has_value:
            protected_warnings.append(
                ProtectedNeverInventWarning(
                    field_id=field.field_id,
                    official_label=mapping.official_label,
                    page_number=mapping.page_number,
                    reason=(
                        "Protected field left blank — automated prefill must not invent."
                    ),
                )
            )

        if mapping.required_before_approval and not has_value:
            missing_required.append(
                MissingRequiredField(
                    field_id=field.field_id,
                    official_label=mapping.official_label,
                    page_number=mapping.page_number,
                    section_name=mapping.section_name,
                )
            )

    if missing_required:
        status = "pending_required_fields"
        ready = False
    else:
        status = "ready_for_steward_review"
        ready = True

    return DraftValidationResult(
        status=status,
        missing_required_fields=missing_required,
        protected_field_warnings=protected_warnings,
        ready_for_steward_review=ready,
    )
