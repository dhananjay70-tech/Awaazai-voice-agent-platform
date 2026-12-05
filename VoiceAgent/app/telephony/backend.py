"""How the telephony adapter talks to the Backend: claim a call once, and report how it ended.

The Backend owns the numbers, agents and call records. A call's WebSocket URL carries a single-use token that only the Backend
can issue (after verifying Plivo's signature on the answer webhook); exchanging it here returns the call's agent configuration
and a short-lived token for the call's OWNER, so knowledge and tools are scoped to that owner exactly as in a browser call.
Authenticated with the shared TELEPHONY_INTERNAL_SECRET. Tokens and secrets are never logged.
"""

import logging
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ClaimedCall:
    session_id: str
    agent_id: str
    system_prompt: str
    language: str
    voice: str | None
    user_token: str
    max_seconds: int


class TelephonyBackend:
    def __init__(self, base_url: str | None, secret: str | None, timeout_seconds: float = 8.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base = base_url.rstrip("/") if base_url else None
        self._secret = secret
        self._timeout = timeout_seconds
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def configured(self) -> bool:
        return bool(self._base and self._secret)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self._timeout), transport=self._transport, follow_redirects=False, trust_env=False)
        return self._client

    async def claim(self, token: str, call_uuid: str, provider: str | None = None) -> ClaimedCall | None:
        """The call's configuration, or None if the Backend does not recognise the call/token (or cannot be reached)."""
        if not self.configured:
            return None
        body: dict[str, str] = {"token": token, "call_uuid": call_uuid}
        if provider:
            body["provider"] = provider
        try:
            response = await self._http().post(
                f"{self._base}/api/v1/telephony/internal/claim", json=body, headers={"X-Telephony-Secret": self._secret},
            )
        except httpx.HTTPError as exc:
            logger.warning("telephony claim failed: category=network type=%s", type(exc).__name__)
            return None
        if response.status_code != 200:
            logger.warning("telephony claim refused: status=%d", response.status_code)
            return None
        try:
            body = response.json()
            return ClaimedCall(
                session_id=str(body["session_id"]), agent_id=str(body["agent_id"]), system_prompt=str(body["system_prompt"]), language=str(body["language"]),
                voice=body.get("voice") if isinstance(body.get("voice"), str) else None, user_token=str(body["user_token"]), max_seconds=int(body["max_seconds"]),
            )
        except (ValueError, KeyError, TypeError):
            logger.warning("telephony claim failed: category=bad_response")
            return None

    async def event(self, call_uuid: str, event: str, reason: str | None = None, provider: str | None = None) -> None:
        """Best effort: the Backend also learns the outcome from the provider's hangup callback."""
        if not self.configured:
            return
        params = {"provider": provider} if provider else None
        try:
            await self._http().post(
                f"{self._base}/api/v1/telephony/internal/calls/{call_uuid}/event",
                params=params,
                json={"event": event, "reason": reason},
                headers={"X-Telephony-Secret": self._secret},
            )
        except httpx.HTTPError as exc:
            logger.warning("telephony event not delivered: event=%s type=%s", event, type(exc).__name__)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
