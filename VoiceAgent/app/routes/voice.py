import hmac
import uuid

from fastapi import APIRouter, Request, WebSocket, status
from pydantic import BaseModel, ConfigDict, Field

from app.voice import tickets
from app.voice.protocol import VoiceSessionCreateRequest, VoiceSessionResponse
from app.voice.service import VoiceStreamService

router = APIRouter(tags=["voice"])
MAX_TOKEN_CHARS = 4096
INTERNAL_SECRET_HEADER = "x-internal-secret"


def _bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or len(token) > MAX_TOKEN_CHARS:
        return None
    return token


def _internal_auth(request: Request) -> bool:
    """True when the caller proved it is the Main Backend.

    The shared TELEPHONY_INTERNAL_SECRET (the Backend<->VoiceAgent secret) guards session creation: browsers
    must go through the Backend, which forwards the user's bearer token for knowledge/integrations scoping.
    When no secret is configured (local development) the endpoint stays open, matching the rest of the service.
    """
    settings = request.app.state.settings
    secret = settings.telephony_internal_secret
    if secret is None:
        return True  # no shared secret configured: nothing to check against (dev only)
    expected = secret.get_secret_value()
    provided = request.headers.get(INTERNAL_SECRET_HEADER, "")
    return bool(expected) and hmac.compare_digest(provided, expected)


def _require_internal(request: Request) -> None:
    if not _internal_auth(request):
        from fastapi import HTTPException

        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="voice session creation requires the main backend")


@router.post("/voice/session", response_model=VoiceSessionResponse)
async def create_voice_session(payload: VoiceSessionCreateRequest, request: Request) -> VoiceSessionResponse:
    """Pre-configure or bind a voice session with agent instructions, language, and voice.

    Callers authenticated with the internal secret (the Main Backend) receive a short-lived `ws_token` the
    browser must present in the WS config message. An optional `Authorization: Bearer <user token>` header
    lets the session look up the agent's knowledge in the Backend (as that user); it is kept in memory for the
    session only and is never logged or returned.
    """
    _require_internal(request)
    service: VoiceStreamService = request.app.state.voice_service
    token = _bearer_token(request)
    internal = _internal_auth(request)
    result = service.create_session(
        session_id=payload.session_id,
        agent_id=payload.agent_id,
        system_prompt=payload.system_prompt,
        language=payload.language,
        voice=payload.voice,
        knowledge_token=token,
        test_mode=payload.test_mode,
    )
    session = service._chat._store.get(result["session_id"])
    if session is not None and internal and request.app.state.settings.telephony_internal_secret is not None:
        session.ws_auth_required = True
        secret = request.app.state.settings.telephony_internal_secret.get_secret_value()
        # The ticket must outlive any single turn and reconnect, but stays short-lived: 4x the idle session TTL
        # (a continuous conversation keeps its session alive past one TTL, so the ticket needs the same headroom).
        ws_token, expires = tickets.mint(
            result["session_id"], secret, request.app.state.settings.session_ttl_seconds * 4
        )
        result["ws_token"], result["ws_token_expires_at"] = ws_token, expires
    await service.attach_runtime_overrides(result["session_id"], token)  # the user's own LLM/STT/TTS keys, if connected
    return VoiceSessionResponse(**result)


class VoiceSessionEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=120)


@router.post("/voice/session/end", status_code=status.HTTP_202_ACCEPTED)
async def end_voice_session(payload: VoiceSessionEnd, request: Request) -> dict:
    """The conversation is over (a new one was started, or the page was left). Triggers the agent's "call ended" workflows in
    the background and answers at once. Ending an unknown or already-ended session is harmless."""
    _require_internal(request)
    service: VoiceStreamService = request.app.state.voice_service
    return {"ended": service.end_session(payload.session_id)}


@router.websocket("/voice/stream")
async def voice_stream(websocket: WebSocket) -> None:
    """One voice turn: send a config message, then text or raw PCM16 audio; receive the transcript, Gemini's reply
    as text, and the reply spoken sentence by sentence (binary MP3 frames).

    The full protocol is documented in app/voice/protocol.py and in the README. It composes the existing STT, chat
    and TTS services; `/stt/stream`, `/chat`, `/chat/stream` and `/tts/stream` are unchanged.
    """
    service: VoiceStreamService = websocket.app.state.voice_service
    await service.run(websocket, request_id=uuid.uuid4().hex[:16])
