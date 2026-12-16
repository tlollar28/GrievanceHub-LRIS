"""Declare explicit referential deletion behavior for case ownership.

Case-owned records cascade. Nullable historical references become NULL.
Shared assistant conversations survive case deletion. Their case link
becomes NULL, while case-specific pins cascade.

This migration refuses existing dangling case UUID references.
"""

from alembic import op
import sqlalchemy as sa

revision = "7202ba1d74cd"
down_revision = "8f62c4a19e0b"
branch_labels = None
depends_on = None

RULES = [('source_documents', 'organization_id', 'organizations', 'id', 'SET NULL'),
 ('source_chunks', 'source_document_id', 'source_documents', 'id', 'CASCADE'),
 ('case_memories', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_domain_events', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_messages', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_report_versions', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_report_versions', 'trigger_message_id', 'case_messages', 'id', 'SET NULL'),
 ('case_steps', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_steps', 'prior_step_id', 'case_steps', 'id', 'SET NULL'),
 ('case_steps', 'report_version_id', 'case_report_versions', 'id', 'SET NULL'),
 ('case_step_outcomes', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_step_outcomes', 'case_step_id', 'case_steps', 'id', 'CASCADE'),
 ('case_timeline_events', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_timeline_events', 'case_step_id', 'case_steps', 'id', 'SET NULL'),
 ('case_timeline_events', 'report_version_id', 'case_report_versions', 'id', 'SET NULL'),
 ('case_timeline_events', 'draft_record_id', 'case_form_draft_records', 'id', 'SET NULL'),
 ('case_form_draft_records', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_form_draft_records', 'case_step_id', 'case_steps', 'id', 'CASCADE'),
 ('case_form_draft_records', 'report_version_id', 'case_report_versions', 'id', 'SET NULL'),
 ('case_saved_artifacts', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_saved_artifacts', 'source_report_version_id', 'case_report_versions', 'id', 'SET NULL'),
 ('case_assets', 'case_id', 'grievance_cases', 'id', 'CASCADE'),
 ('case_assets', 'report_version_id', 'case_report_versions', 'id', 'SET NULL'),
 ('global_assistant_messages',
  'conversation_id',
  'global_assistant_conversations',
  'id',
  'CASCADE'),
 ('global_assistant_attachments',
  'conversation_id',
  'global_assistant_conversations',
  'id',
  'CASCADE')]

PIN_FK = "fk_scp_case_uuid_grievance_cases"
CHAT_FK = "fk_gac_converted_case_uuid"


def _foreign_key(inspector, table, column, target, target_column):
    matching = [
        fk
        for fk in inspector.get_foreign_keys(table, schema="public")
        if fk["constrained_columns"] == [column]
    ]
    if len(matching) != 1:
        raise RuntimeError(
            f"Unexpected FK count for {table}.{column}: {len(matching)}"
        )

    fk = matching[0]
    if (
        fk["referred_table"] != target
        or fk["referred_columns"] != [target_column]
        or not fk["name"]
    ):
        raise RuntimeError(
            f"Unexpected existing FK target for {table}.{column}"
        )

    return fk


def _action(fk):
    return str(
        (fk.get("options") or {}).get("ondelete") or "NO ACTION"
    ).upper()


def _require_no_orphans(bind):
    queries = [
        (
            "steward_case_pins",
            "SELECT p.case_uuid FROM steward_case_pins p "
            "LEFT JOIN grievance_cases c ON c.case_uuid = p.case_uuid "
            "WHERE c.id IS NULL LIMIT 1",
        ),
        (
            "global_assistant_conversations",
            "SELECT g.converted_case_uuid "
            "FROM global_assistant_conversations g "
            "LEFT JOIN grievance_cases c "
            "ON c.case_uuid = g.converted_case_uuid "
            "WHERE g.converted_case_uuid IS NOT NULL "
            "AND c.id IS NULL LIMIT 1",
        ),
    ]

    for table, query in queries:
        orphan = bind.execute(sa.text(query)).scalar()
        if orphan is not None:
            raise RuntimeError(
                f"FK migration refused orphan reference in {table}: "
                f"{orphan}. Review and repair existing data first."
            )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        raise RuntimeError("FK ownership migration requires PostgreSQL.")

    _require_no_orphans(bind)
    inspector = sa.inspect(bind)

    # Preflight every existing FK before any DDL is executed.
    inspected = []
    for table, column, target, target_column, action in RULES:
        fk = _foreign_key(
            inspector, table, column, target, target_column
        )
        if _action(fk) != "NO ACTION":
            raise RuntimeError(
                f"Unexpected prior ON DELETE for {table}.{column}"
            )
        inspected.append((
            table, column, target, target_column, action, fk["name"]
        ))

    for table, column, target, target_column, action, name in inspected:
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(
            name, table, target,
            [column], [target_column],
            ondelete=action,
        )

    op.create_index(
        "ix_scp_case_uuid",
        "steward_case_pins",
        ["case_uuid"],
    )
    op.create_index(
        "ix_gac_converted_case_uuid",
        "global_assistant_conversations",
        ["converted_case_uuid"],
    )

    op.create_foreign_key(
        PIN_FK,
        "steward_case_pins",
        "grievance_cases",
        ["case_uuid"],
        ["case_uuid"],
        ondelete="CASCADE",
    )

    op.create_foreign_key(
        CHAT_FK,
        "global_assistant_conversations",
        "grievance_cases",
        ["converted_case_uuid"],
        ["case_uuid"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        raise RuntimeError("FK ownership downgrade requires PostgreSQL.")

    inspector = sa.inspect(bind)
    inspected = []

    for table, column, target, target_column, action in RULES:
        fk = _foreign_key(
            inspector, table, column, target, target_column
        )
        if _action(fk) != action:
            raise RuntimeError(
                f"Unexpected ON DELETE during downgrade: {table}.{column}"
            )
        inspected.append((
            table, column, target, target_column, fk["name"]
        ))

    op.drop_constraint(
        CHAT_FK,
        "global_assistant_conversations",
        type_="foreignkey",
    )
    op.drop_constraint(
        PIN_FK,
        "steward_case_pins",
        type_="foreignkey",
    )

    op.drop_index(
        "ix_gac_converted_case_uuid",
        table_name="global_assistant_conversations",
    )
    op.drop_index(
        "ix_scp_case_uuid",
        table_name="steward_case_pins",
    )

    for table, column, target, target_column, name in reversed(inspected):
        op.drop_constraint(name, table, type_="foreignkey")
        op.create_foreign_key(
            name, table, target,
            [column], [target_column],
        )
