"""Automatic provider fallback behind the single LLMProvider interface.

Everything that talks to a model (ChatService -> /chat, /chat/stream, /voice/stream) gets its provider from here, so
history, the agent's system instruction, retrieved knowledge and the language rule reach every provider unchanged: the
same `system_instruction` and `messages` are simply handed to the next one.

Rules (each is tested):
  * Temporary failures (rate limit / quota, timeouts, 5xx, connection errors, model overloaded or unavailable, an empty
    reply) move on to the next provider. Authentication / permission failures (401, 403) do too, and are logged as a
    configuration error. A request the provider refused as invalid (HTTP 400/422) does NOT switch: another provider
    would only be sent the same bad request.
  * One attempt per provider per request: a quota-exhausted provider is never retried within the same request.
  * A failed provider is skipped for a cooldown, so concurrent requests do not all rediscover the same outage. If every
    provider is cooling down, they are tried in priority order anyway (an answer beats a guaranteed failure).
  * Streaming switches providers only while nothing has been delivered. Once text reached the caller, a failure is
    raised as an error instead of restarting elsewhere, so the user never gets duplicated or spliced text.
Logs and status contain provider names and failure categories only: never keys, prompts, replies or provider messages.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from app.errors import (
    AppError,
    LLMAllProvidersFailedError,
    LLMAuthError,
    LLMBadResponseError,
    LLMModelUnavailableError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnavailableError,
)
from app.llm.base import ChatMessage, LLMProvider, ToolDecision, ToolDef, ToolTurn

logger = logging.getLogger(__name__)

MAX_COOLDOWN_MULTIPLIER = 5  # repeated failures lengthen the cooldown, up to 5x

_CATEGORY = {
    LLMRateLimitError: "rate_limit",
    LLMAuthError: "auth",
    LLMTimeoutError: "timeout",
    LLMUnavailableError: "unavailable",
    LLMModelUnavailableError: "model_unavailable",
    LLMBadResponseError: "bad_response",
}
# Variable to check when a provider rejects its credentials (printed in the log, never the value).
_KEY_VARIABLE = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY", "cloudflare": "CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID"}


def failure_category(exc: AppError) -> str | None:
    """Category of a failure that justifies trying another provider, or None for a non-retryable one."""
    for error_type, category in _CATEGORY.items():
        if isinstance(exc, error_type):
            return category
    return None  # LLMProviderError (invalid request) and anything unexpected: do not switch


@dataclass
class _Health:
    cooldown_until: float = 0.0
    consecutive_failures: int = 0
    last_failure: str | None = None
    successes: int = 0
    failures: int = 0


@dataclass
class _Attempt:
    name: str
    provider: LLMProvider
    health: _Health = field(default_factory=_Health)


class FallbackProvider:
    def __init__(
        self,
        providers: Sequence[tuple[str, LLMProvider]],
        *,
        cooldown_seconds: dict[str, float] | None = None,
        delay_seconds: float = 0.0,
        not_configured: Sequence[str] = (),
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if not providers:
            raise ValueError("FallbackProvider needs at least one provider")
        self._entries = [_Attempt(name, provider) for name, provider in providers]
        # Cooldown length per kind of failure: quota problems and bad credentials last longer than a network blip.
        self._cooldowns = {"rate_limit": 60.0, "auth": 600.0, "unavailable": 20.0, **(cooldown_seconds or {})}
        self._delay = delay_seconds
        self._not_configured = list(not_configured)
        self._clock = clock
        self._sleep = sleep
        self._last: _Attempt = self._entries[0]

    # ------------------------------------------------------------------ introspection

    @property
    def model(self) -> str:
        """The model that answered most recently (or the primary one before any request)."""
        return self._last.provider.model

    @property
    def provider_name(self) -> str:
        return self._last.name

    @property
    def names(self) -> list[str]:
        return [entry.name for entry in self._entries]

    def status(self) -> list[dict]:
        """Non-sensitive state for monitoring: names, models, availability and failure categories only."""
        now = self._clock()
        report = []
        for priority, entry in enumerate(self._entries, start=1):
            remaining = max(0.0, entry.health.cooldown_until - now)
            report.append({
                "provider": entry.name, "model": entry.provider.model, "priority": priority, "configured": True,
                "state": "cooling_down" if remaining > 0 else "available",
                "cooldown_remaining_seconds": round(remaining),
                "last_failure": entry.health.last_failure, "successes": entry.health.successes, "failures": entry.health.failures,
            })
        for name in self._not_configured:
            report.append({"provider": name, "model": None, "priority": None, "configured": False, "state": "not_configured",
                           "cooldown_remaining_seconds": 0, "last_failure": None, "successes": 0, "failures": 0})
        return report

    # ------------------------------------------------------------------ ordering and health

    def _candidates(self) -> list[_Attempt]:
        now = self._clock()
        ready = [entry for entry in self._entries if entry.health.cooldown_until <= now]
        skipped = [entry.name for entry in self._entries if entry not in ready]
        if skipped:
            logger.info("llm providers skipped (cooling down): %s", skipped)
        # Every provider cooling down: still try them, in priority order. A guaranteed failure helps nobody.
        return ready or list(self._entries)

    def _record_failure(self, entry: _Attempt, category: str) -> None:
        health = entry.health
        health.failures += 1
        health.consecutive_failures += 1
        health.last_failure = category
        kind = {"rate_limit": "rate_limit", "model_unavailable": "rate_limit", "auth": "auth"}.get(category, "unavailable")
        base = 0.0 if category == "bad_response" else self._cooldowns[kind]  # one odd reply is not a reason to stop using a provider
        multiplier = min(health.consecutive_failures, MAX_COOLDOWN_MULTIPLIER) if kind == "unavailable" else 1  # blips escalate
        health.cooldown_until = self._clock() + base * multiplier
        if category == "auth":
            logger.error(
                "llm provider %s rejected its credentials: check %s in VoiceAgent/.env. Skipping it for %.0fs.",
                entry.name, _KEY_VARIABLE.get(entry.name, "the API key"), self._cooldowns["auth"],
            )

    def _record_success(self, entry: _Attempt, attempts: int) -> None:
        entry.health.consecutive_failures = 0
        entry.health.cooldown_until = 0.0
        entry.health.successes += 1
        self._last = entry
        logger.info("llm served by provider=%s model=%s attempts=%d%s", entry.name, entry.provider.model, attempts, " (fallback)" if attempts > 1 else "")

    async def _after_failure(self, entry: _Attempt, category: str, upcoming: list[_Attempt]) -> None:
        self._record_failure(entry, category)
        if upcoming:
            logger.warning("llm fallback: provider=%s failed (%s), trying %s", entry.name, category, upcoming[0].name)
            if self._delay:
                await self._sleep(self._delay)

    def _all_failed(self, failures: dict[str, str], last: AppError) -> AppError:
        logger.error("llm all providers failed: %s", ", ".join(f"{name}={category}" for name, category in failures.items()))
        if len(self._entries) == 1:
            return last  # a single configured provider keeps reporting its own, more specific error
        return LLMAllProvidersFailedError()

    # ------------------------------------------------------------------ LLMProvider

    async def generate(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> str:
        candidates = self._candidates()
        failures: dict[str, str] = {}
        last_error: AppError = LLMUnavailableError()
        for position, entry in enumerate(candidates):
            try:
                reply = await entry.provider.generate(system_instruction=system_instruction, messages=messages)
            except AppError as exc:
                category = failure_category(exc)
                if category is None:
                    logger.warning("llm provider=%s refused the request (%s): not switching providers", entry.name, exc.code)
                    raise
                failures[entry.name], last_error = category, exc
                await self._after_failure(entry, category, candidates[position + 1:])
                continue
            self._record_success(entry, len(failures) + 1)
            return reply
        raise self._all_failed(failures, last_error)

    @property
    def supports_tools(self) -> bool:
        return any(getattr(entry.provider, "supports_tools", False) for entry in self._entries)

    async def select_tools(
        self, *, system_instruction: str, messages: Sequence[ChatMessage], tools: Sequence[ToolDef], tool_turns: Sequence[ToolTurn] = ()
    ) -> ToolDecision:
        """Tool selection on the first provider that supports function calling; same failover rules as generate()."""
        candidates = [entry for entry in self._candidates() if getattr(entry.provider, "supports_tools", False)]
        failures: dict[str, str] = {}
        last_error: AppError = LLMUnavailableError()
        for position, entry in enumerate(candidates):
            try:
                decision = await entry.provider.select_tools(system_instruction=system_instruction, messages=messages, tools=tools, tool_turns=tool_turns)
            except AppError as exc:
                category = failure_category(exc)
                if category is None:
                    raise
                failures[entry.name], last_error = category, exc
                await self._after_failure(entry, category, candidates[position + 1:])
                continue
            self._record_success(entry, len(failures) + 1)
            return decision
        raise self._all_failed(failures, last_error)

    async def stream(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> AsyncIterator[str]:
        candidates = self._candidates()
        failures: dict[str, str] = {}
        last_error: AppError = LLMUnavailableError()
        for position, entry in enumerate(candidates):
            delivered = False  # has any visible text reached the caller from THIS provider?
            source = entry.provider.stream(system_instruction=system_instruction, messages=messages)
            try:
                async for chunk in source:
                    if chunk.strip():
                        delivered = True
                        self._last = entry  # from the first visible text on, `model` names the provider that is answering
                    yield chunk
            except AppError as exc:
                category = failure_category(exc)
                if delivered:
                    # Text is already on its way to the user: restarting elsewhere would duplicate or splice the answer.
                    if category:
                        self._record_failure(entry, category)
                    logger.error("llm provider=%s failed mid-answer (%s): not restarting on another provider", entry.name, category or exc.code)
                    raise
                if category is None:
                    logger.warning("llm provider=%s refused the request (%s): not switching providers", entry.name, exc.code)
                    raise
                failures[entry.name], last_error = category, exc
                await self._after_failure(entry, category, candidates[position + 1:])
                continue
            finally:
                aclose = getattr(source, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except Exception:  # best effort: the stream is being abandoned anyway
                        logger.debug("closing the provider stream failed", exc_info=False)
            self._record_success(entry, len(failures) + 1)
            return
        raise self._all_failed(failures, last_error)

    async def aclose(self) -> None:
        for entry in self._entries:
            try:
                await entry.provider.aclose()
            except Exception:  # shutting down: nothing useful to do with a close failure
                logger.debug("closing provider %s failed", entry.name, exc_info=False)
