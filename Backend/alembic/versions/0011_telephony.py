"""Telephony: provider connections, phone numbers, call records, webhook nonces

Additive only: four new tables in the awaazai schema. Nothing existing is altered. Provider credentials are stored encrypted
(Fernet) in telephony_connections.credentials_encrypted; the application refuses to save them without TOOLS_ENCRYPTION_KEY.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"
NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "telephony_connections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("account_id", sa.String(length=64), nullable=False),
        sa.Column("credentials_encrypted", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("account_name", sa.String(length=120), nullable=True),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=40), nullable=True),
        sa.Column("provider_app_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_telephony_connections_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telephony_connections")),
        sa.UniqueConstraint("owner_id", "provider", name="uq_telephony_connections_owner_id_provider"),
        sa.UniqueConstraint("provider", "account_id", name="uq_telephony_connections_provider_account_id"),
        schema=SCHEMA,
    )
    op.create_index("ix_telephony_connections_owner_id", "telephony_connections", ["owner_id"], schema=SCHEMA)

    op.create_table(
        "phone_numbers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("e164", sa.String(length=20), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=True),
        sa.Column("number_type", sa.String(length=16), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("inbound_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("routing_applied", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_phone_numbers_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["connection_id"], [f"{SCHEMA}.telephony_connections.id"], name=op.f("fk_phone_numbers_connection_id_telephony_connections"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_phone_numbers_agent_id_agents"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_phone_numbers")),
        sa.UniqueConstraint("provider", "e164", name="uq_phone_numbers_provider_e164"),
        schema=SCHEMA,
    )
    op.create_index("ix_phone_numbers_owner_id", "phone_numbers", ["owner_id"], schema=SCHEMA)
    op.create_index("ix_phone_numbers_connection_id", "phone_numbers", ["connection_id"], schema=SCHEMA)
    op.create_index("ix_phone_numbers_agent_id", "phone_numbers", ["agent_id"], schema=SCHEMA)

    op.create_table(
        "phone_calls",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("number_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("provider_call_id", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=12), nullable=False),
        sa.Column("from_number", sa.String(length=32), nullable=True),
        sa.Column("to_number", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("reject_reason", sa.String(length=40), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("session_id", sa.String(length=64), nullable=True),
        sa.Column("stream_token_hash", sa.String(length=64), nullable=True),
        sa.Column("stream_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stream_status", sa.String(length=16), nullable=True),
        sa.Column("hangup_cause", sa.String(length=60), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_phone_calls_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["connection_id"], [f"{SCHEMA}.telephony_connections.id"], name=op.f("fk_phone_calls_connection_id_telephony_connections"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["number_id"], [f"{SCHEMA}.phone_numbers.id"], name=op.f("fk_phone_calls_number_id_phone_numbers"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["agent_id"], [f"{SCHEMA}.agents.id"], name=op.f("fk_phone_calls_agent_id_agents"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_phone_calls")),
        sa.UniqueConstraint("provider", "provider_call_id", name="uq_phone_calls_provider_call_id"),
        schema=SCHEMA,
    )
    op.create_index("ix_phone_calls_owner_id_started_at", "phone_calls", ["owner_id", "started_at"], schema=SCHEMA)
    op.create_index("ix_phone_calls_number_id", "phone_calls", ["number_id"], schema=SCHEMA)

    op.create_table(
        "telephony_nonces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.String(length=16), nullable=False),
        sa.Column("nonce", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telephony_nonces")),
        sa.UniqueConstraint("provider", "nonce", name="uq_telephony_nonces_provider_nonce"),
        schema=SCHEMA,
    )
    op.create_index("ix_telephony_nonces_created_at", "telephony_nonces", ["created_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("telephony_nonces", schema=SCHEMA)
    op.drop_table("phone_calls", schema=SCHEMA)
    op.drop_table("phone_numbers", schema=SCHEMA)
    op.drop_table("telephony_connections", schema=SCHEMA)
