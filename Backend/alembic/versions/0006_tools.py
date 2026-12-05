"""Tools, agent-tool assignments, integration connections and the tool execution log

Additive only: four new tables inside the awaazai schema. Existing users, agents, knowledge sources and conversation
data are not touched.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "tools",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("type", sa.String(length=12), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("requires_confirmation", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("config", postgresql.JSONB(), nullable=False),
        sa.Column("input_schema", postgresql.JSONB(), nullable=False),
        sa.Column("secrets_encrypted", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_tools_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tools")),
        sa.UniqueConstraint("owner_id", "name", name="uq_tools_owner_id_name"),
        schema=SCHEMA,
    )
    op.create_index("ix_tools_owner_id", "tools", ["owner_id"], schema=SCHEMA)

    op.create_table(
        "agent_tools",
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("tool_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_agent_tools_agent_id_agents"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tool_id"], [f"{SCHEMA}.tools.id"], name=op.f("fk_agent_tools_tool_id_tools"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("agent_id", "tool_id", name=op.f("pk_agent_tools")),
        schema=SCHEMA,
    )
    op.create_index("ix_agent_tools_tool_id", "agent_tools", ["tool_id"], schema=SCHEMA)

    op.create_table(
        "integration_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("credentials_encrypted", sa.Text(), nullable=False),
        sa.Column("account_label", sa.String(length=200), nullable=True),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_integration_connections_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integration_connections")),
        sa.UniqueConstraint("owner_id", "provider", name="uq_integration_owner_provider"),
        schema=SCHEMA,
    )
    op.create_index("ix_integration_connections_owner_id", "integration_connections", ["owner_id"], schema=SCHEMA)

    op.create_table(
        "tool_executions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("tool_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("arguments", postgresql.JSONB(), nullable=False),
        sa.Column("result_preview", sa.String(length=600), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_tool_executions_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tool_id"], [f"{SCHEMA}.tools.id"], name=op.f("fk_tool_executions_tool_id_tools"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_tool_executions_agent_id_agents"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_executions")),
        schema=SCHEMA,
    )
    op.create_index("ix_tool_executions_owner_id", "tool_executions", ["owner_id"], schema=SCHEMA)
    op.create_index("ix_tool_executions_tool_id_created_at", "tool_executions", ["tool_id", "created_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("tool_executions", schema=SCHEMA)
    op.drop_table("integration_connections", schema=SCHEMA)
    op.drop_table("agent_tools", schema=SCHEMA)
    op.drop_table("tools", schema=SCHEMA)
