import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider: Literal["plivo", "twilio", "exotel", "sip"] = "plivo"
    auth_id: str | None = Field(default=None, min_length=4, max_length=64)
    account_id: str | None = Field(default=None, min_length=4, max_length=64)
    auth_token: str = Field(min_length=8, max_length=200)  # secret: encrypted at rest, never returned

    @field_validator("auth_token")
    @classmethod
    def printable(cls, value: str) -> str:
        if not value.isprintable() or any(ch.isspace() for ch in value):
            raise ValueError("The Auth Token contains characters it cannot have")
        return value

    @model_validator(mode="after")
    def validate_account_identifier(self) -> "ConnectRequest":
        ident = self.auth_id or self.account_id
        if not ident:
            raise ValueError("Account identifier (auth_id or account_id) is required")
        if self.provider == "plivo":
            if not re.fullmatch(r"[A-Za-z0-9]{10,64}", ident):
                raise ValueError("Plivo Auth ID must be 10–64 letters and digits")
        elif self.provider == "twilio":
            if not re.fullmatch(r"AC[A-Za-z0-9]{32}", ident):
                raise ValueError("Twilio Account SID must start with 'AC' followed by 32 characters")
        self.auth_id = ident
        self.account_id = ident
        return self


class ConnectionRead(BaseModel):
    """Never includes the Auth Token, in any form."""

    id: uuid.UUID
    provider: str
    account_id: str
    account_name: str | None
    status: Literal["unverified", "verified", "failed"]
    last_verified_at: datetime | None
    last_error_code: str | None
    last_error_message: str | None
    created_at: datetime


class NumberRead(BaseModel):
    id: uuid.UUID
    e164: str
    provider: str
    routing_provider: str | None = None
    country: str | None
    number_type: str | None
    ownership_type: Literal["provider", "own_number"] = "provider"
    connection_method: Literal["existing_provider", "call_forwarding"] | None = None
    forwarding_target_number_id: uuid.UUID | None = None
    forwarding_target_e164: str | None = None
    verified: bool = True
    verification_status: Literal["verified", "pending", "failed"] = "verified"
    verification_expires_at: datetime | None = None
    verified_at: datetime | None = None
    agent_id: uuid.UUID | None
    agent_name: str | None
    inbound_enabled: bool
    routing_applied: bool
    # active = enabled AND the provider confirmed it routes calls here; pending = enabled but not confirmed; off = disabled
    inbound_status: Literal["active", "pending", "off"]
    created_at: datetime


class NumberPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: uuid.UUID | None = None  # explicit null removes the agent (and turns inbound calling off)
    inbound_enabled: bool | None = None


class OwnNumberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    country_code: str = Field(default="+91", pattern=r"^\+\d{1,4}$")
    phone_number: str = Field(min_length=4, max_length=20)
    connection_method: Literal["existing_provider", "call_forwarding", "sip_trunk"]
    provider: Literal["plivo", "twilio"] | None = None
    forwarding_target_number_id: uuid.UUID | None = None


class BuyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    provider: Literal["plivo", "twilio"] | None = None
    number: str = Field(min_length=8, max_length=20)
    confirm: bool  # must be true: renting a number is billed by the provider
    compliance_application_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")

    @field_validator("number")
    @classmethod
    def digits(cls, value: str) -> str:
        if not re.fullmatch(r"\+?\d{8,15}", value):
            raise ValueError("Enter the number in international format, e.g. +918041234567")
        return value


class AvailableNumber(BaseModel):
    number: str
    number_type: str | None
    region: str | None
    monthly_rental_rate: str | None


class CallRead(BaseModel):
    id: uuid.UUID
    number_id: uuid.UUID | None
    number: str | None
    provider: str | None = None
    agent_id: uuid.UUID | None
    agent_name: str | None
    direction: str
    from_number: str | None
    status: Literal["ringing", "in_progress", "completed", "rejected", "failed"]
    reject_reason: str | None
    error_code: str | None
    hangup_cause: str | None
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int | None
    conversation_id: uuid.UUID | None


class CallList(BaseModel):
    items: list[CallRead]
    total: int
    limit: int
    offset: int


class ReadinessCheck(BaseModel):
    id: str
    label: str
    ok: bool
    detail: str


class ProviderInfo(BaseModel):
    id: str
    name: str
    tagline: str
    description: str
    supported: bool
    coming_soon: bool
    coming_soon_reason: str | None = None
    supports_number_search: bool = False
    supports_number_buy: bool = False
    supports_call_forwarding: bool = False
    account_id_label: str
    account_id_hint: str
    secret_label: str
    credentials_help: str
    answer_url: str | None = None
    hangup_url: str | None = None
    stream_status_url: str | None = None
    stream_ws_url: str | None = None


class TelephonyConfig(BaseModel):
    provider: str
    ready: bool
    checks: list[ReadinessCheck]
    setup_checks: list[ReadinessCheck] = []
    inbound_ready: bool = False
    providers: list[ProviderInfo] = []
    # URLs to configure at the provider (shown for transparency; the app sets them itself when you enable a number)
    answer_url: str | None
    hangup_url: str | None
    stream_status_url: str | None
    stream_ws_url: str | None


class RoutingTestResult(BaseModel):
    number_id: uuid.UUID
    ok: bool
    checks: list[ReadinessCheck]
    webhook_url: str | None = None
    stream_ws_url: str | None = None
    note: str


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=20, max_length=200)
    call_uuid: str = Field(min_length=1, max_length=64)
    provider: str | None = Field(default=None, max_length=16)


class CallEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event: Literal["ended", "error"]
    reason: str | None = Field(default=None, max_length=60)
