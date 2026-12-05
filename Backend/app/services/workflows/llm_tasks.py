"""Calls the VoiceAgent service's stateless LLM endpoint (`POST /llm/complete`) for the summarize and extract steps.

The LLM lives in VoiceAgent (Gemini with its provider fallback), so workflows reuse it instead of holding a second model
client. The Backend only chooses a TASK (summarize / extract) and supplies DATA; VoiceAgent writes the instructions, so a
workflow cannot inject its own system prompt. Synchronous on purpose: the engine runs in worker threads.
"""

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)
COMPLETE_PATH = "/llm/complete"


class LlmTaskError(Exception):
    """A safe, user-presentable failure."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class LlmTaskClient:
    def __init__(self, base_url: str | None, timeout_seconds: float = 35.0, transport: httpx.BaseTransport | None = None) -> None:
        self._base_url = base_url.rstrip("/") if base_url else None
        self._timeout = timeout_seconds
        self._transport = transport  # tests inject a fake; production uses the network

    @property
    def configured(self) -> bool:
        return self._base_url is not None

    def complete(self, payload: dict[str, Any], timeout: float | None = None) -> str:
        if not self.configured:
            raise LlmTaskError("llm_unavailable", "The voice service (which hosts the AI model) is not configured.")
        try:
            with httpx.Client(timeout=httpx.Timeout(min(timeout or self._timeout, self._timeout)), transport=self._transport, follow_redirects=False, trust_env=False) as client:
                response = client.post(f"{self._base_url}{COMPLETE_PATH}", json=payload)
        except httpx.TimeoutException:
            raise LlmTaskError("timeout", "The AI model took too long to answer.") from None
        except httpx.HTTPError as exc:
            logger.warning("LLM task failed: %s", type(exc).__name__)
            raise LlmTaskError("llm_unavailable", "The voice service could not be reached.") from None
        if response.status_code != 200:
            logger.warning("LLM task failed: HTTP %d", response.status_code)
            raise LlmTaskError("llm_unavailable", "The AI model could not answer right now.")
        try:
            text = response.json()["text"]
        except (ValueError, KeyError, TypeError):
            raise LlmTaskError("llm_bad_response", "The AI model returned an unreadable answer.") from None
        if not isinstance(text, str) or not text.strip():
            raise LlmTaskError("llm_bad_response", "The AI model returned an empty answer.")
        return text.strip()
