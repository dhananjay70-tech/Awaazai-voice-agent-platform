"""Workflows: an ordered list of validated steps that runs when a trigger fires, plus a record of every run.

Every row carries the owner's id and every query filters on it. A workflow belongs to ONE agent and may only use tools
that are assigned to that agent. Steps are stored on the workflow as validated JSON (they are always read and written as a
unit); each run and each step of a run gets its own row so history survives edits and deletes of the workflow.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import SCHEMA, Base
from app.models.agent import JsonType

TRIGGERS = ("manual", "call_started", "call_ended", "agent_action")
EXECUTION_STATUSES = ("running", "success", "partial", "failed", "timed_out", "cancelled")


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Workflow(Base):
    __tablename__ = "workflows"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_workflows_owner_id_name"), Index("ix_workflows_agent_id_trigger_type", "agent_id", "trigger_type"))

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    agent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))  # snake_case: also the name an agent_action workflow has for the LLM
    description: Mapped[str] = mapped_column(String(1000), default="")
    trigger_type: Mapped[str] = mapped_column(String(16))  # manual | call_started | call_ended | agent_action
    inputs: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)  # declared inputs (manual / agent_action)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, default=list)
    on_failure: Mapped[str] = mapped_column(String(8), default="stop")  # stop | continue (a step may override it)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=func.now())


class WorkflowExecution(Base):
    __tablename__ = "workflow_executions"
    __table_args__ = (
        UniqueConstraint("workflow_id", "idempotency_key", name="uq_workflow_executions_idempotency"),  # NULL keys never collide
        Index("ix_workflow_executions_workflow_id_started_at", "workflow_id", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.workflows.id", ondelete="SET NULL"))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="SET NULL"))
    workflow_name: Mapped[str] = mapped_column(String(64))  # kept so history still reads after the workflow is deleted
    trigger: Mapped[str] = mapped_column(String(16))  # manual | call_started | call_ended | agent_action
    status: Mapped[str] = mapped_column(String(12), default="running")
    idempotency_key: Mapped[str | None] = mapped_column(String(120))
    session_id: Mapped[str | None] = mapped_column(String(120))
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    input: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)  # redacted + truncated
    result: Mapped[dict[str, Any] | None] = mapped_column(JsonType)  # bounded, redacted outputs by step id
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class WorkflowStepExecution(Base):
    __tablename__ = "workflow_step_executions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    execution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.workflow_executions.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    step_id: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100), default="")
    action: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(12))  # success | failed | skipped | cancelled
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    input: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)  # rendered, redacted + truncated
    output: Mapped[dict[str, Any] | None] = mapped_column(JsonType)  # bounded, redacted
    error_code: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(500))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    duration_ms: Mapped[int | None] = mapped_column(Integer)


