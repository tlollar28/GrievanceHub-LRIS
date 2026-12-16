"""Add composite indexes for case-scoped queries.

Revision ID: i0j1k2l3m4n5
Revises: h9c0d1e2f3a4
Create Date: 2026-07-26

Existing composite indexes already cover case_id lookups on case_steps,
case_saved_artifacts, and case_assets. Existing idempotency indexes are unchanged.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "i0j1k2l3m4n5"
down_revision: Union[str, Sequence[str], None] = "h9c0d1e2f3a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Supports recent and paginated message reads ordered by created_at and id.
    op.create_index(
        "ix_case_messages_case_id_created_at",
        "case_messages",
        ["case_id", "created_at", "id"],
        unique=False,
    )
    # Serves saved_case_service's ROW_NUMBER() OVER (PARTITION BY case_id
    # ORDER BY version_number DESC, id DESC) dashboard window query.
    op.create_index(
        "ix_case_report_versions_case_id_version",
        "case_report_versions",
        ["case_id", "version_number", "id"],
        unique=False,
    )
    # Serves saved_case_service's per-case outcome reads and its
    # PARTITION BY case_id ORDER BY recorded_at DESC, id DESC window query.
    op.create_index(
        "ix_case_step_outcomes_case_id_recorded_at",
        "case_step_outcomes",
        ["case_id", "recorded_at", "id"],
        unique=False,
    )
    # Supports per-case timeline reads and dashboard event ranking by timestamp and id.
    op.create_index(
        "ix_case_timeline_events_case_id_event_timestamp",
        "case_timeline_events",
        ["case_id", "event_timestamp", "id"],
        unique=False,
    )
    # Supports per-case draft reads ordered by created_at.
    op.create_index(
        "ix_case_form_draft_records_case_id_created_at",
        "case_form_draft_records",
        ["case_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_case_form_draft_records_case_id_created_at",
        table_name="case_form_draft_records",
    )
    op.drop_index(
        "ix_case_timeline_events_case_id_event_timestamp",
        table_name="case_timeline_events",
    )
    op.drop_index(
        "ix_case_step_outcomes_case_id_recorded_at",
        table_name="case_step_outcomes",
    )
    op.drop_index(
        "ix_case_report_versions_case_id_version",
        table_name="case_report_versions",
    )
    op.drop_index(
        "ix_case_messages_case_id_created_at",
        table_name="case_messages",
    )
