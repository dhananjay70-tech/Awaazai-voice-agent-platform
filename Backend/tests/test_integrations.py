"""Account integrations end to end: LLM/STT/TTS provider connections.

Real routes, real SQLite, real Fernet encryption and real validation code. Only the network edges are replaced
(DNS answers + httpx.MockTransport), so no test touches the internet or needs a real API key.
"""

import json

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.tool import IntegrationConnection
from app.services.knowledge.safe_fetch import WebsiteFetchError
from tests.conftest import auth_headers, make_settings

API = "/api/v1"
KEY = Fernet.generate_key().decode()
INTERNAL_SECRET = "test-integrations-secret-0123456789abcdef"
FAKE_KEY = "sk-test-FAKE-KEY-000000000000"

HOSTS = {
    "api.openai.com": "93.184.216.34",
    "api.groq.com": "93.184.216.35",
    "generativelanguage.googleapis.com": "142.250.72.14",
    "openrouter.ai": "104.18.0.1",
    "api.deepgram.com": "104.18.0.2",
    "api.sarvam.ai": "104.18.0.3",
}


def resolver(host, port):
    if host not in HOSTS:
        raise WebsiteFetchError("The provider's address could not be found.")
    return [HOSTS[host]]


class Net:
    """Answers provider validation calls; `handler` is replaced per test."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.payload = {"data": []}

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, json=self.payload)


@pytest.fixture
def net():
    return Net()


@pytest.fixture
def tc(database, net):
    app = create_app(
        settings=make_settings(tools_encryption_key=KEY, integrations_internal_secret=INTERNAL_SECRET, rate_limit_enabled=False),
        database=database,
        tool_resolver=resolver,
        tool_transport=httpx.MockTransport(net),
    )
    with TestClient(app) as client:
        yield client


@pytest.fixture
def alice(tc):
    return auth_headers(tc, "alice@example.com")


@pytest.fixture
def bob(tc):
    return auth_headers(tc, "bob@example.com")


def token_of(headers):
    return headers["Authorization"].removeprefix("Bearer ")


def connect(tc, headers, key="llm_openai", credentials=None, settings=None):
    return tc.put(f"{API}/integrations/{key}", headers=headers, json={
        "credentials": credentials if credentials is not None else {"api_key": FAKE_KEY},
        "settings": settings or {},
    })


# ------------------------------------------------------------------ catalog

def test_catalog_requires_authentication(tc):
    assert tc.get(f"{API}/integrations").status_code == 401


def test_catalog_lists_every_provider_with_no_secret_material(tc, alice):
    catalog = tc.get(f"{API}/integrations", headers=alice).json()
    keys = {p["key"] for p in catalog["providers"]}
    assert {"llm_openai", "llm_gemini", "llm_groq", "llm_openrouter", "llm_cloudflare",
            "stt_deepgram", "tts_deepgram", "tts_sarvam"} <= keys
    assert catalog["secrets_configured"] is True and catalog["runtime_configured"] is True
    assert all(p["connection"] is None for p in catalog["providers"])
    assert FAKE_KEY not in json.dumps(catalog)
    for provider in catalog["providers"]:
        assert provider["kind"] in ("llm", "stt", "tts")
        assert all(set(c) == {"name", "label", "help"} for c in provider["credentials"])


def test_unknown_provider_is_404(tc, alice):
    assert tc.put(f"{API}/integrations/nope", headers=alice, json={"credentials": {}, "settings": {}}).status_code == 404
    assert tc.delete(f"{API}/integrations/nope", headers=alice).status_code == 404


# ------------------------------------------------------------------ connect / validate / disconnect

def test_connect_stores_only_after_the_provider_accepts_and_never_returns_the_key(tc, alice, net, database):
    response = connect(tc, alice)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "connected" and body["provider"] == "llm_openai"
    assert "api_key" not in body and FAKE_KEY not in json.dumps(body)
    assert net.requests and net.requests[0].url.path == "/v1/models"
    assert net.requests[0].headers["host"] == "api.openai.com"  # SSRF pinning connects to the IP, keeps the Host
    assert net.requests[0].headers["authorization"] == f"Bearer {FAKE_KEY}"

    session = database.open_session()
    try:
        row = session.scalar(select(IntegrationConnection).where(IntegrationConnection.provider == "llm_openai"))
        assert row is not None and FAKE_KEY not in row.credentials_encrypted  # encrypted at rest
        stored = json.loads(Fernet(KEY.encode()).decrypt(row.credentials_encrypted.encode()))
        assert stored["api_key"] == FAKE_KEY
    finally:
        session.close()

    catalog = tc.get(f"{API}/integrations", headers=alice).json()
    openai = next(p for p in catalog["providers"] if p["key"] == "llm_openai")
    assert openai["connection"]["status"] == "connected"
    assert FAKE_KEY not in json.dumps(catalog)


def test_rejected_credentials_are_never_stored(tc, alice, net):
    net.status = 401
    response = connect(tc, alice)
    assert response.status_code == 422 and response.json()["error"]["code"] == "integration_credentials_invalid"
    catalog = tc.get(f"{API}/integrations", headers=alice).json()
    assert next(p for p in catalog["providers"] if p["key"] == "llm_openai")["connection"] is None


def test_revalidate_flips_a_dead_connection_to_invalid(tc, alice, net):
    assert connect(tc, alice).status_code == 200
    net.status = 403
    revalidated = tc.post(f"{API}/integrations/llm_openai/validate", headers=alice)
    assert revalidated.status_code == 200 and revalidated.json()["status"] == "invalid"
    assert revalidated.json()["error_message"]


def test_disconnect_removes_the_connection(tc, alice):
    connect(tc, alice)
    assert tc.delete(f"{API}/integrations/llm_openai", headers=alice).status_code == 204
    catalog = tc.get(f"{API}/integrations", headers=alice).json()
    assert next(p for p in catalog["providers"] if p["key"] == "llm_openai")["connection"] is None
    assert tc.post(f"{API}/integrations/llm_openai/validate", headers=alice).status_code == 404


def test_connections_are_per_user(tc, alice, bob, net):
    connect(tc, alice)
    catalog_bob = tc.get(f"{API}/integrations", headers=bob).json()
    assert all(p["connection"] is None for p in catalog_bob["providers"])
    assert tc.post(f"{API}/integrations/llm_openai/validate", headers=bob).status_code == 404


def test_model_setting_is_validated_and_stored(tc, alice):
    bad = connect(tc, alice, settings={"model": "bad model!!"})
    assert bad.status_code == 422
    good = connect(tc, alice, settings={"model": "gpt-4o-mini"})
    assert good.status_code == 200


def test_cloudflare_requires_a_valid_account_id(tc, alice):
    response = connect(tc, alice, key="llm_cloudflare",
                       settings={"account_id": "not-hex"})
    assert response.status_code == 422


# ------------------------------------------------------------------ runtime overrides (VoiceAgent only)

def test_runtime_requires_the_shared_secret_and_the_user_token(tc, alice):
    connect(tc, alice)
    url = f"{API}/integrations/runtime"
    assert tc.get(url, headers=alice).status_code == 403  # no shared secret
    assert tc.get(url, headers={**alice, "X-Integrations-Secret": "wrong-secret-wrong-secret-wrong"}).status_code == 403
    ok = tc.get(url, headers={**alice, "X-Integrations-Secret": INTERNAL_SECRET})
    assert ok.status_code == 200
    overrides = ok.json()
    assert overrides["llm"]["provider"] == "openai" and overrides["llm"]["api_key"] == FAKE_KEY
    assert overrides["stt"] is None and overrides["tts"] is None


def test_runtime_is_empty_when_nothing_is_connected(tc, alice):
    ok = tc.get(f"{API}/integrations/runtime", headers={**alice, "X-Integrations-Secret": INTERNAL_SECRET})
    assert ok.json() == {"llm": None, "stt": None, "tts": None}


def test_runtime_picks_one_provider_per_slot_and_only_connected_ones(tc, alice):
    connect(tc, alice, key="stt_deepgram")
    connect(tc, alice, key="tts_sarvam")
    connect(tc, alice, key="llm_groq", settings={"model": "llama-3.3-70b-versatile"})
    ok = tc.get(f"{API}/integrations/runtime", headers={**alice, "X-Integrations-Secret": INTERNAL_SECRET}).json()
    assert ok["stt"]["provider"] == "deepgram" and ok["stt"]["model"] == "nova-3"
    assert ok["tts"]["provider"] == "sarvam"
    assert ok["llm"]["provider"] == "groq" and ok["llm"]["model"] == "llama-3.3-70b-versatile"


def test_runtime_is_scoped_to_the_calling_user(tc, alice, bob):
    connect(tc, alice)
    overrides = tc.get(f"{API}/integrations/runtime", headers={**bob, "X-Integrations-Secret": INTERNAL_SECRET}).json()
    assert overrides == {"llm": None, "stt": None, "tts": None}
