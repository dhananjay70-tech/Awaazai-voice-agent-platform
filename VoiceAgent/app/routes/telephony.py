import re

from fastapi import APIRouter, WebSocket

router = APIRouter(tags=["telephony"])
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,200}$")


@router.websocket("/telephony/plivo/stream")
async def plivo_stream(websocket: WebSocket) -> None:
    """Plivo's bidirectional audio stream for one inbound call. Reached over wss:// in production (see the README).

    The handshake is refused (HTTP 403) unless telephony is configured and the URL carries a well-formed single-use token; the
    token is only trusted after the Backend accepts it (see app/telephony/session.py)."""
    sessions = websocket.app.state.telephony
    token = websocket.query_params.get("token", "")
    if not sessions.enabled or not _TOKEN.match(token):
        await websocket.close(code=1008)
        return
    await sessions.run(websocket, token, provider="plivo")


@router.websocket("/telephony/twilio/stream")
async def twilio_stream(websocket: WebSocket) -> None:
    """Twilio Media Streams bidirectional audio WebSocket for one inbound call.

    Twilio sends the single-use token in `<Parameter name="token">` inside the `start` event's `customParameters`
    (or optionally as a query parameter); the handshake is refused unless telephony is configured."""
    sessions = websocket.app.state.telephony
    token = websocket.query_params.get("token")
    if not sessions.enabled or (token is not None and not _TOKEN.match(token)):
        await websocket.close(code=1008)
        return
    await sessions.run(websocket, token, provider="twilio")
