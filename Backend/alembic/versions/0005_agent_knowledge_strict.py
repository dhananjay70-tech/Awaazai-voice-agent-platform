"""Per-agent "Use only attached knowledge" setting

Additive: one boolean column, default true (strict grounding), so existing agents become strict.

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-31
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"


def upgrade() -> None:
    op.add_column(
        "agents",
        sa.Column("knowledge_strict", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("agents", "knowledge_strict", schema=SCHEMA)
