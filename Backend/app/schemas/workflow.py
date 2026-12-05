import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Trigger = Literal["manual", "call_started", "call_ended", "agent_action"]


class WorkflowCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=64)
    description: str = Field(default="", max_length=1000)
    agent_id: uuid.UUID
    trigger_type: Trigger
    inputs: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    steps: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    on_failure: Literal["stop", "continue"] = "stop"
    enabled: bool = False  # a new workflow is a draft until you enable it

    @field_validator("name", "description")
    @classmethod
    def strip(cls, value: str) -> str:
        return value.strip()


class WorkflowUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=1000)
    agent_id: uuid.UUID | None = None
    trigger_type: Trigger | None = None
    inputs: list[dict[str, Any]] | None = Field(default=None, max_length=20)
    steps: list[dict[str, Any]] | None = Field(default=None, max_length=50)
    on_failure: Literal["stop", "continue"] | None = None
    enabled: bool | None = None


class LastExecution(BaseModel):
    id: uuid.UUID
    status: str
    trigger: str
    started_at: datetime
    duration_ms: int | None


class WorkflowRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    agent_id: uuid.UUID
    trigger_type: Trigger
    inputs: list[dict[str, Any]]
    steps: list[dict[str, Any]]
    on_failure: str
    enabled: bool
    created_at: datetime
    updated_at: datetime
    needs_confirmation: bool = False  # running it changes something outside AwaazAI, so a person must confirm
    last_execution: LastExecution | None = None


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: dict[str, Any] = Field(default_factory=dict)
    transcript: str | None = Field(default=None, max_length=30_000)  # test text for {{trigger.transcript}} in a manual run
    confirmed: bool = False  # the person's own click on "Confirm and run"
    idempotency_key: str | None = Field(default=None, max_length=100)  # the same key never starts a second run


class StepExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    step_id: str
    name: str
    action: str
    status: str
    attempts: int
    input: dict[str, Any]
    output: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    duration_ms: int | None


class ExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID | None
    workflow_name: str
    agent_id: uuid.UUID | None
    trigger: str
    status: str
    cancel_requested: bool
    input: dict[str, Any]
    error_code: str | None
    error_message: str | None
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    duplicate: bool = False  # True: this idempotency key had already run, so nothing new was started


class ExecutionDetail(ExecutionRead):
    result: dict[str, Any] | None
    steps: list[StepExecutionRead] = Field(default_factory=list)


class TranscriptMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)


class EventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["call_started", "call_ended"]
    session_id: str = Field(min_length=1, max_length=120)
    transcript: list[TranscriptMessage] = Field(default_factory=list, max_length=200)


class EventResponse(BaseModel):
    started: list[dict[str, str]]
    duplicates: int = 0
    skipped_busy: int = 0
