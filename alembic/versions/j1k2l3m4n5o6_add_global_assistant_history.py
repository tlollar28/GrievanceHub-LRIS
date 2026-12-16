"""Add global assistant conversations, messages, attachments, and case pins.

Revision ID: j1k2l3m4n5o6
Revises: i0j1k2l3m4n5
Create Date: 2026-08-18

At this revision, converted_case_uuid stores a case reference without a foreign key.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "j1k2l3m4n5o6"
down_revision: Union[str, Sequence[str], None] = "i0j1k2l3m4n5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "global_assistant_conversations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("conversation_uuid", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column(
            "title",
            sa.String(length=120),
            nullable=False,
            server_default="New conversation",
        ),
        sa.Column(
            "title_source",
            sa.String(length=20),
            nullable=False,
            server_default="fallback",
        ),
        sa.Column("preview_text", sa.String(length=240), nullable=True),
        sa.Column(
            "pinned",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="active",
        ),
        sa.Column("converted_case_uuid", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint(
            "conversation_uuid",
            name="gac_conversation_uuid_key",
        ),
    )
    op.create_index(
        "ix_gac_owner_id",
        "global_assistant_conversations",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        "ix_gac_owner_updated",
        "global_assistant_conversations",
        ["owner_id", "updated_at"],
        unique=False,
    )
    op.create_index(
        "ix_gac_owner_created",
        "global_assistant_conversations",
        ["owner_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_gac_owner_one_active",
        "global_assistant_conversations",
        ["owner_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND deleted_at IS NULL"),
    )

    op.create_table(
        "global_assistant_messages",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("message_uuid", sa.String(length=36), nullable=False),
        sa.Column(
            "conversation_id",
            sa.Integer(),
            sa.ForeignKey("global_assistant_conversations.id"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("message_metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("message_uuid", name="gam_message_uuid_key"),
    )
    op.create_index(
        "ix_gam_conversation_created",
        "global_assistant_messages",
        ["conversation_id", "created_at", "id"],
        unique=False,
    )

    op.create_table(
        "global_assistant_attachments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attachment_uuid", sa.String(length=36), nullable=False),
        sa.Column(
            "conversation_id",
            sa.Integer(),
            sa.ForeignKey("global_assistant_conversations.id"),
            nullable=False,
        ),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_filename", sa.String(length=255), nullable=False),
        sa.Column("stored_path", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.String(length=150), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=128), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=20),
            nullable=False,
            server_default="file",
        ),
        sa.Column(
            "status",
            sa.String(length=20),
            nullable=False,
            server_default="ready",
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("attachment_uuid", name="gaa_attachment_uuid_key"),
    )
    op.create_index(
        "ix_gaa_conversation_id",
        "global_assistant_attachments",
        ["conversation_id"],
        unique=False,
    )

    op.create_table(
        "steward_case_pins",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_id", sa.String(length=64), nullable=False),
        sa.Column("case_uuid", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("owner_id", "case_uuid", name="scp_owner_case_key"),
    )
    op.create_index(
        "ix_scp_owner",
        "steward_case_pins",
        ["owner_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_scp_owner", table_name="steward_case_pins")
    op.drop_table("steward_case_pins")
    op.drop_index(
        "ix_gaa_conversation_id",
        table_name="global_assistant_attachments",
    )
    op.drop_table("global_assistant_attachments")
    op.drop_index(
        "ix_gam_conversation_created",
        table_name="global_assistant_messages",
    )
    op.drop_table("global_assistant_messages")
    op.drop_index(
        "ix_gac_owner_one_active",
        table_name="global_assistant_conversations",
    )
    op.drop_index(
        "ix_gac_owner_created",
        table_name="global_assistant_conversations",
    )
    op.drop_index(
        "ix_gac_owner_updated",
        table_name="global_assistant_conversations",
    )
    op.drop_index("ix_gac_owner_id", table_name="global_assistant_conversations")
    op.drop_table("global_assistant_conversations")
