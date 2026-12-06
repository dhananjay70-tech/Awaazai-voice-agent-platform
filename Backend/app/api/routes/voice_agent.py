from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.dependencies import CurrentUser, SettingsDep, VoiceAgentDep
from app.services.voice_agent_client import voice_ws_url
from app.core.errors import (
    VoiceAgentTimeoutError,
    VoiceAgentUnavailableError,
    VoiceAgentUpstreamError,
)

router = APIRouter(prefix="/voice-agent", tags=["voice-agent"])

PREVIEW_DEFAULT_TEXT = "Hello, welcome to AwaazAI. How can I help you today?"
PREVIEW_MAX_TEXT_CHARS = 300
PREVIEW_MAX_VOICE_ID_CHARS = 100


class VoiceAgentStatus(BaseModel):
    configured: bool
    status: Literal["ok", "not_configured", "unavailable", "timeout"]
    detail: str | None = None
    # Browser WebSocket URL derived from VOICE_AGENT_BASE_URL; the frontend uses it instead of its own env var.
    ws_url: str | None = None


class LlmProviderStatus(BaseModel):
    """One AI provider as VoiceAgent sees it. Names and failure categories only: no keys, no provider messages."""

    provider: str
    model: str | None = None
    priority: int | None = None
    configured: bool
    state: Literal["available", "cooling_down", "not_configured"]
    cooldown_remaining_seconds: int = 0
    last_failure: str | None = None


class LlmStatus(BaseModel):
    status: Literal["ok", "not_configured", "unavailable", "timeout"]
    providers: list[LlmProviderStatus] = []


@router.get("/llm-status", response_model=LlmStatus)
async def voice_agent_llm_status(_: CurrentUser, client: VoiceAgentDep) -> LlmStatus:
    """Which AI providers the voice service can use and whether any is cooling down. Signed-in users only; always 200."""
    if not client.configured:
        return LlmStatus(status="not_configured")
    try:
        raw = await client.llm_status()
    except VoiceAgentTimeoutError:
        return LlmStatus(status="timeout")
    except VoiceAgentUnavailableError:
        return LlmStatus(status="unavailable")
    providers = []
    for item in raw:
        try:
            providers.append(LlmProviderStatus.model_validate(item))  # unknown extra fields are dropped, never passed on
        except ValueError:
            continue
    return LlmStatus(status="ok", providers=providers)


@router.get("/status", response_model=VoiceAgentStatus)
async def voice_agent_status(_: CurrentUser, client: VoiceAgentDep, settings: SettingsDep) -> VoiceAgentStatus:
    """Report whether the VoiceAgent service is reachable. Always 200; the body carries the result."""
    ws_url = voice_ws_url(settings.voice_agent_base_url) if client.configured else None
    if not client.configured:
        return VoiceAgentStatus(configured=False, status="not_configured", detail="VOICE_AGENT_BASE_URL is not set")
    try:
        await client.health()
    except VoiceAgentTimeoutError as exc:
        return VoiceAgentStatus(configured=True, status="timeout", detail=exc.message, ws_url=ws_url)
    except VoiceAgentUnavailableError as exc:
        return VoiceAgentStatus(configured=True, status="unavailable", detail=exc.message, ws_url=ws_url)
    return VoiceAgentStatus(configured=True, status="ok", ws_url=ws_url)


class VoiceEntry(BaseModel):
    """One voice in the configured TTS provider's catalogue. Extra upstream fields are dropped, never passed on."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str | None = None
    provider: str | None = None
    languages: list[str] = []
    gender: str | None = None
    style: str | None = None
    age: str | None = None
    accent: str | None = None
    characteristics: str | None = None
    is_default: bool = False


class VoiceCatalogue(BaseModel):
    """The voice catalogue plus the service status. Always 200; the body carries the result."""

    status: Literal["ok", "not_configured", "unavailable", "timeout"]
    configured: bool | None = None  # whether the VoiceAgent's TTS provider has an API key
    provider: str | None = None
    model: str | None = None
    voices: list[VoiceEntry] = []
    note: str | None = None


@router.get("/voices", response_model=VoiceCatalogue)
async def voice_agent_voices(_: CurrentUser, client: VoiceAgentDep) -> VoiceCatalogue:
    """Voices the configured TTS provider can synthesize. Signed-in users only; always 200."""
    if not client.configured:
        return VoiceCatalogue(status="not_configured")
    try:
        raw = await client.voices()
    except VoiceAgentTimeoutError:
        return VoiceCatalogue(status="timeout")
    except VoiceAgentUnavailableError:
        return VoiceCatalogue(status="unavailable")
    voices = []
    for item in raw.get("voices", []):
        try:
            voices.append(VoiceEntry.model_validate(item))
        except ValueError:
            continue
    return VoiceCatalogue(
        status="ok",
        configured=raw.get("configured") if isinstance(raw.get("configured"), bool) else None,
        provider=raw.get("provider") if isinstance(raw.get("provider"), str) else None,
        model=raw.get("model") if isinstance(raw.get("model"), str) else None,
        voices=voices,
        note=raw.get("note") if isinstance(raw.get("note"), str) else None,
    )


class VoicePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    voice_id: str = Field(min_length=1, max_length=PREVIEW_MAX_VOICE_ID_CHARS, pattern=r"^[A-Za-z0-9_.-]+$")
    language: Literal["english", "hindi", "hinglish"] = "english"
    text: str | None = Field(default=None, max_length=PREVIEW_MAX_TEXT_CHARS)


async def _known_voice_ids(client: VoiceAgentDep) -> set[str]:
    raw = await client.voices()
    return {v.get("id") for v in raw.get("voices", []) if isinstance(v, dict) and isinstance(v.get("id"), str)}


@router.post("/voices/preview")
async def voice_agent_voice_preview(body: VoicePreviewRequest, _: CurrentUser, client: VoiceAgentDep) -> Response:
    """Synthesize a short preview clip for one catalogue voice and return it as audio.

    The voice is checked against the live catalogue first, so a caller cannot synthesize with an arbitrary
    provider-side speaker. Text is capped: previews are short by design.
    """
    known = await _known_voice_ids(client)
    if body.voice_id not in known:
        raise VoiceAgentUpstreamError(400, "unknown_voice", "That voice is not available in the current catalogue.")
    try:
        content_type, audio = await client.tts_preview(
            text=(body.text or PREVIEW_DEFAULT_TEXT).strip() or PREVIEW_DEFAULT_TEXT,
            language=body.language,
            voice=None if body.voice_id == "default" else body.voice_id,
        )
    except VoiceAgentUnavailableError:
        raise
    return Response(content=audio, media_type=content_type, headers={"Cache-Control": "no-store"})
