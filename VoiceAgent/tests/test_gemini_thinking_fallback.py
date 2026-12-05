"""Models that reject thinking_budget=0 (the *-lite family answers HTTP 400) must still work: retry once without it."""

import asyncio
from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from app.errors import LLMProviderError
from app.llm.base import ChatMessage
from app.llm.gemini import GeminiProvider

MESSAGES = [ChatMessage("user", "hello")]


def bad_request():
    return genai_errors.ClientError(400, {"error": {"message": "Request contains an invalid argument.", "status": "INVALID_ARGUMENT"}})


class Models:
    """Rejects any request that carries a thinking_config (like a lite model), accepts the rest."""

    def __init__(self, always_fail=None):
        self.calls, self.always_fail = [], always_fail

    def _check(self, kwargs):
        has_thinking = getattr(kwargs["config"], "thinking_config", None) is not None
        self.calls.append(has_thinking)
        if self.always_fail is not None:
            raise self.always_fail
        if has_thinking:
            raise bad_request()

    async def generate_content(self, **kwargs):
        self._check(kwargs)
        return SimpleNamespace(text="fine answer")

    async def generate_content_stream(self, **kwargs):
        # Like the real SDK, the request is only sent (and can only be refused) when the first chunk is read.
        has_thinking = getattr(kwargs["config"], "thinking_config", None) is not None
        self.calls.append(has_thinking)

        async def chunks():
            if self.always_fail is not None:
                raise self.always_fail
            if has_thinking:
                raise bad_request()
            yield SimpleNamespace(text="fine ")
            yield SimpleNamespace(text="stream")

        return chunks()


def provider(models):
    client = SimpleNamespace(aio=SimpleNamespace(models=models, aclose=lambda: asyncio.sleep(0)))
    return GeminiProvider(api_key="k", model="gemini-lite", timeout_seconds=5, temperature=0.5, max_output_tokens=50, client=client)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def test_generate_retries_once_without_thinking_and_remembers_it():
    models = Models()
    llm = provider(models)
    assert run(llm.generate(system_instruction="s", messages=MESSAGES)) == "fine answer"
    assert models.calls == [True, False]  # rejected with the setting, accepted without it
    run(llm.generate(system_instruction="s", messages=MESSAGES))
    assert models.calls == [True, False, False]  # the next request does not try the setting again


def test_stream_retries_once_without_thinking():
    models = Models()
    llm = provider(models)

    async def collect():
        return [chunk async for chunk in llm.stream(system_instruction="s", messages=MESSAGES)]

    assert "".join(run(collect())) == "fine stream"
    assert models.calls == [True, False]


def test_a_second_400_is_a_real_error_and_is_not_retried_forever():
    models = Models(always_fail=bad_request())
    llm = provider(models)
    with pytest.raises(LLMProviderError):
        run(llm.generate(system_instruction="s", messages=MESSAGES))
    assert len(models.calls) == 2


def test_other_errors_are_not_retried():
    models = Models(always_fail=genai_errors.ClientError(403, {"error": {"message": "denied", "status": "PERMISSION_DENIED"}}))
    llm = provider(models)
    with pytest.raises(Exception):
        run(llm.generate(system_instruction="s", messages=MESSAGES))
    assert len(models.calls) == 1


def test_stream_second_refusal_is_reported_and_nothing_partial_is_sent():
    models = Models(always_fail=bad_request())
    llm = provider(models)

    async def collect():
        return [chunk async for chunk in llm.stream(system_instruction="s", messages=MESSAGES)]

    with pytest.raises(LLMProviderError):
        run(collect())
    assert models.calls == [True, False]
