import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ToolCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=64)
    description: str = Field(max_length=1000)
    type: Literal["http", "function", "integration"]
    enabled: bool = True
    # None = the default for the tool (on for anything other than a plain GET request / read-only function)
    requires_confirmation: bool | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    input_schema: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    # Header name -> value. Stored encrypted, never returned, replaced as a whole when sent again.
    secret_headers: dict[str, str] | None = None

    @field_validator("name", "description")
    @classmethod
    def strip(cls, value: str) -> str:
        return value.strip()


class ToolUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=64)
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    requires_confirmation: bool | None = None
    config: dict[str, Any] | None = None
    input_schema: list[dict[str, Any]] | None = Field(default=None, max_length=20)
    secret_headers: dict[str, str] | None = None  # omit to keep the stored secrets; {} removes them

    @field_validator("name", "description")
    @classmethod
    def strip(cls, value: str | None) -> str | None:
        return value.strip() if isinstance(value, str) else value


class ToolRead(BaseModel):
    """A tool as shown to its owner. Secret values are never part of this: only the NAMES of secret headers."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    type: Literal["http", "function", "integration"]
    enabled: bool
    requires_confirmation: bool
    config: dict[str, Any]
    input_schema: list[dict[str, Any]]
    secret_header_names: list[str] = Field(default_factory=list)
    agent_ids: list[uuid.UUID] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ToolTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    arguments: dict[str, Any] = Field(default_factory=dict)
    confirmed: bool = False  # the user's own click in the UI; never supplied by the LLM


class AgentToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    confirmed: bool = False  # set by VoiceAgent only after the USER said yes to this exact call


class ToolResultRead(BaseModel):
    status: Literal["success", "error", "confirmation_required"]
    content: str = ""
    message: str | None = None
    error_code: str | None = None
    duration_ms: int = 0


class ToolDefinitionRead(BaseModel):
    """What the LLM is shown for one tool of one agent."""

    name: str
    description: str
    parameters: dict[str, Any]
    requires_confirmation: bool


class ExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tool_name: str
    agent_id: uuid.UUID | None
    source: str
    status: str
    error_code: str | None
    duration_ms: int
    arguments: dict[str, Any]
    result_preview: str | None
    created_at: datetime


class ConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    status: Literal["connected", "invalid"]
    account_label: str | None
    validated_at: datetime | None
    error_message: str | None


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credentials: dict[str, str] = Field(max_length=5)
