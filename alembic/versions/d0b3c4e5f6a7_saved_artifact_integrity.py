"""Enforce saved-artifact version and latest-official integrity.

Revision ID: d0b3c4e5f6a7
Revises: d0b2c3e4f5a6
"""

from alembic import op
import sqlalchemy as sa

revision = "d0b3c4e5f6a7"
down_revision = "d0b2c3e4f5a6"
branch_labels = None
depends_on = None

VERSION_CONSTRAINT = "uq_case_saved_artifacts_case_type_version"
LATEST_INDEX = "ux_case_saved_artifacts_one_latest_official"


def upgrade() -> None:
    bind = op.get_bind()

    duplicate_version = bind.execute(
        sa.text(
            "SELECT case_id, artifact_type, version_number, "
            "COUNT(*) AS duplicate_count "
            "FROM case_saved_artifacts "
            "GROUP BY case_id, artifact_type, version_number "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1"
        )
    ).first()

    if duplicate_version is not None:
        raise RuntimeError(
            "Saved-artifact migration refused: duplicate version "
            f"case_id={duplicate_version.case_id}, "
            f"artifact_type={duplicate_version.artifact_type}, "
            f"version_number={duplicate_version.version_number}, "
            f"count={duplicate_version.duplicate_count}. "
            "Review the affected records before migration."
        )

    duplicate_latest = bind.execute(
        sa.text(
            "SELECT case_id, artifact_type, "
            "COUNT(*) AS duplicate_count "
            "FROM case_saved_artifacts "
            "WHERE is_latest_official IS TRUE "
            "GROUP BY case_id, artifact_type "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1"
        )
    ).first()

    if duplicate_latest is not None:
        raise RuntimeError(
            "Saved-artifact migration refused: multiple latest "
            f"artifacts for case_id={duplicate_latest.case_id}, "
            f"artifact_type={duplicate_latest.artifact_type}, "
            f"count={duplicate_latest.duplicate_count}. "
            "Review the affected history before migration."
        )

    op.create_unique_constraint(
        VERSION_CONSTRAINT,
        "case_saved_artifacts",
        ["case_id", "artifact_type", "version_number"],
    )

    op.create_index(
        LATEST_INDEX,
        "case_saved_artifacts",
        ["case_id", "artifact_type"],
        unique=True,
        postgresql_where=sa.text("is_latest_official IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index(
        LATEST_INDEX,
        table_name="case_saved_artifacts",
    )

    op.drop_constraint(
        VERSION_CONSTRAINT,
        "case_saved_artifacts",
        type_="unique",
    )
