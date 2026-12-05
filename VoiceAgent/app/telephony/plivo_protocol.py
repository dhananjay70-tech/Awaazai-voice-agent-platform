"""Plivo's bidirectional audio-stream WebSocket messages (docs: plivo.com/docs/voice-agents/audio-streaming).

Plivo -> us:  {"event":"start","start":{"callId","streamId","mediaFormat":{"encoding","sampleRate"}}}
              {"event":"media","streamId","media":{"track","chunk","timestamp","payload":<base64 audio>}}   (~20 ms each)
              {"event":"dtmf",...}  {"event":"playedStream",...}  {"event":"clearedAudio",...}
Us -> Plivo:  {"event":"playAudio","media":{"contentType":"audio/x-mulaw","sampleRate":8000,"payload":<base64>}}
              {"event":"clearAudio","streamId"}   {"event":"checkpoint","streamId","name"}

The docs do not give a JSON schema for a "stop" event, so the end of a call is detected by the WebSocket closing.
This module only parses and builds messages; it knows nothing about STT, the model or TTS.
"""

import base64
import binascii
import json
from dataclasses import dataclass

MAX_MESSAGE_BYTES = 64 * 1024  # Plivo's documented maximum WebSocket message size
CONTENT_TYPE = "audio/x-mulaw"
SAMPLE_RATE = 8000
MAX_PAYLOAD_BYTES = 12_000  # raw audio per playAudio message (base64 of this stays below Plivo's 16 KB recommendation)


@dataclass(frozen=True)
class Start:
    call_id: str
    stream_id: str
    encoding: str
    sample_rate: int


@dataclass(frozen=True)
class Media:
    audio: bytes  # raw mu-law
    track: str | None


@dataclass(frozen=True)
class Other:
    event: str  # dtmf, playedStream, clearedAudio, ...


def parse(text: str) -> Start | Media | Other | None:
    """One WebSocket text frame -> an event, or None if it is not a message we can read (never raises)."""
    if len(text) > MAX_MESSAGE_BYTES:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("event"), str):
        return None
    event = data["event"]
    if event == "start":
        start = data.get("start")
        if not isinstance(start, dict):
            return None
        fmt = start.get("mediaFormat") if isinstance(start.get("mediaFormat"), dict) else {}
        call_id, stream_id = start.get("callId"), start.get("streamId")
        if not isinstance(call_id, str) or not isinstance(stream_id, str) or not call_id or not stream_id:
            return None
        rate = fmt.get("sampleRate")
        return Start(call_id[:64], stream_id[:64], str(fmt.get("encoding", "")), int(rate) if isinstance(rate, (int, str)) and str(rate).isdigit() else 0)
    if event == "media":
        media = data.get("media")
        if not isinstance(media, dict) or not isinstance(media.get("payload"), str):
            return None
        try:
            audio = base64.b64decode(media["payload"], validate=True)
        except (binascii.Error, ValueError):
            return None
        return Media(audio, media.get("track") if isinstance(media.get("track"), str) else None)
    return Other(event)


def play_audio(mulaw: bytes, stream_id: str | None = None) -> str:
    return json.dumps({"event": "playAudio", "media": {"contentType": CONTENT_TYPE, "sampleRate": SAMPLE_RATE, "payload": base64.b64encode(mulaw).decode()}})


def clear_audio(stream_id: str) -> str:
    return json.dumps({"event": "clearAudio", "streamId": stream_id})


def checkpoint(stream_id: str, name: str) -> str:
    return json.dumps({"event": "checkpoint", "streamId": stream_id, "name": name})
