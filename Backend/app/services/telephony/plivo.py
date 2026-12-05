"""Plivo adapter: REST client, webhook signature check and answer-XML builders. Nothing else in the app knows Plivo's protocol.

Sources (Plivo's official docs, read for this feature):
- REST: base https://api.plivo.com/v1/Account/{auth_id}/ with HTTP Basic (Auth ID : Auth Token). GET .../ returns the account
  (used to verify credentials); GET .../Number/ lists the account's numbers; GET .../PhoneNumber/?country_iso=XX searches
  numbers; POST .../PhoneNumber/{number}/ rents one (India needs an accepted compliance application); POST .../Application/
  creates an application (app_name, answer_url, hangup_url...); POST .../Number/{number}/ with app_id attaches a number to it.
- Webhooks: X-Plivo-Signature-V3 + X-Plivo-Signature-V3-Nonce; HMAC-SHA256 with the Auth Token over
  URL + sorted POST params (name+value, no separator) + "." + nonce, base64 (docs/voice/concepts/signature-validation).
- Answer XML: <Response><Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000">wss://...</Stream></Response>

Not verifiable from the docs alone (marked where used): the exact JSON shape of the list/search/rent responses, and how the
signature string treats the "." before the nonce. Both are parsed/checked defensively and need a real-account smoke test.
"""

import base64
from collections.abc import Mapping
import hashlib
import hmac
import logging
import re
from typing import Any, Literal
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

import httpx

from app.services.telephony.base import (
    AvailableProviderNumber,
    InboundWebhookEvent,
    OwnedProviderNumber,
    ProviderDescriptor,
    ProviderError,
    RoutingResult,
    TelephonyProvider,
    VerifiedAccount,
    normalize_e164,
)

logger = logging.getLogger(__name__)

STREAM_CONTENT_TYPE = "audio/x-mulaw;rate=8000"


class PlivoError(ProviderError):
    """A safe, user-presentable provider failure (never carries the provider's raw message or any credential)."""


# ------------------------------------------------------------------ webhook signature

def _signing_strings(url: str, params: dict[str, str], nonce: str) -> list[str]:
    body = "".join(f"{k}{params[k]}" for k in sorted(params))
    # The docs' prose says "no separator" before the params; their worked example shows a dot. Both forms are accepted
    # (each still needs the secret Auth Token to forge), so a doc inconsistency cannot reject genuine calls.
    return [f"{url}{body}.{nonce}", f"{url}.{body}.{nonce}"] if params else [f"{url}.{nonce}"]


def compute_signature(auth_token: str, url: str, params: dict[str, str], nonce: str) -> str:
    digest = hmac.new(auth_token.encode(), _signing_strings(url, params, nonce)[0].encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def verify_signature(auth_token: str, url: str, params: dict[str, str], nonce: str | None, header: str | None) -> bool:
    """True if X-Plivo-Signature-V3 (possibly a comma-separated list) matches the request. Constant-time comparison."""
    if not auth_token or not nonce or not header:
        return False
    given = [part.strip() for part in header.split(",") if part.strip()]
    for candidate in _signing_strings(url, params, nonce):
        expected = base64.b64encode(hmac.new(auth_token.encode(), candidate.encode(), hashlib.sha256).digest()).decode()
        if any(hmac.compare_digest(expected, g) for g in given):
            return True
    return False


# ------------------------------------------------------------------ XML

def stream_xml(ws_url: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Stream bidirectional="true" keepCallAlive="true" contentType={quoteattr(STREAM_CONTENT_TYPE)}>{escape(ws_url)}</Stream>'
        "</Response>"
    )


def hangup_xml(reason: str = "rejected") -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Hangup reason={quoteattr(reason)}/></Response>'


# ------------------------------------------------------------------ REST

class PlivoClient:
    def __init__(self, base_url: str = "https://api.plivo.com/v1", timeout_seconds: float = 15.0, transport: httpx.BaseTransport | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport  # tests inject a fake; production uses the network

    def _request(self, method: str, auth_id: str, token: str, path: str, *, params: dict | None = None, body: dict | None = None) -> Any:
        url = f"{self._base}/Account/{auth_id}/{path}"
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport, follow_redirects=False, trust_env=False) as client:
                response = client.request(method, url, auth=(auth_id, token), params=params, json=body)
        except httpx.TimeoutException:
            raise PlivoError("provider_timeout", "Plivo did not answer in time. Try again.") from None
        except httpx.HTTPError as exc:
            logger.warning("plivo request failed: type=%s", type(exc).__name__)
            raise PlivoError("provider_unavailable", "Plivo could not be reached. Try again.") from None
        status = response.status_code
        if status in (401, 403):
            raise PlivoError("invalid_credentials", "Plivo rejected the Auth ID or Auth Token.", status)
        if status == 404:
            raise PlivoError("not_found", "Plivo could not find that resource (check the Auth ID, and that the number is on this account).", status)
        if status == 429:
            raise PlivoError("provider_rate_limited", "Plivo is rate limiting requests. Wait a moment and retry.", status)
        if status >= 500:
            raise PlivoError("provider_unavailable", "Plivo had a problem. Try again shortly.", status)
        if status >= 400:
            text = response.text.lower() if response.content else ""
            if "compliance_application_id" in text or "compliance" in text:
                raise PlivoError("compliance_required", "Plivo needs an approved compliance (KYC) application to rent this number. Complete it in the Plivo console first.", status)
            raise PlivoError("provider_rejected", "Plivo rejected the request.", status)
        if status == 204 or not response.content:
            return {}
        try:
            data = response.json()
        except ValueError:
            raise PlivoError("provider_bad_response", "Plivo returned an unreadable answer.", status) from None
        return data if isinstance(data, dict) else {}

    def verify(self, auth_id: str, token: str) -> dict[str, Any]:
        """Prove the credentials work: GET /Account/{auth_id}/. Returns {"name": ..., "account_type": ...}."""
        data = self._request("GET", auth_id, token, "")
        if data.get("auth_id") not in (None, auth_id):
            raise PlivoError("provider_bad_response", "Plivo answered for a different account.")
        return {"name": str(data.get("name") or "")[:120] or None, "account_type": data.get("account_type")}

    def list_numbers(self, auth_id: str, token: str, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        data = self._request("GET", auth_id, token, "Number/", params={"limit": limit, "offset": offset})
        return self._objects(data)

    def search_numbers(self, auth_id: str, token: str, country_iso: str, number_type: str | None, pattern: str | None, limit: int = 20) -> list[dict[str, Any]]:
        params = {"country_iso": country_iso, "limit": limit, **({"type": number_type} if number_type else {}), **({"pattern": pattern} if pattern else {})}
        return self._objects(self._request("GET", auth_id, token, "PhoneNumber/", params=params))

    def rent_number(self, auth_id: str, token: str, number: str, app_id: str | None, compliance_application_id: str | None) -> None:
        body = {**({"app_id": app_id} if app_id else {}), **({"compliance_application_id": compliance_application_id} if compliance_application_id else {})}
        self._request("POST", auth_id, token, f"PhoneNumber/{number.lstrip('+')}/", body=body or None)

    def get_number(self, auth_id: str, token: str, number: str) -> dict[str, Any]:
        return self._request("GET", auth_id, token, f"Number/{number.lstrip('+')}/")

    def create_application(self, auth_id: str, token: str, name: str, answer_url: str, hangup_url: str) -> str:
        data = self._request("POST", auth_id, token, "Application/", body={
            "app_name": name, "answer_url": answer_url, "answer_method": "POST", "hangup_url": hangup_url, "hangup_method": "POST",
        })
        app_id = data.get("app_id")
        if not isinstance(app_id, str) or not app_id:
            raise PlivoError("provider_bad_response", "Plivo did not return an application id.")
        return app_id

    def update_application(self, auth_id: str, token: str, app_id: str, answer_url: str, hangup_url: str) -> None:
        self._request("POST", auth_id, token, f"Application/{app_id}/", body={
            "answer_url": answer_url, "answer_method": "POST", "hangup_url": hangup_url, "hangup_method": "POST",
        })

    def attach_number(self, auth_id: str, token: str, number: str, app_id: str) -> None:
        self._request("POST", auth_id, token, f"Number/{number.lstrip('+')}/", body={"app_id": app_id})

    @staticmethod
    def _objects(data: dict[str, Any]) -> list[dict[str, Any]]:
        objects = data.get("objects")
        if objects is None:
            raise PlivoError("provider_bad_response", "Plivo returned a list in a shape this version does not recognise.")
        return [o for o in objects if isinstance(o, dict)]


PLIVO_ERROR_TEXT = {
    "invalid_credentials": "Plivo rejected the Auth ID or Auth Token.",
    "provider_unavailable": "Plivo could not be reached.",
    "provider_timeout": "Plivo did not answer in time.",
    "provider_rate_limited": "Plivo is rate limiting requests.",
    "not_found": "Plivo could not find that account.",
    "provider_bad_response": "Plivo returned an answer this version could not read.",
}


class PlivoProvider(TelephonyProvider):
    """Modular TelephonyProvider implementation backed by PlivoClient."""

    descriptor = ProviderDescriptor(
        id="plivo",
        name="Plivo",
        tagline="Connect account",
        description="Connect your Plivo account to import or rent numbers and receive inbound calls over signed webhooks and 8 kHz WebSocket audio.",
        supported=True,
        coming_soon=False,
        supports_number_search=True,
        supports_number_buy=True,
        supports_call_forwarding=True,
        account_id_label="Auth ID",
        account_id_hint="MAXXXXXXXXXXXXXXXXXX",
        secret_label="Auth Token",
        credentials_help="Find both in the Plivo console under Overview -> API Keys & Credentials.",
        error_messages=PLIVO_ERROR_TEXT,
    )

    def __init__(self, client: PlivoClient) -> None:
        self.client = client

    def validate_account_id(self, account_id: str) -> str:
        cleaned = account_id.strip()
        if not re.fullmatch(r"[A-Za-z0-9]{10,64}", cleaned):
            raise ValueError("Plivo Auth ID must be 10–64 letters and digits.")
        return cleaned

    def verify_credentials(self, account_id: str, secret: str) -> VerifiedAccount:
        info = self.client.verify(account_id, secret)
        return VerifiedAccount(
            account_id=account_id,
            account_name=info.get("name"),
            account_type=info.get("account_type"),
        )

    def list_owned_numbers(self, account_id: str, secret: str) -> list[OwnedProviderNumber]:
        offset, found = 0, []
        while offset < 100:  # at most five pages of 20
            page = self.client.list_numbers(account_id, secret, 20, offset)
            found.extend(page)
            if len(page) < 20:
                break
            offset += 20
        out: list[OwnedProviderNumber] = []
        for item in found:
            e164 = normalize_e164(str(item.get("number") or ""))
            if e164 is None:
                continue
            number_type = str(item["number_type"])[:16] if item.get("number_type") else (str(item["type"])[:16] if item.get("type") else None)
            country = str(item["country"])[:8] if item.get("country") else None
            out.append(OwnedProviderNumber(e164=e164, country=country, number_type=number_type))
        return out

    def find_owned_number(self, account_id: str, secret: str, e164: str) -> OwnedProviderNumber | None:
        try:
            item = self.client.get_number(account_id, secret, e164)
        except ProviderError as exc:
            if exc.code == "not_found":
                return None
            raise
        norm = normalize_e164(str(item.get("number") or e164))
        if norm != e164:
            return None
        number_type = str(item["number_type"])[:16] if item.get("number_type") else (str(item["type"])[:16] if item.get("type") else None)
        country = str(item["country"])[:8] if item.get("country") else None
        return OwnedProviderNumber(e164=e164, country=country, number_type=number_type)

    def search_available_numbers(
        self,
        account_id: str,
        secret: str,
        country_iso: str,
        number_type: str | None,
        pattern: str | None,
    ) -> list[AvailableProviderNumber]:
        found = self.client.search_numbers(account_id, secret, country_iso.upper(), number_type, pattern)
        out: list[AvailableProviderNumber] = []
        for item in found:
            e164 = normalize_e164(str(item.get("number") or ""))
            if e164:
                out.append(
                    AvailableProviderNumber(
                        number=e164,
                        number_type=item.get("type") or item.get("number_type"),
                        region=item.get("region") or item.get("city"),
                        monthly_rental_rate=str(item["monthly_rental_rate"]) if item.get("monthly_rental_rate") is not None else None,
                    )
                )
        return out

    def buy_number(
        self,
        account_id: str,
        secret: str,
        e164: str,
        compliance_application_id: str | None,
    ) -> OwnedProviderNumber:
        self.client.rent_number(account_id, secret, e164, None, compliance_application_id)
        item = self.client.get_number(account_id, secret, e164)
        number_type = str(item["number_type"])[:16] if isinstance(item, dict) and item.get("number_type") else None
        country = str(item["country"])[:8] if isinstance(item, dict) and item.get("country") else None
        return OwnedProviderNumber(e164=e164, country=country, number_type=number_type)

    def configure_inbound_routing(
        self,
        account_id: str,
        secret: str,
        e164: str,
        provider_app_id: str | None,
        provider_number_id: str | None,
        urls: Mapping[str, str | None],
    ) -> RoutingResult:
        answer_url = urls.get("answer_url") or ""
        hangup_url = urls.get("hangup_url") or ""
        if provider_app_id:
            self.client.update_application(account_id, secret, provider_app_id, answer_url, hangup_url)
            app_id = provider_app_id
        else:
            app_id = self.client.create_application(account_id, secret, f"awaazai-{account_id[:8].lower()}", answer_url, hangup_url)
        self.client.attach_number(account_id, secret, e164, app_id)
        shown = self.client.get_number(account_id, secret, e164)
        applied = app_id in str(shown.get("application") or shown.get("app_id") or "")
        return RoutingResult(provider_app_id=app_id, provider_number_id=provider_number_id, routing_applied=applied)

    def check_inbound_routing(
        self,
        account_id: str,
        secret: str,
        e164: str,
        provider_app_id: str | None,
        provider_number_id: str | None,
        urls: Mapping[str, str | None],
    ) -> bool:
        if not provider_app_id:
            return False
        shown = self.client.get_number(account_id, secret, e164)
        return provider_app_id in str(shown.get("application") or shown.get("app_id") or "")

    def verify_webhook_signature(
        self,
        secret: str,
        url: str,
        params: dict[str, str],
        headers: Mapping[str, str],
    ) -> tuple[bool, str | None]:
        nonce = headers.get("x-plivo-signature-v3-nonce")
        sig = headers.get("x-plivo-signature-v3")
        return verify_signature(secret, url, params, nonce, sig), nonce

    def parse_webhook(self, kind: Literal["answer", "hangup", "stream_status"], form: dict[str, str]) -> InboundWebhookEvent:
        call_id = (form.get("CallUUID") or "")[:64]
        if kind == "answer":
            forwarded = form.get("Diversion") or form.get("X-Plivo-Diversion") or form.get("ForwardedFrom")
            return InboundWebhookEvent(
                kind="answer",
                call_id=call_id,
                from_number=form.get("From"),
                to_number=form.get("To"),
                forwarded_from=forwarded,
            )
        if kind == "hangup":
            dur: int | None = None
            try:
                dur = max(0, int(form["Duration"])) if form.get("Duration") else None
            except ValueError:
                dur = None
            cause = (form.get("HangupCauseName") or form.get("HangupCause") or "")[:60] or None
            return InboundWebhookEvent(kind="hangup", call_id=call_id, hangup_cause=cause, duration_seconds=dur)
        ev = (form.get("Event") or "").lower()
        stream_event = ev if ev in ("started", "stopped", "failed") else None
        return InboundWebhookEvent(kind="stream_status", call_id=call_id, stream_event=stream_event)

    def build_stream_response(self, ws_url: str, token: str, urls: Mapping[str, str | None]) -> str:
        return stream_xml(f"{ws_url}?{urlencode({'token': token})}")

    def build_reject_response(self, reason: str = "rejected") -> str:
        return hangup_xml(reason)
