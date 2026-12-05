"""Automated agent tests: saved test cases and the recorded result of every run.

A test case belongs to one user and one agent. A run stores what was actually asked and answered, each check's result, and a
snapshot of the agent configuration that was tested, so an old result stays understandable after the agent is edited.
`AgentTest.status` is the outcome of the LATEST run ("draft" = never run, or changed since it last ran); it is never set
without an executed run behind it.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, true
from sqlalchemy import Boolean
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import SCHEMA, Base
from app.models.agent import JsonType

TEST_STATUSES = ("draft", "passed", "failed", "error")
RUN_STATUSES = ("running", "passed", "failed", "error")


def _utcnow() -> datetime:
    return datetime.now(UTC)


class AgentTest(Base):
    __tablename__ = "agent_tests"
    __table_args__ = (
        UniqueConstraint("owner_id", "name", name="uq_agent_tests_owner_id_name"),
        Index("ix_agent_tests_owner_id_agent_id", "owner_id", "agent_id"),
        Index("ix_agent_tests_owner_id_status", "owner_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"))
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(500), default="")
    turns: Mapped[list[str]] = mapped_column(JsonType, default=list)  # ordered user messages
    expected_behavior: Mapped[str] = mapped_column(Text, default="")
    required_phrases: Mapped[list[str]] = mapped_column(JsonType, default=list)
    forbidden_phrases: Mapped[list[str]] = mapped_column(JsonType, default=list)
    expected_sources: Mapped[list[str]] = mapped_column(JsonType, default=list)  # knowledge source names that must be used
    expected_tools: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)  # {"must_use": [...], "must_not_use": [...]}
    criteria: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)  # {"case_sensitive", "scope", "use_judge"}
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    status: Mapped[str] = mapped_column(String(8), default="draft")
    last_run_id: Mapped[uuid.UUID | None] = mapped_column()
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_score: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=_utcnow)


class AgentTestRun(Base):
    __tablename__ = "agent_test_runs"
    __table_args__ = (
        Index("ix_agent_test_runs_test_id_created_at", "test_id", "created_at"),
        Index("ix_agent_test_runs_owner_id_created_at", "owner_id", "created_at"),
        Index("ix_agent_test_runs_agent_id", "agent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"))
    test_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.agent_tests.id", ondelete="CASCADE"))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(8), default="running")
    score: Mapped[float | None] = mapped_column(Float)  # passed checks / evaluated checks; NULL when nothing was evaluated
    transcript: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)  # [{"user", "assistant", "knowledge", "tools"}]
    actual_response: Mapped[str | None] = mapped_column(Text)  # the final reply
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)
    failure_reasons: Mapped[list[str]] = mapped_column(JsonType, default=list)
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(300))
    snapshot: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)  # agent + test configuration as tested
    model: Mapped[str | None] = mapped_column(String(100))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
