"""Conversation history: one row per voice session bound to a signed-in user, plus its ordered messages.

Every row carries the owner's id and every query filters on it. The agent reference is nullable (SET NULL) and the agent's
name is copied onto the conversation, so history still reads after the agent is renamed or deleted. Messages are written
idempotently: (conversation_id, client_key) is unique, so a retried or repeated event can never create a second copy.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import SCHEMA, Base
from app.models.agent import JsonType

STATUSES = ("in_progress", "completed", "failed", "cancelled")
FINAL_STATUSES = ("completed", "failed", "cancelled")
OUTCOMES = ("resolved", "unresolved", "escalated", "abandoned")  # NULL = not enough evidence to say
ROLES = ("user", "assistant")
MESSAGE_TYPES = ("text", "tool")


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("owner_id", "session_id", name="uq_conversations_owner_id_session_id"),  # registering twice = same row
        Index("ix_conversations_owner_id_started_at", "owner_id", "started_at"),
        Index("ix_conversations_owner_id_status", "owner_id", "status"),
        Index("ix_conversations_agent_id", "agent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="SET NULL"))
    agent_name: Mapped[str | None] = mapped_column(String(100))  # snapshot at registration
    session_id: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(12), default="in_progress")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    message_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    outcome: Mapped[str | None] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(40))
    summary: Mapped[str | None] = mapped_column(Text)  # generated after the call from the SAVED messages; optional
    recording_ref: Mapped[str | None] = mapped_column(String(500))  # a verified internal reference, never a public URL; NULL = none
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=_utcnow)

    @property
    def has_recording(self) -> bool:
        return bool(self.recording_ref)


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "sequence_number", name="uq_conversation_messages_sequence"),
        UniqueConstraint("conversation_id", "client_key", name="uq_conversation_messages_client_key"),  # idempotency
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"), index=True)
    sequence_number: Mapped[int] = mapped_column(Integer)
    client_key: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(10))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    message_type: Mapped[str] = mapped_column(String(8), default="text")
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JsonType, default=dict)
