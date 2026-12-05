"""Twilio adapter: REST client, X-Twilio-Signature check, and TwiML Media Streams builders.

Docs (Twilio Programmable Voice & Media Streams):
- REST base: https://api.twilio.com/2010-04-01 with HTTP Basic (Account SID : Auth Token).
  - GET /Accounts/{AccountSid}.json verifies credentials and returns friendly_name/status.
  - GET /Accounts/{AccountSid}/IncomingPhoneNumbers.json lists owned numbers (with PN... sid and voice_url).
  - GET /Accounts/{AccountSid}/AvailablePhoneNumbers/{CountryCode}/{Type}.json searches numbers (Local, Mobile, TollFree).
  - POST /Accounts/{AccountSid}/IncomingPhoneNumbers.json (form-encoded) buys a number or updates VoiceUrl/StatusCallback.
- Webhooks: X-Twilio-Signature = base64(HMAC-SHA1(auth_token, url + sorted(k + v))).
- Answer TwiML: <Response><Connect><Stream url="wss://..."><Parameter name="token" value="..."/></Stream></Connect></Response>
"""

import base64
from collections.abc import Mapping
import hashlib
import hmac
import logging
import re
from typing import Any, Literal
from xml.sax.saxutils import quoteattr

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

TWILIO_TYPE_MAP = {
    "local": "Local",
    "fixed": "Local",
    "mobile": "Mobile",
    "national": "National",
    "tollfree": "TollFree",
    None: "Local",
}


class TwilioError(ProviderError):
    """A safe, user-presentable Twilio failure (never carries raw Twilio errors or credentials)."""


def compute_twilio_signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def verify_twilio_signature(auth_token: str, url: str, params: dict[str, str], header: str | None) -> bool:
    if not auth_token or not header:
        return False
    expected = compute_twilio_signature(auth_token, url, params)
    return hmac.compare_digest(expected, header.strip())


def twilio_stream_xml(ws_url: str, token: str, stream_status_url: str | None = None) -> str:
    status_attrs = (
        f' statusCallback={quoteattr(stream_status_url)} statusCallbackMethod="POST"'
        if stream_status_url
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
        f"<Stream url={quoteattr(ws_url)}{status_attrs}>"
        f'<Parameter name="token" value={quoteattr(token)}/>'
        "</Stream></Connect></Response>"
    )


def twilio_hangup_xml(reason: str = "rejected") -> str:
    twilio_reason = "busy" if reason == "busy" else "rejected"
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Reject reason={quoteattr(twilio_reason)}/></Response>'


class TwilioClient:
    def __init__(
        self,
        base_url: str = "https://api.twilio.com/2010-04-01",
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport

    def _request(
        self,
        method: str,
        account_sid: str,
        token: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        form: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        url = path if path.startswith("http") else f"{self._base}/{path.lstrip('/')}"
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport, follow_redirects=False, trust_env=False) as client:
                response = client.request(method, url, auth=(account_sid, token), params=params, data=form)
        except httpx.TimeoutException:
            raise TwilioError("provider_timeout", "Twilio did not answer in time. Try again.") from None
        except httpx.HTTPError as exc:
            logger.warning("twilio request failed: type=%s", type(exc).__name__)
            raise TwilioError("provider_unavailable", "Twilio could not be reached. Try again.") from None

        status = response.status_code
        if status in (401, 403):
            raise TwilioError("invalid_credentials", "Twilio rejected the Account SID or Auth Token.", status)
        if status == 404:
            raise TwilioError("not_found", "Twilio could not find that resource (check the Account SID and phone number).", status)
        if status == 429:
            raise TwilioError("provider_rate_limited", "Twilio is rate limiting requests. Wait a moment and retry.", status)
        if status >= 500:
            raise TwilioError("provider_unavailable", "Twilio had a problem. Try again shortly.", status)
        if status >= 400:
            text = response.text.lower() if response.content else ""
            if "bundle" in text or "address" in text or "regulatory" in text:
                raise TwilioError(
                    "compliance_required",
                    "Twilio requires an approved Regulatory Bundle / Address SID to purchase this number. Complete it in the Twilio Console first.",
                    status,
                )
            raise TwilioError("provider_rejected", "Twilio rejected the request.", status)
        if status == 204 or not response.content:
            return {}
        try:
            data = response.json()
        except ValueError:
            raise TwilioError("provider_bad_response", "Twilio returned an unreadable answer.", status) from None
        return data if isinstance(data, dict) else {}

    def verify(self, account_sid: str, token: str) -> dict[str, Any]:
        data = self._request("GET", account_sid, token, f"Accounts/{account_sid}.json")
        if data.get("sid") not in (None, account_sid):
            raise TwilioError("provider_bad_response", "Twilio answered for a different account.")
        if str(data.get("status") or "").lower() in ("closed", "suspended"):
            raise TwilioError("invalid_credentials", "This Twilio account is suspended or closed.")
        return {
            "name": str(data.get("friendly_name") or "")[:120] or None,
            "account_type": data.get("type"),
        }

    def list_numbers(self, account_sid: str, token: str, page_size: int = 50) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        path = f"Accounts/{account_sid}/IncomingPhoneNumbers.json"
        params: dict[str, Any] | None = {"PageSize": page_size}
        for _ in range(5):
            data = self._request("GET", account_sid, token, path, params=params)
            items = data.get("incoming_phone_numbers")
            if not isinstance(items, list):
                raise TwilioError("provider_bad_response", "Twilio returned numbers in an unexpected shape.")
            results.extend(i for i in items if isinstance(i, dict))
            next_uri = data.get("next_page_uri")
            if not isinstance(next_uri, str) or not next_uri:
                break
            path = next_uri.removeprefix("/2010-04-01/").lstrip("/")
            params = None
        return results

    def find_number_by_e164(self, account_sid: str, token: str, e164: str) -> dict[str, Any] | None:
        data = self._request("GET", account_sid, token, f"Accounts/{account_sid}/IncomingPhoneNumbers.json", params={"PhoneNumber": e164})
        items = data.get("incoming_phone_numbers")
        if not isinstance(items, list):
            raise TwilioError("provider_bad_response", "Twilio returned numbers in an unexpected shape.")
        for item in items:
            if isinstance(item, dict) and normalize_e164(str(item.get("phone_number") or "")) == e164:
                return item
        return None

    def get_number(self, account_sid: str, token: str, pn_sid: str) -> dict[str, Any]:
        return self._request("GET", account_sid, token, f"Accounts/{account_sid}/IncomingPhoneNumbers/{pn_sid}.json")

    def search_numbers(
        self,
        account_sid: str,
        token: str,
        country_iso: str,
        number_type: str | None,
        pattern: str | None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        twilio_type = TWILIO_TYPE_MAP.get(number_type, "Local")
        params: dict[str, Any] = {"PageSize": limit}
        if pattern:
            params["Contains"] = f"{pattern}*"
        try:
            data = self._request(
                "GET",
                account_sid,
                token,
                f"Accounts/{account_sid}/AvailablePhoneNumbers/{country_iso}/{twilio_type}.json",
                params=params,
            )
        except TwilioError as exc:
            if exc.code == "not_found":
                return []
            raise
        items = data.get("available_phone_numbers")
        if not isinstance(items, list):
            raise TwilioError("provider_bad_response", "Twilio returned available numbers in an unexpected shape.")
        return [i for i in items if isinstance(i, dict)]

    def rent_number(self, account_sid: str, token: str, e164: str, bundle_sid: str | None = None) -> dict[str, Any]:
        form: dict[str, str] = {"PhoneNumber": e164}
        if bundle_sid:
            form["BundleSid"] = bundle_sid
        return self._request("POST", account_sid, token, f"Accounts/{account_sid}/IncomingPhoneNumbers.json", form=form)

    def configure_number_webhooks(
        self,
        account_sid: str,
        token: str,
        pn_sid: str,
        voice_url: str,
        status_callback_url: str,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            account_sid,
            token,
            f"Accounts/{account_sid}/IncomingPhoneNumbers/{pn_sid}.json",
            form={
                "VoiceUrl": voice_url,
                "VoiceMethod": "POST",
                "StatusCallback": status_callback_url,
                "StatusCallbackMethod": "POST",
            },
        )


TWILIO_ERROR_TEXT = {
    "invalid_credentials": "Twilio rejected the Account SID or Auth Token.",
    "provider_unavailable": "Twilio could not be reached.",
    "provider_timeout": "Twilio did not answer in time.",
    "provider_rate_limited": "Twilio is rate limiting requests.",
    "not_found": "Twilio could not find that account or phone number.",
    "provider_bad_response": "Twilio returned an answer this version could not read.",
}


class TwilioProvider(TelephonyProvider):
    """Modular TelephonyProvider implementation backed by TwilioClient."""

    descriptor = ProviderDescriptor(
        id="twilio",
        name="Twilio",
        tagline="Connect account",
        description="Connect your Twilio account to import or buy numbers and receive inbound calls via TwiML Media Streams.",
        supported=True,
        coming_soon=False,
        supports_number_search=True,
        supports_number_buy=True,
        supports_call_forwarding=True,
        account_id_label="Account SID",
        account_id_hint="ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
        secret_label="Auth Token",
        credentials_help="Find both in the Twilio Console under Account Info (Account SID and Auth Token).",
        error_messages=TWILIO_ERROR_TEXT,
    )

    def __init__(self, client: TwilioClient) -> None:
        self.client = client

    def validate_account_id(self, account_id: str) -> str:
        cleaned = account_id.strip()
        if not re.fullmatch(r"AC[A-Za-z0-9]{32}", cleaned):
            raise ValueError("Twilio Account SID must start with 'AC' followed by 32 characters.")
        return cleaned

    def verify_credentials(self, account_id: str, secret: str) -> VerifiedAccount:
        info = self.client.verify(account_id, secret)
        return VerifiedAccount(account_id=account_id, account_name=info.get("name"), account_type=info.get("account_type"))

    def list_owned_numbers(self, account_id: str, secret: str) -> list[OwnedProviderNumber]:
        items = self.client.list_numbers(account_id, secret)
        out: list[OwnedProviderNumber] = []
        for item in items:
            e164 = normalize_e164(str(item.get("phone_number") or ""))
            if e164 is None:
                continue
            sid = str(item["sid"])[:64] if item.get("sid") else None
            country = str(item["iso_country"])[:8] if item.get("iso_country") else None
            out.append(OwnedProviderNumber(e164=e164, country=country, number_type=None, provider_number_id=sid))
        return out

    def find_owned_number(self, account_id: str, secret: str, e164: str) -> OwnedProviderNumber | None:
        item = self.client.find_number_by_e164(account_id, secret, e164)
        if not item:
            return None
        sid = str(item["sid"])[:64] if item.get("sid") else None
        country = str(item["iso_country"])[:8] if item.get("iso_country") else None
        return OwnedProviderNumber(e164=e164, country=country, number_type=None, provider_number_id=sid)

    def search_available_numbers(
        self,
        account_id: str,
        secret: str,
        country_iso: str,
        number_type: str | None,
        pattern: str | None,
    ) -> list[AvailableProviderNumber]:
        items = self.client.search_numbers(account_id, secret, country_iso.upper(), number_type, pattern)
        out: list[AvailableProviderNumber] = []
        for item in items:
            e164 = normalize_e164(str(item.get("phone_number") or ""))
            if e164:
                region = item.get("locality") or item.get("region") or item.get("rate_center")
                out.append(
                    AvailableProviderNumber(
                        number=e164,
                        number_type=number_type or "local",
                        region=str(region) if region else None,
                        monthly_rental_rate=None,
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
        created = self.client.rent_number(account_id, secret, e164, compliance_application_id)
        sid = str(created.get("sid") or "")[:64] or None
        confirmed = self.client.get_number(account_id, secret, sid) if sid else self.client.find_number_by_e164(account_id, secret, e164)
        if not confirmed:
            raise TwilioError("not_found", "Twilio did not confirm the purchased phone number.")
        return OwnedProviderNumber(
            e164=e164,
            country=str(confirmed["iso_country"])[:8] if confirmed.get("iso_country") else None,
            number_type=None,
            provider_number_id=str(confirmed.get("sid") or sid or "")[:64] or None,
        )

    def _resolve_number_sid(self, account_id: str, secret: str, e164: str, provider_number_id: str | None) -> str:
        if provider_number_id:
            return provider_number_id
        found = self.client.find_number_by_e164(account_id, secret, e164)
        if not found or not found.get("sid"):
            raise TwilioError("not_found", "Twilio could not find that phone number on your account.")
        return str(found["sid"])[:64]

    def configure_inbound_routing(
        self,
        account_id: str,
        secret: str,
        e164: str,
        provider_app_id: str | None,
        provider_number_id: str | None,
        urls: Mapping[str, str | None],
    ) -> RoutingResult:
        pn_sid = self._resolve_number_sid(account_id, secret, e164, provider_number_id)
        answer_url = urls.get("answer_url") or ""
        hangup_url = urls.get("hangup_url") or ""
        self.client.configure_number_webhooks(account_id, secret, pn_sid, answer_url, hangup_url)
        shown = self.client.get_number(account_id, secret, pn_sid)
        applied = str(shown.get("voice_url") or "").rstrip("/") == answer_url.rstrip("/")
        return RoutingResult(provider_app_id=provider_app_id, provider_number_id=pn_sid, routing_applied=applied)

    def check_inbound_routing(
        self,
        account_id: str,
        secret: str,
        e164: str,
        provider_app_id: str | None,
        provider_number_id: str | None,
        urls: Mapping[str, str | None],
    ) -> bool:
        pn_sid = self._resolve_number_sid(account_id, secret, e164, provider_number_id)
        shown = self.client.get_number(account_id, secret, pn_sid)
        answer_url = urls.get("answer_url") or ""
        return bool(answer_url) and str(shown.get("voice_url") or "").rstrip("/") == answer_url.rstrip("/")

    def verify_webhook_signature(
        self,
        secret: str,
        url: str,
        params: dict[str, str],
        headers: Mapping[str, str],
    ) -> tuple[bool, str | None]:
        sig = headers.get("x-twilio-signature")
        nonce = headers.get("i-twilio-idempotency-token")
        return verify_twilio_signature(secret, url, params, sig), nonce

    def parse_webhook(self, kind: Literal["answer", "hangup", "stream_status"], form: dict[str, str]) -> InboundWebhookEvent:
        call_id = (form.get("CallSid") or "")[:64]
        if kind == "answer":
            return InboundWebhookEvent(
                kind="answer",
                call_id=call_id,
                from_number=form.get("From"),
                to_number=form.get("To"),
                forwarded_from=form.get("ForwardedFrom"),
            )
        if kind == "hangup":
            dur: int | None = None
            try:
                dur = max(0, int(form["CallDuration"])) if form.get("CallDuration") else None
            except ValueError:
                dur = None
            cause = (form.get("CallStatus") or "")[:60] or None
            return InboundWebhookEvent(kind="hangup", call_id=call_id, hangup_cause=cause, duration_seconds=dur)
        raw_ev = (form.get("StreamEvent") or "").lower()
        mapping: dict[str, Literal["started", "stopped", "failed"]] = {
            "stream-started": "started",
            "stream-stopped": "stopped",
            "stream-error": "failed",
        }
        return InboundWebhookEvent(kind="stream_status", call_id=call_id, stream_event=mapping.get(raw_ev))

    def build_stream_response(self, ws_url: str, token: str, urls: Mapping[str, str | None]) -> str:
        return twilio_stream_xml(ws_url, token, urls.get("stream_status_url"))

    def build_reject_response(self, reason: str = "rejected") -> str:
        return twilio_hangup_xml(reason)
