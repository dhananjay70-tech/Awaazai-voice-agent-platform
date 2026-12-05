"""Conversation history: conversations and conversation_messages

Additive only: two new tables inside the awaazai schema. Existing users, agents, knowledge sources, tools and workflows
are not touched.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"
NOW = sa.text("now()")
EMPTY_JSON = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("agent_name", sa.String(length=100), nullable=True),
        sa.Column("session_id", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("message_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("recording_ref", sa.String(length=500), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), server_default=EMPTY_JSON, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_conversations_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_conversations_agent_id_agents"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("owner_id", "session_id", name="uq_conversations_owner_id_session_id"),
        schema=SCHEMA,
    )
    op.create_index("ix_conversations_owner_id_started_at", "conversations", ["owner_id", "started_at"], schema=SCHEMA)
    op.create_index("ix_conversations_owner_id_status", "conversations", ["owner_id", "status"], schema=SCHEMA)
    op.create_index("ix_conversations_agent_id", "conversations", ["agent_id"], schema=SCHEMA)

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("client_key", sa.String(length=64), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("message_type", sa.String(length=8), nullable=False),
        sa.Column("metadata", postgresql.JSONB(), server_default=EMPTY_JSON, nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"], [f"{SCHEMA}.conversations.id"], name=op.f("fk_conversation_messages_conversation_id_conversations"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_messages")),
        sa.UniqueConstraint("conversation_id", "sequence_number", name="uq_conversation_messages_sequence"),
        sa.UniqueConstraint("conversation_id", "client_key", name="uq_conversation_messages_client_key"),
        schema=SCHEMA,
    )
    op.create_index("ix_conversation_messages_conversation_id", "conversation_messages", ["conversation_id"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("conversation_messages", schema=SCHEMA)
    op.drop_table("conversations", schema=SCHEMA)
