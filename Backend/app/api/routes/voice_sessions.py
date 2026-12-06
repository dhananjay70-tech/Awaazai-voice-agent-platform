"""Browser voice sessions, created through the Main Backend.

The browser never talks to the VoiceAgent service's session API directly: it asks this backend (authenticated,
workspace-checked, rate-limited), which creates the session server-to-server and returns the WebSocket URL plus a
short-lived ticket. The ticket is presented in the WS config message; VoiceAgent refuses sessions without it.
"""

from fastapi import APIRouter, status

from app.api.dependencies import (
    BearerTokenDep,
    CurrentUser,
    DbDep,
    RateLimiterDep,
    SettingsDep,
    VoiceAgentDep,
)
from app.api.routes.agents import _get_agent
from app.core.errors import (
    VoiceAgentTimeoutError,
    VoiceAgentUnavailableError,
    VoiceAgentUpstreamError,
)
from app.schemas.voice_session import VoiceSessionCreate, VoiceSessionCreated, VoiceSessionEnd
from app.services.voice_agent_client import voice_ws_url

router = APIRouter(prefix="/voice/sessions", tags=["voice-sessions"])


@router.post("", response_model=VoiceSessionCreated, status_code=status.HTTP_201_CREATED)
async def create_voice_session(
    payload: VoiceSessionCreate,
    db: DbDep,
    user: CurrentUser,
    token: BearerTokenDep,
    client: VoiceAgentDep,
    settings: SettingsDep,
    limiter: RateLimiterDep,
) -> VoiceSessionCreated:
    limiter.check_voice_session(str(user.id))

    agent = None
    if payload.agent_id is not None:
        agent = _get_agent(db, payload.agent_id, user, "agents:read")

    voice = payload.voice
    if agent is not None and not voice:
        voice = (agent.voice_config or {}).get("voice_id")  # the agent's saved voice, unless the caller overrides it

    data = await client.open_voice_session(
        user_token=token,
        agent_id=str(agent.id) if agent is not None else None,
        system_prompt=agent.system_prompt if agent is not None else None,
        language=payload.language,
        voice=voice,
    )

    ws_url = voice_ws_url(settings.voice_agent_base_url)
    if ws_url is None:
        raise VoiceAgentUnavailableError("VoiceAgent service URL is not configured")

    session_id = data.get("session_id")
    ws_token = data.get("ws_token")
    expires_at = data.get("ws_token_expires_at")
    if not isinstance(session_id, str) or not session_id or not isinstance(ws_token, str) or not ws_token or not isinstance(expires_at, int):
        # VoiceAgent only omits the ticket when it has no shared secret configured; the browser could never connect.
        raise VoiceAgentUpstreamError(503, "voice_session_ticket_missing", "The voice service did not issue a session ticket.")

    return VoiceSessionCreated(
        session_id=session_id,
        agent_id=str(agent.id) if agent is not None else (data.get("agent_id") if isinstance(data.get("agent_id"), str) else None),
        language=data.get("language") if isinstance(data.get("language"), str) else payload.language,
        voice=data.get("voice") if isinstance(data.get("voice"), str) else voice,
        ws_url=ws_url,
        ws_token=ws_token,
        ws_token_expires_at=expires_at,
        knowledge_enabled=bool(data.get("knowledge_enabled")),
        knowledge_problem=data.get("knowledge_problem") if isinstance(data.get("knowledge_problem"), str) else None,
        history_enabled=bool(data.get("history_enabled")),
        history_problem=data.get("history_problem") if isinstance(data.get("history_problem"), str) else None,
    )


@router.post("/end", status_code=status.HTTP_202_ACCEPTED)
async def end_voice_session(
    payload: VoiceSessionEnd,
    user: CurrentUser,
    client: VoiceAgentDep,
) -> dict:
    """The browser conversation ended: forward to VoiceAgent so "call ended" workflows fire. Best effort upstream —
    an unreachable voice service must not break page navigation, and sessions expire on their own TTL anyway."""
    try:
        data = await client.end_voice_session(payload.session_id)
    except (VoiceAgentUnavailableError, VoiceAgentTimeoutError, VoiceAgentUpstreamError):
        return {"ended": False}
    return {"ended": bool(data.get("ended", True))}
