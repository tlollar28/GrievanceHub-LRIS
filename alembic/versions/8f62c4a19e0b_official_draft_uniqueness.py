"""Enforce unique official grievance draft versions per case.

Revision ID: 8f62c4a19e0b
Revises: d0b3c4e5f6a7
"""

from alembic import op
import sqlalchemy as sa

revision = "8f62c4a19e0b"
down_revision = "d0b3c4e5f6a7"
branch_labels = None
depends_on = None

INDEX_NAME = "ux_case_form_drafts_official_version"


def upgrade() -> None:
    bind = op.get_bind()

    duplicate = bind.execute(
        sa.text(
            "SELECT case_id, draft_version, COUNT(*) AS duplicate_count "
            "FROM case_form_draft_records "
            "WHERE is_official IS TRUE "
            "GROUP BY case_id, draft_version "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1"
        )
    ).first()

    if duplicate is not None:
        raise RuntimeError(
            "Official draft migration refused: duplicate versions "
            f"case_id={duplicate.case_id}, "
            f"draft_version={duplicate.draft_version}, "
            f"count={duplicate.duplicate_count}. "
            "Review existing records before migration."
        )

    op.create_index(
        INDEX_NAME,
        "case_form_draft_records",
        ["case_id", "draft_version"],
        unique=True,
        postgresql_where=sa.text("is_official IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index(
        INDEX_NAME,
        table_name="case_form_draft_records",
    )
