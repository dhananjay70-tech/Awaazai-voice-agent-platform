"""Multi-provider telephony and own-number verification fields on phone_numbers.

Additive only: adds provider_number_id, ownership_type, connection_method, forwarding_target_number_id,
verified, verification_status, verification_requested_at, and verified_at to awaazai.phone_numbers.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"


def upgrade() -> None:
    op.add_column("phone_numbers", sa.Column("provider_number_id", sa.String(length=64), nullable=True), schema=SCHEMA)
    op.add_column(
        "phone_numbers",
        sa.Column("ownership_type", sa.String(length=24), server_default="provider", nullable=False),
        schema=SCHEMA,
    )
    op.add_column("phone_numbers", sa.Column("connection_method", sa.String(length=24), nullable=True), schema=SCHEMA)
    op.add_column("phone_numbers", sa.Column("forwarding_target_number_id", sa.Uuid(), nullable=True), schema=SCHEMA)
    op.add_column(
        "phone_numbers",
        sa.Column("verified", sa.Boolean(), server_default=sa.true(), nullable=False),
        schema=SCHEMA,
    )
    op.add_column(
        "phone_numbers",
        sa.Column("verification_status", sa.String(length=20), server_default="verified", nullable=False),
        schema=SCHEMA,
    )
    op.add_column("phone_numbers", sa.Column("verification_requested_at", sa.DateTime(timezone=True), nullable=True), schema=SCHEMA)
    op.add_column("phone_numbers", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True), schema=SCHEMA)
    op.create_foreign_key(
        op.f("fk_phone_numbers_forwarding_target_number_id_phone_numbers"),
        "phone_numbers",
        "phone_numbers",
        ["forwarding_target_number_id"],
        ["id"],
        source_schema=SCHEMA,
        referent_schema=SCHEMA,
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_phone_numbers_forwarding_target_number_id",
        "phone_numbers",
        ["forwarding_target_number_id"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("ix_phone_numbers_forwarding_target_number_id", table_name="phone_numbers", schema=SCHEMA)
    op.drop_constraint(op.f("fk_phone_numbers_forwarding_target_number_id_phone_numbers"), "phone_numbers", schema=SCHEMA, type_="foreignkey")
    op.drop_column("phone_numbers", "verified_at", schema=SCHEMA)
    op.drop_column("phone_numbers", "verification_requested_at", schema=SCHEMA)
    op.drop_column("phone_numbers", "verification_status", schema=SCHEMA)
    op.drop_column("phone_numbers", "verified", schema=SCHEMA)
    op.drop_column("phone_numbers", "forwarding_target_number_id", schema=SCHEMA)
    op.drop_column("phone_numbers", "connection_method", schema=SCHEMA)
    op.drop_column("phone_numbers", "ownership_type", schema=SCHEMA)
    op.drop_column("phone_numbers", "provider_number_id", schema=SCHEMA)
