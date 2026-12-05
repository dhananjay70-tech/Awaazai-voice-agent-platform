import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

Role = Literal["owner", "admin", "member", "viewer"]


class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Must not be blank")
        return value


class WorkspaceUpdate(WorkspaceCreate):
    pass


class WorkspaceRead(BaseModel):
    id: uuid.UUID
    name: str
    is_personal: bool
    role: Role  # the caller's role here
    permissions: list[str]
    member_count: int
    created_at: datetime


class MemberRead(BaseModel):
    id: uuid.UUID  # the membership id
    user_id: uuid.UUID
    email: str
    full_name: str | None
    role: Role
    status: str
    joined_at: datetime
    is_you: bool


class MemberUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


class InvitationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    role: Role = "member"

    @field_validator("email", mode="after")
    @classmethod
    def lowercase(cls, value: str) -> str:
        return value.strip().lower()


class InvitationRead(BaseModel):
    """Never includes the token or its hash."""

    id: uuid.UUID
    email: str
    role: Role
    status: Literal["pending", "accepted", "cancelled", "expired"]  # "expired" is reported once the deadline has passed
    invited_by_name: str | None
    created_at: datetime
    last_sent_at: datetime
    expires_at: datetime
    accepted_at: datetime | None
    send_count: int


class InvitationDelivery(InvitationRead):
    """The answer to creating / resending: says honestly how (and whether) the invitation was delivered."""

    delivery: Literal["email", "dev_link"]
    # Development only (no email is sent). Absent whenever email delivery is used. Shown once, never stored or logged.
    dev_accept_url: str | None = None


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=20, max_length=200)


class InvitationPreview(BaseModel):
    workspace_name: str
    role: Role
    email: str
    expires_at: datetime
    already_member: bool


class AcceptResult(BaseModel):
    workspace_id: uuid.UUID
    workspace_name: str
    role: Role
