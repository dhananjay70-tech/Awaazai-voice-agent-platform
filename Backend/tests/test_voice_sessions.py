"""POST /voice/sessions + /voice/sessions/end: the Main Backend creates browser voice sessions on the VoiceAgent
service server-to-server and returns the WebSocket URL plus a short-lived ticket. The browser never calls
VoiceAgent's session API directly."""

import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import AGENT_PAYLOAD, auth_headers, make_settings, make_voice_agent_client

URL = "/api/v1/voice/sessions"


def voice_session_payload(**overrides):
    return {
        "session_id": "sess-123",
        "agent_id": "agent-1",
        "language": "english",
        "voice": None,
        "knowledge_enabled": True,
        "knowledge_problem": None,
        "history_enabled": True,
        "history_problem": None,
        "ws_token": "ticket-abc",
        "ws_token_expires_at": 1893456000,
        **overrides,
    }


def make_app(settings, database, handler):
    voice_client = make_voice_agent_client(handler)
    app = create_app(settings=settings, database=database, voice_agent_client=voice_client)
    return TestClient(app)


@pytest.fixture
def voice_settings():
    return make_settings(voice_agent_base_url="https://voice-agent.test")


def create_agent(http, headers, **overrides):
    return http.post("/api/v1/agents", json={**AGENT_PAYLOAD, **overrides}, headers=headers)


def test_session_routes_require_auth(client):
    assert client.post(URL, json={"language": "english"}).status_code == 401
    assert client.post(f"{URL}/end", json={"session_id": "s"}).status_code == 401


def test_create_session_returns_ws_url_and_ticket(settings, database, voice_settings):
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.read() and __import__("json").loads(request.content)
        return httpx.Response(201, json=voice_session_payload())

    app = make_app(voice_settings, database, handler)
    with app as http:
        headers = auth_headers(http, "alice@example.com")
        agent = create_agent(http, headers).json()

        response = http.post(URL, json={"agent_id": agent["id"], "language": "english"}, headers=headers)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["session_id"] == "sess-123"
    assert body["ws_url"] == "wss://voice-agent.test/voice/stream"  # https -> wss, derived server-side
    assert body["ws_token"] == "ticket-abc"
    assert body["ws_token_expires_at"] == 1893456000
    assert body["agent_id"] == agent["id"]
    assert body["knowledge_enabled"] is True and body["history_enabled"] is True
    # server-to-server: the user's bearer token is forwarded for knowledge scoping
    assert seen["path"] == "/voice/session"
    assert seen["auth"].startswith("Bearer ")
    assert seen["body"]["agent_id"] == agent["id"]
    assert seen["body"]["system_prompt"] == AGENT_PAYLOAD["system_prompt"]
    assert seen["body"]["language"] == "english"


def test_create_session_without_agent_is_general(settings, database, voice_settings):
    def handler(request):
        return httpx.Response(201, json=voice_session_payload(agent_id=None))

    app = make_app(voice_settings, database, handler)
    with app as http:
        headers = auth_headers(http)
        response = http.post(URL, json={"language": "hinglish"}, headers=headers)

    assert response.status_code == 201
    body = response.json()
    assert body["agent_id"] is None
    assert body["ws_url"].startswith("wss://")


def test_agent_of_another_user_is_not_found(settings, database, voice_settings):
    def handler(request):  # must never be reached
        raise AssertionError("voice service must not be called for an agent the user cannot access")

    app = make_app(voice_settings, database, handler)
    with app as http:
        alice = auth_headers(http, "alice@example.com")
        agent = create_agent(http, alice).json()
        mallory = auth_headers(http, "mallory@example.com")
        response = http.post(URL, json={"agent_id": agent["id"], "language": "english"}, headers=mallory)

    assert response.status_code == 404


def test_missing_ticket_is_an_upstream_error(settings, database, voice_settings):
    """When VoiceAgent has no shared secret it issues no ticket; the browser could never connect, so fail loudly."""

    def handler(request):
        payload = voice_session_payload()
        del payload["ws_token"], payload["ws_token_expires_at"]
        return httpx.Response(201, json=payload)

    app = make_app(voice_settings, database, handler)
    with app as http:
        headers = auth_headers(http)
        response = http.post(URL, json={"language": "english"}, headers=headers)

    assert response.status_code == 502
    assert response.json()["error"]["code"] == "voice_session_ticket_missing"


def test_unconfigured_voice_service_is_reported(settings, database):
    app = make_app(make_settings(), database, lambda request: httpx.Response(201, json=voice_session_payload()))
    with app as http:
        headers = auth_headers(http)
        response = http.post(URL, json={"language": "english"}, headers=headers)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "voice_agent_unavailable"


def test_end_session_forwards_to_voice_agent(settings, database, voice_settings):
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        import json

        seen["body"] = json.loads(request.content)
        return httpx.Response(202, json={"ended": True})

    app = make_app(voice_settings, database, handler)
    with app as http:
        headers = auth_headers(http)
        response = http.post(f"{URL}/end", json={"session_id": "sess-123"}, headers=headers)

    assert response.status_code == 202
    assert response.json() == {"ended": True}
    assert seen["path"] == "/voice/session/end"
    assert seen["body"] == {"session_id": "sess-123"}


def test_end_session_is_best_effort_when_voice_service_is_down(settings, database, voice_settings):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    app = make_app(voice_settings, database, handler)
    with app as http:
        headers = auth_headers(http)
        response = http.post(f"{URL}/end", json={"session_id": "sess-123"}, headers=headers)

    assert response.status_code == 202
    assert response.json() == {"ended": False}


def test_status_reports_the_ws_url(settings, database, voice_settings):
    app = make_app(voice_settings, database, lambda request: httpx.Response(200, json={"status": "ok"}))
    with app as http:
        headers = auth_headers(http)
        response = http.get("/api/v1/voice-agent/status", headers=headers)

    assert response.status_code == 200
    assert response.json()["ws_url"] == "wss://voice-agent.test/voice/stream"
