"""Drop five duplicate UUID indexes; keep constraint-backed unique indexes.

Only explicitly listed indexes are removed. A preflight checks their
identity and the surviving PostgreSQL uniqueness constraints.
"""
from alembic import op
from sqlalchemy import inspect

revision = "a5cf1e370bb2"
down_revision = "d004f1a2c3b4"
branch_labels = None
depends_on = None

PAIRS = (
    ("case_step_outcomes", "outcome_uuid", "case_step_outcomes_outcome_uuid_key",
     "ix_case_step_outcomes_outcome_uuid"),
    ("case_timeline_events", "event_uuid", "case_timeline_events_event_uuid_key",
     "ix_case_timeline_events_event_uuid"),
    ("case_form_draft_records", "draft_uuid", "case_form_draft_records_draft_uuid_key",
     "ix_case_form_draft_records_draft_uuid"),
    ("case_saved_artifacts", "artifact_uuid", "case_saved_artifacts_artifact_uuid_key",
     "ix_case_saved_artifacts_artifact_uuid"),
    ("case_assets", "asset_uuid", "case_assets_asset_uuid_key",
     "ix_case_assets_asset_uuid"),
)


def _preflight(*, index_expected):
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        raise RuntimeError("DB-05 requires PostgreSQL.")
    inspector = inspect(conn)
    for table, column, constraint_name, index_name in PAIRS:
        constraints = {
            item["name"]: item for item in inspector.get_unique_constraints(table)
        }
        unique = constraints.get(constraint_name)
        if unique is None or unique["column_names"] != [column]:
            raise RuntimeError(f"STOP: Unique constraint changed: {table}.{column}.")
        indexes = {item["name"]: item for item in inspector.get_indexes(table)}
        index = indexes.get(index_name)
        if index_expected:
            if (index is None or index.get("column_names") != [column]
                    or index.get("unique") is not True
                    or index.get("duplicates_constraint")
                    or index.get("dialect_options", {}).get("postgresql_where")):
                raise RuntimeError(f"STOP: Expected duplicate index missing/changed: {index_name}.")
        elif index is not None:
            raise RuntimeError(f"STOP: Duplicate index unexpectedly present: {index_name}.")


def upgrade():
    _preflight(index_expected=True)
    for table, column, constraint_name, index_name in PAIRS:
        op.drop_index(index_name, table_name=table)


def downgrade():
    _preflight(index_expected=False)
    for table, column, constraint_name, index_name in reversed(PAIRS):
        op.create_index(index_name, table, [column], unique=True)
