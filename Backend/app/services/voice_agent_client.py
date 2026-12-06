"""HTTP client for the separate VoiceAgent service (see ../VoiceAgent).

This is only the integration boundary. The AI engine (STT, LLM, TTS, RAG, LangGraph)
lives in VoiceAgent and is intentionally NOT implemented here, and no AI responses are
ever fabricated when the service is down: callers get VoiceAgentUnavailableError or
VoiceAgentTimeoutError instead.

TODO(VoiceAgent): VoiceAgent has no documented API yet. The only call below, GET /health,
is an ASSUMED liveness endpoint. Add real methods (start session, push agent config, ...)
once the VoiceAgent service defines them.
"""

import logging
import re
import uuid
from typing import Any

import httpx

from app.core.errors import (
    VoiceAgentTimeoutError,
    VoiceAgentUnavailableError,
    VoiceAgentUpstreamError,
)

logger = logging.getLogger(__name__)

class VoiceAgentTestError(Exception):
    """A safe, user-presentable reason an automated test could not talk to the agent."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


_CODE = re.compile(r"^[a-z0-9_]{1,40}$")
HEALTH_PATH = "/health"  # ASSUMPTION: confirm against the VoiceAgent service when it exists
LLM_STATUS_PATH = "/llm/status"
VOICES_PATH = "/tts/voices"
TTS_STREAM_PATH = "/tts/stream"
VOICE_SESSION_PATH = "/voice/session"
VOICE_SESSION_END_PATH = "/voice/session/end"
VOICE_STREAM_PATH = "/voice/stream"


def voice_ws_url(base_url: str | None) -> str | None:
    """Browser WebSocket URL for voice turns, derived from VOICE_AGENT_BASE_URL (http->ws, https->wss)."""
    if not base_url:
        return None
    base = base_url.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + VOICE_STREAM_PATH
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + VOICE_STREAM_PATH
    return None


class VoiceAgentClient:
    def __init__(
        self,
        base_url: str | None,
        timeout_seconds: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
        internal_secret: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/") if base_url else None
        self._timeout = timeout_seconds
        self._transport = transport  # lets tests inject a fake transport instead of real network
        # Shared Backend<->VoiceAgent secret (TELEPHONY_INTERNAL_SECRET). Sent as X-Internal-Secret so the
        # voice service knows session creation/termination comes from this backend, not a browser.
        self._internal_secret = internal_secret
        self._client: httpx.AsyncClient | None = None

    def _internal_headers(self) -> dict[str, str]:
        return {"X-Internal-Secret": self._internal_secret} if self._internal_secret else {}

    @property
    def configured(self) -> bool:
        return self._base_url is not None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self._base_url or "",
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
            )
        return self._client

    async def health(self) -> dict[str, Any]:
        """Ask the VoiceAgent service if it is alive.

        Raises VoiceAgentUnavailableError (not configured / unreachable / bad status)
        or VoiceAgentTimeoutError.
        """
        if not self.configured:
            raise VoiceAgentUnavailableError("VoiceAgent service URL is not configured")
        try:
            response = await self._http().get(HEALTH_PATH)
        except httpx.TimeoutException as exc:
            logger.warning("VoiceAgent health check timed out")
            raise VoiceAgentTimeoutError() from exc
        except httpx.HTTPError as exc:
            logger.warning("VoiceAgent health check failed: %s", exc.__class__.__name__)
            raise VoiceAgentUnavailableError() from exc

        if response.status_code >= 400:
            raise VoiceAgentUnavailableError(f"VoiceAgent service returned HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            body = None
        return body if isinstance(body, dict) else {}

    async def llm_status(self) -> list[dict[str, Any]]:
        """Which AI providers VoiceAgent has, in fallback order, with their health (names and categories only)."""
        if not self.configured:
            raise VoiceAgentUnavailableError("VoiceAgent service URL is not configured")
        try:
            response = await self._http().get(LLM_STATUS_PATH)
        except httpx.TimeoutException as exc:
            raise VoiceAgentTimeoutError() from exc
        except httpx.HTTPError as exc:
            raise VoiceAgentUnavailableError() from exc
        if response.status_code >= 400:
            raise VoiceAgentUnavailableError(f"VoiceAgent service returned HTTP {response.status_code}")
        try:
            providers = response.json()["providers"]
        except (ValueError, KeyError, TypeError):
            raise VoiceAgentUnavailableError("VoiceAgent returned an unreadable provider status") from None
        return providers if isinstance(providers, list) else []

    async def voices(self) -> dict[str, Any]:
        """The configured TTS provider's voice catalogue (names and metadata only, never keys)."""
        if not self.configured:
            raise VoiceAgentUnavailableError("VoiceAgent service URL is not configured")
        try:
            response = await self._http().get(VOICES_PATH)
        except httpx.TimeoutException as exc:
            raise VoiceAgentTimeoutError() from exc
        except httpx.HTTPError as exc:
            raise VoiceAgentUnavailableError() from exc
        if response.status_code >= 400:
            raise VoiceAgentUnavailableError(f"VoiceAgent service returned HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("voices"), list):
            raise VoiceAgentUnavailableError("VoiceAgent returned an unreadable voice catalogue")
        return body

    async def tts_preview(self, *, text: str, language: str, voice: str | None, timeout: float = 30.0) -> tuple[str, bytes]:
        """Synthesize `text` through the configured TTS provider; returns (content_type, audio bytes).

        Synthesis is slow, so this uses a longer per-request timeout than the client's default. Upstream errors are
        JSON with a safe code/message (the service never leaks provider details), passed through as VoiceAgentUpstreamError.
        """
        if not self.configured:
            raise VoiceAgentUnavailableError("VoiceAgent service URL is not configured")
        body: dict[str, Any] = {"text": text, "language": language}
        if voice:
            body["voice"] = voice
        try:
            response = await self._http().post(TTS_STREAM_PATH, json=body, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise VoiceAgentTimeoutError() from exc
        except httpx.HTTPError as exc:
            raise VoiceAgentUnavailableError() from exc
        if response.status_code >= 400:
            try:
                error = response.json().get("error", {})
            except ValueError:
                error = {}
            raise VoiceAgentUpstreamError(
                response.status_code,
                error.get("code") if isinstance(error, dict) else None,
                error.get("message") if isinstance(error, dict) else None,
            )
        content_type = response.headers.get("content-type", "").split(";")[0].strip()
        if not content_type.startswith("audio/") or not response.content:
            raise VoiceAgentUnavailableError("VoiceAgent returned an unreadable audio preview")
        return content_type, response.content

    # ------------------------------------------------------------------ automated agent tests

    async def _test_post(self, path: str, body: dict[str, Any], timeout: float, token: str | None = None) -> dict[str, Any]:
        if not self.configured:
            raise VoiceAgentTestError("voice_agent_not_configured", "The voice service is not configured (VOICE_AGENT_BASE_URL), so tests cannot run.")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        headers.update(self._internal_headers())
        try:
            response = await self._http().post(path, json=body, headers=headers, timeout=timeout)
        except httpx.TimeoutException:
            raise VoiceAgentTestError("voice_agent_timeout", "The voice service did not answer in time.") from None
        except httpx.HTTPError:
            raise VoiceAgentTestError("voice_agent_unavailable", "The voice service could not be reached. Is VoiceAgent running?") from None
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code >= 400:
            error = data.get("error", {}) if isinstance(data, dict) else {}
            code = error.get("code") if isinstance(error.get("code"), str) and _CODE.match(error["code"]) else f"voice_agent_http_{response.status_code}"
            message = error.get("message") if isinstance(error.get("message"), str) else "The voice service could not complete the request."
            raise VoiceAgentTestError(code, message[:200])
        if not isinstance(data, dict):
            raise VoiceAgentTestError("voice_agent_bad_response", "The voice service returned an unreadable answer.")
        return data

    async def open_test_session(self, token: str, agent, language: str, timeout: float = 60.0) -> str:
        """A test-mode session bound to this agent: its saved prompt, with knowledge and tools scoped by the user's own token.
        Not recorded in Conversations and it triggers no workflows."""
        session_id = "t" + uuid.uuid4().hex[:31]
        data = await self._test_post(
            "/voice/session",
            {"session_id": session_id, "agent_id": str(agent.id), "system_prompt": agent.system_prompt, "language": language, "test_mode": True},
            timeout, token,
        )
        return str(data.get("session_id") or session_id)

    async def send_test_turn(self, session_id: str, message: str, language: str, timeout: float = 60.0) -> dict[str, Any]:
        data = await self._test_post("/agent-test/turn", {"session_id": session_id, "message": message, "language": language}, timeout)
        reply = data.get("reply")
        if not isinstance(reply, str):
            raise VoiceAgentTestError("voice_agent_bad_response", "The voice service returned an unreadable answer.")
        knowledge, tools = data.get("knowledge"), data.get("tools")
        return {
            "reply": reply, "model": data.get("model") if isinstance(data.get("model"), str) else None,
            "knowledge": knowledge if isinstance(knowledge, dict) else {"enabled": False}, "tools": tools if isinstance(tools, dict) else {"enabled": False},
        }

    async def close_test_session(self, session_id: str) -> None:
        try:
            await self._test_post("/voice/session/end", {"session_id": session_id}, 5.0)
        except VoiceAgentTestError:
            pass

    # ------------------------------------------------------------------ browser voice sessions (backend-mediated)

    async def _session_post(self, path: str, body: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
        try:
            response = await self._http().post(path, json=body, headers=headers, timeout=timeout)
        except httpx.TimeoutException as exc:
            raise VoiceAgentTimeoutError() from exc
        except httpx.HTTPError as exc:
            raise VoiceAgentUnavailableError() from exc
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code >= 400:
            error = data.get("error", {}) if isinstance(data, dict) else {}
            raise VoiceAgentUpstreamError(
                response.status_code,
                error.get("code") if isinstance(error, dict) else None,
                error.get("message") if isinstance(error, dict) else None,
            )
        if not isinstance(data, dict):
            raise VoiceAgentUnavailableError("VoiceAgent returned an unreadable session response")
        return data

    async def open_voice_session(
        self,
        *,
        user_token: str,
        agent_id: str | None,
        system_prompt: str | None,
        language: str,
        voice: str | None,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Create a browser voice session server-to-server.

        The user's bearer token is forwarded so VoiceAgent can scope knowledge/integrations lookups to that
        user; X-Internal-Secret proves the call comes from this backend. Returns VoiceAgent's session payload,
        including the short-lived `ws_token` the browser must present on the WebSocket.
        """
        if not self.configured:
            raise VoiceAgentUnavailableError("VoiceAgent service URL is not configured")
        body: dict[str, Any] = {"language": language}
        if agent_id:
            body["agent_id"] = agent_id
        if system_prompt:
            body["system_prompt"] = system_prompt
        if voice:
            body["voice"] = voice
        headers = {"Authorization": f"Bearer {user_token}", **self._internal_headers()}
        return await self._session_post(VOICE_SESSION_PATH, body, headers, timeout)

    async def end_voice_session(self, session_id: str, timeout: float = 10.0) -> dict[str, Any]:
        """Tell VoiceAgent the browser conversation ended (internal-secret auth, best effort upstream)."""
        if not self.configured:
            raise VoiceAgentUnavailableError("VoiceAgent service URL is not configured")
        return await self._session_post(VOICE_SESSION_END_PATH, {"session_id": session_id}, self._internal_headers(), timeout)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
