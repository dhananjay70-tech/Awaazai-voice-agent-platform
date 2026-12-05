"""Automated agent tests and their runs; an index for analytics on tool executions

Additive only: two new tables in the awaazai schema plus one index on the existing tool_executions table (no column or row
changes). Existing users, agents, knowledge, tools, workflows, conversations and workspaces are not touched.

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"
NOW = sa.text("now()")
EMPTY_OBJ = sa.text("'{}'::jsonb")
EMPTY_ARR = sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.create_table(
        "agent_tests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=500), server_default="", nullable=False),
        sa.Column("turns", postgresql.JSONB(), server_default=EMPTY_ARR, nullable=False),
        sa.Column("expected_behavior", sa.Text(), server_default="", nullable=False),
        sa.Column("required_phrases", postgresql.JSONB(), server_default=EMPTY_ARR, nullable=False),
        sa.Column("forbidden_phrases", postgresql.JSONB(), server_default=EMPTY_ARR, nullable=False),
        sa.Column("expected_sources", postgresql.JSONB(), server_default=EMPTY_ARR, nullable=False),
        sa.Column("expected_tools", postgresql.JSONB(), server_default=EMPTY_OBJ, nullable=False),
        sa.Column("criteria", postgresql.JSONB(), server_default=EMPTY_OBJ, nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("status", sa.String(length=8), server_default="draft", nullable=False),
        sa.Column("last_run_id", sa.Uuid(), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_score", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_agent_tests_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_agent_tests_agent_id_agents"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_tests")),
        sa.UniqueConstraint("owner_id", "name", name="uq_agent_tests_owner_id_name"),
        schema=SCHEMA,
    )
    op.create_index("ix_agent_tests_owner_id_agent_id", "agent_tests", ["owner_id", "agent_id"], schema=SCHEMA)
    op.create_index("ix_agent_tests_owner_id_status", "agent_tests", ["owner_id", "status"], schema=SCHEMA)

    op.create_table(
        "agent_test_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("test_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("transcript", postgresql.JSONB(), server_default=EMPTY_ARR, nullable=False),
        sa.Column("actual_response", sa.Text(), nullable=True),
        sa.Column("checks", postgresql.JSONB(), server_default=EMPTY_ARR, nullable=False),
        sa.Column("failure_reasons", postgresql.JSONB(), server_default=EMPTY_ARR, nullable=False),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("error_message", sa.String(length=300), nullable=True),
        sa.Column("snapshot", postgresql.JSONB(), server_default=EMPTY_OBJ, nullable=False),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_agent_test_runs_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["test_id"], [f"{SCHEMA}.agent_tests.id"], name=op.f("fk_agent_test_runs_test_id_agent_tests"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_agent_test_runs_agent_id_agents"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_test_runs")),
        schema=SCHEMA,
    )
    op.create_index("ix_agent_test_runs_test_id_created_at", "agent_test_runs", ["test_id", "created_at"], schema=SCHEMA)
    op.create_index("ix_agent_test_runs_owner_id_created_at", "agent_test_runs", ["owner_id", "created_at"], schema=SCHEMA)
    op.create_index("ix_agent_test_runs_agent_id", "agent_test_runs", ["agent_id"], schema=SCHEMA)

    # Analytics filters tool executions by owner and time; the existing indexes are on owner_id and (tool_id, created_at) only.
    op.create_index("ix_tool_executions_owner_id_created_at", "tool_executions", ["owner_id", "created_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("ix_tool_executions_owner_id_created_at", table_name="tool_executions", schema=SCHEMA)
    op.drop_table("agent_test_runs", schema=SCHEMA)
    op.drop_table("agent_tests", schema=SCHEMA)
