"""Phone numbers and multi-provider telephony.

Three kinds of endpoint, with three different kinds of authentication:
- management (`/telephony/connection*`, `/numbers*`, `/calls*`): the signed-in user's JWT; every query is scoped to the owner.
- provider webhooks (`/telephony/{provider}/answer|hangup|stream-status`): authenticated ONLY by the provider's webhook
  signature over the owner's decrypted Auth Token (looked up from the number or call), plus replay protection where supported.
- internal (`/telephony/internal/*`): VoiceAgent only, with the shared TELEPHONY_INTERNAL_SECRET. VoiceAgent claims a call once
  (single-use stream token) and receives a short-lived token for the call's OWNER, so the call can use exactly that owner's
  agent, knowledge and tools and nothing else.
Provider credentials are encrypted with the project's SecretBox and are never returned or logged.
"""

import hmac
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentUser, DbDep, RateLimiterDep, SecretBoxDep, SettingsDep, TelephonyDep, VoiceAgentDep
from app.core.errors import AppError, ForbiddenError, NotFoundError, ToolSecretsNotConfiguredError, VoiceAgentTimeoutError, VoiceAgentUnavailableError
from app.core.security import create_access_token
from app.models.agent import Agent
from app.models.conversation import Conversation
from app.models.telephony import PhoneCall, PhoneNumber, TelephonyConnection, TelephonyNonce
from app.models.user import User
from app.schemas.telephony import (
    AvailableNumber,
    BuyRequest,
    CallEvent,
    CallList,
    CallRead,
    ClaimRequest,
    ConnectionRead,
    ConnectRequest,
    NumberPatch,
    NumberRead,
    OwnNumberRequest,
    ProviderInfo,
    ReadinessCheck,
    RoutingTestResult,
    TelephonyConfig,
)
from app.services.agent_tests.runner import voice_language
from app.services.telephony.base import ProviderError, TelephonyProvider, normalize_e164
from app.services.workspaces import aware, hash_token, new_token

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telephony", tags=["telephony"])
XML = "application/xml"
ACTIVE_CALL = ("ringing", "in_progress")
VERIFICATION_TTL_MINUTES = 15


class TelephonyNotReadyError(AppError):
    status_code = 503
    code = "telephony_not_configured"
    message = "Telephony is not fully configured on this server."


class ProviderFailure(AppError):
    status_code = 502
    code = "provider_error"
    message = "The telephony provider could not complete the request."


class ProviderNotSupportedError(AppError):
    status_code = 501
    code = "provider_not_supported"
    message = "This telephony provider integration is coming soon."


class ConnectionRequiredError(AppError):
    status_code = 409
    code = "connection_required"
    message = "Connect and verify your telephony provider account first."


class NumberNotVerifiedError(AppError):
    status_code = 409
    code = "number_not_verified"
    message = "Verify ownership of this phone number before turning inbound calls on."


class AgentRequiredError(AppError):
    status_code = 409
    code = "agent_required"
    message = "Assign an agent to this number before turning inbound calls on."


class AccountInUseError(AppError):
    status_code = 409
    code = "account_in_use"
    message = "That provider account is already connected to another AwaazAI user."


class InvalidRequestError(AppError):
    status_code = 422
    code = "invalid_request"
    message = "The request is not valid."


class UnsupportedLanguageError(AppError):
    status_code = 422
    code = "unsupported_language"
    message = "That agent's language has no voice mode, so it cannot take phone calls."


class InvalidCredentialsAtProvider(AppError):
    status_code = 409
    code = "invalid_credentials"
    message = "The provider rejected the saved credentials. Check them in the provider console and reconnect."


def _fail(exc: ProviderError, provider: TelephonyProvider | None = None) -> AppError:
    if exc.code == "provider_not_supported":
        return ProviderNotSupportedError(exc.message)
    if exc.code == "invalid_credentials":
        name = provider.descriptor.name if provider else "The provider"
        return InvalidCredentialsAtProvider(f"{name} rejected the saved credentials. Check them in the {name} console and reconnect.")
    err = ProviderFailure(exc.message)
    err.code = exc.code
    return err


def _now() -> datetime:
    return datetime.now(UTC)


# ------------------------------------------------------------------ readiness & URLs

def readiness(settings, box) -> list[ReadinessCheck]:
    secret = settings.telephony_internal_secret
    return [
        ReadinessCheck(
            id="encryption",
            label="Credential encryption",
            ok=box.available,
            detail="Provider secrets are encrypted at rest." if box.available else "Set TOOLS_ENCRYPTION_KEY in Backend/.env; credentials are refused without it.",
        ),
        ReadinessCheck(
            id="public_url",
            label="Public HTTPS URL for webhooks",
            ok=bool(settings.telephony_public_base_url),
            detail=settings.telephony_public_base_url or "Set TELEPHONY_PUBLIC_BASE_URL to the backend's public https:// address (providers cannot reach localhost).",
        ),
        ReadinessCheck(
            id="voice_ws",
            label="Secure WebSocket URL for call audio",
            ok=bool(settings.telephony_voice_ws_url),
            detail=settings.telephony_voice_ws_url or "Set TELEPHONY_VOICE_WS_URL to VoiceAgent's public wss:// …/telephony/plivo/stream address.",
        ),
        ReadinessCheck(
            id="internal_secret",
            label="Backend ⇄ VoiceAgent shared secret",
            ok=secret is not None,
            detail="Configured." if secret else "Set the same TELEPHONY_INTERNAL_SECRET (32+ characters) in Backend and VoiceAgent.",
        ),
    ]


def _urls(settings, provider_id: str = "plivo") -> dict[str, str | None]:
    if provider_id not in ("plivo", "twilio"):
        return {"answer_url": None, "hangup_url": None, "stream_status_url": None, "stream_ws_url": None}
    base = (settings.telephony_public_base_url or "").rstrip("/")
    prefix = f"{base}/api/v1/telephony/{provider_id}" if base else None
    return {
        "answer_url": f"{prefix}/answer" if prefix else None,
        "hangup_url": f"{prefix}/hangup" if prefix else None,
        "stream_status_url": f"{prefix}/stream-status" if prefix else None,
        "stream_ws_url": settings.voice_ws_url_for(provider_id),
    }


def _require_ready(settings, box) -> None:
    missing = [c for c in readiness(settings, box) if not c.ok]
    if missing:
        raise TelephonyNotReadyError("Telephony is not configured: " + "; ".join(c.detail for c in missing))


def _setup_status(db: Session, user: User, settings, box, registry) -> tuple[list[ReadinessCheck], bool]:
    conns = list(db.scalars(select(TelephonyConnection).where(TelephonyConnection.owner_id == user.id)))
    numbers = list(db.scalars(select(PhoneNumber).where(PhoneNumber.owner_id == user.id)))
    verified_conns = [c for c in conns if c.status == "verified" and (p := registry.get(c.provider)) and p.descriptor.supported]
    verified_numbers = [n for n in numbers if n.verified]
    assigned_numbers = [n for n in verified_numbers if n.agent_id is not None]

    server_checks = {c.id: c for c in readiness(settings, box)}
    provider_ok = len(verified_conns) > 0
    number_ok = len(verified_numbers) > 0
    agent_ok = len(assigned_numbers) > 0
    all_ok = (
        server_checks["encryption"].ok
        and server_checks["public_url"].ok
        and server_checks["voice_ws"].ok
        and server_checks["internal_secret"].ok
        and provider_ok
        and number_ok
        and agent_ok
    )

    checks = [
        ReadinessCheck(
            id="provider_connected",
            label="Provider connected",
            ok=provider_ok,
            detail=", ".join(registry.get(c.provider).descriptor.name for c in verified_conns) if provider_ok else "Connect and verify Plivo or Twilio first.",
        ),
        ReadinessCheck(
            id="number_verified",
            label="Number verified",
            ok=number_ok,
            detail=f"{len(verified_numbers)} verified number{'s' if len(verified_numbers) != 1 else ''}." if number_ok else "Import, buy, or verify a phone number.",
        ),
        server_checks["public_url"],
        server_checks["voice_ws"],
        server_checks["internal_secret"],
        ReadinessCheck(
            id="agent_assigned",
            label="Agent assigned",
            ok=agent_ok,
            detail=f"{len(assigned_numbers)} number{'s' if len(assigned_numbers) != 1 else ''} assigned to a voice agent." if agent_ok else "Assign a voice-capable AwaazAI agent to a verified number.",
        ),
        ReadinessCheck(
            id="inbound_ready",
            label="Inbound calling ready",
            ok=all_ok,
            detail="All requirements satisfied. Enable inbound calling on a configured number." if all_ok else (
                server_checks["encryption"].detail if not server_checks["encryption"].ok else "Complete the missing checks above before enabling inbound calling."
            ),
        ),
    ]
    return checks, all_ok


# ------------------------------------------------------------------ helpers

def _provider_or_422(registry, provider_id: str) -> TelephonyProvider:
    prov = registry.get(provider_id)
    if prov is None:
        raise InvalidRequestError(f"Unknown telephony provider: {provider_id}")
    return prov


def _supported_provider(registry, provider_id: str) -> TelephonyProvider:
    prov = _provider_or_422(registry, provider_id)
    if not prov.descriptor.supported:
        raise ProviderNotSupportedError(prov.descriptor.coming_soon_reason or f"{prov.descriptor.name} integration is coming soon.")
    return prov


def _connections(db: Session, user: User) -> list[TelephonyConnection]:
    return list(db.scalars(select(TelephonyConnection).where(TelephonyConnection.owner_id == user.id).order_by(TelephonyConnection.created_at)))


def _connection(db: Session, user: User, provider: str | None = None) -> TelephonyConnection | None:
    if provider is not None:
        return db.scalar(select(TelephonyConnection).where(TelephonyConnection.owner_id == user.id, TelephonyConnection.provider == provider))
    conns = _connections(db, user)
    if not conns:
        return None
    # Preserve Plivo-first selection when no provider is specified
    for c in conns:
        if c.provider == "plivo":
            return c
    for c in conns:
        if c.status == "verified":
            return c
    return conns[0]


def _verified(db: Session, user: User, registry, provider: str | None = None) -> tuple[TelephonyConnection, TelephonyProvider]:
    conn = _connection(db, user, provider)
    if conn is None or conn.status != "verified":
        if provider:
            prov = registry.get(provider)
            name = prov.descriptor.name if prov else provider
            raise ConnectionRequiredError(f"Connect and verify your {name} account first.")
        raise ConnectionRequiredError("Connect and verify your Plivo account first.")
    return conn, _supported_provider(registry, conn.provider)


def _token_of(conn: TelephonyConnection, box) -> str:
    return str(box.decrypt(conn.credentials_encrypted).get("auth_token") or "")


def _conn_read(conn: TelephonyConnection, registry) -> ConnectionRead:
    prov = registry.get(conn.provider)
    name = prov.descriptor.name if prov else conn.provider
    err_map = prov.descriptor.error_messages if prov else {}
    return ConnectionRead(
        id=conn.id,
        provider=conn.provider,
        account_id=conn.account_id,
        account_name=conn.account_name,
        status=conn.status,
        last_verified_at=conn.last_verified_at,
        last_error_code=conn.last_error_code,
        last_error_message=(
            err_map.get(conn.last_error_code or "", f"{name} verification failed.")
            if conn.last_error_code
            else None
        ),
        created_at=conn.created_at,
    )


def _number_reads(db: Session, numbers: list[PhoneNumber]) -> list[NumberRead]:
    if not numbers:
        return []
    agent_ids = {n.agent_id for n in numbers if n.agent_id}
    names = dict(db.execute(select(Agent.id, Agent.name).where(Agent.id.in_(agent_ids))).all()) if agent_ids else {}
    target_ids = {n.forwarding_target_number_id for n in numbers if n.forwarding_target_number_id}
    targets = (
        {row.id: row for row in db.scalars(select(PhoneNumber).where(PhoneNumber.id.in_(target_ids))).all()}
        if target_ids
        else {}
    )
    out: list[NumberRead] = []
    for n in numbers:
        target = targets.get(n.forwarding_target_number_id) if n.forwarding_target_number_id else None
        routing_provider = target.provider if target else (n.provider if n.provider in ("plivo", "twilio") else None)
        expires_at = (
            aware(n.verification_requested_at) + timedelta(minutes=VERIFICATION_TTL_MINUTES)
            if n.verification_status == "pending" and n.verification_requested_at is not None
            else None
        )
        out.append(
            NumberRead(
                id=n.id,
                e164=n.e164,
                provider=n.provider,
                routing_provider=routing_provider,
                country=n.country,
                number_type=n.number_type,
                ownership_type=n.ownership_type,
                connection_method=n.connection_method,
                forwarding_target_number_id=n.forwarding_target_number_id,
                forwarding_target_e164=target.e164 if target else None,
                verified=n.verified,
                verification_status=n.verification_status,
                verification_expires_at=expires_at,
                verified_at=n.verified_at,
                agent_id=n.agent_id,
                agent_name=names.get(n.agent_id),
                inbound_enabled=n.inbound_enabled,
                routing_applied=n.routing_applied,
                inbound_status="off" if not n.inbound_enabled else ("active" if n.routing_applied else "pending"),
                created_at=n.created_at,
            )
        )
    return out


def _owned_number(db: Session, number_id: uuid.UUID, user: User) -> PhoneNumber:
    number = db.scalar(select(PhoneNumber).where(PhoneNumber.id == number_id, PhoneNumber.owner_id == user.id))
    if number is None:
        raise NotFoundError("Phone number not found")
    return number


def _verify_now(db: Session, conn: TelephonyConnection, token: str, provider: TelephonyProvider) -> None:
    """Ask the provider whether these credentials work, and record the honest result."""
    try:
        info = provider.verify_credentials(conn.account_id, token)
    except ProviderError as exc:
        conn.status = "failed" if exc.code in ("invalid_credentials", "not_found") else "unverified"
        conn.last_error_code = exc.code
    else:
        conn.status = "verified"
        conn.last_error_code = None
        conn.account_name = info.account_name
        conn.last_verified_at = _now()
    db.commit()


# ------------------------------------------------------------------ management: config and connections

@router.get("/config", response_model=TelephonyConfig)
def config(
    db: DbDep,
    user: CurrentUser,
    settings: SettingsDep,
    box: SecretBoxDep,
    registry: TelephonyDep,
    provider: Annotated[str, Query()] = "plivo",
) -> TelephonyConfig:
    checks = readiness(settings, box)
    setup_checks, inbound_ready = _setup_status(db, user, settings, box, registry)
    providers_info = []
    for desc in registry.list_descriptors():
        urls = _urls(settings, desc.id)
        providers_info.append(
            ProviderInfo(
                id=desc.id,
                name=desc.name,
                tagline=desc.tagline,
                description=desc.description,
                supported=desc.supported,
                coming_soon=desc.coming_soon,
                coming_soon_reason=desc.coming_soon_reason,
                supports_number_search=desc.supports_number_search,
                supports_number_buy=desc.supports_number_buy,
                supports_call_forwarding=desc.supports_call_forwarding,
                account_id_label=desc.account_id_label,
                account_id_hint=desc.account_id_hint,
                secret_label=desc.secret_label,
                credentials_help=desc.credentials_help,
                **urls,
            )
        )
    active_provider = provider if registry.get(provider) else "plivo"
    return TelephonyConfig(
        provider=active_provider,
        ready=all(c.ok for c in checks),
        checks=checks,
        setup_checks=setup_checks,
        inbound_ready=inbound_ready,
        providers=providers_info,
        **_urls(settings, active_provider),
    )


@router.get("/connections", response_model=list[ConnectionRead])
def list_connections(db: DbDep, user: CurrentUser, registry: TelephonyDep) -> list[ConnectionRead]:
    return [_conn_read(c, registry) for c in _connections(db, user)]


@router.get("/connection", response_model=ConnectionRead | None)
def get_connection(
    db: DbDep,
    user: CurrentUser,
    registry: TelephonyDep,
    provider: Annotated[str | None, Query()] = None,
) -> ConnectionRead | None:
    conn = _connection(db, user, provider)
    return _conn_read(conn, registry) if conn else None


@router.post("/connection", response_model=ConnectionRead)
def connect(
    payload: ConnectRequest,
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    limiter: RateLimiterDep,
) -> ConnectionRead:
    """Save provider credentials (encrypted) and verify them server-side. Refused if unsupported or encryption is missing."""
    prov = _supported_provider(registry, payload.provider)
    if not box.available:
        raise ToolSecretsNotConfiguredError()
    limiter.check_telephony_connect(str(user.id))
    account_id = payload.auth_id or payload.account_id or ""
    conn = _connection(db, user, payload.provider)
    encrypted = box.encrypt({"auth_token": payload.auth_token})
    if conn is None:
        conn = TelephonyConnection(
            owner_id=user.id,
            provider=payload.provider,
            account_id=account_id,
            credentials_encrypted=encrypted,
            status="unverified",
        )
        db.add(conn)
    else:
        if conn.account_id != account_id and db.scalar(select(func.count()).select_from(PhoneNumber).where(PhoneNumber.connection_id == conn.id)):
            raise AccountInUseError(
                f"Disconnect your current {prov.descriptor.name} account (which removes its numbers from AwaazAI) before connecting a different one."
            )
        conn.account_id = account_id
        conn.credentials_encrypted = encrypted
        conn.status = "unverified"
        conn.provider_app_id = None
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AccountInUseError(f"That {prov.descriptor.name} account is already connected to another AwaazAI user.") from None
    _verify_now(db, conn, payload.auth_token, prov)
    return _conn_read(conn, registry)


@router.post("/connection/verify", response_model=ConnectionRead)
def verify_connection(
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    limiter: RateLimiterDep,
    provider: Annotated[str | None, Query()] = None,
) -> ConnectionRead:
    conn = _connection(db, user, provider)
    if conn is None:
        raise ConnectionRequiredError()
    prov = _supported_provider(registry, conn.provider)
    limiter.check_telephony_connect(str(user.id))
    _verify_now(db, conn, _token_of(conn, box), prov)
    return _conn_read(conn, registry)


@router.delete("/connection", status_code=status.HTTP_204_NO_CONTENT)
def disconnect(
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    provider: Annotated[str | None, Query()] = None,
) -> Response:
    """Forget the credentials and this account's numbers in AwaazAI. Nothing is changed at the provider."""
    conn = _connection(db, user, provider)
    if conn is not None:
        prov = registry.get(conn.provider)
        if prov is not None and box.available:
            try:
                prov.disconnect(conn.account_id, _token_of(conn, box), conn.provider_app_id)
            except Exception:
                pass
        db.execute(delete(PhoneNumber).where(PhoneNumber.connection_id == conn.id))
        db.delete(conn)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ management: numbers

@router.get("/numbers", response_model=list[NumberRead])
def list_numbers(db: DbDep, user: CurrentUser) -> list[NumberRead]:
    numbers = list(db.scalars(select(PhoneNumber).where(PhoneNumber.owner_id == user.id).order_by(PhoneNumber.created_at, PhoneNumber.e164)))
    return _number_reads(db, numbers)


@router.post("/numbers/sync", response_model=list[NumberRead])
def sync_numbers(
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    provider: Annotated[str | None, Query()] = None,
) -> list[NumberRead]:
    """Import the numbers that already exist on your verified provider account. Numbers claimed by another user are skipped."""
    conn, prov = _verified(db, user, registry, provider)
    token = _token_of(conn, box)
    try:
        found = prov.list_owned_numbers(conn.account_id, token)
    except ProviderError as exc:
        raise _fail(exc, prov) from None
    for item in found:
        row = db.scalar(select(PhoneNumber).where(PhoneNumber.provider == conn.provider, PhoneNumber.e164 == item.e164))
        if row is None:
            db.add(
                PhoneNumber(
                    owner_id=user.id,
                    connection_id=conn.id,
                    provider=conn.provider,
                    provider_number_id=item.provider_number_id,
                    e164=item.e164,
                    country=item.country,
                    number_type=item.number_type,
                    ownership_type="provider",
                    verified=True,
                    verification_status="verified",
                    verified_at=_now(),
                )
            )
        elif row.owner_id == user.id:
            row.country = item.country or row.country
            row.number_type = item.number_type or row.number_type
            row.provider_number_id = item.provider_number_id or row.provider_number_id
            row.verified = True
            row.verification_status = "verified"
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
    return list_numbers(db, user)


@router.get("/numbers/search", response_model=list[AvailableNumber])
def search_numbers(
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    country_iso: Annotated[str, Query(pattern=r"^[A-Za-z]{2}$")],
    number_type: Annotated[Literal["local", "mobile", "fixed", "national", "tollfree"] | None, Query(alias="type")] = None,
    pattern: Annotated[str | None, Query(pattern=r"^\d{1,10}$")] = None,
    provider: Annotated[str | None, Query()] = None,
) -> list[AvailableNumber]:
    """Numbers the provider has available to rent. Searching is free; renting is a separate, confirmed step."""
    conn, prov = _verified(db, user, registry, provider)
    try:
        found = prov.search_available_numbers(conn.account_id, _token_of(conn, box), country_iso.upper(), number_type, pattern)
    except ProviderError as exc:
        raise _fail(exc, prov) from None
    return [
        AvailableNumber(number=item.number, number_type=item.number_type, region=item.region, monthly_rental_rate=item.monthly_rental_rate)
        for item in found
    ]


@router.post("/numbers/buy", response_model=NumberRead, status_code=status.HTTP_201_CREATED)
def buy_number(
    payload: BuyRequest,
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    limiter: RateLimiterDep,
) -> NumberRead:
    """Rent a number from the provider (billed by provider). Needs `confirm: true`."""
    if not payload.confirm:
        raise InvalidRequestError("Confirm that you want to rent this number (your telephony provider bills for it).")
    conn, prov = _verified(db, user, registry, payload.provider)
    e164 = normalize_e164(payload.number)
    if e164 is None:
        raise InvalidRequestError("That is not a valid phone number.")
    limiter.check_telephony_provision(str(user.id))
    token = _token_of(conn, box)
    try:
        owned = prov.buy_number(conn.account_id, token, e164, payload.compliance_application_id)
    except ProviderError as exc:
        raise _fail(exc, prov) from None
    number = PhoneNumber(
        owner_id=user.id,
        connection_id=conn.id,
        provider=conn.provider,
        provider_number_id=owned.provider_number_id,
        e164=owned.e164,
        country=owned.country,
        number_type=owned.number_type,
        ownership_type="provider",
        verified=True,
        verification_status="verified",
        verified_at=_now(),
    )
    db.add(number)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AccountInUseError("That number is already registered in AwaazAI.") from None
    return _number_reads(db, [number])[0]


def _parse_own_e164(country_code: str, phone_number: str) -> str:
    raw = phone_number.strip()
    if raw.startswith("+"):
        e164 = normalize_e164(raw)
    else:
        local_digits = "".join(ch for ch in raw if ch.isdigit())
        if country_code == "+91" and len(local_digits) == 11 and local_digits.startswith("0"):
            local_digits = local_digits[1:]
        cc_digits = country_code.lstrip("+")
        if country_code == "+91" and len(local_digits) == 12 and local_digits.startswith("91"):
            e164 = normalize_e164(local_digits)
        else:
            e164 = normalize_e164(cc_digits + local_digits)
    if e164 is None:
        raise InvalidRequestError("Enter a valid phone number (8–15 digits in E.164 format).")
    if country_code == "+91" and len(e164) != 13:
        raise InvalidRequestError("Indian (+91) mobile and business numbers must be 10 digits after +91.")
    return e164


@router.post("/numbers/own", response_model=NumberRead, status_code=status.HTTP_201_CREATED)
def add_own_number(
    payload: OwnNumberRequest,
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
) -> NumberRead:
    """Connect an existing phone number through a verified provider account or call-forwarding route."""
    e164 = _parse_own_e164(payload.country_code, payload.phone_number)

    if payload.connection_method == "sip_trunk":
        raise ProviderNotSupportedError(
            "Direct SIP trunk termination for your own number is coming soon. Use an existing Plivo/Twilio account or call forwarding to a connected provider number."
        )

    if payload.connection_method == "existing_provider":
        if not payload.provider:
            raise InvalidRequestError("Select which connected provider account hosts this number.")
        conn, prov = _verified(db, user, registry, payload.provider)
        try:
            owned = prov.find_owned_number(conn.account_id, _token_of(conn, box), e164)
        except ProviderError as exc:
            raise _fail(exc, prov) from None
        if owned is None:
            raise InvalidRequestError(
                f"{e164} was not found on your connected {prov.descriptor.name} account. "
                f"To use a personal/business SIM or landline number that is not hosted on {prov.descriptor.name}, choose Call forwarding instead."
            )
        existing = db.scalar(select(PhoneNumber).where(PhoneNumber.provider == conn.provider, PhoneNumber.e164 == e164))
        if existing is not None:
            if existing.owner_id != user.id:
                raise AccountInUseError("That number is already registered to another AwaazAI user.")
            raise AccountInUseError("That number is already connected in AwaazAI.")
        number = PhoneNumber(
            owner_id=user.id,
            connection_id=conn.id,
            provider=conn.provider,
            provider_number_id=owned.provider_number_id,
            e164=e164,
            country=owned.country or ("IN" if e164.startswith("+91") else None),
            number_type=owned.number_type,
            ownership_type="own_number",
            connection_method="existing_provider",
            verified=True,
            verification_status="verified",
            verified_at=_now(),
        )
        db.add(number)
        db.commit()
        return _number_reads(db, [number])[0]

    # call_forwarding
    if payload.forwarding_target_number_id is None:
        raise InvalidRequestError("Select a connected provider number to forward calls to.")
    target = _owned_number(db, payload.forwarding_target_number_id, user)
    if target.ownership_type != "provider" or target.provider not in ("plivo", "twilio"):
        raise InvalidRequestError("Calls can only be forwarded to a verified Plivo or Twilio number on your account.")
    if target.e164 == e164:
        raise InvalidRequestError("A number cannot forward to itself.")
    conn = db.get(TelephonyConnection, target.connection_id)
    if conn is None or conn.status != "verified":
        raise ConnectionRequiredError("The forwarding target number's provider account must be connected and verified.")

    existing = db.scalar(select(PhoneNumber).where(PhoneNumber.provider == "forwarding", PhoneNumber.e164 == e164))
    if existing is not None:
        if existing.owner_id != user.id:
            raise AccountInUseError("That number is already registered to another AwaazAI user.")
        raise AccountInUseError("That number is already added in AwaazAI.")

    number = PhoneNumber(
        owner_id=user.id,
        connection_id=conn.id,
        provider="forwarding",
        e164=e164,
        country="IN" if e164.startswith("+91") else None,
        number_type="mobile" if e164.startswith("+91") else None,
        ownership_type="own_number",
        connection_method="call_forwarding",
        forwarding_target_number_id=target.id,
        verified=False,
        verification_status="pending",
        verification_requested_at=_now(),
    )
    db.add(number)
    db.commit()
    return _number_reads(db, [number])[0]


@router.post("/numbers/{number_id}/verify", response_model=NumberRead)
def verify_number_ownership(
    number_id: uuid.UUID,
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
) -> NumberRead:
    """Verify or refresh ownership status for a number."""
    number = _owned_number(db, number_id, user)
    if number.connection_method == "call_forwarding":
        if not number.verified:
            # Start / refresh the 15-minute inbound verification call window; also ensure target DID routing is ready if configured
            number.verification_status = "pending"
            number.verification_requested_at = _now()
            db.commit()
        return _number_reads(db, [number])[0]

    conn = db.get(TelephonyConnection, number.connection_id)
    if conn is None or conn.status != "verified":
        raise ConnectionRequiredError()
    prov = _supported_provider(registry, conn.provider)
    try:
        owned = prov.find_owned_number(conn.account_id, _token_of(conn, box), number.e164)
    except ProviderError as exc:
        raise _fail(exc, prov) from None
    if owned is None:
        number.verified = False
        number.verification_status = "failed"
        number.inbound_enabled = False
    else:
        number.verified = True
        number.verification_status = "verified"
        number.verified_at = number.verified_at or _now()
        number.provider_number_id = owned.provider_number_id or number.provider_number_id
    db.commit()
    return _number_reads(db, [number])[0]


def _apply_routing(db: Session, conn: TelephonyConnection, number: PhoneNumber, prov: TelephonyProvider, box, settings) -> None:
    """Point this number's calls at AwaazAI via the provider module, and confirm."""
    urls = _urls(settings, conn.provider)
    token = _token_of(conn, box)
    try:
        res = prov.configure_inbound_routing(
            conn.account_id,
            token,
            number.e164,
            conn.provider_app_id,
            number.provider_number_id,
            urls,
        )
    except ProviderError as exc:
        db.rollback()
        raise _fail(exc, prov) from None
    if res.provider_app_id:
        conn.provider_app_id = res.provider_app_id
    if res.provider_number_id:
        number.provider_number_id = res.provider_number_id
    number.routing_applied = res.routing_applied


@router.patch("/numbers/{number_id}", response_model=NumberRead)
def update_number(
    number_id: uuid.UUID,
    payload: NumberPatch,
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    settings: SettingsDep,
) -> NumberRead:
    number = _owned_number(db, number_id, user)
    fields = payload.model_fields_set
    if "agent_id" in fields:
        if payload.agent_id is None:
            number.agent_id, number.inbound_enabled = None, False
        else:
            agent = db.scalar(select(Agent).where(Agent.id == payload.agent_id, Agent.owner_id == user.id))
            if agent is None:
                raise NotFoundError("Agent not found")
            if voice_language(agent.language) is None:
                raise UnsupportedLanguageError()
            number.agent_id = agent.id
    if payload.inbound_enabled is True:
        if not number.verified:
            raise NumberNotVerifiedError()
        if number.agent_id is None:
            raise AgentRequiredError()
        _require_ready(settings, box)
        conn = db.get(TelephonyConnection, number.connection_id)
        if conn is None or conn.status != "verified":
            raise ConnectionRequiredError()
        prov = _supported_provider(registry, conn.provider)
        if number.connection_method == "call_forwarding":
            if not number.forwarding_target_number_id:
                raise InvalidRequestError("This forwarded number has no provider target number.")
            target = _owned_number(db, number.forwarding_target_number_id, user)
            _apply_routing(db, conn, target, prov, box, settings)
            number.routing_applied = target.routing_applied
        else:
            _apply_routing(db, conn, number, prov, box, settings)
        number.inbound_enabled = True
    elif payload.inbound_enabled is False:
        number.inbound_enabled = False
    db.commit()
    return _number_reads(db, [number])[0]


@router.post("/numbers/{number_id}/test-routing", response_model=RoutingTestResult)
async def test_number_routing(
    number_id: uuid.UUID,
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    registry: TelephonyDep,
    settings: SettingsDep,
    voice_agent: VoiceAgentDep,
) -> RoutingTestResult:
    """Run live pre-flight routing checks against server config, provider API, and VoiceAgent."""
    number = _owned_number(db, number_id, user)
    checks: list[ReadinessCheck] = []
    server = {c.id: c for c in readiness(settings, box)}
    checks.extend([server["encryption"], server["public_url"], server["voice_ws"], server["internal_secret"]])

    conn = db.get(TelephonyConnection, number.connection_id)
    prov = registry.get(conn.provider) if conn else None
    routing_provider_id = conn.provider if conn else "plivo"
    urls = _urls(settings, routing_provider_id)

    provider_ok = False
    provider_detail = "No telephony provider connection found."
    routing_ok = False
    routing_detail = "Cannot check routing without a verified provider connection."

    if conn is not None and prov is not None and prov.descriptor.supported and box.available:
        token = _token_of(conn, box)
        try:
            prov.verify_credentials(conn.account_id, token)
            provider_ok = True
            provider_detail = f"{prov.descriptor.name} credentials verified live."
        except ProviderError as exc:
            provider_detail = exc.message

        if provider_ok:
            target = (
                db.get(PhoneNumber, number.forwarding_target_number_id)
                if number.connection_method == "call_forwarding" and number.forwarding_target_number_id
                else number
            )
            if target is None:
                routing_detail = "Forwarding target provider number is missing."
            else:
                try:
                    routing_ok = prov.check_inbound_routing(
                        conn.account_id,
                        token,
                        target.e164,
                        conn.provider_app_id,
                        target.provider_number_id,
                        urls,
                    )
                    number.routing_applied = routing_ok
                    if target.id != number.id:
                        target.routing_applied = routing_ok
                    db.commit()
                    routing_detail = (
                        f"{prov.descriptor.name} confirms {target.e164} routes inbound calls to AwaazAI."
                        if routing_ok
                        else f"{prov.descriptor.name} does not currently route {target.e164} to AwaazAI. Turn inbound calling on to apply routing."
                    )
                except ProviderError as exc:
                    routing_detail = exc.message

    checks.append(ReadinessCheck(id="provider_connected", label="Provider credentials live check", ok=provider_ok, detail=provider_detail))
    checks.append(
        ReadinessCheck(
            id="number_verified",
            label="Number ownership verified",
            ok=number.verified,
            detail="Ownership verified." if number.verified else "Number ownership verification is still pending.",
        )
    )
    agent = db.scalar(select(Agent).where(Agent.id == number.agent_id, Agent.owner_id == user.id)) if number.agent_id else None
    agent_ok = agent is not None and voice_language(agent.language) is not None
    checks.append(
        ReadinessCheck(
            id="agent_assigned",
            label="Voice-capable agent assigned",
            ok=agent_ok,
            detail=f"Assigned to {agent.name}." if agent_ok else ("Agent language has no voice mode." if agent else "No agent assigned."),
        )
    )
    checks.append(ReadinessCheck(id="provider_routing", label="Provider webhook routing active", ok=routing_ok, detail=routing_detail))

    voice_ok = False
    voice_detail = "VOICE_AGENT_BASE_URL is not configured on the backend."
    if voice_agent.configured:
        try:
            await voice_agent.health()
            voice_ok = True
            voice_detail = "VoiceAgent service responded healthy."
        except (VoiceAgentUnavailableError, VoiceAgentTimeoutError) as exc:
            voice_detail = exc.message
    checks.append(ReadinessCheck(id="voice_agent", label="VoiceAgent service reachable", ok=voice_ok, detail=voice_detail))

    all_ok = all(c.ok for c in checks) and number.inbound_enabled
    if all_ok:
        note = "All routing checks passed. Place a real test call to confirm live PSTN audio end-to-end."
    elif not number.inbound_enabled:
        note = "Inbound calling is currently switched off for this number. Turn it on after fixing any failing checks."
    else:
        note = "One or more routing checks failed. Fix the items above and run the test again."

    return RoutingTestResult(
        number_id=number.id,
        ok=all_ok,
        checks=checks,
        webhook_url=urls.get("answer_url"),
        stream_ws_url=urls.get("stream_ws_url"),
        note=note,
    )


@router.delete("/numbers/{number_id}", status_code=status.HTTP_204_NO_CONTENT)
def forget_number(number_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    """Stop managing this number in AwaazAI (stays on the provider; call history is kept)."""
    number = _owned_number(db, number_id, user)
    dependents = db.scalars(
        select(PhoneNumber).where(PhoneNumber.owner_id == user.id, PhoneNumber.forwarding_target_number_id == number.id)
    ).all()
    for dep in dependents:
        dep.inbound_enabled = False
        dep.routing_applied = False
        dep.forwarding_target_number_id = None
        dep.verified = False
        dep.verification_status = "pending"
    db.delete(number)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ management: calls

def _call_reads(db: Session, rows) -> list[CallRead]:
    return [
        CallRead(
            id=c.id,
            number_id=c.number_id,
            number=e164,
            provider=c.provider,
            agent_id=c.agent_id,
            agent_name=agent,
            direction=c.direction,
            from_number=c.from_number,
            status=c.status,
            reject_reason=c.reject_reason,
            error_code=c.error_code,
            hangup_cause=c.hangup_cause,
            started_at=c.started_at,
            ended_at=c.ended_at,
            duration_seconds=c.duration_seconds,
            conversation_id=conv,
        )
        for c, e164, agent, conv in rows
    ]


def _call_query(user: User):
    return (
        select(PhoneCall, PhoneNumber.e164, Agent.name, Conversation.id)
        .outerjoin(PhoneNumber, PhoneNumber.id == PhoneCall.number_id)
        .outerjoin(Agent, Agent.id == PhoneCall.agent_id)
        .outerjoin(Conversation, (Conversation.session_id == PhoneCall.session_id) & (Conversation.owner_id == PhoneCall.owner_id))
        .where(PhoneCall.owner_id == user.id)
    )


def _close_stale_calls(db: Session, user: User, settings) -> None:
    cutoff = _now() - timedelta(minutes=settings.telephony_max_call_minutes + 5)
    stale = db.scalars(
        select(PhoneCall).where(PhoneCall.owner_id == user.id, PhoneCall.status.in_(ACTIVE_CALL), PhoneCall.started_at < cutoff)
    ).all()
    for call in stale:
        call.status, call.error_code, call.ended_at = "failed", "interrupted", _now()
    if stale:
        db.commit()


@router.get("/calls", response_model=CallList)
def list_calls(
    db: DbDep,
    user: CurrentUser,
    settings: SettingsDep,
    number_id: uuid.UUID | None = None,
    call_status: Annotated[Literal["ringing", "in_progress", "completed", "rejected", "failed"] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CallList:
    _close_stale_calls(db, user, settings)
    where = [PhoneCall.owner_id == user.id] + ([PhoneCall.number_id == number_id] if number_id else []) + ([PhoneCall.status == call_status] if call_status else [])
    total = db.scalar(select(func.count()).select_from(PhoneCall).where(*where)) or 0
    rows = db.execute(_call_query(user).where(*where[1:]).order_by(PhoneCall.started_at.desc()).limit(limit).offset(offset)).all()
    return CallList(items=_call_reads(db, rows), total=total, limit=limit, offset=offset)


@router.get("/calls/{call_id}", response_model=CallRead)
def get_call(call_id: uuid.UUID, db: DbDep, user: CurrentUser, settings: SettingsDep) -> CallRead:
    _close_stale_calls(db, user, settings)
    rows = db.execute(_call_query(user).where(PhoneCall.id == call_id)).all()
    if not rows:
        raise NotFoundError("Call not found")
    return _call_reads(db, rows)[0]


# ------------------------------------------------------------------ provider webhooks (Plivo + Twilio)

async def _signed_form(
    request: Request,
    db: Session,
    settings,
    box,
    provider: TelephonyProvider,
    owner_lookup,
) -> tuple[dict[str, str], TelephonyConnection, object]:
    """Parse a provider webhook and prove it came from that provider using the owner's Auth Token."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    found = owner_lookup(form)
    if found is None:
        raise NotFoundError("Unknown call")
    conn, record = found
    base = (settings.telephony_public_base_url or "").rstrip("/")
    url = f"{base}{request.url.path}" + (f"?{request.url.query}" if request.url.query else "")
    valid, nonce = provider.verify_webhook_signature(_token_of(conn, box), url, form, request.headers)
    if not base or not valid:
        logger.warning("telephony webhook refused: bad signature provider=%s path=%s", provider.descriptor.id, request.url.path)
        raise ForbiddenError("Invalid signature.")
    if nonce:
        db.execute(delete(TelephonyNonce).where(TelephonyNonce.created_at < _now() - timedelta(days=1)))
        db.add(TelephonyNonce(provider=provider.descriptor.id, nonce=nonce[:128]))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            logger.warning("telephony webhook refused: replayed nonce provider=%s path=%s", provider.descriptor.id, request.url.path)
            raise ForbiddenError("This request was already processed.") from None
    return form, conn, record


def _by_number(db: Session, provider: TelephonyProvider):
    def lookup(form: dict[str, str]):
        event = provider.parse_webhook("answer", form)
        e164 = normalize_e164(event.to_number)
        number = (
            db.scalar(select(PhoneNumber).where(PhoneNumber.provider == provider.descriptor.id, PhoneNumber.e164 == e164))
            if e164
            else None
        )
        conn = db.get(TelephonyConnection, number.connection_id) if number else None
        return (conn, number) if conn else None

    return lookup


def _by_call(db: Session, provider: TelephonyProvider):
    def lookup(form: dict[str, str]):
        event = provider.parse_webhook("hangup", form)
        call = db.scalar(
            select(PhoneCall).where(PhoneCall.provider == provider.descriptor.id, PhoneCall.provider_call_id == event.call_id)
        )
        conn = db.get(TelephonyConnection, call.connection_id) if call and call.connection_id else None
        return (conn, call) if conn else None

    return lookup


def _xml(body: str) -> Response:
    return Response(content=body, media_type=XML, headers={"Cache-Control": "no-store"})


def _resolve_forwarded_and_verify(
    db: Session,
    target_number: PhoneNumber,
    from_e164: str | None,
    forwarded_from_raw: str | None,
) -> tuple[PhoneNumber, bool]:
    """Handle pending call-forwarding ownership proof and resolve which PhoneNumber answers the call.

    Returns (effective_number, completed_verification_call).
    """
    completed_verification = False
    if from_e164:
        cutoff = _now() - timedelta(minutes=VERIFICATION_TTL_MINUTES)
        pending = db.scalar(
            select(PhoneNumber).where(
                PhoneNumber.owner_id == target_number.owner_id,
                PhoneNumber.connection_method == "call_forwarding",
                PhoneNumber.forwarding_target_number_id == target_number.id,
                PhoneNumber.e164 == from_e164,
                PhoneNumber.verification_status == "pending",
            )
        )
        if pending is not None and pending.verification_requested_at is not None and aware(pending.verification_requested_at) >= cutoff:
            pending.verified = True
            pending.verification_status = "verified"
            pending.verified_at = _now()
            completed_verification = True

    fwd_e164 = normalize_e164(forwarded_from_raw)
    if fwd_e164:
        fwd_num = db.scalar(
            select(PhoneNumber).where(
                PhoneNumber.owner_id == target_number.owner_id,
                PhoneNumber.connection_method == "call_forwarding",
                PhoneNumber.forwarding_target_number_id == target_number.id,
                PhoneNumber.e164 == fwd_e164,
                PhoneNumber.verified.is_(True),
                PhoneNumber.inbound_enabled.is_(True),
            )
        )
        if fwd_num is not None:
            return fwd_num, completed_verification

    if target_number.inbound_enabled:
        return target_number, completed_verification

    # Many Indian PSTN carriers strip Diversion/ForwardedFrom on mobile forwarding.
    # If the target DID itself is not directly enabled and has exactly one verified, enabled forwarded number, route to it.
    forwarded_candidates = db.scalars(
        select(PhoneNumber).where(
            PhoneNumber.owner_id == target_number.owner_id,
            PhoneNumber.connection_method == "call_forwarding",
            PhoneNumber.forwarding_target_number_id == target_number.id,
            PhoneNumber.verified.is_(True),
            PhoneNumber.inbound_enabled.is_(True),
        )
    ).all()
    if len(forwarded_candidates) == 1:
        return forwarded_candidates[0], completed_verification

    return target_number, completed_verification


async def _handle_answer(provider_id: str, request: Request, db: Session, settings, box, registry) -> Response:
    prov = _supported_provider(registry, provider_id)
    form, conn, target_number = await _signed_form(request, db, settings, box, prov, _by_number(db, prov))
    event = prov.parse_webhook("answer", form)
    if not event.call_id:
        raise NotFoundError("Unknown call")

    from_e164 = normalize_e164(event.from_number)
    number, verified_now = _resolve_forwarded_and_verify(db, target_number, from_e164, event.forwarded_from)

    if verified_now and not number.inbound_enabled:
        db.commit()
        return _xml(prov.build_reject_response("rejected"))

    agent = db.scalar(select(Agent).where(Agent.id == number.agent_id, Agent.owner_id == number.owner_id)) if number.agent_id else None
    active = (
        db.scalar(
            select(func.count())
            .select_from(PhoneCall)
            .where(
                PhoneCall.owner_id == number.owner_id,
                PhoneCall.status.in_(ACTIVE_CALL),
                PhoneCall.started_at > _now() - timedelta(minutes=settings.telephony_max_call_minutes + 5),
            )
        )
        or 0
    )

    urls = _urls(settings, provider_id)
    ws_url = urls.get("stream_ws_url")
    reject = None
    if not number.inbound_enabled:
        reject = "inbound_disabled"
    elif not number.verified:
        reject = "number_not_verified"
    elif agent is None:
        reject = "no_agent"
    elif voice_language(agent.language) is None:
        reject = "unsupported_language"
    elif not ws_url or settings.telephony_internal_secret is None:
        reject = "not_configured"
    elif active >= settings.telephony_max_concurrent_calls_per_user:
        reject = "busy"

    call = db.scalar(select(PhoneCall).where(PhoneCall.provider == provider_id, PhoneCall.provider_call_id == event.call_id))
    if call is not None and (call.status != "ringing" or call.stream_claimed_at is not None):
        db.commit()
        return _xml(prov.build_reject_response("rejected"))
    if call is None:
        call = PhoneCall(
            owner_id=number.owner_id,
            connection_id=conn.id,
            number_id=number.id,
            agent_id=number.agent_id,
            provider=provider_id,
            provider_call_id=event.call_id,
            direction="inbound",
            from_number=(from_e164 or (event.from_number or ""))[:32],
            to_number=number.e164,
            started_at=_now(),
        )
        db.add(call)
    if reject:
        call.status, call.reject_reason, call.ended_at = "rejected", reject, _now()
        db.commit()
        return _xml(prov.build_reject_response("busy" if reject == "busy" and provider_id == "twilio" else "rejected"))

    token = new_token()
    call.status = "ringing"
    call.session_id = uuid.uuid4().hex
    call.stream_token_hash = hash_token(token)
    call.reject_reason = None
    db.commit()
    return _xml(prov.build_stream_response(ws_url, token, urls))


async def _handle_hangup(provider_id: str, request: Request, db: Session, settings, box, registry) -> Response:
    prov = _supported_provider(registry, provider_id)
    form, _, call = await _signed_form(request, db, settings, box, prov, _by_call(db, prov))
    event = prov.parse_webhook("hangup", form)
    if call.status not in ("rejected", "failed", "completed"):
        claimed = call.stream_claimed_at is not None
        call.status = "completed" if claimed else "failed"
        call.error_code = None if claimed else (call.error_code or "stream_not_started")
    call.ended_at = call.ended_at or _now()
    call.hangup_cause = event.hangup_cause or call.hangup_cause
    if event.duration_seconds is not None:
        call.duration_seconds = event.duration_seconds
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _handle_stream_status(provider_id: str, request: Request, db: Session, settings, box, registry) -> Response:
    prov = _supported_provider(registry, provider_id)
    form, _, call = await _signed_form(request, db, settings, box, prov, _by_call(db, prov))
    event = prov.parse_webhook("stream_status", form)
    if event.stream_event in ("started", "stopped", "failed"):
        call.stream_status = event.stream_event
        if event.stream_event == "failed" and call.status not in ("completed", "rejected"):
            call.status, call.error_code = "failed", "stream_failed"
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/plivo/answer")
async def plivo_answer(request: Request, db: DbDep, settings: SettingsDep, box: SecretBoxDep, registry: TelephonyDep) -> Response:
    return await _handle_answer("plivo", request, db, settings, box, registry)


@router.post("/plivo/hangup")
async def plivo_hangup(request: Request, db: DbDep, settings: SettingsDep, box: SecretBoxDep, registry: TelephonyDep) -> Response:
    return await _handle_hangup("plivo", request, db, settings, box, registry)


@router.post("/plivo/stream-status")
async def plivo_stream_status(request: Request, db: DbDep, settings: SettingsDep, box: SecretBoxDep, registry: TelephonyDep) -> Response:
    return await _handle_stream_status("plivo", request, db, settings, box, registry)


@router.post("/twilio/answer")
async def twilio_answer(request: Request, db: DbDep, settings: SettingsDep, box: SecretBoxDep, registry: TelephonyDep) -> Response:
    return await _handle_answer("twilio", request, db, settings, box, registry)


@router.post("/twilio/hangup")
async def twilio_hangup(request: Request, db: DbDep, settings: SettingsDep, box: SecretBoxDep, registry: TelephonyDep) -> Response:
    return await _handle_hangup("twilio", request, db, settings, box, registry)


@router.post("/twilio/stream-status")
async def twilio_stream_status(request: Request, db: DbDep, settings: SettingsDep, box: SecretBoxDep, registry: TelephonyDep) -> Response:
    return await _handle_stream_status("twilio", request, db, settings, box, registry)


# ------------------------------------------------------------------ internal (VoiceAgent only)

def _internal(settings, secret: str | None) -> None:
    expected = settings.telephony_internal_secret
    if expected is None:
        raise TelephonyNotReadyError("TELEPHONY_INTERNAL_SECRET is not set.")
    if not secret or not hmac.compare_digest(secret.encode(), expected.get_secret_value().encode()):
        raise ForbiddenError("Invalid internal credentials.")


@router.post("/internal/claim")
def claim_call(
    payload: ClaimRequest,
    db: DbDep,
    settings: SettingsDep,
    x_telephony_secret: Annotated[str | None, Header()] = None,
) -> dict:
    """VoiceAgent exchanges the single-use stream token for the call's configuration."""
    _internal(settings, x_telephony_secret)
    query = select(PhoneCall).where(PhoneCall.provider_call_id == payload.call_uuid)
    if payload.provider:
        query = query.where(PhoneCall.provider == payload.provider)
    call = db.scalar(query.with_for_update())
    fresh = call is not None and aware(call.started_at) > _now() - timedelta(seconds=settings.telephony_call_token_ttl_seconds)
    if (
        call is None
        or not fresh
        or call.status != "ringing"
        or call.stream_claimed_at is not None
        or not call.stream_token_hash
        or not hmac.compare_digest(call.stream_token_hash, hash_token(payload.token))
    ):
        raise NotFoundError("Call not found")
    number = db.get(PhoneNumber, call.number_id) if call.number_id else None
    agent = db.scalar(select(Agent).where(Agent.id == call.agent_id, Agent.owner_id == call.owner_id)) if call.agent_id else None
    language = voice_language(agent.language) if agent else None
    if number is None or not number.inbound_enabled or not number.verified or agent is None or language is None:
        raise NotFoundError("Call not found")
    token, lifetime = create_access_token(str(call.owner_id), settings)
    call.stream_claimed_at, call.status, call.stream_token_hash = _now(), "in_progress", None
    db.commit()
    voice = (agent.voice_config or {}).get("voice_id")
    return {
        "session_id": call.session_id,
        "agent_id": str(agent.id),
        "system_prompt": agent.system_prompt,
        "language": language,
        "voice": voice,
        "user_token": token,
        "max_seconds": min(settings.telephony_max_call_minutes * 60, max(60, lifetime - 120)),
    }


@router.post("/internal/calls/{call_uuid}/event", status_code=status.HTTP_204_NO_CONTENT)
def call_event(
    call_uuid: str,
    payload: CallEvent,
    db: DbDep,
    settings: SettingsDep,
    x_telephony_secret: Annotated[str | None, Header()] = None,
    provider: Annotated[str | None, Query()] = None,
) -> Response:
    _internal(settings, x_telephony_secret)
    query = select(PhoneCall).where(PhoneCall.provider_call_id == call_uuid)
    if provider:
        query = query.where(PhoneCall.provider == provider)
    call = db.scalar(query)
    if call is None:
        raise NotFoundError("Call not found")
    if call.status not in ("completed", "rejected", "failed"):
        if payload.event == "ended":
            call.status = "completed"
        else:
            call.status = "failed"
            call.error_code = "".join(ch for ch in (payload.reason or "error").lower() if ch.isalnum() or ch == "_")[:40] or "error"
    call.ended_at = call.ended_at or _now()
    if call.stream_claimed_at and call.duration_seconds is None:
        call.duration_seconds = max(0, int((call.ended_at - aware(call.stream_claimed_at)).total_seconds()))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
