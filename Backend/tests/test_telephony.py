"""Telephony (Plivo): credentials, numbers, agent assignment, signed webhooks, the internal claim, and call history.

The Plivo REST API is a fake (or httpx.MockTransport for the client itself) and nothing here calls Plivo or places a call.
These are MOCK tests: they prove our side of the contract, not that Plivo behaves as documented (see the real-provider smoke
test notes in the README).
"""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.security import decode_access_token
from app.main import create_app
from app.models.agent import Agent
from app.models.conversation import Conversation
from app.models.telephony import PhoneCall, PhoneNumber, TelephonyConnection, TelephonyNonce
from app.services.telephony.plivo import PlivoClient, PlivoError, compute_signature, hangup_xml, normalize_e164, stream_xml, verify_signature
from app.services.telephony.twilio import TwilioClient, TwilioError, compute_twilio_signature, twilio_hangup_xml, twilio_stream_xml, verify_twilio_signature
from tests.conftest import AGENT_PAYLOAD, auth_headers, make_settings

API = "/api/v1"
BASE = "https://backend.test"
WS = "wss://voice.test/telephony/plivo/stream"
SECRET = "s" * 40
AUTH_ID = "MAABCDEFGHIJKLMNOPQR"
AUTH_TOKEN = "super-secret-auth-token-value"
NUMBER = "+918041234567"


class FakePlivo:
    """Same methods as PlivoClient; records calls and can be told to fail."""

    def __init__(self):
        self.verify_error: PlivoError | None = None
        self.numbers = [{"number": "918041234567", "number_type": "fixed", "country": "IN"}, {"number": "+919000000001", "type": "mobile"}]
        self.available = [{"number": "919100000001", "type": "fixed", "region": "Bangalore", "monthly_rental_rate": "1.00"}]
        self.rent_error: PlivoError | None = None
        self.attach_error: PlivoError | None = None
        self.attached: dict[str, str] = {}
        self.app_ids = 0
        self.calls: list[tuple] = []
        self.confirm_attachment = True
        self.rented: list[str] = []

    def verify(self, auth_id, token):
        self.calls.append(("verify", auth_id, token))
        if self.verify_error:
            raise self.verify_error
        return {"name": "Acme Telecom", "account_type": "standard"}

    def list_numbers(self, auth_id, token, limit=20, offset=0):
        self.calls.append(("list", offset))
        return self.numbers if offset == 0 else []

    def search_numbers(self, auth_id, token, country_iso, number_type, pattern, limit=20):
        self.calls.append(("search", country_iso, number_type, pattern))
        return self.available

    def rent_number(self, auth_id, token, number, app_id, compliance):
        self.calls.append(("rent", number, compliance))
        if self.rent_error:
            raise self.rent_error
        self.rented.append(number)

    def get_number(self, auth_id, token, number):
        digits = number.lstrip("+")
        if number in self.rented or any(n["number"].lstrip("+") == digits for n in self.numbers):
            app = self.attached.get(digits)
            return {"number": digits, "application": f"/v1/Account/{auth_id}/Application/{app}/" if app and self.confirm_attachment else None}
        raise PlivoError("not_found", "nope", 404)

    def create_application(self, auth_id, token, name, answer_url, hangup_url):
        self.app_ids += 1
        self.calls.append(("create_app", answer_url, hangup_url))
        return f"app{self.app_ids}"

    def update_application(self, auth_id, token, app_id, answer_url, hangup_url):
        self.calls.append(("update_app", app_id, answer_url, hangup_url))

    def attach_number(self, auth_id, token, number, app_id):
        self.calls.append(("attach", number, app_id))
        if self.attach_error:
            raise self.attach_error
        self.attached[number.lstrip("+")] = app_id


def settings_for(**over):
    values = dict(
        tools_encryption_key=Fernet.generate_key().decode(), telephony_public_base_url=BASE, telephony_voice_ws_url=WS, telephony_internal_secret=SECRET,
    )
    values.update(over)
    return make_settings(**values)


class FakeTwilio:
    def __init__(self):
        self.verify_error: TwilioError | None = None
        self.numbers = [
            {"sid": "PN11111111111111111111111111111111", "phone_number": "+14155550101", "iso_country": "US", "voice_url": ""},
            {"sid": "PN22222222222222222222222222222222", "phone_number": "+918049999999", "iso_country": "IN", "voice_url": ""},
        ]
        self.available = [{"phone_number": "+14155550199", "locality": "San Francisco"}]
        self.voice_urls: dict[str, str] = {}
        self.calls: list[tuple] = []
        self.confirm_routing = True

    def verify(self, sid, token):
        self.calls.append(("verify", sid, token))
        if self.verify_error:
            raise self.verify_error
        return {"name": "Acme Twilio", "account_type": "Full"}

    def list_numbers(self, sid, token, page_size=50):
        self.calls.append(("list", sid))
        return self.numbers

    def find_number_by_e164(self, sid, token, e164):
        return next((n for n in self.numbers if n["phone_number"] == e164), None)

    def get_number(self, sid, token, pn_sid):
        item = next((n for n in self.numbers if n["sid"] == pn_sid), None)
        if not item:
            raise TwilioError("not_found", "nope", 404)
        return {**item, "voice_url": self.voice_urls.get(pn_sid, "") if self.confirm_routing else ""}

    def search_numbers(self, sid, token, country_iso, number_type, pattern, limit=20):
        self.calls.append(("search", country_iso, number_type, pattern))
        return self.available

    def rent_number(self, sid, token, e164, bundle_sid=None):
        self.calls.append(("rent", e164, bundle_sid))
        pn = {"sid": "PN99999999999999999999999999999999", "phone_number": e164, "iso_country": "US", "voice_url": ""}
        self.numbers.append(pn)
        return pn

    def configure_number_webhooks(self, sid, token, pn_sid, voice_url, status_callback_url):
        self.calls.append(("configure", pn_sid, voice_url, status_callback_url))
        self.voice_urls[pn_sid] = voice_url
        return {"sid": pn_sid, "voice_url": voice_url}


@pytest.fixture
def plivo():
    return FakePlivo()


@pytest.fixture
def twilio():
    return FakeTwilio()


@pytest.fixture
def client(database, plivo, twilio):
    with TestClient(create_app(settings=settings_for(), database=database, plivo_client=plivo, twilio_client=twilio)) as c:
        yield c


def agent(client, headers, name="Support", **extra):
    return client.post(f"{API}/agents", json={**AGENT_PAYLOAD, "name": name, "language": "en", **extra}, headers=headers).json()["id"]


def connect(client, headers, auth_id=AUTH_ID, token=AUTH_TOKEN):
    return client.post(f"{API}/telephony/connection", json={"auth_id": auth_id, "auth_token": token}, headers=headers)


def ready_number(client, headers, plivo, enable=True, with_agent=True):
    """A verified connection with one synced number, an agent assigned and (optionally) inbound calling on."""
    assert connect(client, headers).json()["status"] == "verified"
    numbers = client.post(f"{API}/telephony/numbers/sync", headers=headers).json()
    number = next(n for n in numbers if n["e164"] == NUMBER)
    if with_agent:
        aid = agent(client, headers)
        assert client.patch(f"{API}/telephony/numbers/{number['id']}", json={"agent_id": aid}, headers=headers).status_code == 200
        number["agent_id"] = aid
    if enable:
        r = client.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": True}, headers=headers)
        assert r.status_code == 200, r.text
    return number


# ---- webhook helpers

def signed_post(client, path, form, token=AUTH_TOKEN, nonce=None, sign=True, url_base=BASE):
    nonce = nonce or uuid.uuid4().hex
    headers = {}
    if sign:
        headers = {"X-Plivo-Signature-V3": compute_signature(token, f"{url_base}{API}/telephony/plivo/{path}", form, nonce), "X-Plivo-Signature-V3-Nonce": nonce}
    return client.post(f"{API}/telephony/plivo/{path}", data=form, headers=headers)


def inbound(call_uuid=None, to="918041234567", frm="919876543210"):
    return {"CallUUID": call_uuid or str(uuid.uuid4()), "From": frm, "To": to, "Direction": "inbound", "CallStatus": "ringing"}


def token_from(xml: str) -> str:
    return xml.split("token=")[1].split("<")[0]


# ================================================================== signatures and XML (pure)

def test_signature_roundtrip_and_tampering():
    params = {"CallUUID": "abc", "From": "1", "To": "2"}
    sig = compute_signature("tok", "https://x.test/hook", params, "nonce1")
    assert verify_signature("tok", "https://x.test/hook", params, "nonce1", sig)
    assert verify_signature("tok", "https://x.test/hook", dict(reversed(list(params.items()))), "nonce1", sig)  # parameter order is irrelevant
    assert verify_signature("tok", "https://x.test/hook", params, "nonce1", f"junk, {sig}")  # a comma-separated list of signatures
    for bad in (
        ("other", "https://x.test/hook", params, "nonce1", sig), ("tok", "https://x.test/other", params, "nonce1", sig),
        ("tok", "https://x.test/hook", {**params, "To": "3"}, "nonce1", sig), ("tok", "https://x.test/hook", params, "nonce2", sig),
        ("tok", "https://x.test/hook", params, None, sig), ("tok", "https://x.test/hook", params, "nonce1", None), ("", "https://x.test/hook", params, "nonce1", sig),
    ):
        assert verify_signature(*bad) is False


def test_the_documented_dot_variant_is_accepted_too():
    import base64, hashlib, hmac
    params = {"a": "1"}
    mac = base64.b64encode(hmac.new(b"tok", f"https://x.test/h.a1.n".encode(), hashlib.sha256).digest()).decode()
    assert verify_signature("tok", "https://x.test/h", params, "n", mac)


def test_xml_and_number_helpers():
    xml = stream_xml("wss://v.test/s?token=abc&x=1")
    assert 'bidirectional="true"' in xml and 'contentType="audio/x-mulaw;rate=8000"' in xml and "token=abc&amp;x=1" in xml
    assert hangup_xml() .endswith('<Hangup reason="rejected"/></Response>')
    assert normalize_e164("+91 80 4123 4567") == "+918041234567" and normalize_e164("918041234567") == "+918041234567"
    assert normalize_e164("123") is None and normalize_e164(None) is None


# ================================================================== PlivoClient against a mocked HTTP API

def client_for(handler):
    return PlivoClient("https://api.plivo.test/v1", timeout_seconds=1.0, transport=httpx.MockTransport(handler))


def test_verify_uses_basic_auth_on_the_documented_account_path():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"] = str(request.url), request.headers["authorization"]
        return httpx.Response(200, json={"auth_id": AUTH_ID, "name": "Acme", "account_type": "standard"})

    assert client_for(handler).verify(AUTH_ID, AUTH_TOKEN) == {"name": "Acme", "account_type": "standard"}
    assert seen["url"] == f"https://api.plivo.test/v1/Account/{AUTH_ID}/" and seen["auth"].startswith("Basic ")


@pytest.mark.parametrize("response, code", [
    (httpx.Response(401, json={"error": "secret detail"}), "invalid_credentials"), (httpx.Response(404, json={}), "not_found"),
    (httpx.Response(429, json={}), "provider_rate_limited"), (httpx.Response(503, json={}), "provider_unavailable"),
    (httpx.Response(200, text="<html>"), "provider_bad_response"), (httpx.Response(400, json={"error": "compliance_application_id is required"}), "compliance_required"),
    (httpx.Response(400, json={"error": "weird"}), "provider_rejected"),
])
def test_provider_errors_become_safe_codes_without_provider_text(response, code):
    with pytest.raises(PlivoError) as info:
        client_for(lambda r: response).verify(AUTH_ID, AUTH_TOKEN)
    assert info.value.code == code and "secret detail" not in info.value.message and AUTH_TOKEN not in info.value.message


def test_network_failures_are_provider_errors():
    def boom(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(PlivoError) as info:
        client_for(boom).verify(AUTH_ID, AUTH_TOKEN)
    assert info.value.code == "provider_unavailable"

    def slow(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(PlivoError) as info:
        client_for(slow).verify(AUTH_ID, AUTH_TOKEN)
    assert info.value.code == "provider_timeout"


def test_application_and_attachment_requests():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, request.content))
        return httpx.Response(201, json={"app_id": "123", "message": "created"})

    c = client_for(handler)
    assert c.create_application(AUTH_ID, AUTH_TOKEN, "n", "https://a/answer", "https://a/hangup") == "123"
    c.attach_number(AUTH_ID, AUTH_TOKEN, "+918041234567", "123")
    assert seen[0][1] == f"/v1/Account/{AUTH_ID}/Application/" and b"answer_url" in seen[0][2]
    assert seen[1][1] == f"/v1/Account/{AUTH_ID}/Number/918041234567/" and b'"app_id"' in seen[1][2]
    with pytest.raises(PlivoError):
        client_for(lambda r: httpx.Response(200, json={"message": "created"})).create_application(AUTH_ID, AUTH_TOKEN, "n", "a", "h")
    with pytest.raises(PlivoError):
        client_for(lambda r: httpx.Response(200, json={"unexpected": 1})).list_numbers(AUTH_ID, AUTH_TOKEN)


# ================================================================== connection and credentials

def test_requires_authentication(client):
    for method, path in (("get", "/telephony/numbers"), ("get", "/telephony/connection"), ("get", "/telephony/calls"), ("get", "/telephony/config")):
        assert getattr(client, method)(API + path).status_code == 401


def test_connect_verifies_with_the_provider_and_never_returns_the_token(client, plivo, database):
    h = auth_headers(client)
    r = connect(client, h)
    body = r.json()
    assert r.status_code == 200 and body["status"] == "verified" and body["account_name"] == "Acme Telecom" and body["last_verified_at"]
    assert AUTH_TOKEN not in r.text and "auth_token" not in body and "credentials" not in r.text
    assert ("verify", AUTH_ID, AUTH_TOKEN) in plivo.calls  # the provider was really asked
    assert AUTH_TOKEN not in client.get(f"{API}/telephony/connection", headers=h).text
    with next(database.session()) as db:
        stored = db.scalar(select(TelephonyConnection))
        assert AUTH_TOKEN not in stored.credentials_encrypted and stored.credentials_encrypted.startswith("gAAAA")  # Fernet, not plain text


def test_credentials_are_refused_without_an_encryption_key(database, plivo):
    with TestClient(create_app(settings=settings_for(tools_encryption_key=""), database=database, plivo_client=plivo)) as c:
        h = auth_headers(c)
        r = connect(c, h)
        assert r.status_code == 503 and AUTH_TOKEN not in r.text
        assert c.get(f"{API}/telephony/connection", headers=h).json() is None and plivo.calls == []
        cfg = c.get(f"{API}/telephony/config", headers=h).json()
        assert cfg["ready"] is False and next(x for x in cfg["checks"] if x["id"] == "encryption")["ok"] is False


def test_rejected_credentials_are_saved_as_failed_so_they_can_be_fixed_and_retried(client, plivo):
    h = auth_headers(client)
    plivo.verify_error = PlivoError("invalid_credentials", "x", 401)
    body = connect(client, h).json()
    assert body["status"] == "failed" and body["last_error_code"] == "invalid_credentials" and "Auth ID or Auth Token" in body["last_error_message"]
    plivo.verify_error = None
    retried = client.post(f"{API}/telephony/connection/verify", headers=h).json()
    assert retried["status"] == "verified" and retried["last_error_code"] is None


def test_a_provider_outage_leaves_the_connection_unverified_not_failed(client, plivo):
    h = auth_headers(client)
    plivo.verify_error = PlivoError("provider_unavailable", "x")
    body = connect(client, h).json()
    assert body["status"] == "unverified" and body["last_error_code"] == "provider_unavailable"


@pytest.mark.parametrize("payload", [
    {"auth_id": "short", "auth_token": AUTH_TOKEN}, {"auth_id": AUTH_ID, "auth_token": "short"}, {"auth_id": "bad id with spaces!!", "auth_token": AUTH_TOKEN},
    {"auth_id": AUTH_ID, "auth_token": "has space inside token"}, {"auth_id": AUTH_ID}, {"auth_id": AUTH_ID, "auth_token": AUTH_TOKEN, "extra": 1},
])
def test_credential_input_is_validated(client, payload):
    h = auth_headers(client)
    r = client.post(f"{API}/telephony/connection", json=payload, headers=h)
    assert r.status_code == 422 and AUTH_TOKEN not in r.text


def test_a_provider_account_can_belong_to_one_user_only(client):
    alice, bob = auth_headers(client), auth_headers(client, "bob@example.com")
    assert connect(client, alice).status_code == 200
    r = connect(client, bob)
    assert r.status_code == 409 and r.json()["error"]["code"] == "account_in_use"
    assert client.get(f"{API}/telephony/connection", headers=bob).json() is None


def test_credential_checks_are_rate_limited(database, plivo):
    with TestClient(create_app(settings=settings_for(rate_limit_telephony_connect_max=2), database=database, plivo_client=plivo)) as c:
        h = auth_headers(c)
        assert [connect(c, h).status_code for _ in range(3)] == [200, 200, 429]


def test_disconnect_forgets_credentials_and_numbers_but_keeps_call_history(client, plivo, database):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    signed_post(client, "answer", inbound())
    assert client.delete(f"{API}/telephony/connection", headers=h).status_code == 204
    assert client.get(f"{API}/telephony/connection", headers=h).json() is None and client.get(f"{API}/telephony/numbers", headers=h).json() == []
    assert client.get(f"{API}/telephony/calls", headers=h).json()["total"] == 1


# ================================================================== numbers

def test_sync_imports_the_accounts_numbers_and_needs_a_verified_connection(client, plivo):
    h = auth_headers(client)
    assert client.post(f"{API}/telephony/numbers/sync", headers=h).json()["error"]["code"] == "connection_required"
    connect(client, h)
    numbers = client.post(f"{API}/telephony/numbers/sync", headers=h).json()
    assert [n["e164"] for n in numbers] == ["+918041234567", "+919000000001"]
    assert numbers[0]["country"] == "IN" and numbers[0]["number_type"] == "fixed" and numbers[0]["agent_id"] is None and numbers[0]["inbound_status"] == "off"
    assert len(client.post(f"{API}/telephony/numbers/sync", headers=h).json()) == 2  # idempotent


def test_a_failed_connection_cannot_sync(client, plivo):
    h = auth_headers(client)
    plivo.verify_error = PlivoError("invalid_credentials", "x", 401)
    connect(client, h)
    assert client.post(f"{API}/telephony/numbers/sync", headers=h).status_code == 409


def test_numbers_are_private_to_their_owner(client, plivo):
    alice, bob = auth_headers(client), auth_headers(client, "bob@example.com")
    number = ready_number(client, alice, plivo)
    assert client.get(f"{API}/telephony/numbers", headers=bob).json() == []
    for call in (
        lambda: client.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": False}, headers=bob),
        lambda: client.delete(f"{API}/telephony/numbers/{number['id']}", headers=bob),
    ):
        assert call().status_code == 404
    assert client.get(f"{API}/telephony/numbers", headers=alice).json()[0]["inbound_status"] == "active"


def test_search_and_buy_need_confirmation_and_proof_from_the_provider(client, plivo):
    h = auth_headers(client)
    connect(client, h)
    found = client.get(f"{API}/telephony/numbers/search", params={"country_iso": "in", "type": "fixed"}, headers=h).json()
    assert found == [{"number": "+919100000001", "number_type": "fixed", "region": "Bangalore", "monthly_rental_rate": "1.00"}]
    assert ("search", "IN", "fixed", None) in plivo.calls
    assert client.get(f"{API}/telephony/numbers/search", params={"country_iso": "india"}, headers=h).status_code == 422
    unconfirmed = client.post(f"{API}/telephony/numbers/buy", json={"number": "+919100000001", "confirm": False}, headers=h)
    assert unconfirmed.status_code == 422 and not plivo.rented
    bought = client.post(f"{API}/telephony/numbers/buy", json={"number": "+919100000001", "confirm": True, "compliance_application_id": "KYC123"}, headers=h)
    assert bought.status_code == 201 and bought.json()["e164"] == "+919100000001" and ("rent", "+919100000001", "KYC123") in plivo.calls
    assert [n["e164"] for n in client.get(f"{API}/telephony/numbers", headers=h).json()] == ["+919100000001"]


def test_a_purchase_the_provider_refuses_adds_nothing(client, plivo):
    h = auth_headers(client)
    connect(client, h)
    plivo.rent_error = PlivoError("compliance_required", "Plivo needs an approved compliance (KYC) application to rent this number. Complete it in the Plivo console first.", 400)
    r = client.post(f"{API}/telephony/numbers/buy", json={"number": "+919100000001", "confirm": True}, headers=h)
    assert r.status_code == 502 and r.json()["error"]["code"] == "compliance_required" and "KYC" in r.json()["error"]["message"]
    assert client.get(f"{API}/telephony/numbers", headers=h).json() == []


def test_a_purchase_that_cannot_be_confirmed_is_not_recorded(client, plivo):
    h = auth_headers(client)
    connect(client, h)
    plivo.numbers = []  # the "rent" call would succeed, but the number never shows up on the account
    plivo.rent_number = lambda *a, **k: None
    r = client.post(f"{API}/telephony/numbers/buy", json={"number": "+919100000009", "confirm": True}, headers=h)
    assert r.status_code == 502 and client.get(f"{API}/telephony/numbers", headers=h).json() == []


def test_purchases_are_rate_limited(database, plivo):
    with TestClient(create_app(settings=settings_for(rate_limit_telephony_provision_max=1), database=database, plivo_client=plivo)) as c:
        h = auth_headers(c)
        connect(c, h)
        body = {"number": "+919100000001", "confirm": True}
        assert c.post(f"{API}/telephony/numbers/buy", json=body, headers=h).status_code == 201
        assert c.post(f"{API}/telephony/numbers/buy", json={**body, "number": "+919100000002"}, headers=h).status_code == 429


# ================================================================== assignment and enabling

def test_assign_and_remove_an_agent(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo, enable=True)
    listed = client.get(f"{API}/telephony/numbers", headers=h).json()[0]
    assert listed["agent_name"] == "Support" and listed["inbound_status"] == "active" and listed["routing_applied"] is True
    removed = client.patch(f"{API}/telephony/numbers/{number['id']}", json={"agent_id": None}, headers=h).json()
    assert removed["agent_id"] is None and removed["inbound_enabled"] is False and removed["inbound_status"] == "off"  # no agent, nobody to answer


def test_an_agent_must_belong_to_the_user(client, plivo):
    alice, bob = auth_headers(client), auth_headers(client, "bob@example.com")
    number = ready_number(client, alice, plivo, enable=False, with_agent=False)
    bobs_agent = agent(client, bob, "Bobs")
    r = client.patch(f"{API}/telephony/numbers/{number['id']}", json={"agent_id": bobs_agent}, headers=alice)
    assert r.status_code == 404
    assert client.patch(f"{API}/telephony/numbers/{number['id']}", json={"agent_id": str(uuid.uuid4())}, headers=alice).status_code == 404
    assert client.get(f"{API}/telephony/numbers", headers=alice).json()[0]["agent_id"] is None


def test_an_agent_whose_language_has_no_voice_mode_cannot_take_calls(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo, enable=False, with_agent=False)
    french = agent(client, h, "French", language="fr")
    r = client.patch(f"{API}/telephony/numbers/{number['id']}", json={"agent_id": french}, headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_language"


def test_inbound_calling_needs_an_agent(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo, enable=False, with_agent=False)
    r = client.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": True}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "agent_required"


def test_enabling_points_the_number_at_awaazai_and_confirms_it(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    create = next(c for c in plivo.calls if c[0] == "create_app")
    assert create[1] == f"{BASE}/api/v1/telephony/plivo/answer" and create[2] == f"{BASE}/api/v1/telephony/plivo/hangup"
    assert ("attach", NUMBER, "app1") in plivo.calls


def test_enabling_a_second_number_reuses_the_application(client, plivo):
    h = auth_headers(client)
    first = ready_number(client, h, plivo)
    second = next(n for n in client.get(f"{API}/telephony/numbers", headers=h).json() if n["id"] != first["id"])
    client.patch(f"{API}/telephony/numbers/{second['id']}", json={"agent_id": first["agent_id"], "inbound_enabled": True}, headers=h)
    assert plivo.app_ids == 1 and ("update_app", "app1", f"{BASE}/api/v1/telephony/plivo/answer", f"{BASE}/api/v1/telephony/plivo/hangup") in plivo.calls


def test_unconfirmed_routing_is_shown_as_pending_not_active(client, plivo):
    h = auth_headers(client)
    plivo.confirm_attachment = False
    ready_number(client, h, plivo)
    n = client.get(f"{API}/telephony/numbers", headers=h).json()[0]
    assert n["inbound_enabled"] is True and n["routing_applied"] is False and n["inbound_status"] == "pending"


def test_a_provider_failure_while_enabling_leaves_inbound_off(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo, enable=False)
    plivo.attach_error = PlivoError("provider_unavailable", "Plivo had a problem. Try again shortly.", 503)
    r = client.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": True}, headers=h)
    assert r.status_code == 502 and r.json()["error"]["code"] == "provider_unavailable"
    assert client.get(f"{API}/telephony/numbers", headers=h).json()[0]["inbound_enabled"] is False
    plivo.attach_error = None
    assert client.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": True}, headers=h).status_code == 200  # retry works


def test_enabling_is_refused_until_telephony_is_configured(database, plivo):
    with TestClient(create_app(settings=settings_for(telephony_public_base_url="", telephony_internal_secret=""), database=database, plivo_client=plivo)) as c:
        h = auth_headers(c)
        number = ready_number(c, h, plivo, enable=False)
        r = c.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": True}, headers=h)
        assert r.status_code == 503 and "TELEPHONY_PUBLIC_BASE_URL" in r.json()["error"]["message"] and "TELEPHONY_INTERNAL_SECRET" in r.json()["error"]["message"]
        assert not any(c[0] in ("create_app", "attach") for c in plivo.calls)


def test_config_must_be_https_and_wss():
    with pytest.raises(ValueError, match="https"):
        make_settings(telephony_public_base_url="http://backend.test")
    with pytest.raises(ValueError, match="wss"):
        make_settings(telephony_voice_ws_url="ws://voice.test/x")
    with pytest.raises(ValueError, match="32"):
        make_settings(telephony_internal_secret="short")


def test_config_endpoint_lists_the_urls_to_use(client):
    h = auth_headers(client)
    cfg = client.get(f"{API}/telephony/config", headers=h).json()
    assert cfg["ready"] is True and cfg["answer_url"] == f"{BASE}/api/v1/telephony/plivo/answer" and cfg["stream_ws_url"] == WS
    assert SECRET not in str(cfg)


def test_forgetting_a_number_keeps_its_calls(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo)
    signed_post(client, "answer", inbound())
    assert client.delete(f"{API}/telephony/numbers/{number['id']}", headers=h).status_code == 204
    calls = client.get(f"{API}/telephony/calls", headers=h).json()
    assert calls["total"] == 1 and calls["items"][0]["number"] is None


# ================================================================== webhooks

def test_a_signed_inbound_call_gets_the_stream_xml_and_a_call_record(client, plivo, database):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    form = inbound("call-1")
    r = signed_post(client, "answer", form)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert f"<Stream bidirectional=\"true\"" in r.text and WS in r.text and "token=" in r.text
    token = token_from(r.text)
    assert len(token) >= 40
    with next(database.session()) as db:
        call = db.scalar(select(PhoneCall))
        assert (call.status, call.provider_call_id, call.from_number, call.to_number) == ("ringing", "call-1", "+919876543210", NUMBER)
        assert call.stream_token_hash and token not in call.stream_token_hash and call.session_id and call.agent_id
    listed = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert listed["status"] == "ringing" and listed["agent_name"] == "Support" and listed["number"] == NUMBER


@pytest.mark.parametrize("mutate", ["no_headers", "wrong_token", "wrong_url", "tampered_param"])
def test_forged_webhooks_are_refused_and_change_nothing(client, plivo, database, mutate):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    form = inbound()
    if mutate == "no_headers":
        r = signed_post(client, "answer", form, sign=False)
    elif mutate == "wrong_token":
        r = signed_post(client, "answer", form, token="an-attackers-guess-of-the-token")
    elif mutate == "wrong_url":
        r = signed_post(client, "answer", form, url_base="https://evil.test")
    else:
        nonce = "n1"
        sig = compute_signature(AUTH_TOKEN, f"{BASE}{API}/telephony/plivo/answer", form, nonce)
        r = client.post(f"{API}/telephony/plivo/answer", data={**form, "From": "910000000000"}, headers={"X-Plivo-Signature-V3": sig, "X-Plivo-Signature-V3-Nonce": nonce})
    assert r.status_code == 403 and "<Stream" not in r.text
    with next(database.session()) as db:
        assert db.scalar(select(PhoneCall)) is None and db.scalar(select(TelephonyNonce)) is None


def test_another_users_auth_token_cannot_sign_for_my_number(client, plivo):
    alice = auth_headers(client)
    ready_number(client, alice, plivo)
    r = signed_post(client, "answer", inbound(), token="bobs-valid-auth-token-for-his-account")
    assert r.status_code == 403


def test_a_replayed_request_is_refused(client, plivo, database):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    form = inbound("replay-1")
    assert signed_post(client, "answer", form, nonce="fixed-nonce").status_code == 200
    again = signed_post(client, "answer", form, nonce="fixed-nonce")
    assert again.status_code == 403
    with next(database.session()) as db:
        assert len(db.scalars(select(PhoneCall)).all()) == 1


def test_calls_to_unknown_numbers_are_refused(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    assert signed_post(client, "answer", inbound(to="919999999999")).status_code == 404


@pytest.mark.parametrize("setup, reason", [("disabled", "inbound_disabled"), ("no_agent", "no_agent")])
def test_calls_to_numbers_that_cannot_answer_are_rejected_and_recorded(client, plivo, database, setup, reason):
    h = auth_headers(client)
    number = ready_number(client, h, plivo)
    if setup == "disabled":
        client.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": False}, headers=h)
    else:  # the agent disappeared while the number was still switched on
        with next(database.session()) as db:
            db.get(PhoneNumber, uuid.UUID(number["id"])).agent_id = None
            db.commit()
    r = signed_post(client, "answer", inbound())
    assert r.status_code == 200 and 'Hangup reason="rejected"' in r.text and "<Stream" not in r.text
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "rejected" and call["reject_reason"] == reason


def test_an_agent_that_became_unsupported_is_rejected(client, plivo, database):
    h = auth_headers(client)
    number = ready_number(client, h, plivo)
    with next(database.session()) as db:
        db.get(Agent, uuid.UUID(number["agent_id"])).language = "fr"
        db.commit()
    assert 'Hangup reason="rejected"' in signed_post(client, "answer", inbound()).text


def test_concurrent_calls_per_user_are_capped(database, plivo):
    with TestClient(create_app(settings=settings_for(telephony_max_concurrent_calls_per_user=1), database=database, plivo_client=plivo)) as c:
        h = auth_headers(c)
        ready_number(c, h, plivo)
        assert "<Stream" in signed_post(c, "answer", inbound("c1")).text
        second = signed_post(c, "answer", inbound("c2"))
        assert 'Hangup reason="rejected"' in second.text
        assert c.get(f"{API}/telephony/calls?status=rejected", headers=h).json()["items"][0]["reject_reason"] == "busy"


def test_a_retried_answer_for_an_unclaimed_call_gets_a_fresh_token_and_the_old_one_dies(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    form = inbound("retry-1")
    first = token_from(signed_post(client, "answer", form).text)
    second = token_from(signed_post(client, "answer", form).text)
    assert first != second
    assert claim(client, first, "retry-1").status_code == 404
    assert claim(client, second, "retry-1").status_code == 200


def test_hangup_records_the_outcome(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("hang-1")).text)
    assert claim(client, token, "hang-1").status_code == 200
    r = signed_post(client, "hangup", {"CallUUID": "hang-1", "To": "918041234567", "From": "919876543210", "CallStatus": "completed", "Duration": "42", "HangupCauseName": "Normal Hangup"})
    assert r.status_code == 204
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "completed" and call["duration_seconds"] == 42 and call["hangup_cause"] == "Normal Hangup" and call["ended_at"]


def test_a_call_that_ended_without_audio_is_a_failure_not_a_success(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    signed_post(client, "answer", inbound("never-streamed"))
    signed_post(client, "hangup", {"CallUUID": "never-streamed", "CallStatus": "completed", "Duration": "3"})
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "failed" and call["error_code"] == "stream_not_started"


def test_forged_hangup_and_stream_callbacks_are_refused(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    signed_post(client, "answer", inbound("c9"))
    for path, form in (("hangup", {"CallUUID": "c9", "CallStatus": "completed", "Duration": "99"}), ("stream-status", {"CallUUID": "c9", "Event": "failed"})):
        assert signed_post(client, path, form, sign=False).status_code == 403
        assert signed_post(client, path, form, token="wrong-token-wrong-token").status_code == 403
    assert client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]["status"] == "ringing"
    assert signed_post(client, "hangup", {"CallUUID": "does-not-exist"}).status_code == 404


def test_stream_status_callbacks(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("s1")).text)
    claim(client, token, "s1")
    assert signed_post(client, "stream-status", {"CallUUID": "s1", "Event": "started"}).status_code == 204
    assert client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]["status"] == "in_progress"
    signed_post(client, "stream-status", {"CallUUID": "s1", "Event": "failed", "StatusReason": "x"})
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "failed" and call["error_code"] == "stream_failed"


# ================================================================== internal claim (VoiceAgent only)

def claim(client, token, call_uuid, secret=SECRET):
    return client.post(f"{API}/telephony/internal/claim", json={"token": token, "call_uuid": call_uuid}, headers={"X-Telephony-Secret": secret} if secret else {})


def test_the_claim_returns_the_calls_agent_and_a_token_for_its_owner_only(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo)
    me = client.get(f"{API}/users/me", headers=h).json()["id"]
    token = token_from(signed_post(client, "answer", inbound("claim-1")).text)
    r = claim(client, token, "claim-1")
    body = r.json()
    assert r.status_code == 200 and body["agent_id"] == number["agent_id"] and body["language"] == "english" and body["system_prompt"] == AGENT_PAYLOAD["system_prompt"]
    assert decode_access_token(body["user_token"], settings_for()) == me  # acts as the owner, no one else
    assert 60 <= body["max_seconds"] <= 25 * 60
    assert client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]["status"] == "in_progress"


def test_a_stream_token_works_exactly_once(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("once")).text)
    assert claim(client, token, "once").status_code == 200
    assert claim(client, token, "once").status_code == 404


@pytest.mark.parametrize("secret", [None, "", "x" * 40, SECRET[:-1]])
def test_the_claim_needs_the_shared_secret(client, plivo, secret):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("sec")).text)
    assert claim(client, token, "sec", secret=secret).status_code == 403
    assert claim(client, token, "sec").status_code == 200  # and the failed attempts did not burn the token


def test_the_claim_rejects_wrong_or_mismatched_tokens(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("m1")).text)
    other = token_from(signed_post(client, "answer", inbound("m2")).text)
    assert claim(client, "a" * 43, "m1").status_code == 404
    assert claim(client, other, "m1").status_code == 404  # another call's token
    assert claim(client, token, "unknown-call").status_code == 404


def test_the_claim_window_is_short(database, plivo):
    with TestClient(create_app(settings=settings_for(telephony_call_token_ttl_seconds=30), database=database, plivo_client=plivo)) as c:
        h = auth_headers(c)
        ready_number(c, h, plivo)
        token = token_from(signed_post(c, "answer", inbound("old")).text)
        with next(database.session()) as db:
            call = db.scalar(select(PhoneCall))
            call.started_at = datetime.now(UTC) - timedelta(minutes=5)
            db.commit()
        assert claim(c, token, "old").status_code == 404


def test_a_number_switched_off_after_ringing_cannot_be_claimed(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("late")).text)
    client.patch(f"{API}/telephony/numbers/{number['id']}", json={"inbound_enabled": False}, headers=h)
    assert claim(client, token, "late").status_code == 404


def test_the_internal_api_is_unavailable_without_a_configured_secret(database, plivo):
    with TestClient(create_app(settings=settings_for(telephony_internal_secret=""), database=database, plivo_client=plivo)) as c:
        assert claim(c, "a" * 43, "x").status_code == 503


def test_events_from_voiceagent_close_the_call_record(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("ev1")).text)
    claim(client, token, "ev1")
    url = f"{API}/telephony/internal/calls/ev1/event"
    assert client.post(url, json={"event": "ended"}, headers={"X-Telephony-Secret": "nope"}).status_code == 403
    assert client.post(url, json={"event": "ended"}, headers={"X-Telephony-Secret": SECRET}).status_code == 204
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "completed" and call["ended_at"] and call["duration_seconds"] is not None
    assert client.post(f"{API}/telephony/internal/calls/nope/event", json={"event": "ended"}, headers={"X-Telephony-Secret": SECRET}).status_code == 404


def test_a_provider_stream_error_is_recorded_as_a_failure(client, plivo):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    token = token_from(signed_post(client, "answer", inbound("er1")).text)
    claim(client, token, "er1")
    client.post(f"{API}/telephony/internal/calls/er1/event", json={"event": "error", "reason": "Provider Error!"}, headers={"X-Telephony-Secret": SECRET})
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "failed" and call["error_code"] == "providererror"


# ================================================================== call history

def test_call_history_is_private_filterable_and_linked_to_the_conversation(client, plivo, database):
    alice, bob = auth_headers(client), auth_headers(client, "bob@example.com")
    ready_number(client, alice, plivo)
    token = token_from(signed_post(client, "answer", inbound("h1")).text)
    claim(client, token, "h1")
    signed_post(client, "answer", inbound("h2", to="919000000001"))  # an un-enabled number: rejected
    with next(database.session()) as db:
        call = db.scalar(select(PhoneCall).where(PhoneCall.provider_call_id == "h1"))
        db.add(Conversation(owner_id=call.owner_id, session_id=call.session_id, status="completed", started_at=datetime.now(UTC)))
        db.commit()
    mine = client.get(f"{API}/telephony/calls", headers=alice).json()
    assert mine["total"] == 2 and client.get(f"{API}/telephony/calls?status=in_progress", headers=alice).json()["total"] == 1
    assert next(c for c in mine["items"] if c["status"] == "in_progress")["conversation_id"] is not None
    assert client.get(f"{API}/telephony/calls", headers=bob).json()["total"] == 0
    call_id = mine["items"][0]["id"]
    assert client.get(f"{API}/telephony/calls/{call_id}", headers=alice).status_code == 200
    assert client.get(f"{API}/telephony/calls/{call_id}", headers=bob).status_code == 404
    assert client.get(f"{API}/telephony/calls?status=bogus", headers=alice).status_code == 422


def test_calls_that_never_reported_an_end_are_closed_as_interrupted(client, plivo, database):
    h = auth_headers(client)
    ready_number(client, h, plivo)
    signed_post(client, "answer", inbound("stale"))
    with next(database.session()) as db:
        db.scalar(select(PhoneCall)).started_at = datetime.now(UTC) - timedelta(hours=3)
        db.commit()
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "failed" and call["error_code"] == "interrupted"


# ================================================================== multi-provider (Twilio, Exotel, SIP, Use My Own Number, Setup Status & Test Routing)

TWILIO_SID = "ACXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"
TWILIO_TOKEN = "twilio-secret-auth-token-value"


def twilio_signed_post(client, path, form, token=TWILIO_TOKEN, sign=True, url_base=BASE):
    headers = {}
    if sign:
        headers = {"X-Twilio-Signature": compute_twilio_signature(token, f"{url_base}{API}/telephony/twilio/{path}", form)}
    return client.post(f"{API}/telephony/twilio/{path}", data=form, headers=headers)


def test_twilio_signature_and_twiml_builders():
    params = {"CallSid": "CA123", "From": "+14155550100", "To": "+14155550101"}
    sig = compute_twilio_signature("tok", "https://x.test/twilio/answer", params)
    assert verify_twilio_signature("tok", "https://x.test/twilio/answer", params, sig)
    assert verify_twilio_signature("tok", "https://x.test/twilio/answer", params, "bad") is False
    xml = twilio_stream_xml("wss://voice.test/telephony/twilio/stream", "tok-123", "https://backend.test/stream-status")
    assert "<Connect><Stream" in xml and '<Parameter name="token" value="tok-123"' in xml
    assert '<Reject reason="busy"' in twilio_hangup_xml("busy")


def test_twilio_client_verify_and_routing_against_mock_http():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        if request.url.path.endswith(f"/Accounts/{TWILIO_SID}.json"):
            return httpx.Response(200, json={"sid": TWILIO_SID, "friendly_name": "Acme Twilio", "status": "active"})
        if request.method == "POST" and "IncomingPhoneNumbers/PN1.json" in request.url.path:
            return httpx.Response(200, json={"sid": "PN1", "voice_url": "https://b.test/answer"})
        return httpx.Response(200, json={"sid": "PN1", "voice_url": "https://b.test/answer"})

    tc = TwilioClient("https://api.twilio.test/2010-04-01", timeout_seconds=1.0, transport=httpx.MockTransport(handler))
    assert tc.verify(TWILIO_SID, TWILIO_TOKEN) == {"name": "Acme Twilio", "account_type": None}
    assert tc.configure_number_webhooks(TWILIO_SID, TWILIO_TOKEN, "PN1", "https://b.test/answer", "https://b.test/hangup")["voice_url"] == "https://b.test/answer"


def test_twilio_end_to_end_connect_sync_enable_and_signed_webhook_claim(client, twilio, database):
    h = auth_headers(client)
    res = client.post(
        f"{API}/telephony/connection",
        json={"provider": "twilio", "auth_id": TWILIO_SID, "auth_token": TWILIO_TOKEN},
        headers=h,
    )
    assert res.status_code == 200 and res.json()["status"] == "verified" and res.json()["provider"] == "twilio"
    assert TWILIO_TOKEN not in res.text

    nums = client.post(f"{API}/telephony/numbers/sync?provider=twilio", headers=h).json()
    assert len(nums) == 2 and nums[0]["provider"] == "twilio" and nums[0]["verified"] is True

    aid = agent(client, h)
    num = nums[0]
    assert client.patch(f"{API}/telephony/numbers/{num['id']}", json={"agent_id": aid, "inbound_enabled": True}, headers=h).json()["inbound_status"] == "active"

    r = twilio_signed_post(client, "answer", {"CallSid": "CA999", "From": "+14155550100", "To": num["e164"]})
    assert r.status_code == 200 and '<Parameter name="token" value="' in r.text
    token = r.text.split('value="')[1].split('"')[0]

    # Forged Twilio signature is rejected
    assert twilio_signed_post(client, "answer", {"CallSid": "CA998", "From": "+14155550100", "To": num["e164"]}, sign=False).status_code == 403

    # VoiceAgent claims the Twilio call with provider="twilio"
    claimed = client.post(
        f"{API}/telephony/internal/claim",
        json={"token": token, "call_uuid": "CA999", "provider": "twilio"},
        headers={"X-Telephony-Secret": SECRET},
    )
    assert claimed.status_code == 200 and claimed.json()["agent_id"] == aid

    assert twilio_signed_post(client, "hangup", {"CallSid": "CA999", "CallStatus": "completed", "CallDuration": "18"}).status_code == 204
    call = client.get(f"{API}/telephony/calls", headers=h).json()["items"][0]
    assert call["status"] == "completed" and call["duration_seconds"] == 18


def test_exotel_and_sip_are_honestly_rejected_as_coming_soon(client):
    h = auth_headers(client)
    for prov in ("exotel", "sip"):
        r = client.post(
            f"{API}/telephony/connection",
            json={"provider": prov, "auth_id": "account_12345678", "auth_token": "some-token-value"},
            headers=h,
        )
        assert r.status_code == 501 and r.json()["error"]["code"] == "provider_not_supported"
    assert client.get(f"{API}/telephony/connections", headers=h).json() == []


def test_config_exposes_providers_and_seven_setup_checks(client, plivo):
    h = auth_headers(client)
    cfg = client.get(f"{API}/telephony/config", headers=h).json()
    assert [p["id"] for p in cfg["providers"]] == ["plivo", "twilio", "exotel", "sip"]
    assert next(p for p in cfg["providers"] if p["id"] == "exotel")["coming_soon"] is True
    assert next(p for p in cfg["providers"] if p["id"] == "sip")["coming_soon"] is True
    assert next(p for p in cfg["providers"] if p["id"] == "twilio")["stream_ws_url"] == "wss://voice.test/telephony/twilio/stream"
    assert [c["id"] for c in cfg["setup_checks"]] == [
        "provider_connected", "number_verified", "public_url", "voice_ws", "internal_secret", "agent_assigned", "inbound_ready",
    ]
    assert cfg["inbound_ready"] is False
    ready_number(client, h, plivo)
    cfg2 = client.get(f"{API}/telephony/config", headers=h).json()
    assert cfg2["inbound_ready"] is True and all(c["ok"] for c in cfg2["setup_checks"])


def test_use_my_own_number_existing_provider_and_sip_rejection(client, plivo):
    h = auth_headers(client)
    connect(client, h)
    # SIP trunk is coming soon
    sip_res = client.post(
        f"{API}/telephony/numbers/own",
        json={"country_code": "+91", "phone_number": "9876543210", "connection_method": "sip_trunk"},
        headers=h,
    )
    assert sip_res.status_code == 501

    # Invalid Indian number length
    bad = client.post(
        f"{API}/telephony/numbers/own",
        json={"country_code": "+91", "phone_number": "12345", "connection_method": "existing_provider", "provider": "plivo"},
        headers=h,
    )
    assert bad.status_code == 422

    # Number not actually on the Plivo account is refused honestly
    not_owned = client.post(
        f"{API}/telephony/numbers/own",
        json={"country_code": "+91", "phone_number": "9876543210", "connection_method": "existing_provider", "provider": "plivo"},
        headers=h,
    )
    assert not_owned.status_code == 422 and "not found" in not_owned.json()["error"]["message"].lower()

    # Number that really exists on the Plivo account succeeds and is verified
    owned = client.post(
        f"{API}/telephony/numbers/own",
        json={"country_code": "+91", "phone_number": "8041234567", "connection_method": "existing_provider", "provider": "plivo"},
        headers=h,
    )
    assert owned.status_code == 201 and owned.json()["verified"] is True and owned.json()["ownership_type"] == "own_number"


def test_use_my_own_number_call_forwarding_requires_real_verification_call_before_enabling(client, plivo):
    h = auth_headers(client)
    target = ready_number(client, h, plivo, enable=False, with_agent=False)
    aid = agent(client, h, "Mobile Agent")

    own = client.post(
        f"{API}/telephony/numbers/own",
        json={
            "country_code": "+91",
            "phone_number": "9876543210",
            "connection_method": "call_forwarding",
            "forwarding_target_number_id": target["id"],
        },
        headers=h,
    ).json()
    assert own["e164"] == "+919876543210" and own["verified"] is False and own["verification_status"] == "pending"

    # Assign agent, then try to enable BEFORE ownership verification -> 409 number_not_verified
    assert client.patch(f"{API}/telephony/numbers/{own['id']}", json={"agent_id": aid}, headers=h).status_code == 200
    blocked = client.patch(f"{API}/telephony/numbers/{own['id']}", json={"inbound_enabled": True}, headers=h)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "number_not_verified"

    # Simulate a real signed Plivo webhook from +919876543210 to the forwarding target DID -> proves ownership!
    signed_post(client, "answer", inbound("verify-call-1", to=target["e164"].lstrip("+"), frm="919876543210"))
    nums = client.get(f"{API}/telephony/numbers", headers=h).json()
    own_after = next(n for n in nums if n["id"] == own["id"])
    assert own_after["verified"] is True and own_after["verification_status"] == "verified"

    # Now inbound calling can be enabled and routes forwarded calls to Mobile Agent
    enabled = client.patch(f"{API}/telephony/numbers/{own['id']}", json={"inbound_enabled": True}, headers=h)
    assert enabled.status_code == 200 and enabled.json()["inbound_status"] == "active"

    fwd_call = signed_post(client, "answer", inbound("fwd-call-1", to=target["e164"].lstrip("+"), frm="919000000111"))
    assert fwd_call.status_code == 200 and "<Stream" in fwd_call.text
    token = token_from(fwd_call.text)
    claimed = client.post(f"{API}/telephony/internal/claim", json={"token": token, "call_uuid": "fwd-call-1"}, headers={"X-Telephony-Secret": SECRET})
    assert claimed.status_code == 200 and claimed.json()["agent_id"] == aid


def test_routing_test_endpoint_reports_real_checks(client, plivo):
    h = auth_headers(client)
    number = ready_number(client, h, plivo, enable=True)
    res = client.post(f"{API}/telephony/numbers/{number['id']}/test-routing", headers=h)
    assert res.status_code == 200
    body = res.json()
    by_id = {c["id"]: c for c in body["checks"]}
    assert by_id["provider_connected"]["ok"] is True
    assert by_id["number_verified"]["ok"] is True
    assert by_id["agent_assigned"]["ok"] is True
    assert by_id["provider_routing"]["ok"] is True
    assert by_id["voice_agent"]["ok"] is False  # VOICE_AGENT_BASE_URL is not configured in test settings
    assert body["ok"] is False  # honest: does not pretend VoiceAgent is reachable when it isn't

