"""LLMProvider for services that speak the OpenAI "chat completions" protocol: Groq, OpenRouter, Cloudflare Workers AI.

Each provider keeps its own endpoint, API key and model (this is not key rotation). Only the wire format is shared.

Security: the response body of a failed call is never logged or returned (it can echo request details); only the failure
category and the numeric HTTP status are. The API key is only ever placed in the Authorization header.
"""

import json
import logging
from collections.abc import AsyncIterator, Sequence

import httpx

from app.errors import (
    AppError,
    LLMAuthError,
    LLMBadResponseError,
    LLMModelUnavailableError,
    LLMProviderError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.base import ChatMessage

logger = logging.getLogger(__name__)

# Some models emit typographic spaces and hyphens that text-to-speech engines read badly; replace them with plain ones.
_PLAIN = str.maketrans({"\u202f": " ", "\u00a0": " ", "\u2009": " ", "\u200a": " ", "\u2011": "-", "\u200b": ""})


def _clean(text: str) -> str:
    return text.translate(_PLAIN)


class OpenAICompatProvider:
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        model_env_var: str,
        temperature: float,
        max_output_tokens: int,
        timeout_seconds: float,
        connect_timeout_seconds: float,
        extra_headers: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,  # tests inject a fake; production uses the network
    ) -> None:
        self.name = name
        self.model = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model_env_var = model_env_var
        self._temperature = temperature
        self._max_tokens = max_output_tokens
        self._headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", **(extra_headers or {})}
        self._timeout = httpx.Timeout(timeout_seconds, connect=connect_timeout_seconds)
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------ plumbing

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout, transport=self._transport, follow_redirects=False, trust_env=False)
        return self._client

    def _payload(self, system_instruction: str, messages: Sequence[ChatMessage], stream: bool) -> dict:
        # The system instruction (agent prompt, language rule, retrieved knowledge) goes first, unchanged, followed by the
        # whole conversation in order: exactly what Gemini receives, in this protocol's format.
        wire = [{"role": "system", "content": system_instruction}]
        wire += [{"role": m.role, "content": m.text} for m in messages]
        return {
            "model": self.model,
            "messages": wire,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "stream": stream,
        }

    def _error_for_status(self, status: int):
        """Map an HTTP status to one of our safe error types (and log only the category and the number)."""
        if status in (401, 403):
            category, error = "auth", LLMAuthError()
        elif status in (402, 429):  # 402: OpenRouter "insufficient credits" is a quota problem, like 429
            category, error = "rate_limit", LLMRateLimitError()
        elif status == 404:
            category, error = "model_unavailable", LLMModelUnavailableError(
                f"The configured {self.name} model is not available. Set {self._model_env_var} to a supported model."
            )
        elif status in (408, 504):
            category, error = "timeout", LLMTimeoutError()
        elif status >= 500:
            category, error = "server_error", LLMUnavailableError()
        else:  # 400, 413, 422 ...: the request itself was refused; another provider will not fix a bad request
            category, error = "client_error", LLMProviderError()
        logger.warning("%s call failed: category=%s http_code=%d", self.name, category, status)
        return error

    def _translate(self, exc: Exception):
        if isinstance(exc, httpx.TimeoutException):
            logger.warning("%s call failed: category=timeout", self.name)
            return LLMTimeoutError()
        if isinstance(exc, (httpx.HTTPError, OSError)):
            logger.warning("%s call failed: category=network type=%s", self.name, type(exc).__name__)
            return LLMUnavailableError()
        logger.warning("%s call failed: category=unexpected type=%s", self.name, type(exc).__name__)
        return LLMProviderError()

    # ------------------------------------------------------------------ LLMProvider

    async def generate(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> str:
        try:
            response = await self._http().post(self._url, headers=self._headers, json=self._payload(system_instruction, messages, False))
        except Exception as exc:
            raise self._translate(exc) from None
        if response.status_code != 200:
            raise self._error_for_status(response.status_code)
        try:
            text = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            logger.warning("%s returned an unreadable response", self.name)
            raise LLMBadResponseError() from None
        if not isinstance(text, str) or not text.strip():
            logger.warning("%s returned an empty reply", self.name)
            raise LLMBadResponseError()
        return _clean(text).strip()

    async def stream(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> AsyncIterator[str]:
        """Yield text chunks as they arrive (server-sent events). Leaving the generator closes the HTTP connection."""
        produced = False
        try:
            async with self._http().stream("POST", self._url, headers=self._headers, json=self._payload(system_instruction, messages, True)) as response:
                if response.status_code != 200:
                    raise self._error_for_status(response.status_code)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        event = json.loads(data)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get("error") is not None:
                        logger.warning("%s reported an error inside the stream", self.name)
                        raise (LLMUnavailableError() if not produced else LLMProviderError())
                    try:
                        text = event["choices"][0]["delta"].get("content")
                    except (KeyError, IndexError, TypeError, AttributeError):
                        continue
                    if isinstance(text, str) and text:
                        if text.strip():
                            produced = True
                        yield _clean(text)
        except AppError:
            raise  # already one of our safe error types
        except GeneratorExit:
            raise  # the consumer closed the stream: the `async with` above has closed the connection
        except Exception as exc:
            raise self._translate(exc) from None
        if not produced:
            logger.warning("%s returned an empty stream", self.name)
            raise LLMBadResponseError()

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
