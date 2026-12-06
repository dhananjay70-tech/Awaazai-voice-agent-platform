"""Fetches a session's provider overrides from the Backend (GET /api/v1/integrations/runtime).

The Backend returns the LLM/STT/TTS providers the SIGNED-IN USER connected in the dashboard, with their API keys
decrypted server-side. This client sends the user's own bearer token plus the shared INTEGRATIONS_INTERNAL_SECRET,
so only VoiceAgent can read keys back; the browser never sees them.

Failure policy mirrors KnowledgeClient: overrides are best effort. If the Backend is unreachable or refuses, the
session simply uses the deployment-configured providers.
"""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

RUNTIME_PATH = "/api/v1/integrations/runtime"


class RuntimeIntegrationsClient:
    def __init__(self, base_url: str | None, secret: str | None, *, timeout_seconds: float = 4.0) -> None:
        self._base_url = base_url.rstrip("/") if base_url else None
        self._secret = secret
        self._timeout = timeout_seconds

    @property
    def configured(self) -> bool:
        return bool(self._base_url and self._secret)

    async def overrides(self, user_token: str) -> dict[str, dict[str, str]] | None:
        """-> {"llm": {...}, "stt": {...}, "tts": {...}} (each possibly None), or None when unavailable."""
        if not self.configured:
            return None
        try:
            async with httpx.AsyncClient(timeout=self._timeout, trust_env=False) as client:
                response = await client.get(
                    f"{self._base_url}{RUNTIME_PATH}",
                    headers={
                        "Authorization": f"Bearer {user_token}",
                        "X-Integrations-Secret": self._secret,
                        "Accept": "application/json",
                    },
                )
        except httpx.HTTPError:
            logger.warning("integrations runtime lookup failed: backend unreachable")
            return None
        if response.status_code != 200:
            logger.warning("integrations runtime lookup refused: status=%d", response.status_code)
            return None
        try:
            data = response.json()
        except ValueError:
            return None
        out: dict[str, dict[str, str]] = {}
        for kind in ("llm", "stt", "tts"):
            spec = data.get(kind)
            out[kind] = spec if isinstance(spec, dict) and spec.get("api_key") else None
        return out

    async def aclose(self) -> None:
        # A short-lived client per call: nothing to close.
        return None
