"""One phone call over Plivo's audio-stream WebSocket, run through the SAME core pipeline as the browser voice WebSocket.

    Plivo mu-law 8 kHz --(g711)--> linear16 8 kHz --> STT provider --> utterances
    utterance --> ChatService.stream (session history, the agent's prompt, knowledge retrieval, enabled tools) --> sentences
    sentence --> TtsService.prepare_telephony (8 kHz mu-law) --> playAudio messages --> Plivo

Nothing here changes the browser path (`/voice/stream`); this is a separate adapter over the same services. Security: the socket
is accepted only with a well-formed token, and the call is real only if the Backend accepts that token (single use, issued after
Plivo's signature was verified). The agent, prompt, language and the owner's token all come from that claim, never from the
caller. Transcripts, audio, tokens and provider messages are never logged.

Barge-in: speech detected while the agent is talking cancels the reply being generated/spoken and tells Plivo to drop audio it
has buffered (`clearAudio`). Cleanup: whatever ends the call (hang-up, error, timeout, capacity), the reply task and STT session
are cancelled/closed, the conversation session is ended (which finalizes its history and runs call-ended workflows) and the
Backend is told.
"""

import asyncio
import logging
import re
import time
import traceback
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from app import session_providers
from app.chat_service import ChatService
from app.config import Settings
from app.errors import AppError, SttNotConfiguredError, SttProviderError
from app.stt.base import AudioFormat
from app.stt.service import SttStreamService
from app.streaming import TokenEvent
from app.telephony import plivo_protocol, twilio_protocol
from app.telephony.backend import ClaimedCall, TelephonyBackend
from app.telephony.g711 import mulaw_to_pcm16
from app.tts.service import TtsService
from app.voice.sentences import SentenceChunker

logger = logging.getLogger(__name__)
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,200}$")

WS_POLICY_VIOLATION = 1008
WS_UNSUPPORTED = 1003
WS_TRY_AGAIN = 1013
WS_INTERNAL = 1011


@dataclass
class _Call:
    ws: WebSocket
    proto: Any
    start: Any
    claim: ClaimedCall
    started: float
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    turn: asyncio.Task | None = None
    pending: list[str] = field(default_factory=list)
    turns: int = 0
    interrupts: int = 0
    audio_in_bytes: int = 0
    audio_out_bytes: int = 0


class TelephonySessions:
    def __init__(self, settings: Settings, chat: ChatService, stt: SttStreamService, tts: TtsService, backend: TelephonyBackend,
                 clock=time.monotonic, integrations=None) -> None:
        self._s, self._chat, self._stt, self._tts, self._backend, self._clock = settings, chat, stt, tts, backend, clock
        self._integrations = integrations  # RuntimeIntegrationsClient | None: the caller's own provider keys
        self._active = 0

    @property
    def enabled(self) -> bool:
        return self._backend.configured

    @property
    def active_calls(self) -> int:
        return self._active

    # ------------------------------------------------------------------ the call

    async def run(self, ws: WebSocket, token: str | None = None, provider: str = "plivo") -> None:
        proto = twilio_protocol if provider == "twilio" else plivo_protocol
        await ws.accept()
        call: _Call | None = None
        call_uuid: str | None = None
        outcome, reason = "ended", None
        stt_session = None
        try:
            start = await self._read_start(ws, proto)
            call_uuid = start.call_id
            effective_token = token or getattr(start, "token", None) or ""
            if not _TOKEN_RE.match(effective_token):
                await ws.close(code=WS_POLICY_VIOLATION)
                call_uuid = None
                return
            if self._active >= self._s.telephony_max_concurrent_calls:
                outcome, reason = "error", "capacity"  # reported once, by _finish
                await ws.close(code=WS_TRY_AGAIN)
                return
            if start.encoding != proto.CONTENT_TYPE or start.sample_rate != proto.SAMPLE_RATE:
                outcome, reason = "error", "unsupported_format"
                await ws.close(code=WS_UNSUPPORTED)
                return
            if provider == "plivo":
                claim = await self._backend.claim(effective_token, call_uuid)
            else:
                claim = await self._backend.claim(effective_token, call_uuid, provider=provider)
            if claim is None:
                await ws.close(code=WS_POLICY_VIOLATION)  # not a call the Backend knows about (or the token was already used)
                call_uuid = None  # nothing to report: this connection owns no call
                return
            self._active += 1
            call = _Call(ws, proto, start, claim, self._clock())
            try:
                stt_session = await self._open_conversation(call)
                await self._pump(call, stt_session)
            finally:
                self._active -= 1
        except WebSocketDisconnect:
            pass  # the caller hung up (or provider closed the stream): the normal end
        except TimeoutError:
            outcome, reason = "error", "start_timeout" if call is None else "max_duration"
        except AppError as exc:
            outcome, reason = "error", exc.code
            logger.warning("phone call failed: code=%s", exc.code)
        except Exception as exc:
            outcome, reason = "error", "internal_error"
            logger.error("phone call crashed: %s\n%s", type(exc).__name__, "".join(traceback.format_tb(exc.__traceback__)))
        finally:
            await self._finish(ws, call, stt_session, call_uuid, outcome, reason, provider)

    async def _read_start(self, ws: WebSocket, proto: Any):
        async with asyncio.timeout(self._s.telephony_start_timeout_seconds):
            while True:
                event = proto.parse(await ws.receive_text())
                if isinstance(event, proto.Start):
                    return event
                if isinstance(event, proto.Other) and event.event == "connected":
                    continue
                if event is None:
                    raise AppError("The first message was not a telephony start event.")

    async def _open_conversation(self, call: _Call):
        c = call.claim
        store = self._chat._store
        voice = c.voice if c.voice and c.voice in self._s.tts_allowed_voices else None
        session = store.bind_session(c.session_id, system_prompt=c.system_prompt, language=c.language, voice=voice, agent_id=c.agent_id, knowledge_token=c.user_token)
        if self._chat.call_events is not None:
            self._chat.call_events.session_started(c.session_id, session)
        if self._chat.history is not None:
            self._chat.history.session_started(c.session_id, c.user_token, c.agent_id)  # the call appears in Conversations
        if self._integrations is not None and c.user_token:
            overrides = await self._integrations.overrides(c.user_token)  # the number owner's own provider keys
            if overrides:
                session.provider_overrides = overrides
        provider = session_providers.stt_for(session, self._stt.provider, self._s)
        if provider is None:
            raise SttNotConfiguredError()
        return await provider.open(language=c.language, audio=AudioFormat("linear16", call.proto.SAMPLE_RATE, 1))

    async def _pump(self, call: _Call, stt_session) -> None:
        reader = asyncio.create_task(self._read_audio(call, stt_session), name="phone-audio-in")
        listener = asyncio.create_task(self._listen(call, stt_session), name="phone-transcripts")
        tasks = (reader, listener)
        try:
            async with asyncio.timeout(call.claim.max_seconds):
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()  # re-raises WebSocketDisconnect / provider errors
        finally:
            for task in (*tasks, call.turn):
                if task is not None:
                    task.cancel()
            await asyncio.gather(*(t for t in (*tasks, call.turn) if t is not None), return_exceptions=True)

    async def _finish(self, ws: WebSocket, call: _Call | None, stt_session, call_uuid: str | None, outcome: str, reason: str | None, provider: str = "plivo") -> None:
        if stt_session is not None:
            try:
                await stt_session.aclose()
            except Exception:
                logger.debug("closing the STT session failed", exc_info=False)
        if call is not None:
            self._chat._store.end_session(call.claim.session_id)  # finalizes the conversation and runs call-ended workflows
            logger.info(
                "phone call finished: outcome=%s reason=%s turns=%d interrupts=%d in_bytes=%d out_bytes=%d seconds=%.0f",
                outcome, reason or "-", call.turns, call.interrupts, call.audio_in_bytes, call.audio_out_bytes, self._clock() - call.started,
            )
        if call_uuid is not None:
            if provider == "plivo":
                await self._backend.event(call_uuid, outcome, reason)
            else:
                await self._backend.event(call_uuid, outcome, reason, provider=provider)
        try:
            await ws.close()
        except Exception:  # already closed by us or by provider
            pass

    async def aclose(self) -> None:
        await self._backend.aclose()

    # ------------------------------------------------------------------ audio in -> transcripts

    async def _read_audio(self, call: _Call, stt_session) -> None:
        proto = call.proto
        while True:
            event = proto.parse(await call.ws.receive_text())
            if isinstance(event, proto.Other) and event.event == "stop":
                return
            if isinstance(event, proto.Media) and event.track in (None, "inbound") and event.audio:
                call.audio_in_bytes += len(event.audio)
                await stt_session.send_audio(mulaw_to_pcm16(event.audio))  # awaiting gives natural backpressure

    async def _listen(self, call: _Call, stt_session) -> None:
        async for event in stt_session.events():
            text = event.text.strip()
            if not text:
                continue
            if call.turn is not None and not call.turn.done():
                await self._interrupt(call)  # the caller is speaking over the agent
            if event.kind == "final":
                call.pending.append(text)
                if event.speech_final:
                    utterance, call.pending = " ".join(call.pending), []
                    call.turn = asyncio.create_task(self._respond(call, utterance), name="phone-reply")
        # the STT stream ended on its own: the call cannot continue
        raise SttProviderError()

    async def _interrupt(self, call: _Call) -> None:
        call.interrupts += 1
        task, call.turn = call.turn, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._send(call, call.proto.clear_audio(call.start.stream_id))

    # ------------------------------------------------------------------ reply: model -> speech -> provider

    async def _send(self, call: _Call, message: str) -> None:
        async with call.send_lock:
            await call.ws.send_text(message)

    async def _respond(self, call: _Call, text: str) -> None:
        call.turns += 1
        c = call.claim
        chunker = SentenceChunker(max(20, min(self._s.voice_max_sentence_chars, self._s.tts_max_text_chars)))
        events = self._chat.stream(message=text, session_id=c.session_id, language=c.language, agent_prompt=c.system_prompt)
        try:
            async for event in events:
                if isinstance(event, TokenEvent):
                    for sentence in chunker.feed(event.text):
                        await self._speak(call, sentence)
            for sentence in chunker.flush():
                await self._speak(call, sentence)
            await self._send(call, call.proto.checkpoint(call.start.stream_id, f"turn-{call.turns}"))
        except asyncio.CancelledError:
            raise
        except AppError as exc:
            logger.warning("phone reply failed: code=%s", exc.code)  # the call goes on; the caller can try again
        except WebSocketDisconnect:
            raise
        finally:
            aclose = getattr(events, "aclose", None)
            if aclose is not None:
                try:
                    await aclose()  # releases the session lock and the model slot, also when cancelled by barge-in
                except Exception:
                    logger.debug("closing the reply stream failed", exc_info=False)

    async def _speak(self, call: _Call, sentence: str) -> None:
        c = call.claim
        voice = c.voice if c.voice and c.voice in self._s.tts_allowed_voices else None
        session = self._chat._store.get(c.session_id)
        provider = session_providers.tts_for(session, self._tts.provider, self._s)
        if provider is None:
            return  # no TTS for this call at all: skip speech rather than fail the call
        try:
            audio = self._tts.prepare_for(provider, text=sentence, language=c.language, voice=voice, telephony=True)
            async for chunk in audio:
                for i in range(0, len(chunk), call.proto.MAX_PAYLOAD_BYTES):
                    piece = chunk[i:i + call.proto.MAX_PAYLOAD_BYTES]
                    call.audio_out_bytes += len(piece)
                    await self._send(call, call.proto.play_audio(piece, call.start.stream_id))
        except AppError as exc:
            logger.warning("phone speech failed: code=%s", exc.code)  # skip this sentence; the text reply is still in the history
