import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Status = Literal["in_progress", "completed", "failed", "cancelled"]
FinalStatus = Literal["completed", "failed", "cancelled"]
Outcome = Literal["resolved", "unresolved", "escalated", "abandoned"]
MAX_MESSAGE_CHARS = 20_000
MAX_META_BYTES = 4_000
_CODE = re.compile(r"[^a-z0-9_]")


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _check_time(value: datetime | None) -> datetime | None:
    """A client-supplied time must be timezone-aware-able and not in the future (5 minutes of clock skew allowed)."""
    value = _aware(value)
    if value is not None and value > datetime.now(UTC) + timedelta(minutes=5):
        raise ValueError("timestamp must not be in the future")
    return value


def _check_meta(value: dict[str, Any]) -> dict[str, Any]:
    if len(json.dumps(value, default=str)) > MAX_META_BYTES:
        raise ValueError("metadata is too large")
    return value


def _safe_code(value: str | None) -> str | None:
    """Error codes are short machine words ('llm_timeout'). Anything else is reduced to that shape, never stored as free text."""
    if value is None:
        return None
    return _CODE.sub("_", value.strip().lower())[:40] or None


class ConversationRegister(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=120)
    agent_id: uuid.UUID | None = None
    started_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    _t = field_validator("started_at")(_check_time)
    _m = field_validator("metadata")(_check_meta)


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")  # the idempotency key
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    timestamp: datetime | None = None
    message_type: Literal["text", "tool"] = "text"
    metadata: dict[str, Any] = Field(default_factory=dict)

    _t = field_validator("timestamp")(_check_time)
    _m = field_validator("metadata")(_check_meta)

    @field_validator("content")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value


class FinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: FinalStatus
    ended_at: datetime | None = None
    error_code: str | None = Field(default=None, max_length=60)
    metadata: dict[str, Any] = Field(default_factory=dict)

    _t = field_validator("ended_at")(_check_time)
    _m = field_validator("metadata")(_check_meta)

    @field_validator("error_code")
    @classmethod
    def code(cls, value: str | None) -> str | None:
        return _safe_code(value)


class SummaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=4000)
    outcome: Outcome | None = None  # omit it when the transcript does not show one


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    session_id: str
    agent_id: uuid.UUID | None
    agent_name: str | None
    status: Status
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int | None
    message_count: int
    outcome: Outcome | None
    error_code: str | None
    summary: str | None
    has_recording: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="meta")
    created_at: datetime
    updated_at: datetime


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sequence_number: int
    role: Literal["user", "assistant"]
    content: str
    timestamp: datetime
    message_type: str
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="meta")


class MessageWriteResult(BaseModel):
    message: MessageRead
    duplicate: bool


class ConversationList(BaseModel):
    items: list[ConversationRead]
    total: int
    limit: int
    offset: int


class WorkflowRunRead(BaseModel):
    id: uuid.UUID
    workflow_name: str
    trigger: str
    status: str
    started_at: datetime
    duration_ms: int | None
    error_code: str | None


class ToolCallRead(BaseModel):
    message_sequence: int
    name: str
    status: str


class ConversationDetail(ConversationRead):
    messages: list[MessageRead]
    tool_calls: list[ToolCallRead]
    workflow_runs: list[WorkflowRunRead]


class ConversationStats(BaseModel):
    total: int
    by_status: dict[str, int]
    by_outcome: dict[str, int]
    total_messages: int
    average_duration_seconds: float | None
