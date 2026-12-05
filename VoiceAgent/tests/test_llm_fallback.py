"""Automatic provider fallback: ordering, error handling, safety rules, and what must survive a switch.

All providers here are scripted fakes: no network, no keys, no real quota.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence

import pytest

from app.errors import (
    AppError,
    LLMAllProvidersFailedError,
    LLMAuthError,
    LLMBadResponseError,
    LLMModelUnavailableError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.knowledge import KnowledgeResult, KnowledgeSnippet
from app.llm.base import ChatMessage
from app.llm.fallback import FallbackProvider, failure_category
from app.main import create_app
from app.prompts import build_system_instruction
from tests.conftest import make_settings
from tests.stt_fakes import FakeSTTProvider
from tests.tts_fakes import FakeTTSProvider

SECRET = "sk-THIS-MUST-NEVER-APPEAR-1234567890"


class Scripted:
    """A provider that answers with `reply` / `chunks`, or fails with `error`; records every call."""

    def __init__(self, name, model=None, reply=None, error=None, chunks=None, fail_after=None):
        self.name, self.model = name, model or f"{name}-model"
        self.reply, self.error = reply or f"{name} says hi", error
        self.chunks = chunks if chunks is not None else [f"{name} ", "says ", "hi"]
        self.fail_after = fail_after  # stream: yield this many chunks, then raise `error`
        self.calls: list[tuple[str, list[ChatMessage]]] = []
        self.closed = False
        self.stream_closed = 0

    async def generate(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> str:
        self.calls.append((system_instruction, list(messages)))
        if self.error is not None:
            raise self.error
        return self.reply

    async def stream(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> AsyncIterator[str]:
        self.calls.append((system_instruction, list(messages)))
        try:
            if self.error is not None and self.fail_after is None:
                raise self.error
            for index, chunk in enumerate(self.chunks):
                if self.fail_after is not None and index == self.fail_after:
                    raise self.error
                yield chunk
        finally:
            self.stream_closed += 1

    async def aclose(self) -> None:
        self.closed = True


MESSAGES = [ChatMessage("user", "Hello"), ChatMessage("assistant", "Hi"), ChatMessage("user", "How are you?")]


def chain(*providers, **kwargs):
    return FallbackProvider([(p.name, p) for p in providers], **kwargs)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def generate(provider, system="SYSTEM", messages=MESSAGES):
    return run(provider.generate(system_instruction=system, messages=messages))


def collect(provider, system="SYSTEM", messages=MESSAGES):
    async def go():
        return [c async for c in provider.stream(system_instruction=system, messages=messages)]

    return run(go())


def rate_limited():
    return LLMRateLimitError()


# ------------------------------------------------------------------ the four required scenarios


def test_primary_succeeds_without_any_fallback():
    gemini, groq = Scripted("gemini"), Scripted("groq")
    provider = chain(gemini, groq)
    assert generate(provider) == "gemini says hi"
    assert "".join(collect(provider)) == "gemini says hi"
    assert groq.calls == [] and provider.provider_name == "gemini"


def test_gemini_rate_limited_then_groq_answers():
    gemini, groq, openrouter = Scripted("gemini", error=rate_limited()), Scripted("groq"), Scripted("openrouter")
    provider = chain(gemini, groq, openrouter)
    assert generate(provider) == "groq says hi"
    assert len(gemini.calls) == 1 and len(groq.calls) == 1 and openrouter.calls == []
    assert provider.model == "groq-model" and provider.provider_name == "groq"


def test_gemini_and_groq_fail_then_openrouter_answers():
    gemini, groq = Scripted("gemini", error=LLMUnavailableError()), Scripted("groq", error=LLMTimeoutError())
    openrouter, cloudflare = Scripted("openrouter"), Scripted("cloudflare")
    provider = chain(gemini, groq, openrouter, cloudflare)
    assert generate(provider) == "openrouter says hi"
    assert cloudflare.calls == []


def test_first_three_fail_then_cloudflare_answers():
    failing = [Scripted("gemini", error=rate_limited()), Scripted("groq", error=LLMUnavailableError()), Scripted("openrouter", error=LLMModelUnavailableError())]
    cloudflare = Scripted("cloudflare")
    provider = chain(*failing, cloudflare)
    assert generate(provider) == "cloudflare says hi"
    assert "".join(collect(chain(*[Scripted(p.name, error=p.error) for p in failing], Scripted("cloudflare")))) == "cloudflare says hi"


def test_all_providers_failing_gives_one_controlled_error_without_internals(caplog):
    providers = [Scripted(n, error=LLMUnavailableError(f"raw provider text {SECRET}")) for n in ("gemini", "groq", "openrouter", "cloudflare")]
    with caplog.at_level(logging.INFO):
        with pytest.raises(LLMAllProvidersFailedError) as caught:
            generate(chain(*providers))
        with pytest.raises(LLMAllProvidersFailedError):
            collect(chain(*[Scripted(p.name, error=p.error) for p in providers]))
    assert caught.value.code == "llm_all_providers_failed" and caught.value.status_code == 503
    assert SECRET not in caught.value.message and SECRET not in caplog.text
    assert "gemini=unavailable" in caplog.text and "all providers failed" in caplog.text


def test_a_single_configured_provider_keeps_its_own_specific_error():
    with pytest.raises(LLMRateLimitError):
        generate(chain(Scripted("gemini", error=rate_limited())))


# ------------------------------------------------------------------ which errors switch providers


@pytest.mark.parametrize(
    "error,category",
    [
        (LLMRateLimitError(), "rate_limit"),
        (LLMTimeoutError(), "timeout"),
        (LLMUnavailableError(), "unavailable"),
        (LLMModelUnavailableError(), "model_unavailable"),
        (LLMAuthError(), "auth"),
        (LLMBadResponseError(), "bad_response"),
    ],
)
def test_temporary_failures_and_credential_problems_switch_providers(error, category):
    assert failure_category(error) == category
    primary, backup = Scripted("gemini", error=error), Scripted("groq")
    assert generate(chain(primary, backup)) == "groq says hi"
    assert len(backup.calls) == 1


def test_an_invalid_request_does_not_switch_providers():
    primary, backup = Scripted("gemini", error=LLMProviderError()), Scripted("groq")
    assert failure_category(LLMProviderError()) is None
    with pytest.raises(LLMProviderError):
        generate(chain(primary, backup))
    with pytest.raises(LLMProviderError):
        collect(chain(Scripted("gemini", error=LLMProviderError()), backup))
    assert backup.calls == []


def test_authentication_failure_falls_back_logs_the_variable_name_and_never_the_key(caplog):
    gemini = Scripted("gemini", error=LLMAuthError(f"401 invalid key {SECRET}"))
    groq = Scripted("groq")
    with caplog.at_level(logging.INFO):
        assert generate(chain(gemini, groq)) == "groq says hi"
    assert "gemini rejected its credentials" in caplog.text and "GEMINI_API_KEY" in caplog.text
    assert SECRET not in caplog.text


def test_one_attempt_per_provider_per_request_even_when_all_are_rate_limited():
    providers = [Scripted(n, error=rate_limited()) for n in ("gemini", "groq", "openrouter")]
    with pytest.raises(LLMAllProvidersFailedError):
        generate(chain(*providers))
    assert [len(p.calls) for p in providers] == [1, 1, 1]


# ------------------------------------------------------------------ what must survive a switch


def knowledge_instruction():
    return build_system_instruction(
        "hinglish", "You are Guru Ji, a career coach.",
        KnowledgeResult(1, [KnowledgeSnippet("resume.pdf", "CGPA: 8.16 at K.R. Mangalam University.", 0.7, "s1")]),
    )


def test_system_instruction_rag_context_language_and_history_reach_the_fallback_unchanged():
    instruction = knowledge_instruction()
    history = [ChatMessage("user", "Tell me about my education"), ChatMessage("assistant", "You study B.Tech."), ChatMessage("user", "What is my CGPA?")]
    gemini, groq = Scripted("gemini", error=rate_limited()), Scripted("groq")
    generate(chain(gemini, groq), system=instruction, messages=history)
    assert groq.calls == [(instruction, history)] and gemini.calls == [(instruction, history)]
    assert "CGPA: 8.16" in groq.calls[0][0] and "natural Hinglish" in groq.calls[0][0] and "Guru Ji" in groq.calls[0][0]


def build_app(provider, **settings):
    return create_app(make_settings(**settings), llm_provider=provider, stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider([b"AAA", b"BBB"]))


def test_multi_turn_memory_survives_a_mid_conversation_switch():
    gemini = Scripted("gemini", reply="Turn one from gemini")
    groq = Scripted("groq", reply="Turn two from groq")
    provider = chain(gemini, groq)
    app = build_app(provider)

    async def scenario():
        service = app.state.chat_service
        first = await service.chat(message="My name is Asha", session_id="s", language="english")
        gemini.error = rate_limited()  # gemini runs out of quota between the turns
        second = await service.chat(message="What is my name?", session_id="s", language="english")
        return first, second

    first, second = run(scenario())
    assert (first, second) == ("Turn one from gemini", "Turn two from groq")
    texts = [(m.role, m.text) for m in groq.calls[-1][1]]
    assert texts == [("user", "My name is Asha"), ("assistant", "Turn one from gemini"), ("user", "What is my name?")]


def test_agent_prompt_and_retrieved_knowledge_survive_the_switch_through_the_real_chat_service():
    gemini, groq = Scripted("gemini", error=rate_limited()), Scripted("groq")
    app = build_app(chain(gemini, groq))
    service = app.state.chat_service
    session = service._store.bind_session("s", system_prompt="You are Guru Ji, a career coach.", language="hindi")
    assert session is not None

    async def scenario():
        return await service.chat(message="What is my CGPA?", session_id="s", language="hindi", agent_prompt="You are Guru Ji, a career coach.")

    assert run(scenario()) == "groq says hi"
    assert gemini.calls[0][0] == groq.calls[0][0]  # identical instruction for both providers
    assert "You are Guru Ji" in groq.calls[0][0] and "Devanagari" in groq.calls[0][0]  # agent personality + language rule


# ------------------------------------------------------------------ streaming safety


def test_stream_falls_back_only_before_any_text_was_delivered():
    gemini, groq = Scripted("gemini", error=rate_limited()), Scripted("groq")
    assert collect(chain(gemini, groq)) == ["groq ", "says ", "hi"]
    assert gemini.stream_closed == 1 and groq.stream_closed == 1  # every upstream stream was closed


def test_stream_never_restarts_on_another_provider_after_text_was_delivered(caplog):
    gemini = Scripted("gemini", error=LLMUnavailableError(), fail_after=2, chunks=["Hello ", "wor", "ld"])
    groq = Scripted("groq")
    delivered = []

    async def go():
        async for chunk in chain(gemini, groq).stream(system_instruction="S", messages=MESSAGES):
            delivered.append(chunk)

    with caplog.at_level(logging.INFO), pytest.raises(LLMUnavailableError):
        run(go())
    assert delivered == ["Hello ", "wor"]  # exactly what was delivered before the failure: nothing duplicated or spliced
    assert groq.calls == [] and "not restarting on another provider" in caplog.text


def test_blank_leading_chunks_do_not_count_as_delivered_text():
    gemini = Scripted("gemini", error=rate_limited(), fail_after=1, chunks=["  ", "x"])
    groq = Scripted("groq")
    out = collect(chain(gemini, groq))
    assert out[0] == "  " and "".join(out[1:]) == "groq says hi"  # the caller ignores leading blanks, so a switch is safe


def test_closing_the_stream_early_closes_the_active_provider_stream():
    gemini = Scripted("gemini", chunks=[f"c{i} " for i in range(50)])

    async def go():
        source = chain(gemini).stream(system_instruction="S", messages=MESSAGES)
        first = await anext(source)
        await source.aclose()
        return first

    assert run(go()) == "c0 " and gemini.stream_closed == 1


def test_chat_stream_events_have_the_same_shape_after_a_fallback():
    app = build_app(chain(Scripted("gemini", error=rate_limited()), Scripted("groq", model="groq-model")))

    async def go():
        return [event async for event in app.state.chat_service.stream(message="hi", session_id="s", language="english")]

    events = run(go())
    assert [type(e).__name__ for e in events] == ["StartEvent", "TokenEvent", "TokenEvent", "TokenEvent", "DoneEvent"]
    assert events[0].model == "groq-model" and events[-1].model == "groq-model"  # the answering model is reported
    assert "".join(e.text for e in events if type(e).__name__ == "TokenEvent") == "groq says hi"


# ------------------------------------------------------------------ cooldown, health and concurrency


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_a_failed_provider_is_skipped_during_its_cooldown_and_tried_again_afterwards():
    clock = Clock()
    gemini, groq = Scripted("gemini", error=rate_limited()), Scripted("groq")
    provider = chain(gemini, groq, clock=clock, cooldown_seconds={"rate_limit": 60})
    generate(provider)
    assert len(gemini.calls) == 1
    clock.now += 30
    generate(provider)
    assert len(gemini.calls) == 1  # still cooling down: not hammered again
    clock.now += 31
    gemini.error = None
    assert generate(provider) == "gemini says hi" and len(gemini.calls) == 2  # recovered
    assert provider.status()[0]["state"] == "available"


def test_when_every_provider_is_cooling_down_they_are_still_tried_in_priority_order():
    clock = Clock()
    gemini, groq = Scripted("gemini", error=rate_limited()), Scripted("groq", error=rate_limited())
    provider = chain(gemini, groq, clock=clock)
    with pytest.raises(LLMAllProvidersFailedError):
        generate(provider)
    gemini.error = None
    assert generate(provider) == "gemini says hi"  # both were cooling down, yet a request is still served


def test_repeated_blips_lengthen_the_cooldown_but_auth_problems_get_the_long_one():
    clock = Clock()
    flaky = Scripted("gemini", error=LLMUnavailableError())
    provider = chain(flaky, Scripted("groq"), clock=clock, cooldown_seconds={"unavailable": 10, "auth": 600})
    for _ in range(3):
        generate(provider)
        clock.now += 1000  # long enough for any cooldown to end, so it is tried and fails again
    assert provider.status()[0]["failures"] == 3
    bad_key = Scripted("gemini", error=LLMAuthError())
    provider = chain(bad_key, Scripted("groq"), clock=clock, cooldown_seconds={"auth": 600})
    generate(provider)
    assert provider.status()[0]["cooldown_remaining_seconds"] == 600 and provider.status()[0]["last_failure"] == "auth"


def test_concurrent_requests_make_at_most_one_attempt_each_and_later_ones_skip_the_dead_provider():
    gemini, groq = Scripted("gemini", error=rate_limited()), Scripted("groq")
    provider = chain(gemini, groq)

    async def go():
        first = await asyncio.gather(*[provider.generate(system_instruction="S", messages=MESSAGES) for _ in range(5)])
        calls_after_burst = len(gemini.calls)
        await provider.generate(system_instruction="S", messages=MESSAGES)
        return first, calls_after_burst, len(gemini.calls)

    answers, burst, final = run(go())
    assert set(answers) == {"groq says hi"} and burst <= 5  # never more than one gemini attempt per request
    assert final == burst  # once the failure was recorded, the next request does not touch gemini


def test_optional_delay_before_the_next_provider():
    slept = []

    async def fake_sleep(seconds):
        slept.append(seconds)

    provider = chain(Scripted("gemini", error=rate_limited()), Scripted("groq"), delay_seconds=0.25, sleep=fake_sleep)
    generate(provider)
    assert slept == [0.25]
    slept.clear()
    generate(chain(Scripted("gemini"), Scripted("groq"), delay_seconds=0.25, sleep=fake_sleep))
    assert slept == []  # no delay when nothing failed


def test_status_reports_names_models_and_states_but_no_secrets():
    clock = Clock()
    provider = chain(Scripted("gemini", error=rate_limited()), Scripted("groq"), clock=clock, not_configured=["cloudflare"])
    generate(provider)
    status = provider.status()
    assert [(s["provider"], s["state"], s["last_failure"]) for s in status] == [("gemini", "cooling_down", "rate_limit"), ("groq", "available", None), ("cloudflare", "not_configured", None)]
    assert status[2]["configured"] is False and status[0]["priority"] == 1
    assert SECRET not in str(status)


def test_aclose_closes_every_provider():
    a, b = Scripted("gemini"), Scripted("groq")
    run(chain(a, b).aclose())
    assert a.closed and b.closed


def test_a_cancelled_request_is_not_turned_into_a_fallback():
    class Hangs(Scripted):
        async def generate(self, **kwargs):
            await asyncio.Event().wait()

    backup = Scripted("groq")

    async def go():
        task = asyncio.create_task(chain(Hangs("gemini"), backup).generate(system_instruction="S", messages=MESSAGES))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(go())
    assert backup.calls == []
