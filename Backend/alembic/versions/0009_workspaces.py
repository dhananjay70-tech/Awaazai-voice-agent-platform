"""Workspaces, memberships, invitations; agents get a workspace

Additive only. Creates workspaces, workspace_members and workspace_invitations, adds a NULLABLE agents.workspace_id, then
backfills: every existing user gets a personal workspace (and owner membership) and each existing agent is placed in its
owner's personal workspace. Nothing is deleted or moved to anyone else, so every account sees exactly what it saw before.
The backfill is idempotent (safe to re-run). Downgrade removes only what this revision added.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("personal_owner_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["personal_owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_workspaces_personal_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], [f"{SCHEMA}.users.id"], name=op.f("fk_workspaces_created_by_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspaces")),
        sa.UniqueConstraint("personal_owner_id", name="uq_workspaces_personal_owner_id"),
        schema=SCHEMA,
    )
    op.create_table(
        "workspace_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="active", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], [f"{SCHEMA}.workspaces.id"], name=op.f("fk_workspace_members_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_workspace_members_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_members")),
        sa.UniqueConstraint("workspace_id", "user_id", name="uq_workspace_members_workspace_id_user_id"),
        schema=SCHEMA,
    )
    op.create_index("ix_workspace_members_user_id", "workspace_members", ["user_id"], schema=SCHEMA)
    op.create_table(
        "workspace_invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=10), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("accepted_by", sa.Uuid(), nullable=True),
        sa.Column("send_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["workspace_id"], [f"{SCHEMA}.workspaces.id"], name=op.f("fk_workspace_invitations_workspace_id_workspaces"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invited_by"], [f"{SCHEMA}.users.id"], name=op.f("fk_workspace_invitations_invited_by_users"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["accepted_by"], [f"{SCHEMA}.users.id"], name=op.f("fk_workspace_invitations_accepted_by_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workspace_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_workspace_invitations_token_hash")),
        schema=SCHEMA,
    )
    op.create_index("ix_workspace_invitations_workspace_id", "workspace_invitations", ["workspace_id"], schema=SCHEMA)
    op.create_index(
        "uq_workspace_invitations_pending", "workspace_invitations", ["workspace_id", "email"], unique=True, schema=SCHEMA,
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.add_column("agents", sa.Column("workspace_id", sa.Uuid(), nullable=True), schema=SCHEMA)
    op.create_foreign_key(
        op.f("fk_agents_workspace_id_workspaces"), "agents", "workspaces", ["workspace_id"], ["id"],
        source_schema=SCHEMA, referent_schema=SCHEMA, ondelete="SET NULL",
    )
    op.create_index("ix_agents_workspace_id", "agents", ["workspace_id"], schema=SCHEMA)

    # Backfill (idempotent): a personal workspace + owner membership for every user, and each agent into its owner's one.
    op.execute(sa.text(f"""
        INSERT INTO {SCHEMA}.workspaces (id, name, personal_owner_id, created_by, created_at, updated_at)
        SELECT gen_random_uuid(), left(coalesce(nullif(trim(u.full_name), ''), split_part(u.email, '@', 1)), 60) || '''s workspace',
               u.id, u.id, now(), now()
        FROM {SCHEMA}.users u
        WHERE NOT EXISTS (SELECT 1 FROM {SCHEMA}.workspaces w WHERE w.personal_owner_id = u.id)
    """))
    op.execute(sa.text(f"""
        INSERT INTO {SCHEMA}.workspace_members (id, workspace_id, user_id, role, status, created_at, updated_at)
        SELECT gen_random_uuid(), w.id, w.personal_owner_id, 'owner', 'active', now(), now()
        FROM {SCHEMA}.workspaces w
        WHERE w.personal_owner_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM {SCHEMA}.workspace_members m WHERE m.workspace_id = w.id AND m.user_id = w.personal_owner_id)
    """))
    op.execute(sa.text(f"""
        UPDATE {SCHEMA}.agents a SET workspace_id = w.id
        FROM {SCHEMA}.workspaces w
        WHERE w.personal_owner_id = a.owner_id AND a.workspace_id IS NULL
    """))


def downgrade() -> None:
    op.drop_index("ix_agents_workspace_id", table_name="agents", schema=SCHEMA)
    op.drop_constraint(op.f("fk_agents_workspace_id_workspaces"), "agents", schema=SCHEMA, type_="foreignkey")
    op.drop_column("agents", "workspace_id", schema=SCHEMA)
    op.drop_table("workspace_invitations", schema=SCHEMA)
    op.drop_table("workspace_members", schema=SCHEMA)
    op.drop_table("workspaces", schema=SCHEMA)
