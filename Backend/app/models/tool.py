"""Tools an agent may call, their agent assignments, integration connections and a redacted execution log.

Every row carries the owner's id and every query filters on it. Secrets (secret headers, integration credentials)
are stored only as Fernet ciphertext and are never returned by the API.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import SCHEMA, Base
from app.models.agent import JsonType

TOOL_TYPES = ("http", "function", "integration")


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Tool(Base):
    __tablename__ = "tools"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_tools_owner_id_name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))  # the function name the LLM sees: snake_case
    description: Mapped[str] = mapped_column(String(1000))  # tells the LLM WHEN to use it
    type: Mapped[str] = mapped_column(String(12))  # http | function | integration
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    requires_confirmation: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)  # no secrets in here
    input_schema: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)
    secrets_encrypted: Mapped[str | None] = mapped_column(Text)  # Fernet token of {"header": "value"}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=func.now()
    )


class AgentTool(Base):
    """Which tools an agent may call. Both ends must belong to the same user (checked by the API)."""

    __tablename__ = "agent_tools"

    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="CASCADE"), primary_key=True)
    tool_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.tools.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IntegrationConnection(Base):
    __tablename__ = "integration_connections"
    __table_args__ = (UniqueConstraint("owner_id", "provider", name="uq_integration_owner_provider"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(12))  # connected | invalid (only ever "connected" after a real check)
    credentials_encrypted: Mapped[str] = mapped_column(Text)
    account_label: Mapped[str | None] = mapped_column(String(200))  # e.g. the GitHub login the token belongs to
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())


class ToolExecution(Base):
    __tablename__ = "tool_executions"
    __table_args__ = (
        Index("ix_tool_executions_tool_id_created_at", "tool_id", "created_at"),
        Index("ix_tool_executions_owner_id_created_at", "owner_id", "created_at"),  # analytics
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    tool_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.tools.id", ondelete="SET NULL"))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="SET NULL"))
    tool_name: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(10))  # test | agent
    status: Mapped[str] = mapped_column(String(24))  # success | error | confirmation_required
    error_code: Mapped[str | None] = mapped_column(String(40))
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    arguments: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)  # redacted + truncated
    result_preview: Mapped[str | None] = mapped_column(String(600))  # redacted + truncated
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
