"""Knowledge base tables: sources (uploaded files / websites), their embedded chunks, and agent attachments.

Every row carries the owner's id and every query filters on it, so one user's knowledge can never be returned
for another user. Chunk vectors live in PostgreSQL (pgvector) next to the rest of the data.
"""

import uuid
from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import SCHEMA, Base

# gemini-embedding-001 is requested with 768 output dimensions. Changing this needs a migration and a re-embed.
EMBEDDING_DIM = 768

# pgvector on PostgreSQL; plain JSON elsewhere (the SQLite test database, where similarity is computed in Python).
EmbeddingType = JSON().with_variant(Vector(EMBEDDING_DIM), "postgresql")

def _utcnow() -> datetime:
    return datetime.now(UTC)


SOURCE_KINDS = ("file", "website")
SOURCE_STATUSES = ("queued", "processing", "ready", "failed")


class KnowledgeSource(Base):
    __tablename__ = "knowledge_sources"
    __table_args__ = (Index("ix_knowledge_sources_owner_id_created_at", "owner_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # file | website
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(12), default="queued")  # queued | processing | ready | failed
    error_message: Mapped[str | None] = mapped_column(String(500))  # a safe, user-facing message, never a stack trace
    url: Mapped[str | None] = mapped_column(String(2048))  # websites only
    filename: Mapped[str | None] = mapped_column(String(255))  # files only (display only, never used as a path)
    content_type: Mapped[str | None] = mapped_column(String(100))  # derived from the validated content
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    # Extracted plain text, kept so a source can be viewed and re-chunked/re-embedded without the original upload.
    content_text: Mapped[str | None] = mapped_column(Text)
    char_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    # Python-side default (microseconds) so "newest first" is stable even when several sources arrive in one second.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (Index("ix_knowledge_chunks_owner_id_source_id", "owner_id", "source_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.knowledge_sources.id", ondelete="CASCADE"), index=True
    )
    # Denormalised so retrieval filters by owner without a join, and deleting a user can never leave orphans.
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"))
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    section: Mapped[str | None] = mapped_column(String(200))  # heading the chunk falls under (EDUCATION, AWARDS ...)
    embedding: Mapped[list[float]] = mapped_column(EmbeddingType)


class AgentKnowledgeSource(Base):
    """Which knowledge sources an agent may use. Both ends must belong to the same user (checked by the API)."""

    __tablename__ = "agent_knowledge_sources"

    agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.agents.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.knowledge_sources.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
