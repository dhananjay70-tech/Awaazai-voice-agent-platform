"""Conversation history from the voice lifecycle: what is sent to the Backend, in which order, and what never breaks audio.

The Backend is an httpx.MockTransport that behaves like the real one (one row per message key); the model, STT and TTS are
fakes. No network, no keys.
"""

import asyncio
import json
import logging
import uuid

import httpx
import pytest

from app.errors import LLMTimeoutError
from app.history import HistoryClient, HistoryRecorder, parse_summary
from app.main import create_app
from tests.conftest import FakeProvider, make_settings
from tests.stt_fakes import FakeSTTProvider
from tests.test_tools import AGENT_ID, TOKEN, FakeToolsBackend, ToolModel, bind, decision, run, voice_turn, ask
from tests.tts_fakes import FakeTTSProvider


class FakeHistoryBackend:
    """Enough of POST/GET/PUT /api/v1/conversations to check the protocol: idempotent on (conversation, client_key)."""

    def __init__(self, fail_with: int | None = None, fail_first: int = 0):
        self.requests: list[httpx.Request] = []
        self.conversations: dict[str, dict] = {}
        self.messages: dict[str, dict[str, dict]] = {}
        self.fail_with, self.fail_first, self.attempts = fail_with, fail_first, 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.attempts += 1
        if self.fail_with and self.attempts > self.fail_first:
            return httpx.Response(self.fail_with, json={"error": {"code": "x"}})
        if self.fail_first and self.attempts <= self.fail_first:
            return httpx.Response(503, json={})
        path = request.url.path.removeprefix("/api/v1/conversations")
        body = json.loads(request.content) if request.content else {}
        if request.method == "POST" and path == "":
            existing = next((c for c in self.conversations.values() if c["session_id"] == body["session_id"]), None)
            if existing:
                return httpx.Response(200, json=existing)
            cid = str(uuid.uuid4())
            self.conversations[cid] = {"id": cid, "status": "in_progress", "token": request.headers["authorization"], **body}
            self.messages[cid] = {}
            return httpx.Response(201, json=self.conversations[cid])
        cid = path.split("/")[1]
        conv = self.conversations[cid]
        if path.endswith("/messages"):
            dup = body["client_key"] in self.messages[cid]
            self.messages[cid].setdefault(body["client_key"], {**body, "sequence_number": len(self.messages[cid]) + 1})
            return httpx.Response(200 if dup else 201, json={"duplicate": dup})
        if path.endswith("/finalize"):
            conv.update(status=body["status"], error_code=body.get("error_code"), final=body)
            return httpx.Response(200, json=conv)
        if path.endswith("/summary"):
            conv["summary_body"] = body
            return httpx.Response(200, json=conv)
        if request.method == "GET":
            return httpx.Response(200, json={"messages": [{"role": m["role"], "content": m["content"]} for m in self.messages[cid].values()]})
        return httpx.Response(404, json={})

    def client(self) -> HistoryClient:
        return HistoryClient("http://backend.test", transport=httpx.MockTransport(self))

    @property
    def only(self) -> dict:
        assert len(self.conversations) == 1
        return next(iter(self.conversations.values()))

    def saved(self, cid: str | None = None) -> list[tuple[str, str, str]]:
        cid = cid or self.only["id"]
        return [(k, m["role"], m["content"]) for k, m in self.messages[cid].items()]


def make_app(history, tools=None, model=None, **settings):
    model = model or ToolModel()
    return create_app(
        make_settings(history_retries=settings.pop("history_retries", 0), **settings), llm_provider=model, stt_provider=FakeSTTProvider(),
        tts_provider=FakeTTSProvider([b"AAA", b"BBB"]), tools_client=(tools or FakeToolsBackend(tools=[])).client(), history_client=history.client(),
    ), model


async def settle(app):
    """Let the background history workers finish (in production they run on their own, behind the audio)."""
    tasks = list(app.state.chat_service.history._tasks)
    if tasks:
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 10)


async def end(app, sid):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        assert (await http.post("/voice/session/end", json={"session_id": sid})).status_code == 202
    await settle(app)


async def bind_response(app, sid, token=TOKEN, agent_id=AGENT_ID):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return (await http.post("/voice/session", headers=headers, json={"session_id": sid, "agent_id": agent_id, "language": "english"})).json()


# ------------------------------------------------------------------ the lifecycle

def test_a_voice_conversation_is_registered_saved_in_order_and_finalized():
    history = FakeHistoryBackend()
    app, _ = make_app(history)

    async def scenario():
        await bind(app, "s1")
        await voice_turn(app, "s1", "नमस्ते mujhe help chahiye")
        await voice_turn(app, "s1", "thanks")  # a second WebSocket connection on the same session = a reconnect
        await end(app, "s1")

    run(scenario())
    conv = history.only
    assert conv["session_id"] == "s1" and conv["agent_id"] == AGENT_ID
    assert conv["token"] == f"Bearer {TOKEN}"  # the owner is whoever the token says: no owner id is ever sent
    assert "owner" not in json.dumps(history.requests[0].content.decode()).lower()
    assert history.saved() == [
        ("t1:user", "user", "नमस्ते mujhe help chahiye"), ("t1:assistant", "assistant", "Done. Here you go."),
        ("t2:user", "user", "thanks"), ("t2:assistant", "assistant", "Done. Here you go."),
    ]
    assert conv["status"] == "completed" and conv["final"]["metadata"] == {}
    paths = [r.url.path.rsplit("/", 1)[-1] for r in history.requests]
    assert paths[0] == "conversations" and paths[-1] == "finalize"  # register first, finalize last


def test_the_session_response_says_whether_the_conversation_will_be_saved():
    history = FakeHistoryBackend()
    app, _ = make_app(history)
    saved = run(bind_response(app, "a"))
    assert saved["history_enabled"] is True and saved["history_problem"] is None
    anonymous = run(bind_response(app, "b", token=None))
    assert anonymous["history_enabled"] is False and "not signed in" in anonymous["history_problem"]
    assert history.conversations == {} or all(c["session_id"] != "b" for c in history.conversations.values())
    off = make_app(FakeHistoryBackend(), history_enabled=False)[0]
    assert run(bind_response(off, "c"))["history_enabled"] is False


def test_a_turn_records_the_tools_that_ran_without_arguments_or_results():
    history = FakeHistoryBackend()
    backend = FakeToolsBackend()
    model = ToolModel([decision(("get_weather", {"city": "Pune"}))])
    app, _ = make_app(history, tools=backend, model=model)

    async def scenario():
        await bind(app, "s1")
        await ask(app, "s1", "weather in Pune?")
        await end(app, "s1")

    run(scenario())
    meta = history.messages[history.only["id"]]["t1:assistant"]["metadata"]
    assert meta["tools"]["calls"] == [{"name": "get_weather", "status": "success"}]
    assert "Pune" not in json.dumps(meta) and "temp_c" not in json.dumps(meta)


def test_the_blocking_chat_endpoint_is_saved_too_and_once():
    history = FakeHistoryBackend()
    app, _ = make_app(history)

    async def scenario():
        await bind(app, "s1")
        await ask(app, "s1", "hello")
        await end(app, "s1")

    run(scenario())
    assert [k for k, *_ in history.saved()] == ["t1:user", "t1:assistant"]


def test_a_failed_generation_keeps_the_user_message_and_ends_the_conversation_as_failed():
    history = FakeHistoryBackend()
    app, _ = make_app(history, model=ToolModel(stream_error=LLMTimeoutError()))

    async def scenario():
        await bind(app, "s1")
        items, _ = (None, None)
        try:
            await voice_turn(app, "s1", "are you there?")
        except Exception:
            pass
        await end(app, "s1")

    run(scenario())
    assert history.saved() == [("t1:user", "user", "are you there?")]  # no reply is invented
    assert history.only["status"] == "failed" and history.only["error_code"] == "llm_timeout"


def test_a_session_that_never_spoke_is_cancelled_not_completed():
    history = FakeHistoryBackend()
    app, _ = make_app(history)

    async def scenario():
        await bind(app, "s1")
        await end(app, "s1")

    run(scenario())
    assert history.only["status"] == "cancelled" and history.saved() == []


def test_an_idle_expiry_ends_the_conversation_like_an_explicit_end():
    history = FakeHistoryBackend()
    app, _ = make_app(history)

    async def scenario():
        await bind(app, "s1")
        await ask(app, "s1", "hi")
        app.state.chat_service._store.end_session("s1")  # what the TTL sweeper does for an abandoned call
        await settle(app)

    run(scenario())
    assert history.only["status"] == "completed"


def test_a_session_without_a_token_is_never_sent_anywhere():
    history = FakeHistoryBackend()
    app, _ = make_app(history)

    async def scenario():
        await bind(app, "s1", token=None)
        await ask(app, "s1", "hi")
        await end(app, "s1")

    run(scenario())
    assert history.requests == []


# ------------------------------------------------------------------ idempotency and failures

def test_a_retried_write_does_not_create_a_second_message():
    history = FakeHistoryBackend(fail_first=2)  # the first two calls fail with 503, then everything works
    app = make_app(history, history_retries=3)[0]
    app.state.chat_service.history._retry_delay = 0.0

    async def scenario():
        await bind(app, "s1")
        await ask(app, "s1", "hello")
        await end(app, "s1")

    run(scenario())
    assert [k for k, *_ in history.saved()] == ["t1:user", "t1:assistant"] and history.only["status"] == "completed"


def test_the_same_message_reported_twice_is_saved_once():
    history = FakeHistoryBackend()
    recorder = HistoryRecorder(history.client())

    async def scenario():
        recorder.session_started("s1", TOKEN, AGENT_ID)
        turn = recorder.next_turn("s1")
        recorder.message("s1", "user", "hello", turn)
        recorder.message("s1", "user", "hello", turn)  # repeated event for the same turn
        recorder.message("s1", "assistant", "hi", turn)
        recorder.message("s1", "assistant", "hi", turn)
        recorder.session_ended("s1")
        await asyncio.gather(*recorder._tasks)

    run(scenario())
    assert [k for k, *_ in history.saved()] == ["t1:user", "t1:assistant"]


def test_a_dead_backend_never_breaks_the_voice_stream_and_the_loss_is_not_silent(caplog):
    history = FakeHistoryBackend(fail_with=500)
    app, _ = make_app(history)
    caplog.set_level(logging.WARNING)

    async def scenario():
        await bind(app, "s1")
        items, done = await voice_turn(app, "s1", "my secret question")
        await end(app, "s1")
        return items, done

    items, done = run(scenario())
    assert done["type"] == "done" and any(i["type"] == "reply_text" for i in items if isinstance(i, dict))  # audio/text streamed normally
    assert any(isinstance(i, bytes) for i in items)
    assert history.conversations == {}  # nothing pretends to be saved
    assert "history register failed" in caplog.text
    assert "my secret question" not in caplog.text and TOKEN not in caplog.text


def test_a_rejected_token_stops_further_calls_for_that_conversation():
    history = FakeHistoryBackend(fail_with=401)
    app, _ = make_app(history)

    async def scenario():
        await bind(app, "s1")
        for text in ("one", "two", "three"):
            await ask(app, "s1", text)
        await end(app, "s1")

    run(scenario())
    assert len(history.requests) == 1  # one attempt, then the conversation is marked unsaveable


def test_the_queue_is_bounded_and_the_dropped_writes_are_recorded_with_the_conversation():
    history = FakeHistoryBackend()
    gate = asyncio.Event()
    inner = history.client()
    real = inner.request

    async def slow(method, path, token, body=None):
        await gate.wait()  # the Backend is slow: writes pile up behind it
        return await real(method, path, token, body)

    inner.request = slow
    recorder = HistoryRecorder(inner, queue_size=3)

    async def scenario():
        recorder.session_started("s1", TOKEN, None)
        for i in range(10):
            recorder.message("s1", "user", f"m{i}", recorder.next_turn("s1"))  # never blocks, however slow the Backend is
        recorder.session_ended("s1")
        gate.set()
        await asyncio.gather(*recorder._tasks)

    run(scenario())
    assert history.only["final"]["metadata"]["unsaved_writes"] >= 6
    assert len(history.saved()) <= 4


# ------------------------------------------------------------------ summaries

def test_a_summary_is_generated_from_the_saved_transcript_and_stored_separately():
    history = FakeHistoryBackend()
    seen = {}

    async def summarizer(instruction, text):
        seen["text"] = text
        return '```json\n{"summary": "Caller asked for help.", "outcome": "resolved"}\n```'

    recorder = HistoryRecorder(history.client(), summarizer=summarizer)

    async def scenario():
        recorder.session_started("s1", TOKEN, None)
        t = recorder.next_turn("s1")
        recorder.message("s1", "user", "I need help", t)
        recorder.message("s1", "assistant", "Sure.", t)
        recorder.session_ended("s1")
        await asyncio.gather(*recorder._tasks)

    run(scenario())
    assert "user: I need help" in seen["text"] and "assistant: Sure." in seen["text"]
    assert history.only["summary_body"] == {"summary": "Caller asked for help.", "outcome": "resolved"}


@pytest.mark.parametrize("reply", ["not json at all", '{"summary": ""}', '{"outcome": "resolved"}', "[1, 2]"])
def test_unusable_summaries_are_dropped_and_the_transcript_stays(reply):
    history = FakeHistoryBackend()

    async def summarizer(instruction, text):
        return reply

    recorder = HistoryRecorder(history.client(), summarizer=summarizer)

    async def scenario():
        recorder.session_started("s1", TOKEN, None)
        t = recorder.next_turn("s1")
        recorder.message("s1", "user", "hi", t)
        recorder.message("s1", "assistant", "hello", t)
        recorder.session_ended("s1")
        await asyncio.gather(*recorder._tasks)

    run(scenario())
    assert "summary_body" not in history.only and history.only["status"] == "completed" and len(history.saved()) == 2


def test_a_failing_summarizer_never_loses_the_transcript():
    history = FakeHistoryBackend()

    async def summarizer(instruction, text):
        raise RuntimeError("model down")

    recorder = HistoryRecorder(history.client(), summarizer=summarizer)

    async def scenario():
        recorder.session_started("s1", TOKEN, None)
        t = recorder.next_turn("s1")
        recorder.message("s1", "user", "hi", t)
        recorder.message("s1", "assistant", "hello", t)
        recorder.session_ended("s1")
        await asyncio.gather(*recorder._tasks)

    run(scenario())
    assert history.only["status"] == "completed" and len(history.saved()) == 2


def test_parse_summary_never_invents_an_outcome():
    assert parse_summary('{"summary": "ok", "outcome": "unknown"}') == {"summary": "ok"}
    assert parse_summary('{"summary": "ok", "outcome": "SOLVED!!"}') == {"summary": "ok"}
    assert parse_summary('{"summary": "ok", "outcome": "Escalated"}') == {"summary": "ok", "outcome": "escalated"}


def test_summaries_are_off_unless_enabled():
    history = FakeHistoryBackend()
    app, _ = make_app(history)
    assert app.state.chat_service.history._summarizer is None
    on, _ = make_app(history, history_summary_enabled=True)
    assert on.state.chat_service.history._summarizer is not None
