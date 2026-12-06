import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.errors import VoiceAgentTimeoutError, VoiceAgentUnavailableError
from app.main import create_app
from app.services.voice_agent_client import VoiceAgentClient
from tests.conftest import auth_headers, make_voice_agent_client

STATUS_URL = "/api/v1/voice-agent/status"


# --- the client itself ---

def test_health_ok():
    client = make_voice_agent_client(lambda request: httpx.Response(200, json={"status": "ok"}))
    assert asyncio.run(client.health()) == {"status": "ok"}


def test_not_configured_raises_unavailable():
    with pytest.raises(VoiceAgentUnavailableError):
        asyncio.run(VoiceAgentClient(None).health())


def test_timeout_is_reported_as_timeout():
    def handler(request):
        raise httpx.ReadTimeout("too slow", request=request)

    with pytest.raises(VoiceAgentTimeoutError):
        asyncio.run(make_voice_agent_client(handler).health())


def test_connection_refused_is_reported_as_unavailable():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(VoiceAgentUnavailableError):
        asyncio.run(make_voice_agent_client(handler).health())


def test_error_status_is_reported_as_unavailable():
    with pytest.raises(VoiceAgentUnavailableError):
        asyncio.run(make_voice_agent_client(lambda request: httpx.Response(503)).health())


def test_non_json_body_does_not_crash():
    assert asyncio.run(make_voice_agent_client(lambda request: httpx.Response(200, text="OK")).health()) == {}


# --- the API endpoint ---

def status_for(settings, database, voice_client, headers_from=None):
    app = create_app(settings=settings, database=database, voice_agent_client=voice_client)
    with TestClient(app) as http:
        headers = auth_headers(http)
        return http.get(STATUS_URL, headers=headers)


def test_status_requires_auth(client):
    assert client.get(STATUS_URL).status_code == 401


def test_status_not_configured(client):
    response = client.get(STATUS_URL, headers=auth_headers(client))
    assert response.status_code == 200
    assert response.json()["status"] == "not_configured"
    assert response.json()["configured"] is False


def test_status_ok(settings, database):
    voice = make_voice_agent_client(lambda request: httpx.Response(200, json={}))
    response = status_for(settings, database, voice)
    assert response.json() == {"configured": True, "status": "ok", "detail": None, "ws_url": None}


def test_status_unavailable(settings, database):
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    response = status_for(settings, database, make_voice_agent_client(handler))
    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"


def test_status_timeout(settings, database):
    def handler(request):
        raise httpx.ConnectTimeout("slow", request=request)

    response = status_for(settings, database, make_voice_agent_client(handler))
    assert response.json()["status"] == "timeout"


# --- AI provider status (fallback chain) ---

LLM_STATUS_URL = "/api/v1/voice-agent/llm-status"
PROVIDERS = {
    "providers": [
        {"provider": "gemini", "model": "gemini-3.5-flash", "priority": 1, "configured": True, "state": "cooling_down",
         "cooldown_remaining_seconds": 42, "last_failure": "rate_limit", "successes": 3, "failures": 1, "api_key": "SHOULD-NOT-PASS"},
        {"provider": "groq", "model": "qwen/qwen3.8-27b", "priority": 2, "configured": True, "state": "available",
         "cooldown_remaining_seconds": 0, "last_failure": None},
        {"provider": "cloudflare", "model": None, "priority": None, "configured": False, "state": "not_configured"},
    ]
}


def llm_status_app(settings, database, handler):
    return create_app(settings=settings, database=database, voice_agent_client=make_voice_agent_client(handler))


def test_llm_status_requires_sign_in(settings, database):
    app = llm_status_app(settings, database, lambda request: httpx.Response(200, json=PROVIDERS))
    with TestClient(app) as client:
        assert client.get(LLM_STATUS_URL).status_code == 401


def test_llm_status_passes_provider_health_through_without_extra_fields(settings, database):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json=PROVIDERS)

    with TestClient(llm_status_app(settings, database, handler)) as client:
        body = client.get(LLM_STATUS_URL, headers=auth_headers(client)).json()
    assert seen == ["/llm/status"] and body["status"] == "ok"
    assert [p["provider"] for p in body["providers"]] == ["gemini", "groq", "cloudflare"]
    assert body["providers"][0]["state"] == "cooling_down" and body["providers"][0]["last_failure"] == "rate_limit"
    assert "api_key" not in str(body) and "SHOULD-NOT-PASS" not in str(body) and "successes" not in body["providers"][0]


@pytest.mark.parametrize(
    "handler,expected",
    [
        (lambda request: (_ for _ in ()).throw(httpx.ConnectError("refused", request=request)), "unavailable"),
        (lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=request)), "timeout"),
        (lambda request: httpx.Response(500), "unavailable"),
        (lambda request: httpx.Response(200, text="not json"), "unavailable"),
    ],
)
def test_llm_status_failures_are_a_normal_200_with_a_status(settings, database, handler, expected):
    with TestClient(llm_status_app(settings, database, handler)) as client:
        response = client.get(LLM_STATUS_URL, headers=auth_headers(client))
    assert response.status_code == 200 and response.json() == {"status": expected, "providers": []}


def test_llm_status_when_the_voice_service_is_not_configured(settings, database):
    app = create_app(settings=settings, database=database)  # no VOICE_AGENT_BASE_URL
    with TestClient(app) as client:
        assert client.get(LLM_STATUS_URL, headers=auth_headers(client)).json() == {"status": "not_configured", "providers": []}


# --- voice catalogue and preview ---

VOICES_URL = "/api/v1/voice-agent/voices"
PREVIEW_URL = "/api/v1/voice-agent/voices/preview"
CATALOGUE = {
    "provider": "sarvam",
    "model": "bulbul:v4-flash",
    "configured": True,
    "note": None,
    "voices": [
        {"id": "default", "name": "Provider default", "provider": "sarvam", "languages": ["english", "hindi", "hinglish"], "is_default": True},
        {"id": "ishita_en_customer", "name": "Ishita", "provider": "sarvam", "languages": ["english"], "style": "customer", "api_key": "LEAK"},
        {"id": "aayan_hi_conversational", "name": "Aayan", "provider": "sarvam", "languages": ["hindi"], "style": "conversational"},
    ],
}


def voices_app(settings, database, handler):
    return create_app(settings=settings, database=database, voice_agent_client=make_voice_agent_client(handler))


def test_voices_requires_sign_in(settings, database):
    app = voices_app(settings, database, lambda request: httpx.Response(200, json=CATALOGUE))
    with TestClient(app) as client:
        assert client.get(VOICES_URL).status_code == 401
        assert client.post(PREVIEW_URL, json={"voice_id": "default"}).status_code == 401


def test_voices_passes_the_catalogue_through_without_extra_fields(settings, database):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json=CATALOGUE)

    with TestClient(voices_app(settings, database, handler)) as client:
        body = client.get(VOICES_URL, headers=auth_headers(client)).json()
    assert seen == ["/tts/voices"]
    assert body["status"] == "ok" and body["provider"] == "sarvam" and body["configured"] is True
    assert [v["id"] for v in body["voices"]] == ["default", "ishita_en_customer", "aayan_hi_conversational"]
    assert "LEAK" not in str(body) and "api_key" not in body["voices"][1]


@pytest.mark.parametrize(
    "handler,expected",
    [
        (lambda request: (_ for _ in ()).throw(httpx.ConnectError("refused", request=request)), "unavailable"),
        (lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("slow", request=request)), "timeout"),
        (lambda request: httpx.Response(500), "unavailable"),
        (lambda request: httpx.Response(200, text="not json"), "unavailable"),
    ],
)
def test_voices_failures_are_a_normal_200_with_a_status(settings, database, handler, expected):
    with TestClient(voices_app(settings, database, handler)) as client:
        response = client.get(VOICES_URL, headers=auth_headers(client))
    assert response.status_code == 200 and response.json()["status"] == expected and response.json()["voices"] == []


def test_voices_when_the_voice_service_is_not_configured(settings, database):
    app = create_app(settings=settings, database=database)
    with TestClient(app) as client:
        assert client.get(VOICES_URL, headers=auth_headers(client)).json()["status"] == "not_configured"


def preview_handler(audio=b"ID3fake-mp3", error=None):
    def handler(request):
        if request.url.path == "/tts/voices":
            return httpx.Response(200, json=CATALOGUE)
        assert request.url.path == "/tts/stream"
        if error is not None:
            return error(request)
        return httpx.Response(200, content=audio, headers={"content-type": "audio/mpeg"})

    return handler


def test_preview_returns_the_audio_for_a_catalogue_voice(settings, database):
    seen = []

    def handler(request):
        seen.append((request.url.path, request.content.decode() if request.content else ""))
        if request.url.path == "/tts/voices":
            return httpx.Response(200, json=CATALOGUE)
        return httpx.Response(200, content=b"mp3-bytes", headers={"content-type": "audio/mpeg; charset=binary"})

    with TestClient(voices_app(settings, database, handler)) as client:
        response = client.post(
            PREVIEW_URL,
            json={"voice_id": "ishita_en_customer", "language": "english"},
            headers=auth_headers(client),
        )
    assert response.status_code == 200
    assert response.content == b"mp3-bytes"
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.headers["cache-control"] == "no-store"
    stream_call = next(body for path, body in seen if path == "/tts/stream")
    assert '"voice":"ishita_en_customer"' in stream_call and '"language":"english"' in stream_call


def test_preview_default_voice_sends_no_voice(settings, database):
    with TestClient(voices_app(settings, database, preview_handler())) as client:
        response = client.post(PREVIEW_URL, json={"voice_id": "default"}, headers=auth_headers(client))
    assert response.status_code == 200


def test_preview_rejects_a_voice_outside_the_catalogue(settings, database):
    def handler(request):
        if request.url.path == "/tts/voices":
            return httpx.Response(200, json=CATALOGUE)
        raise AssertionError("/tts/stream must not be called for an unknown voice")

    with TestClient(voices_app(settings, database, handler)) as client:
        response = client.post(PREVIEW_URL, json={"voice_id": "not-a-voice"}, headers=auth_headers(client))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unknown_voice"


def test_preview_validates_the_request(settings, database):
    with TestClient(voices_app(settings, database, preview_handler())) as client:
        headers = auth_headers(client)
        assert client.post(PREVIEW_URL, json={}, headers=headers).status_code == 422
        assert client.post(PREVIEW_URL, json={"voice_id": "x" * 101}, headers=headers).status_code == 422
        assert client.post(PREVIEW_URL, json={"voice_id": "default", "language": "klingon"}, headers=headers).status_code == 422
        assert client.post(PREVIEW_URL, json={"voice_id": "default", "text": "x" * 301}, headers=headers).status_code == 422


def test_preview_maps_upstream_errors(settings, database):
    def upstream_error(request):
        return httpx.Response(400, json={"error": {"code": "tts_invalid_voice", "message": "Unsupported voice."}})

    with TestClient(voices_app(settings, database, preview_handler(error=upstream_error))) as client:
        response = client.post(PREVIEW_URL, json={"voice_id": "ishita_en_customer"}, headers=auth_headers(client))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "tts_invalid_voice"


def test_preview_reports_the_service_as_unavailable(settings, database):
    def handler(request):
        if request.url.path == "/tts/voices":
            return httpx.Response(200, json=CATALOGUE)
        raise httpx.ConnectError("refused", request=request)

    with TestClient(voices_app(settings, database, handler)) as client:
        response = client.post(PREVIEW_URL, json={"voice_id": "default"}, headers=auth_headers(client))
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "voice_agent_unavailable"
