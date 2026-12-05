"""Priority configuration, provider building, the status endpoint, and the voice/chat pipelines on top of a fallback chain."""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.errors import LLMRateLimitError
from app.llm.fallback import FallbackProvider
from app.main import build_provider, create_app
from tests.asgi_client import WsCall
from tests.conftest import make_settings
from tests.stt_fakes import FakeSTTProvider
from tests.test_llm_fallback import Scripted, chain, run
from tests.tts_fakes import FakeTTSProvider

ALL_KEYS = dict(
    gemini_api_key="g1", groq_api_key="g2", openrouter_api_key="o3", cloudflare_account_id="acct", cloudflare_api_token="c4",
)


def test_default_priority_is_gemini_groq_openrouter_cloudflare():
    settings = make_settings()
    assert settings.llm_priority_list == ["gemini", "groq", "openrouter", "cloudflare"]
    assert build_provider(make_settings(**ALL_KEYS)).names == ["gemini", "groq", "openrouter", "cloudflare"]


def test_priority_is_configurable_and_case_and_spacing_insensitive():
    settings = make_settings(llm_provider_priority=" Cloudflare , gemini ,groq,gemini ")
    assert settings.llm_priority_list == ["cloudflare", "gemini", "groq"]  # duplicates dropped, order kept
    assert build_provider(make_settings(llm_provider_priority="cloudflare,groq", **ALL_KEYS)).names == ["cloudflare", "groq"]


def test_llm_provider_alone_moves_that_provider_to_the_front():
    assert make_settings(llm_provider="groq").llm_priority_list == ["groq", "gemini", "openrouter", "cloudflare"]
    assert make_settings(llm_provider="groq", llm_provider_priority="gemini,groq").llm_priority_list == ["gemini", "groq"]  # the explicit list wins


def test_unknown_provider_names_stop_startup_with_a_clear_message():
    with pytest.raises(ValidationError, match="unknown provider"):
        make_settings(llm_provider_priority="gemini,chatgpt")


def test_providers_without_credentials_are_skipped_and_reported():
    provider = build_provider(make_settings(gemini_api_key="g1", openrouter_api_key="o3"))
    assert isinstance(provider, FallbackProvider) and provider.names == ["gemini", "openrouter"]
    states = {item["provider"]: item["state"] for item in provider.status()}
    assert states == {"gemini": "available", "openrouter": "available", "groq": "not_configured", "cloudflare": "not_configured"}


def test_exactly_one_configured_provider_is_used_directly_as_before():
    from app.llm.gemini import GeminiProvider

    assert isinstance(build_provider(make_settings(gemini_api_key="g1")), GeminiProvider)
    assert build_provider(make_settings()) is None


def test_a_fallback_only_setup_works_without_gemini():
    provider = build_provider(make_settings(groq_api_key="g2", openrouter_api_key="o3"))
    assert provider.names == ["groq", "openrouter"]


def test_cooldown_and_delay_settings_reach_the_chain():
    settings = make_settings(llm_cooldown_rate_limit_seconds=5, llm_cooldown_auth_seconds=7, llm_cooldown_unavailable_seconds=3, llm_fallback_delay_seconds=0.5, **ALL_KEYS)
    provider = build_provider(settings)
    assert provider._cooldowns == {"rate_limit": 5, "auth": 7, "unavailable": 3} and provider._delay == 0.5


# ------------------------------------------------------------------ status endpoint


def test_status_endpoint_lists_provider_health_without_secrets():
    gemini, groq = Scripted("gemini", error=LLMRateLimitError()), Scripted("groq")
    provider = chain(gemini, groq, not_configured=["cloudflare"])
    app = create_app(make_settings(), llm_provider=provider, stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider([b"A"]))

    async def use():
        await app.state.chat_service.chat(message="hi", session_id="s", language="english")

    run(use())
    with TestClient(app) as client:
        body = client.get("/llm/status").json()
    rows = {row["provider"]: row for row in body["providers"]}
    assert rows["gemini"]["state"] == "cooling_down" and rows["gemini"]["last_failure"] == "rate_limit"
    assert rows["groq"]["state"] == "available" and rows["cloudflare"]["state"] == "not_configured"
    assert set(rows["groq"]) == {"provider", "model", "priority", "configured", "state", "cooldown_remaining_seconds", "last_failure"}
    assert "key" not in json.dumps(body).lower().replace("monkey", "")


def test_status_endpoint_with_a_single_or_missing_provider():
    app = create_app(make_settings(), llm_provider=Scripted("gemini"), stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider([b"A"]))
    with TestClient(app) as client:
        assert [p["provider"] for p in client.get("/llm/status").json()["providers"]] == ["gemini"]
    none = create_app(make_settings(), stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider([b"A"]))
    with TestClient(none) as client:
        assert client.get("/llm/status").json() == {"providers": []}


# ------------------------------------------------------------------ existing pipelines are unchanged on top of a chain


def app_with_chain(*providers):
    return create_app(make_settings(), llm_provider=chain(*providers), stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider([b"AAA", b"BBB", b"CCC"]))


def test_chat_endpoint_response_format_is_unchanged_after_a_fallback():
    app = app_with_chain(Scripted("gemini", error=LLMRateLimitError()), Scripted("groq", reply="Namaste from groq", model="groq-model"))
    with TestClient(app) as client:
        response = client.post("/chat", json={"message": "hi", "session_id": "s1", "language": "hinglish"})
    assert response.status_code == 200
    assert response.json() == {"session_id": "s1", "reply": "Namaste from groq", "model": "groq-model"}


def test_chat_stream_sse_format_is_unchanged_after_a_fallback():
    app = app_with_chain(Scripted("gemini", error=LLMRateLimitError()), Scripted("groq", model="groq-model"))
    with TestClient(app) as client:
        response = client.post("/chat/stream", json={"message": "hi", "session_id": "s2", "language": "english"})
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
    events = [line.split(": ", 1)[1] for line in response.text.splitlines() if line.startswith("event: ")]
    assert events[0] == "start" and events[-1] == "done" and events.count("token") == 3
    text = "".join(json.loads(line[6:])["text"] for prev, line in zip(response.text.splitlines(), response.text.splitlines()[1:]) if prev == "event: token")
    assert text == "groq says hi"  # exactly one copy of the answer: nothing duplicated by the switch


def test_all_providers_failing_gives_a_json_error_with_the_usual_shape():
    app = app_with_chain(Scripted("gemini", error=LLMRateLimitError()), Scripted("groq", error=LLMRateLimitError()))
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/chat", json={"message": "hi", "session_id": "s3"})
    assert response.status_code == 503
    error = response.json()["error"]
    assert error["code"] == "llm_all_providers_failed" and "request_id" in error and "Traceback" not in response.text


def test_the_voice_pipeline_runs_unchanged_on_the_fallback_provider():
    app = app_with_chain(Scripted("gemini", error=LLMRateLimitError()), Scripted("groq", chunks=["Namaste! ", "Main theek hoon. ", "Aap kaise ho?"], model="groq-model"))

    async def scenario():
        call = WsCall(app, path="/voice/stream")
        assert await call.wait_accepted()
        call.send_json({"type": "config", "language": "hinglish", "session_id": "voice-1"})
        call.send_json({"type": "text", "text": "Namaste"})
        items = await call.items()
        await call.finished()
        return items

    items = run(scenario())
    events = [i for i in items if isinstance(i, dict)]
    kinds = [e["type"] for e in events]
    assert kinds[0] == "ready" and kinds[-1] == "done" and "error" not in kinds
    assert "".join(e["text"] for e in events if e["type"] == "reply_text") == "Namaste! Main theek hoon. Aap kaise ho?"
    assert kinds.count("audio_start") == 3 and any(isinstance(i, bytes) for i in items)  # speech still produced, sentence by sentence
    assert events[-1]["model"] == "groq-model" and events[-1]["audio_complete"] is True
