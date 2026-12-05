"""Workflows, workflow executions and step executions

Additive only: three new tables inside the awaazai schema. Existing users, agents, knowledge sources, tools and their
data are not touched.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "workflows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("trigger_type", sa.String(length=16), nullable=False),
        sa.Column("inputs", postgresql.JSONB(), nullable=False),
        sa.Column("steps", postgresql.JSONB(), nullable=False),
        sa.Column("on_failure", sa.String(length=8), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_workflows_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_workflows_agent_id_agents"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflows")),
        sa.UniqueConstraint("owner_id", "name", name="uq_workflows_owner_id_name"),
        schema=SCHEMA,
    )
    op.create_index("ix_workflows_owner_id", "workflows", ["owner_id"], schema=SCHEMA)
    op.create_index("ix_workflows_agent_id_trigger_type", "workflows", ["agent_id", "trigger_type"], schema=SCHEMA)

    op.create_table(
        "workflow_executions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("workflow_name", sa.String(length=64), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("session_id", sa.String(length=120), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("input", postgresql.JSONB(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_workflow_executions_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_id"], [f"{SCHEMA}.workflows.id"], name=op.f("fk_workflow_executions_workflow_id_workflows"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_workflow_executions_agent_id_agents"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_executions")),
        sa.UniqueConstraint("workflow_id", "idempotency_key", name="uq_workflow_executions_idempotency"),
        schema=SCHEMA,
    )
    op.create_index("ix_workflow_executions_owner_id", "workflow_executions", ["owner_id"], schema=SCHEMA)
    op.create_index("ix_workflow_executions_workflow_id_started_at", "workflow_executions", ["workflow_id", "started_at"], schema=SCHEMA)

    op.create_table(
        "workflow_step_executions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("step_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("input", postgresql.JSONB(), nullable=False),
        sa.Column("output", postgresql.JSONB(), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["execution_id"], [f"{SCHEMA}.workflow_executions.id"], name=op.f("fk_workflow_step_executions_execution_id_workflow_executions"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_step_executions")),
        schema=SCHEMA,
    )
    op.create_index("ix_workflow_step_executions_execution_id", "workflow_step_executions", ["execution_id"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("workflow_step_executions", schema=SCHEMA)
    op.drop_table("workflow_executions", schema=SCHEMA)
    op.drop_table("workflows", schema=SCHEMA)
