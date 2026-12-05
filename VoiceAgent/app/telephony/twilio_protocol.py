"""Twilio Media Streams bidirectional WebSocket messages.

Docs: https://www.twilio.com/docs/voice/media-streams/websocket-messages
- Twilio -> us:
  {"event":"connected","protocol":"Call","version":"1.0.0"}
  {"event":"start","sequenceNumber":"1","start":{"streamSid":"MZ...","accountSid":"AC...","callSid":"CA...",
   "tracks":["inbound"],"customParameters":{"token":"..."},"mediaFormat":{"encoding":"audio/x-mulaw","sampleRate":8000,"channels":1}}}
  {"event":"media","sequenceNumber":"2","media":{"track":"inbound","chunk":"1","timestamp":"5","payload":"<base64>"}}
  {"event":"stop","sequenceNumber":"3","stop":{...}}
- Us -> Twilio:
  {"event":"media","streamSid":"MZ...","media":{"payload":"<base64>"}}
  {"event":"clear","streamSid":"MZ..."}
  {"event":"mark","streamSid":"MZ...","mark":{"name":"turn-1"}}
"""

import base64
import binascii
import json
from dataclasses import dataclass

MAX_MESSAGE_BYTES = 64 * 1024
CONTENT_TYPE = "audio/x-mulaw"
SAMPLE_RATE = 8000
MAX_PAYLOAD_BYTES = 12_000


@dataclass(frozen=True)
class Start:
    call_id: str
    stream_id: str
    encoding: str
    sample_rate: int
    token: str | None = None


@dataclass(frozen=True)
class Media:
    audio: bytes
    track: str | None


@dataclass(frozen=True)
class Other:
    event: str


def parse(text: str) -> Start | Media | Other | None:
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
        call_id = start.get("callSid")
        stream_id = start.get("streamSid") or data.get("streamSid")
        if not isinstance(call_id, str) or not isinstance(stream_id, str) or not call_id or not stream_id:
            return None
        rate = fmt.get("sampleRate")
        custom = start.get("customParameters") if isinstance(start.get("customParameters"), dict) else {}
        token = custom.get("token") if isinstance(custom.get("token"), str) else None
        return Start(
            call_id=call_id[:64],
            stream_id=stream_id[:64],
            encoding=str(fmt.get("encoding", "")),
            sample_rate=int(rate) if isinstance(rate, (int, str)) and str(rate).isdigit() else 0,
            token=token,
        )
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
    return json.dumps({
        "event": "media",
        "streamSid": stream_id or "",
        "media": {"payload": base64.b64encode(mulaw).decode()},
    })


def clear_audio(stream_id: str) -> str:
    return json.dumps({"event": "clear", "streamSid": stream_id})


def checkpoint(stream_id: str, name: str) -> str:
    return json.dumps({"event": "mark", "streamSid": stream_id, "mark": {"name": name}})
