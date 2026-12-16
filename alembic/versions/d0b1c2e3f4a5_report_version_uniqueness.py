"""Enforce unique report versions within each case.

Revision ID: d0b1c2e3f4a5
Revises: k2l3m4n5o6p7
"""

from alembic import op
import sqlalchemy as sa

revision = "d0b1c2e3f4a5"
down_revision = "k2l3m4n5o6p7"
branch_labels = None
depends_on = None

CONSTRAINT = "uq_case_report_versions_case_id_version_number"


def upgrade() -> None:
    bind = op.get_bind()

    duplicate = bind.execute(
        sa.text(
            "SELECT case_id, version_number, COUNT(*) AS duplicate_count "
            "FROM case_report_versions "
            "GROUP BY case_id, version_number "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1"
        )
    ).first()

    if duplicate is not None:
        raise RuntimeError(
            "DB-01 migration refused: duplicate report versions exist "
            f"for case_id={duplicate.case_id}, "
            f"version_number={duplicate.version_number}, "
            f"count={duplicate.duplicate_count}. "
            "Review and reconcile affected historical records first."
        )

    op.create_unique_constraint(
        CONSTRAINT,
        "case_report_versions",
        ["case_id", "version_number"],
    )


def downgrade() -> None:
    op.drop_constraint(
        CONSTRAINT,
        "case_report_versions",
        type_="unique",
    )
