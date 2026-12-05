"""Knowledge base: sources, embedded chunks (pgvector) and agent attachments

Additive only. Needs the pgvector extension (already available on Supabase; `CREATE EXTENSION IF NOT EXISTS`
is a no-op when it is installed). Chunks are stored with a 768-dimension vector and searched with an exact,
owner-filtered cosine scan, which is correct at this scale; add an HNSW index later if a single user ever holds
hundreds of thousands of chunks.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-25
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SCHEMA = "awaazai"
EMBEDDING_DIM = 768


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "knowledge_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("content_type", sa.String(length=100), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("content_text", sa.Text(), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_knowledge_sources_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_sources")),
        schema=SCHEMA,
    )
    op.create_index("ix_knowledge_sources_owner_id", "knowledge_sources", ["owner_id"], schema=SCHEMA)
    op.create_index(
        "ix_knowledge_sources_owner_id_created_at", "knowledge_sources", ["owner_id", "created_at"], schema=SCHEMA
    )

    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.ForeignKeyConstraint(
            ["source_id"],
            [f"{SCHEMA}.knowledge_sources.id"],
            name=op.f("fk_knowledge_chunks_source_id_knowledge_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], [f"{SCHEMA}.users.id"], name=op.f("fk_knowledge_chunks_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_chunks")),
        schema=SCHEMA,
    )
    op.create_index("ix_knowledge_chunks_source_id", "knowledge_chunks", ["source_id"], schema=SCHEMA)
    op.create_index(
        "ix_knowledge_chunks_owner_id_source_id", "knowledge_chunks", ["owner_id", "source_id"], schema=SCHEMA
    )

    op.create_table(
        "agent_knowledge_sources",
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            [f"{SCHEMA}.agents.id"],
            name=op.f("fk_agent_knowledge_sources_agent_id_agents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            [f"{SCHEMA}.knowledge_sources.id"],
            name=op.f("fk_agent_knowledge_sources_source_id_knowledge_sources"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("agent_id", "source_id", name=op.f("pk_agent_knowledge_sources")),
        schema=SCHEMA,
    )
    op.create_index("ix_agent_knowledge_sources_source_id", "agent_knowledge_sources", ["source_id"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("ix_agent_knowledge_sources_source_id", table_name="agent_knowledge_sources", schema=SCHEMA)
    op.drop_table("agent_knowledge_sources", schema=SCHEMA)
    op.drop_index("ix_knowledge_chunks_owner_id_source_id", table_name="knowledge_chunks", schema=SCHEMA)
    op.drop_index("ix_knowledge_chunks_source_id", table_name="knowledge_chunks", schema=SCHEMA)
    op.drop_table("knowledge_chunks", schema=SCHEMA)
    op.drop_index("ix_knowledge_sources_owner_id_created_at", table_name="knowledge_sources", schema=SCHEMA)
    op.drop_index("ix_knowledge_sources_owner_id", table_name="knowledge_sources", schema=SCHEMA)
    op.drop_table("knowledge_sources", schema=SCHEMA)
    # The vector extension is left installed: other schemas in a shared database may use it.
