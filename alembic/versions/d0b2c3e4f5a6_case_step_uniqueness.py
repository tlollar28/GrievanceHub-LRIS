"""Enforce one row per grievance step type within each case.

Revision ID: d0b2c3e4f5a6
Revises: d0b1c2e3f4a5
"""

from alembic import op
import sqlalchemy as sa

revision = "d0b2c3e4f5a6"
down_revision = "d0b1c2e3f4a5"
branch_labels = None
depends_on = None

CONSTRAINT = "uq_case_steps_case_id_step_type"


def upgrade() -> None:
    bind = op.get_bind()

    duplicate = bind.execute(
        sa.text(
            "SELECT case_id, step_type, COUNT(*) AS duplicate_count "
            "FROM case_steps "
            "GROUP BY case_id, step_type "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1"
        )
    ).first()

    if duplicate is not None:
        raise RuntimeError(
            "DB-02 migration refused: duplicate grievance steps exist "
            f"for case_id={duplicate.case_id}, "
            f"step_type={duplicate.step_type}, "
            f"count={duplicate.duplicate_count}. "
            "Review affected records and their history before migration."
        )

    op.create_unique_constraint(
        CONSTRAINT,
        "case_steps",
        ["case_id", "step_type"],
    )


def downgrade() -> None:
    op.drop_constraint(
        CONSTRAINT,
        "case_steps",
        type_="unique",
    )
