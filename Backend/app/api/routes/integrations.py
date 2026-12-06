"""Account integrations: per-user LLM / STT / TTS provider configuration.

Listing, connecting, re-validating and disconnecting are ordinary authenticated endpoints. Credentials are
checked against the real provider API BEFORE anything is stored, encrypted with the same SecretBox as tool
secrets, and never returned by any endpoint.

`GET /integrations/runtime` is the service-to-service endpoint VoiceAgent calls (shared
INTEGRATIONS_INTERNAL_SECRET header + the user's own bearer token) to learn which providers a session should
use. It is the ONLY place decrypted keys leave the Backend, and it requires the shared secret, so a browser
session alone can never read them back.
"""

import hmac
import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Header, Response, status
from sqlalchemy import delete, select

from app.api.dependencies import CurrentUser, DbDep, SecretBoxDep, SettingsDep, ToolRunnerDep
from app.core.errors import ForbiddenError, IntegrationCredentialsError, NotFoundError
from app.models.tool import IntegrationConnection
from app.models.user import User
from app.schemas.integration import (
    IntegrationConnectRequest,
    IntegrationConnectionRead,
    IntegrationsCatalog,
    RuntimeOverrides,
)
from app.services import account_integrations
from app.services.tools.integrations import IntegrationError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/integrations", tags=["integrations"])


def _provider(key: str):
    provider = account_integrations.get(key)
    if provider is None:
        raise NotFoundError("Integration not found")
    return provider


def _connection_read(connection: IntegrationConnection | None) -> IntegrationConnectionRead | None:
    return IntegrationConnectionRead.model_validate(connection) if connection else None


@router.get("", response_model=IntegrationsCatalog)
def catalog(db: DbDep, user: CurrentUser, box: SecretBoxDep, settings: SettingsDep) -> IntegrationsCatalog:
    """Every connectable provider with THIS user's connection status. No secret material, ever."""
    connections = {
        c.provider: c
        for c in db.scalars(select(IntegrationConnection).where(IntegrationConnection.owner_id == user.id))
    }
    providers = []
    for spec in account_integrations.describe():
        item = {**spec, "connection": _connection_read(connections.get(spec["key"]))}
        providers.append(item)
    return IntegrationsCatalog(
        providers=providers,
        secrets_configured=box.available,
        runtime_configured=settings.integrations_internal_secret is not None,
    )


def _validate(key: str, payload: IntegrationConnectRequest, runner) -> tuple[str, dict]:
    try:
        return account_integrations.validate(
            key, payload.credentials, payload.settings,
            {"resolver": runner._resolver, "transport": runner._transport},
        )
    except IntegrationError as exc:
        raise IntegrationCredentialsError(exc.message) from None


def _store(db: DbDep, user: User, box: SecretBoxDep, key: str, label: str, values: dict) -> IntegrationConnection:
    box.encrypt({})  # refuses with 503 BEFORE storing anything if secrets cannot be encrypted
    connection = db.scalar(
        select(IntegrationConnection).where(IntegrationConnection.owner_id == user.id, IntegrationConnection.provider == key)
    )
    if connection is None:
        connection = IntegrationConnection(owner_id=user.id, provider=key)
        db.add(connection)
    connection.credentials_encrypted = box.encrypt(values)
    connection.status, connection.account_label, connection.error_message = "connected", label, None
    connection.validated_at = datetime.now(UTC)
    db.commit()
    db.refresh(connection)
    return connection


@router.put("/{key}", response_model=IntegrationConnectionRead)
def connect(key: str, payload: IntegrationConnectRequest, db: DbDep, user: CurrentUser, box: SecretBoxDep, runner: ToolRunnerDep) -> IntegrationConnection:
    """Validate the credentials with the real provider FIRST; only a successful check is stored (encrypted)."""
    provider = _provider(key)
    label, values = _validate(provider.key, payload, runner)
    return _store(db, user, box, provider.key, label, values)


@router.post("/{key}/validate", response_model=IntegrationConnectionRead)
def revalidate(key: str, db: DbDep, user: CurrentUser, box: SecretBoxDep, runner: ToolRunnerDep) -> IntegrationConnection:
    """Re-check stored credentials with the provider. A failure flips the status to invalid, never stays 'connected'."""
    provider = _provider(key)
    connection = db.scalar(
        select(IntegrationConnection).where(IntegrationConnection.owner_id == user.id, IntegrationConnection.provider == provider.key)
    )
    if connection is None:
        raise NotFoundError("This integration is not connected")
    stored = box.decrypt(connection.credentials_encrypted)
    credentials = {c["name"]: stored[c["name"]] for c in provider.credentials if c["name"] in stored}
    settings = {s["name"]: stored[s["name"]] for s in provider.settings if s["name"] in stored}
    try:
        label, values = account_integrations.validate(
            provider.key, credentials, settings, {"resolver": runner._resolver, "transport": runner._transport}
        )
        connection.credentials_encrypted = box.encrypt(values)  # keep settings normalised after a re-check
        connection.status, connection.account_label, connection.error_message = "connected", label, None
        connection.validated_at = datetime.now(UTC)
    except IntegrationError as exc:
        connection.status, connection.error_message = "invalid", exc.message[:300]
    db.commit()
    db.refresh(connection)
    return connection


@router.delete("/{key}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect(key: str, db: DbDep, user: CurrentUser) -> Response:
    _provider(key)
    db.execute(
        delete(IntegrationConnection).where(IntegrationConnection.owner_id == user.id, IntegrationConnection.provider == key)
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ service-to-service runtime overrides

def _require_internal(settings, secret: str | None) -> None:
    expected = settings.integrations_internal_secret
    if expected is None:
        raise IntegrationCredentialsError("INTEGRATIONS_INTERNAL_SECRET is not set on the Backend.")
    if not secret or not hmac.compare_digest(secret.encode(), expected.get_secret_value().encode()):
        raise ForbiddenError("Invalid internal credentials.")


@router.get("/runtime", response_model=RuntimeOverrides)
def runtime_overrides(
    db: DbDep,
    user: CurrentUser,
    box: SecretBoxDep,
    settings: SettingsDep,
    x_integrations_secret: Annotated[str | None, Header()] = None,
) -> RuntimeOverrides:
    """The provider overrides for THIS user's sessions, decrypted. VoiceAgent only (shared secret + user token)."""
    _require_internal(settings, x_integrations_secret)
    kind_of = {p.key: p.kind for p in account_integrations.PROVIDERS.values()}
    out: dict[str, dict | None] = {"llm": None, "stt": None, "tts": None}
    rows = db.scalars(
        select(IntegrationConnection).where(
            IntegrationConnection.owner_id == user.id, IntegrationConnection.status == "connected"
        )
    )
    for row in rows:
        kind = kind_of.get(row.provider)
        if kind is None or out[kind] is not None:
            continue  # one provider per pipeline slot; the first connected one wins deterministically
        try:
            stored = box.decrypt(row.credentials_encrypted)
            out[kind] = account_integrations.runtime_spec(row.provider, stored)
        except Exception:
            logger.warning("integrations runtime: could not decrypt provider %s for a session", row.provider)
    return RuntimeOverrides(**out)
