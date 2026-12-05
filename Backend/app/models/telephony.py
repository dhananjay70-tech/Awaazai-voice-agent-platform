"""Telephony: provider connections, phone numbers and call records.

Every row carries the owner's id and every query filters on it. Provider credentials are stored only as a Fernet token
(`credentials_encrypted`), never in clear and never returned by the API. A phone number belongs to exactly one connection and
(optionally) one of the owner's agents; an inbound call is resolved owner -> number -> agent from these rows alone.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import SCHEMA, Base

PROVIDERS = ("plivo", "twilio", "exotel", "sip")
CONNECTION_STATUSES = ("unverified", "verified", "failed")
CALL_STATUSES = ("ringing", "in_progress", "completed", "rejected", "failed")
OWNERSHIP_TYPES = ("provider", "own_number")
CONNECTION_METHODS = ("existing_provider", "call_forwarding")
VERIFICATION_STATUSES = ("verified", "pending", "failed")


def _utcnow() -> datetime:
    return datetime.now(UTC)


class TelephonyConnection(Base):
    __tablename__ = "telephony_connections"
    __table_args__ = (
        UniqueConstraint("owner_id", "provider", name="uq_telephony_connections_owner_id_provider"),
        UniqueConstraint("provider", "account_id", name="uq_telephony_connections_provider_account_id"),  # one provider account, one AwaazAI user
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(16), default="plivo")
    account_id: Mapped[str] = mapped_column(String(64))  # Plivo "Auth ID": an identifier, not a secret
    credentials_encrypted: Mapped[str] = mapped_column(Text)  # Fernet token of {"auth_token": ...}
    status: Mapped[str] = mapped_column(String(12), default="unverified")
    account_name: Mapped[str | None] = mapped_column(String(120))  # from the provider, shown after a successful verification
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(40))
    provider_app_id: Mapped[str | None] = mapped_column(String(64))  # the provider-side application that routes calls to our webhooks
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=_utcnow)


class PhoneNumber(Base):
    __tablename__ = "phone_numbers"
    __table_args__ = (UniqueConstraint("provider", "e164", name="uq_phone_numbers_provider_e164"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"), index=True)
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.telephony_connections.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(16), default="plivo")
    provider_number_id: Mapped[str | None] = mapped_column(String(64))
    e164: Mapped[str] = mapped_column(String(20))  # "+" and digits
    country: Mapped[str | None] = mapped_column(String(8))
    number_type: Mapped[str | None] = mapped_column(String(16))
    ownership_type: Mapped[str] = mapped_column(String(24), default="provider", server_default="provider")
    connection_method: Mapped[str | None] = mapped_column(String(24))
    forwarding_target_number_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.phone_numbers.id", ondelete="SET NULL"), index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    verification_status: Mapped[str] = mapped_column(String(20), default="verified", server_default="verified")
    verification_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="SET NULL"), index=True)
    inbound_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    routing_applied: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # the provider confirmed it sends this number's calls to us
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=_utcnow)


class PhoneCall(Base):
    __tablename__ = "phone_calls"
    __table_args__ = (
        UniqueConstraint("provider", "provider_call_id", name="uq_phone_calls_provider_call_id"),
        Index("ix_phone_calls_owner_id_started_at", "owner_id", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"))
    connection_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.telephony_connections.id", ondelete="SET NULL"))
    number_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.phone_numbers.id", ondelete="SET NULL"), index=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA}.agents.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(16), default="plivo")
    provider_call_id: Mapped[str] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(12), default="inbound")
    from_number: Mapped[str | None] = mapped_column(String(32))
    to_number: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(12), default="ringing")
    reject_reason: Mapped[str | None] = mapped_column(String(40))
    error_code: Mapped[str | None] = mapped_column(String(40))
    session_id: Mapped[str | None] = mapped_column(String(64))  # the conversation's session id (see Conversations)
    stream_token_hash: Mapped[str | None] = mapped_column(String(64))  # sha256 of the single-use token in the stream URL
    stream_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stream_status: Mapped[str | None] = mapped_column(String(16))  # started | stopped | failed (provider stream callback)
    hangup_cause: Mapped[str | None] = mapped_column(String(60))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), onupdate=_utcnow)


class TelephonyNonce(Base):
    """Provider webhook nonces already seen: a replayed request carries a nonce that is rejected the second time."""

    __tablename__ = "telephony_nonces"
    __table_args__ = (UniqueConstraint("provider", "nonce", name="uq_telephony_nonces_provider_nonce"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(16))
    nonce: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True)
