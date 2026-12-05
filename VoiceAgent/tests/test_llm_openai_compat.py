"""The Groq / OpenRouter / Cloudflare adapter against a fake HTTP transport (no network, no real keys)."""

import asyncio
import json
import logging

import httpx
import pytest

from app.config import Settings
from app.errors import (
    LLMAuthError,
    LLMBadResponseError,
    LLMModelUnavailableError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.base import ChatMessage
from app.llm.openai_compat import OpenAICompatProvider
from app.main import _build_one
from tests.conftest import make_settings

KEY = "gsk_FAKE_KEY_that_must_never_be_logged_0123456789"
HISTORY = [ChatMessage("user", "Namaste"), ChatMessage("assistant", "Namaste! Kaise ho?"), ChatMessage("user", "What is my CGPA?")]


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


class Server:
    def __init__(self, respond):
        self.requests: list[httpx.Request] = []
        self.respond = respond

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.respond(request)

    def provider(self, **kwargs) -> OpenAICompatProvider:
        params = dict(
            name="groq", base_url="https://api.example.test/openai/v1", api_key=KEY, model="test-model", model_env_var="GROQ_MODEL",
            temperature=0.5, max_output_tokens=123, timeout_seconds=5, connect_timeout_seconds=2, transport=httpx.MockTransport(self),
        )
        params.update(kwargs)
        return OpenAICompatProvider(**params)


def completion(text):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}]})


def sse(*texts, error=None):
    lines = [f"data: {json.dumps({'choices': [{'delta': {'content': t}}]})}\n\n" for t in texts]
    if error:
        lines.append(f"data: {json.dumps({'error': {'message': 'boom'}})}\n\n")
    lines.append("data: [DONE]\n\n")
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content="".join(lines).encode())


def collect(provider, system="SYSTEM", messages=HISTORY):
    async def go():
        return [c async for c in provider.stream(system_instruction=system, messages=messages)]

    return run(go())


def test_request_has_the_provider_url_key_model_limits_and_the_whole_conversation():
    server = Server(lambda r: completion("8.16"))
    reply = run(server.provider().generate(system_instruction="You are Guru Ji.\nKnowledge: CGPA 8.16", messages=HISTORY))
    assert reply == "8.16"
    request = server.requests[0]
    assert str(request.url) == "https://api.example.test/openai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == "test-model" and body["max_tokens"] == 123 and body["temperature"] == 0.5 and body["stream"] is False
    assert body["messages"] == [
        {"role": "system", "content": "You are Guru Ji.\nKnowledge: CGPA 8.16"},  # agent prompt + language rule + retrieved knowledge
        {"role": "user", "content": "Namaste"},
        {"role": "assistant", "content": "Namaste! Kaise ho?"},
        {"role": "user", "content": "What is my CGPA?"},
    ]


def test_hindi_text_is_sent_and_returned_intact():
    server = Server(lambda r: completion("आपका CGPA 8.16 है।"))
    reply = run(server.provider().generate(system_instruction="हिंदी में जवाब दें", messages=[ChatMessage("user", "मेरा CGPA क्या है?")]))
    assert reply == "आपका CGPA 8.16 है।"
    assert json.loads(server.requests[0].content)["messages"][1]["content"] == "मेरा CGPA क्या है?"


def test_typographic_spaces_and_hyphens_are_made_plain_for_speech():
    assert run(Server(lambda r: completion("K R Mangalam University and multi‑agent")).provider().generate(system_instruction="S", messages=HISTORY)) == "K R Mangalam University and multi-agent"
    assert collect(Server(lambda r: sse("a b", " c‑d")).provider()) == ["a b", " c-d"]


def test_streaming_request_and_server_sent_events_are_parsed_in_order():
    server = Server(lambda r: sse("Hel", "lo ", "there"))
    assert collect(server.provider()) == ["Hel", "lo ", "there"]
    assert json.loads(server.requests[0].content)["stream"] is True


def test_streaming_ignores_keepalives_role_only_deltas_and_garbage():
    body = (
        ": keep-alive\n\n"
        f"data: {json.dumps({'choices': [{'delta': {'role': 'assistant'}}]})}\n\n"
        "data: not json\n\n"
        f"data: {json.dumps({'choices': [{'delta': {'content': 'ok'}}]})}\n\n"
        "data: [DONE]\n\n"
    )
    assert collect(Server(lambda r: httpx.Response(200, content=body.encode())).provider()) == ["ok"]


@pytest.mark.parametrize(
    "status,error",
    [
        (401, LLMAuthError), (403, LLMAuthError), (429, LLMRateLimitError), (402, LLMRateLimitError), (404, LLMModelUnavailableError),
        (408, LLMTimeoutError), (504, LLMTimeoutError), (500, LLMUnavailableError), (502, LLMUnavailableError), (503, LLMUnavailableError),
        (400, LLMProviderError), (422, LLMProviderError),
    ],
)
def test_http_statuses_map_to_the_safe_error_types_for_both_call_styles(status, error):
    server = Server(lambda r: httpx.Response(status, json={"error": {"message": f"provider detail {KEY}"}}))
    with pytest.raises(error) as caught:
        run(server.provider().generate(system_instruction="S", messages=HISTORY))
    assert KEY not in caught.value.message and "provider detail" not in caught.value.message
    with pytest.raises(error):
        collect(server.provider())


def test_model_unavailable_error_names_the_variable_to_change():
    server = Server(lambda r: httpx.Response(404))
    with pytest.raises(LLMModelUnavailableError) as caught:
        run(server.provider(name="openrouter", model_env_var="OPENROUTER_MODEL").generate(system_instruction="S", messages=HISTORY))
    assert "OPENROUTER_MODEL" in caught.value.message and "openrouter" in caught.value.message


def test_timeouts_and_connection_errors_are_translated():
    def timeout(request):
        raise httpx.ReadTimeout("slow")

    def refused(request):
        raise httpx.ConnectError("refused 10.0.0.9")

    with pytest.raises(LLMTimeoutError):
        run(Server(timeout).provider().generate(system_instruction="S", messages=HISTORY))
    with pytest.raises(LLMUnavailableError) as caught:
        run(Server(refused).provider().generate(system_instruction="S", messages=HISTORY))
    assert "10.0.0.9" not in caught.value.message
    with pytest.raises(LLMTimeoutError):
        collect(Server(timeout).provider())
    with pytest.raises(LLMUnavailableError):
        collect(Server(refused).provider())


@pytest.mark.parametrize("body", [{"choices": []}, {"choices": [{"message": {"content": "   "}}]}, {"nope": 1}])
def test_empty_or_unreadable_replies_are_bad_responses(body):
    with pytest.raises(LLMBadResponseError):
        run(Server(lambda r: httpx.Response(200, json=body)).provider().generate(system_instruction="S", messages=HISTORY))


def test_not_json_is_a_bad_response_and_an_empty_stream_is_too():
    with pytest.raises(LLMBadResponseError):
        run(Server(lambda r: httpx.Response(200, text="<html>gateway</html>")).provider().generate(system_instruction="S", messages=HISTORY))
    with pytest.raises(LLMBadResponseError):
        collect(Server(lambda r: sse()).provider())


def test_an_error_event_before_any_text_is_retryable_and_after_text_is_not():
    with pytest.raises(LLMUnavailableError):
        collect(Server(lambda r: sse(error=True)).provider())
    delivered = []

    async def go():
        async for chunk in Server(lambda r: sse("partial ", error=True)).provider().stream(system_instruction="S", messages=HISTORY):
            delivered.append(chunk)

    with pytest.raises(LLMProviderError):
        run(go())
    assert delivered == ["partial "]


def test_the_key_never_appears_in_logs_even_when_calls_fail(caplog):
    with caplog.at_level(logging.DEBUG):
        for status in (401, 429, 500):
            server = Server(lambda r, s=status: httpx.Response(s, text=f"echo {KEY}"))
            with pytest.raises(Exception):
                run(server.provider().generate(system_instruction="S", messages=HISTORY))
    assert KEY not in caplog.text and "echo" not in caplog.text
    assert "category=auth http_code=401" in caplog.text


def test_closing_the_stream_early_releases_the_connection():
    closed = {"value": False}

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            for text in ["a", "b", "c", "d"]:
                yield f"data: {json.dumps({'choices': [{'delta': {'content': text}}]})}\n\n".encode()
                await asyncio.sleep(0)

        async def aclose(self):
            closed["value"] = True

    provider = Server(lambda r: httpx.Response(200, stream=Body())).provider()

    async def go():
        source = provider.stream(system_instruction="S", messages=HISTORY)
        first = await anext(source)
        await source.aclose()
        return first

    assert run(go()) == "a" and closed["value"] is True


# ------------------------------------------------------------------ settings -> provider wiring


def test_each_provider_is_built_from_its_own_credentials_endpoint_and_model():
    settings = make_settings(
        groq_api_key="g-key", groq_model="groq-m", openrouter_api_key="o-key", openrouter_model="or-m",
        cloudflare_account_id="acct123", cloudflare_api_token="c-key", cloudflare_model="@cf/model",
    )
    groq, openrouter, cloudflare = (_build_one(n, settings) for n in ("groq", "openrouter", "cloudflare"))
    assert (groq._url, groq.model) == ("https://api.groq.com/openai/v1/chat/completions", "groq-m")
    assert (openrouter._url, openrouter.model) == ("https://openrouter.ai/api/v1/chat/completions", "or-m")
    assert (cloudflare._url, cloudflare.model) == ("https://api.cloudflare.com/client/v4/accounts/acct123/ai/v1/chat/completions", "@cf/model")
    assert groq._headers["Authorization"] == "Bearer g-key" and openrouter._headers["Authorization"] == "Bearer o-key"
    assert cloudflare._headers["Authorization"] == "Bearer c-key"  # three independent keys, not one rotated around


def test_cloudflare_needs_both_the_account_and_the_token():
    assert _build_one("cloudflare", make_settings(cloudflare_api_token="t")) is None
    assert _build_one("cloudflare", make_settings(cloudflare_account_id="a")) is None
    assert _build_one("groq", make_settings()) is None and _build_one("openrouter", make_settings()) is None


def test_provider_secrets_are_masked_wherever_settings_are_printed():
    settings = make_settings(groq_api_key=KEY, openrouter_api_key=KEY + "2", cloudflare_api_token=KEY + "3", gemini_api_key=KEY + "4")
    for rendering in (repr(settings), str(settings), settings.model_dump_json(), str(settings.model_dump())):
        assert "FAKE_KEY" not in rendering


def test_blank_credentials_count_as_missing(monkeypatch):
    for name in ("GROQ_API_KEY", "OPENROUTER_API_KEY", "CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"):
        monkeypatch.setenv(name, "  ")
    settings = Settings(_env_file=None)
    assert settings.groq_api_key is None and settings.openrouter_api_key is None
    assert settings.cloudflare_api_token is None and settings.cloudflare_account_id is None
