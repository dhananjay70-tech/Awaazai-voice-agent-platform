"""Remember which section (heading) each knowledge chunk came from

Additive and nullable: existing chunks keep working with section NULL; "Reprocess" on a source fills it in.

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-26
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"


def upgrade() -> None:
    op.add_column("knowledge_chunks", sa.Column("section", sa.String(length=200), nullable=True), schema=SCHEMA)


def downgrade() -> None:
    op.drop_column("knowledge_chunks", "section", schema=SCHEMA)
