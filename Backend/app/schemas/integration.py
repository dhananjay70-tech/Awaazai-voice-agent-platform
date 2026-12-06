import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class IntegrationSetting(BaseModel):
    name: str
    label: str
    help: str = ""
    required: bool = False
    default: str = ""
    pattern: str | None = None


class IntegrationProviderRead(BaseModel):
    """One connectable account integration. Never contains credential values."""

    key: str
    title: str
    description: str
    kind: Literal["llm", "stt", "tts"]
    credentials: list[dict[str, str]]
    settings: list[IntegrationSetting] = Field(default_factory=list)
    setup_help: str = ""
    connection: "IntegrationConnectionRead | None" = None


class IntegrationConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    status: Literal["connected", "invalid"]
    account_label: str | None
    validated_at: datetime | None
    error_message: str | None


class IntegrationConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credentials: dict[str, str] = Field(max_length=5)
    settings: dict[str, str] = Field(default_factory=dict, max_length=10)


class IntegrationsCatalog(BaseModel):
    providers: list[IntegrationProviderRead]
    secrets_configured: bool
    runtime_configured: bool


class RuntimeOverrides(BaseModel):
    """What VoiceAgent may build per-session providers from. Contains API keys: service-to-service only."""

    llm: dict[str, str] | None = None
    stt: dict[str, str] | None = None
    tts: dict[str, str] | None = None


IntegrationProviderRead.model_rebuild()
