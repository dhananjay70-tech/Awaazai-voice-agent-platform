"""Backend-mediated browser voice sessions: POST /voice/session requires the shared internal secret when one is
configured, issues a short-lived ws_token, and WS /voice/stream refuses ticketed sessions without a valid token."""

import asyncio

from fastapi.testclient import TestClient

from app.main import create_app
from app.voice import tickets
from tests.asgi_client import WsCall
from tests.conftest import FakeProvider, make_settings
from tests.stt_fakes import FakeSTTProvider
from tests.tts_fakes import FakeTTSProvider

SECRET = "s" * 40
INTERNAL = {"X-Internal-Secret": SECRET}
REPLY = ["Hello there. ", "How can I help?"]


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


def make_app(secret=SECRET, **settings):
    kwargs = {"telephony_internal_secret": secret} if secret else {}
    return create_app(
        make_settings(**kwargs, **settings),
        llm_provider=FakeProvider(chunks=REPLY),
        stt_provider=FakeSTTProvider(),
        tts_provider=FakeTTSProvider([b"AAA", b"BBB"]),
    )


def create_session(client, headers=INTERNAL, **overrides):
    return client.post("/voice/session", json={"language": "english", **overrides}, headers=headers)


# ---------------------------------------------------------------- ticket primitives

def test_ticket_roundtrip_and_rejections():
    token, expires = tickets.mint("sess-1", SECRET, 60, now=1000.0)
    assert expires == 1060
    assert tickets.verify(token, "sess-1", SECRET, now=1030.0)
    assert not tickets.verify(token, "sess-1", SECRET, now=1061.0)  # expired
    assert not tickets.verify(token, "sess-2", SECRET, now=1030.0)  # another session's ticket
    assert not tickets.verify(token + "x", "sess-1", SECRET, now=1030.0)  # tampered
    assert not tickets.verify(token, "sess-1", "other-secret", now=1030.0)  # wrong secret
    assert not tickets.verify(None, "sess-1", SECRET, now=1030.0)
    assert not tickets.verify("not-a-ticket", "sess-1", SECRET, now=1030.0)


# ---------------------------------------------------------------- session creation

def test_session_creation_requires_the_internal_secret_when_configured():
    app = make_app()
    with TestClient(app) as client:
        assert create_session(client, headers={}).status_code == 403
        assert create_session(client, headers={"X-Internal-Secret": "wrong"}).status_code == 403
        response = create_session(client)
    assert response.status_code == 200
    body = response.json()
    assert body["ws_token"] and body["ws_token_expires_at"] > 0
    session = app.state.chat_service._store.get(body["session_id"])
    assert session.ws_auth_required is True


def test_session_creation_stays_open_without_a_configured_secret():
    """Local development has no shared secret: nothing to check against, and no ticket is issued or required."""
    app = make_app(secret=None)
    with TestClient(app) as client:
        response = create_session(client, headers={})
    assert response.status_code == 200
    assert response.json()["ws_token"] is None
    session = app.state.chat_service._store.get(response.json()["session_id"])
    assert session.ws_auth_required is False


def test_session_end_requires_the_internal_secret_when_configured():
    app = make_app()
    with TestClient(app) as client:
        assert client.post("/voice/session/end", json={"session_id": "s"}).status_code == 403
        assert client.post("/voice/session/end", json={"session_id": "s"}, headers=INTERNAL).status_code == 202


# ---------------------------------------------------------------- websocket enforcement

def ws_config(session_id, token=None):
    config = {"type": "config", "language": "english", "session_id": session_id}
    if token is not None:
        config["session_token"] = token
    return config


async def _turn(app, config, text="hello"):
    call = WsCall(app, path="/voice/stream")
    assert await call.wait_accepted()
    call.send_json(config)
    call.send_json({"type": "text", "text": text})
    items = await call.items()
    await call.finished()
    return items


def _error_codes(items):
    return [e["code"] for e in items if isinstance(e, dict) and e["type"] == "error"]


def test_ws_refuses_a_ticketed_session_without_a_valid_token():
    app = make_app()

    async def scenario():
        with TestClient(app) as client:
            body = create_session(client).json()
        sid, token = body["session_id"], body["ws_token"]

        for bad in (None, "forged", tickets.mint("other-session", SECRET, 60)[0]):
            items = await _turn(app, ws_config(sid, bad))
            assert _error_codes(items) == ["voice_unauthorized"], items
            assert any(isinstance(e, dict) and e["type"] == "error" and e["fatal"] for e in items)

        items = await _turn(app, ws_config(sid, token))
        types = [e["type"] for e in items if isinstance(e, dict)]
        assert "ready" in types and "done" in types, items
        assert "voice_unauthorized" not in _error_codes(items)

    run(scenario())


def test_ws_sessions_without_a_ticket_requirement_are_unaffected():
    """Sessions not created through the backend (dev path, VoiceTestPage) keep working with no token."""
    app = make_app(secret=None)

    async def scenario():
        items = await _turn(app, {"type": "config", "language": "english"})
        types = [e["type"] for e in items if isinstance(e, dict)]
        assert "ready" in types and "done" in types, items

    run(scenario())
