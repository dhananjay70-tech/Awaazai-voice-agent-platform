"""Phone calls over Plivo's audio stream: audio conversion, protocol parsing, TTS telephony output and the call session.

Everything is offline: the Backend, STT, model and TTS are fakes, and the "phone" is a scripted WebSocket. These are MOCK tests;
they prove how our adapter behaves given Plivo's documented message formats, not that a real Plivo call works (that needs the
manual smoke test described in the README).
"""

import asyncio
import base64
import json
import logging
import struct

import httpx
import pytest

from app.main import create_app
from app.telephony import plivo_protocol as proto
from app.telephony import twilio_protocol as tw_proto
from app.telephony.backend import ClaimedCall, TelephonyBackend
from app.telephony.g711 import PcmToMulaw, mulaw_to_pcm16, pcm16_to_mulaw
from app.tts.deepgram import DeepgramTtsProvider
from app.tts.sarvam import SarvamTtsProvider
from tests.asgi_client import WsCall
from tests.conftest import FakeProvider, make_settings
from tests.stt_fakes import FakeSTTProvider, FakeSTTSession, final, partial
from tests.test_history import FakeHistoryBackend
from tests.test_tools import FakeToolsBackend, run
from tests.tts_fakes import FakeTTSProvider

SECRET = "t" * 40
TOKEN = "A" * 43
CALL = "11111111-2222-3333-4444-555555555555"
USER_TOKEN = "owner-jwt-for-this-call"
AGENT_ID = "9f0c2d6e-8a8c-4f64-9d57-111111111111"


# ================================================================== G.711

def test_mulaw_known_values():
    assert mulaw_to_pcm16(b"\xff") == struct.pack("<h", 0)  # digital silence
    assert struct.unpack("<h", mulaw_to_pcm16(b"\x00"))[0] == -32124 and struct.unpack("<h", mulaw_to_pcm16(b"\x80"))[0] == 32124
    assert pcm16_to_mulaw(struct.pack("<h", 0)) == b"\xff"
    assert len(mulaw_to_pcm16(bytes(160))) == 320 and len(pcm16_to_mulaw(bytes(320))) == 160


def test_every_mulaw_byte_survives_a_round_trip_and_pcm_stays_within_the_codec_error():
    for value in range(256):
        pcm = mulaw_to_pcm16(bytes([value]))
        back = pcm16_to_mulaw(pcm)
        assert mulaw_to_pcm16(back) == pcm  # decode(encode(decode(x))) == decode(x): the codec is idempotent
    for sample in (-32768, -20000, -1000, -50, -1, 0, 1, 50, 1000, 20000, 32767):
        restored = struct.unpack("<h", mulaw_to_pcm16(pcm16_to_mulaw(struct.pack("<h", sample))))[0]
        assert abs(restored - sample) <= max(40, abs(sample) * 0.07)  # mu-law is logarithmic: error grows with level


def test_pcm_must_be_whole_samples():
    with pytest.raises(ValueError):
        pcm16_to_mulaw(b"\x00")


def test_streaming_conversion_carries_a_split_sample():
    pcm = struct.pack("<4h", 100, -200, 3000, -4000)
    expected = pcm16_to_mulaw(pcm)
    conv = PcmToMulaw()
    out = b"".join(conv.feed(pcm[i:i + 3]) for i in range(0, len(pcm), 3)) + conv.flush()  # odd-sized chunks
    assert out == expected


def test_streaming_conversion_skips_a_wav_header_but_not_raw_audio():
    pcm = struct.pack("<3h", 500, -500, 7000)
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16) + b"data" + struct.pack("<I", len(pcm))
    assert len(header) == 44
    conv = PcmToMulaw()
    assert conv.feed(header[:20]) + conv.feed(header[20:] + pcm) == pcm16_to_mulaw(pcm)  # header split across chunks
    raw = PcmToMulaw()
    assert raw.feed(pcm + pcm) == pcm16_to_mulaw(pcm + pcm)
    with pytest.raises(ValueError):
        PcmToMulaw().feed(b"RIFF" + b"x" * 5000)


# ================================================================== Plivo messages

def start_msg(call=CALL, stream="stream-1", encoding="audio/x-mulaw", rate=8000):
    return json.dumps({"event": "start", "sequenceNumber": 1, "start": {"callId": call, "streamId": stream, "accountId": "MA1", "tracks": ["inbound"], "mediaFormat": {"encoding": encoding, "sampleRate": rate}}})


def media_msg(audio=b"\xff" * 160, track="inbound"):
    return json.dumps({"event": "media", "sequenceNumber": 2, "streamId": "stream-1", "media": {"track": track, "chunk": 1, "timestamp": "1", "payload": base64.b64encode(audio).decode()}})


def test_parse_start_media_and_other_events():
    assert proto.parse(start_msg()) == proto.Start(CALL, "stream-1", "audio/x-mulaw", 8000)
    assert proto.parse(media_msg(b"\x01\x02")) == proto.Media(b"\x01\x02", "inbound")
    assert proto.parse('{"event":"dtmf","dtmf":{"digit":"5"}}') == proto.Other("dtmf")
    assert proto.parse('{"event":"playedStream","name":"turn-1"}') == proto.Other("playedStream")


@pytest.mark.parametrize("raw", [
    "not json", "[]", '{"event": 5}', '{"event":"start"}', '{"event":"start","start":{"callId":"","streamId":"s"}}', '{"event":"start","start":{"streamId":"s"}}',
    '{"event":"media","media":{}}', '{"event":"media","media":{"payload":"***not-base64***"}}', pytest.param("x" * (70 * 1024), id="oversized"),
])
def test_unreadable_messages_parse_to_none_instead_of_raising(raw):
    assert proto.parse(raw) is None


def test_outgoing_messages_match_the_documented_shapes():
    assert json.loads(proto.play_audio(b"\x01\x02\x03")) == {"event": "playAudio", "media": {"contentType": "audio/x-mulaw", "sampleRate": 8000, "payload": "AQID"}}
    assert json.loads(proto.clear_audio("s1")) == {"event": "clearAudio", "streamId": "s1"}
    assert json.loads(proto.checkpoint("s1", "turn-1")) == {"event": "checkpoint", "streamId": "s1", "name": "turn-1"}


# ================================================================== TTS telephony output

def collect(async_gen):
    async def go():
        return [chunk async for chunk in async_gen]
    return run(go())


def with_transport(provider, handler):
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return provider


def test_deepgram_asks_for_8khz_mulaw_without_a_container():
    seen = {}

    def handler(request):
        seen["params"], seen["body"] = dict(request.url.params), json.loads(request.content)
        return httpx.Response(200, content=b"\x7f\x7f\x7f", headers={"content-type": "audio/mulaw;rate=8000"})

    provider = with_transport(DeepgramTtsProvider(api_key="k", default_voice="aura-2-thalia-en", url="https://api.deepgram.com/v1/speak", bit_rate=48000, timeout_seconds=5), handler)
    assert b"".join(collect(provider.stream_telephony(text="hello", voice="aura-2-thalia-en"))) == b"\x7f\x7f\x7f"
    assert seen["params"] == {"model": "aura-2-thalia-en", "encoding": "mulaw", "sample_rate": "8000", "container": "none"} and seen["body"] == {"text": "hello"}


def sarvam(handler):
    return with_transport(SarvamTtsProvider(
        api_key="k", url="https://api.sarvam.ai/text-to-speech/stream", model="bulbul:v4-flash", language_codes={"english": "en-IN", "hindi": "hi-IN", "hinglish": "hi-IN"},
        default_speakers={"english": "a", "hindi": "b", "hinglish": "c"}, sample_rate=24000, bitrate="128k", timeout_seconds=5), handler)


def test_sarvam_telephony_requests_8khz_linear16_and_returns_mulaw_with_or_without_a_wav_header():
    pcm = struct.pack("<4h", 100, -100, 2000, -2000)
    wav = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16) + b"data" + struct.pack("<I", len(pcm)) + pcm
    seen = []
    for payload in (pcm, wav):
        def handler(request, payload=payload):
            seen.append(json.loads(request.content))
            return httpx.Response(200, content=payload, headers={"content-type": "audio/wav"})

        out = b"".join(collect(sarvam(handler).stream_telephony(text="नमस्ते", voice="c", language="hinglish")))
        assert out == pcm16_to_mulaw(pcm)
    assert seen[0]["output_audio_codec"] == "linear16" and seen[0]["speech_sample_rate"] == 8000 and seen[0]["language_code"] == "hi-IN" and seen[0]["text"] == "नमस्ते"


def test_the_web_path_still_asks_for_mp3():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=b"ID3", headers={"content-type": "audio/mpeg"})

    collect(sarvam(handler).stream(text="hi", voice="a", language="english"))
    assert seen["output_audio_codec"] == "mp3"


# ================================================================== the call session

class PhoneTTS(FakeTTSProvider):
    """A fake TTS provider with phone output (the bytes stand in for mu-law)."""

    stream_telephony = FakeTTSProvider.stream


class FakeBackend(TelephonyBackend):
    def __init__(self, claim=None):
        super().__init__("https://backend.test", SECRET)
        self._claim = claim if claim is not False else None
        self.claims: list[tuple[str, str]] = []
        self.events: list[tuple[str, str, str | None]] = []

    async def claim(self, token, call_uuid):
        self.claims.append((token, call_uuid))
        return self._claim

    async def event(self, call_uuid, event, reason=None):
        self.events.append((call_uuid, event, reason))


def claimed(**over):
    values = dict(session_id="sess-phone-1", agent_id=AGENT_ID, system_prompt="You are the Acme phone agent.", language="english", voice=None, user_token=USER_TOKEN, max_seconds=600)
    values.update(over)
    return ClaimedCall(**values)


def make(claim=None, stt=None, tts=None, model=None, backend=None, **settings):
    backend = backend if backend is not None else FakeBackend(claim if claim is not None else claimed())
    stt = stt or FakeSTTProvider(on_chunk={1: [final("what are your opening hours", speech_final=True)]})
    tts = tts or PhoneTTS([b"\x01\x02\x03\x04", b"\x05\x06"])
    model = model or FakeProvider(chunks=["We open at ", "nine. ", "Anything else?"])
    history = FakeHistoryBackend()
    app = create_app(
        make_settings(telephony_internal_secret=SECRET, telephony_start_timeout_seconds=1.0, **settings), llm_provider=model, stt_provider=stt, tts_provider=tts,
        tools_client=FakeToolsBackend(tools=[]).client(), telephony_backend=backend, history_client=history.client(),
    )
    return app, backend, stt, tts, model, history


async def open_call(app, token=TOKEN, start=True, **start_kwargs):
    call = WsCall(app, path=f"/telephony/plivo/stream?token={token}")
    assert await call.wait_accepted()
    if start:
        call.send_text(start_msg(**start_kwargs))
    return call


async def read_until(call, predicate, limit=60):
    """Messages Plivo would receive, until `predicate(message)` is true. Returns all messages read."""
    seen = []
    for _ in range(limit):
        message = await call.next_event()
        if message is None:
            break
        seen.append(message)
        if predicate(message):
            break
    return seen


async def settle(app):
    await asyncio.sleep(0.05)
    assert app.state.telephony.active_calls == 0


def test_a_call_runs_the_whole_pipeline_and_answers_in_phone_audio():
    app, backend, stt, tts, model, history = make()

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())  # the first 20 ms of the caller's speech: the fake STT then reports a finished utterance
        messages = await read_until(call, lambda m: m.get("event") == "checkpoint")
        call.disconnect()
        await call.finished()
        await settle(app)
        return messages

    messages = run(scenario())
    plays = [m for m in messages if m["event"] == "playAudio"]
    assert plays and all(m["media"]["contentType"] == "audio/x-mulaw" and m["media"]["sampleRate"] == 8000 for m in plays)
    audio = b"".join(base64.b64decode(m["media"]["payload"]) for m in plays)
    assert audio == (b"\x01\x02\x03\x04" + b"\x05\x06") * len(tts.calls)  # every sentence's audio, in order, unmodified
    assert messages[-1] == {"event": "checkpoint", "streamId": "stream-1", "name": "turn-1"}
    assert backend.claims == [(TOKEN, CALL)]
    assert backend.events == [(CALL, "ended", None)]
    assert stt.opened[0][1].sample_rate == 8000 and stt.opened[0][1].encoding == "linear16"  # the STT got 8 kHz linear16
    assert stt.last.audio[0] == mulaw_to_pcm16(b"\xff" * 160) and stt.last.closed
    assert " ".join(t for t, _ in tts.calls).startswith("We open at nine.")
    assert model.calls[0][0].count("Acme phone agent") >= 1  # the agent's own prompt reached the model
    assert tts.calls and tts.calls[0][1] == "aura-2-thalia-en"  # default voice


def test_the_conversation_is_remembered_recorded_for_the_owner_and_closed_when_the_call_ends():
    app, backend, stt, tts, model, history = make()
    store = app.state.chat_service._store

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())
        await read_until(call, lambda m: m.get("event") == "checkpoint")
        session = store.get("sess-phone-1")
        remembered = [m.text for m in session.messages()]
        bound = (session.agent_id, session.knowledge_token, session.system_prompt)
        call.disconnect()
        await call.finished()
        await settle(app)
        return remembered, bound

    remembered, bound = run(scenario())
    assert remembered == ["what are your opening hours", "We open at nine. Anything else?"]
    assert bound == (AGENT_ID, USER_TOKEN, "You are the Acme phone agent.")  # the owner's token, from the claim, not from the caller
    assert store.get("sess-phone-1") is None  # ended
    assert history.requests and history.requests[0].headers["authorization"] == f"Bearer {USER_TOKEN}"  # the call shows up in Conversations
    assert history.only["session_id"] == "sess-phone-1" and history.only["status"] == "completed"


@pytest.mark.parametrize("token", ["short", "has spaces in it which is not a token!!", "", "x" * 300])
def test_the_handshake_is_refused_without_a_well_formed_token(token):
    app, backend, *_ = make()

    async def scenario():
        call = WsCall(app, path=f"/telephony/plivo/stream?token={token}")
        return await call.wait_accepted()

    assert run(scenario()) is False and backend.claims == []


def test_the_handshake_is_refused_when_telephony_is_not_configured():
    app = create_app(make_settings(), llm_provider=FakeProvider(), stt_provider=FakeSTTProvider(), tts_provider=PhoneTTS(), tools_client=FakeToolsBackend(tools=[]).client())

    async def scenario():
        return await WsCall(app, path=f"/telephony/plivo/stream?token={TOKEN}").wait_accepted()

    assert run(scenario()) is False


def test_a_token_the_backend_does_not_recognise_ends_the_call_before_any_audio_is_processed():
    app, backend, stt, tts, model, history = make(backend=FakeBackend(False))

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())
        assert await call.next_event() is None
        await call.finished()
        await settle(app)
        return call

    call = run(scenario())
    assert call.close_code == 1008 and backend.claims == [(TOKEN, CALL)]
    assert stt.opened == [] and tts.calls == [] and model.calls == [] and backend.events == [] and history.requests == []


def test_the_first_message_must_be_a_start_event_in_time():
    app, backend, *_ = make()

    async def garbage():
        call = await open_call(app, start=False)
        call.send_text("this is not json")
        assert await call.next_event() is None
        await call.finished()
        await settle(app)

    run(garbage())
    assert backend.claims == []
    app2, backend2, *_ = make()

    async def silent():
        call = await open_call(app2, start=False)  # connects and says nothing
        assert await call.next_event() is None
        await call.finished()
        await settle(app2)

    run(silent())
    assert backend2.claims == []


def test_audio_in_another_format_is_refused_before_the_token_is_spent():
    app, backend, *_ = make()

    async def scenario():
        call = await open_call(app, encoding="audio/x-l16", rate=16000)
        assert await call.next_event() is None
        await call.finished()
        await settle(app)
        return call

    call = run(scenario())
    assert call.close_code == 1003 and backend.claims == [] and backend.events == [(CALL, "error", "unsupported_format")]


def test_calls_beyond_the_capacity_are_turned_away():
    app, backend, *_ = make(telephony_max_concurrent_calls=1)

    async def scenario():
        first = await open_call(app)
        await asyncio.sleep(0.05)
        assert app.state.telephony.active_calls == 1
        second = await open_call(app, start=True, call="22222222-0000-0000-0000-000000000000")
        assert await second.next_event() is None
        await second.finished()
        first.disconnect()
        await first.finished()
        await settle(app)
        return second

    second = run(scenario())
    assert second.close_code == 1013 and ("22222222-0000-0000-0000-000000000000", "error", "capacity") in backend.events


def test_the_caller_interrupting_stops_the_reply_and_clears_buffered_audio():
    gate = asyncio.Event()  # the TTS never finishes the first sentence: the agent is "still talking"
    tts = PhoneTTS([b"\x01\x02", b"\x03\x04"], hang_after=1)
    stt = FakeSTTProvider(on_chunk={1: [final("tell me a long story", speech_final=True)], 3: [partial("actually wait")]})
    app, backend, _, _, model, _ = make(stt=stt, tts=tts)
    store = app.state.chat_service._store

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())
        before = await read_until(call, lambda m: m.get("event") == "playAudio")
        call.send_text(media_msg())
        call.send_text(media_msg())  # third chunk: the STT reports the caller speaking over the agent
        after = await read_until(call, lambda m: m.get("event") == "clearAudio")
        remembered = [m.text for m in store.get("sess-phone-1").messages()]
        call.disconnect()
        await call.finished()
        await settle(app)
        return before, after, remembered

    before, after, remembered = run(scenario())
    assert after[-1] == {"event": "clearAudio", "streamId": "stream-1"}
    assert tts.cancelled is True and tts.in_flight == 0  # the speech request was abandoned, not left running
    assert remembered == []  # a reply that was cut off is not committed to the conversation as if it had been said
    assert [m for m in after if m["event"] == "checkpoint"] == []


def test_hanging_up_in_the_middle_of_a_reply_cleans_everything_up():
    tts = PhoneTTS([b"\x01\x02"], hang_after=1)
    app, backend, stt, _, model, history = make(tts=tts)
    store = app.state.chat_service._store

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())
        await read_until(call, lambda m: m.get("event") == "playAudio")
        call.disconnect()
        await call.finished()
        await settle(app)

    run(scenario())
    assert tts.cancelled and tts.in_flight == 0 and stt.last.closed
    assert store.get("sess-phone-1") is None and backend.events == [(CALL, "ended", None)]


def test_a_speech_recognition_failure_ends_the_call_and_reports_it():
    stt = FakeSTTProvider(on_chunk={1: []}, error_at_chunk=2, error=__import__("app.errors", fromlist=["SttProviderError"]).SttProviderError())
    app, backend, *_ = make(stt=stt)

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())
        call.send_text(media_msg())
        assert await call.next_event() is None
        await call.finished()
        await settle(app)

    run(scenario())
    assert backend.events and backend.events[0][1] == "error" and backend.events[0][2]
    assert app.state.chat_service._store.get("sess-phone-1") is None and stt.last.closed


def test_a_call_without_speech_recognition_configured_ends_with_that_exact_reason():
    backend = FakeBackend(claimed())
    app = create_app(make_settings(telephony_internal_secret=SECRET, telephony_start_timeout_seconds=1.0), llm_provider=FakeProvider(), stt_provider=None, tts_provider=PhoneTTS(),
                     tools_client=FakeToolsBackend(tools=[]).client(), telephony_backend=backend)

    async def scenario():
        call = await open_call(app)
        assert await call.next_event() is None
        await call.finished()
        await settle(app)

    run(scenario())
    assert backend.events == [(CALL, "error", "stt_not_configured")]


def test_speech_synthesis_failing_does_not_drop_the_call():
    from app.errors import TtsProviderError

    tts = PhoneTTS([b"\x01"], error=TtsProviderError(), error_after=0)
    app, backend, stt, _, model, _ = make(tts=tts)

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())
        messages = await read_until(call, lambda m: m.get("event") == "checkpoint")
        call.disconnect()
        await call.finished()
        await settle(app)
        return messages

    messages = run(scenario())
    assert not [m for m in messages if m["event"] == "playAudio"] and messages[-1]["event"] == "checkpoint"  # no sound, but the call lives
    assert backend.events == [(CALL, "ended", None)]


def test_a_call_is_cut_off_at_its_maximum_duration():
    app, backend, *_ = make(claim=claimed(max_seconds=1), stt=FakeSTTProvider())

    async def scenario():
        call = await open_call(app)
        assert await call.next_event() is None
        await call.finished()
        await settle(app)

    run(scenario())
    assert backend.events == [(CALL, "error", "max_duration")]


def test_non_speech_events_and_other_tracks_are_ignored():
    stt = FakeSTTProvider()
    app, backend, *_ = make(stt=stt)

    async def scenario():
        call = await open_call(app)
        call.send_text('{"event":"dtmf","dtmf":{"digit":"5"}}')
        call.send_text(media_msg(track="outbound"))
        call.send_text("garbage that is not json")
        call.send_text(media_msg())
        await asyncio.sleep(0.1)
        call.disconnect()
        await call.finished()
        await settle(app)

    run(scenario())
    assert len(stt.last.audio) == 1  # only the real inbound media reached the recogniser


def test_logs_never_contain_the_token_the_transcript_or_the_reply(caplog):
    caplog.set_level(logging.DEBUG)
    app, backend, *_ = make()

    async def scenario():
        call = await open_call(app)
        call.send_text(media_msg())
        await read_until(call, lambda m: m.get("event") == "checkpoint")
        call.disconnect()
        await call.finished()
        await settle(app)

    run(scenario())
    text = caplog.text
    for secret in (TOKEN, USER_TOKEN, SECRET, "opening hours", "We open at nine"):
        assert secret not in text


# ================================================================== talking to the Backend

def test_claim_and_event_requests_carry_the_shared_secret_and_nothing_else_is_trusted():
    seen = []

    def handler(request):
        seen.append((request.url.path, request.headers.get("x-telephony-secret"), json.loads(request.content)))
        if request.url.path.endswith("/internal/claim"):
            return httpx.Response(200, json={"session_id": "s", "agent_id": "a", "system_prompt": "p", "language": "hindi", "voice": None, "user_token": "u", "max_seconds": 300})
        return httpx.Response(204)

    backend = TelephonyBackend("https://backend.test/", SECRET, transport=httpx.MockTransport(handler))

    async def go():
        claim = await backend.claim(TOKEN, CALL)
        await backend.event(CALL, "ended")
        await backend.aclose()
        return claim

    claim = run(go())
    assert claim.language == "hindi" and claim.max_seconds == 300
    assert seen[0] == ("/api/v1/telephony/internal/claim", SECRET, {"token": TOKEN, "call_uuid": CALL})
    assert seen[1][0] == f"/api/v1/telephony/internal/calls/{CALL}/event" and seen[1][1] == SECRET


@pytest.mark.parametrize("response", [httpx.Response(404, json={}), httpx.Response(403, json={}), httpx.Response(500), httpx.Response(200, json={"oops": 1}), httpx.Response(200, text="<html>")])
def test_a_refused_or_broken_claim_is_none_never_an_exception(response):
    backend = TelephonyBackend("https://backend.test", SECRET, transport=httpx.MockTransport(lambda r: response))
    assert run(backend.claim(TOKEN, CALL)) is None


def test_an_unreachable_backend_means_no_call():
    def boom(request):
        raise httpx.ConnectError("down")

    backend = TelephonyBackend("https://backend.test", SECRET, transport=httpx.MockTransport(boom))
    assert run(backend.claim(TOKEN, CALL)) is None
    run(backend.event(CALL, "ended"))  # best effort: must not raise
    assert TelephonyBackend(None, SECRET).configured is False and TelephonyBackend("https://b", None).configured is False
    assert run(TelephonyBackend(None, None).claim(TOKEN, CALL)) is None


# ================================================================== Twilio Media Streams

def test_twilio_protocol_parse_and_build():
    assert tw_proto.parse('{"event":"connected","protocol":"Call"}') == tw_proto.Other("connected")
    start = tw_proto.parse(json.dumps({
        "event": "start",
        "start": {
            "callSid": "CA123",
            "streamSid": "MZ123",
            "customParameters": {"token": TOKEN},
            "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000},
        },
    }))
    assert start == tw_proto.Start("CA123", "MZ123", "audio/x-mulaw", 8000, token=TOKEN)
    assert json.loads(tw_proto.play_audio(b"\x01\x02", "MZ123")) == {
        "event": "media", "streamSid": "MZ123", "media": {"payload": "AQI="},
    }
    assert json.loads(tw_proto.clear_audio("MZ123")) == {"event": "clear", "streamSid": "MZ123"}
    assert json.loads(tw_proto.checkpoint("MZ123", "turn-1")) == {"event": "mark", "streamSid": "MZ123", "mark": {"name": "turn-1"}}


def test_twilio_websocket_call_uses_custom_parameter_token_and_streams_audio():
    class TwilioFakeBackend(FakeBackend):
        async def claim(self, token, call_uuid, provider=None):
            self.claims.append((token, call_uuid, provider))
            return self._claim

        async def event(self, call_uuid, event, reason=None, provider=None):
            self.events.append((call_uuid, event, reason, provider))

    backend = TwilioFakeBackend(claimed())
    app, *_ = make(backend=backend)

    async def scenario():
        call = WsCall(app, path="/telephony/twilio/stream")
        assert await call.wait_accepted()
        call.send_text('{"event":"connected","protocol":"Call","version":"1.0.0"}')
        call.send_text(json.dumps({
            "event": "start",
            "start": {
                "callSid": "CA999",
                "streamSid": "MZ999",
                "customParameters": {"token": TOKEN},
                "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000},
            },
        }))
        call.send_text(json.dumps({
            "event": "media",
            "media": {"track": "inbound", "payload": base64.b64encode(b"\xff" * 160).decode()},
        }))
        messages = await read_until(call, lambda m: m.get("event") == "mark")
        call.send_text('{"event":"stop"}')
        await call.finished()
        await settle(app)
        return messages

    messages = run(scenario())
    assert any(m["event"] == "media" and m["streamSid"] == "MZ999" for m in messages)
    assert messages[-1] == {"event": "mark", "streamSid": "MZ999", "mark": {"name": "turn-1"}}
    assert backend.claims == [(TOKEN, "CA999", "twilio")]
    assert backend.events == [("CA999", "ended", None, "twilio")]
