import uuid

from fastapi import APIRouter, Request, WebSocket, status
from pydantic import BaseModel, ConfigDict, Field

from app.voice.protocol import VoiceSessionCreateRequest, VoiceSessionResponse
from app.voice.service import VoiceStreamService

router = APIRouter(tags=["voice"])
MAX_TOKEN_CHARS = 4096


def _bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or len(token) > MAX_TOKEN_CHARS:
        return None
    return token


@router.post("/voice/session", response_model=VoiceSessionResponse)
async def create_voice_session(payload: VoiceSessionCreateRequest, request: Request) -> VoiceSessionResponse:
    """Pre-configure or bind a voice session with agent instructions, language, and voice.

    An optional `Authorization: Bearer <user token>` header lets the session look up the agent's knowledge in the
    Backend (as that user). It is kept in memory for the session only and is never logged or returned.
    """
    service: VoiceStreamService = request.app.state.voice_service
    token = _bearer_token(request)
    result = service.create_session(
        session_id=payload.session_id,
        agent_id=payload.agent_id,
        system_prompt=payload.system_prompt,
        language=payload.language,
        voice=payload.voice,
        knowledge_token=token,
        test_mode=payload.test_mode,
    )
    await service.attach_runtime_overrides(result["session_id"], token)  # the user's own LLM/STT/TTS keys, if connected
    return VoiceSessionResponse(**result)


class VoiceSessionEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=120)


@router.post("/voice/session/end", status_code=status.HTTP_202_ACCEPTED)
async def end_voice_session(payload: VoiceSessionEnd, request: Request) -> dict:
    """The conversation is over (a new one was started, or the page was left). Triggers the agent's "call ended" workflows in
    the background and answers at once. Ending an unknown or already-ended session is harmless."""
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
