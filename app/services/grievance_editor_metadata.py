"""Editor projection of the authoritative template registry."""
from app.services.grievance_form_draft_builder import (
    get_exact_template_field_mappings, OFFICIAL_STEP_1_TEMPLATE_ID, OFFICIAL_STEP_2_TEMPLATE_ID,
)

# Presentation-only layout choices; required/protected/editable policy comes
# exclusively from the authoritative field mappings.
_MULTILINE_FIELDS = frozenset(['corrective_action_requested', 'facts_continued', 'facts_datetime_location', 'facts_what_happened', 'home_address', 'union_business_address', 'violation_articles_citations', 'violation_local_mou', 'violation_national', 'violation_other_grounds'])


def editor_metadata() -> dict:
    return {
        template: [
            {"id": m.field_id, "label": m.official_label, "section": m.section_name,
             "page": m.page_number, "required": m.required_before_approval,
             "protected": m.protected_never_invent, "editable": m.steward_editable,
             "multiline": m.field_id in _MULTILINE_FIELDS}
            for m in get_exact_template_field_mappings(template)
        ]
        for template in (OFFICIAL_STEP_1_TEMPLATE_ID, OFFICIAL_STEP_2_TEMPLATE_ID)
    }
