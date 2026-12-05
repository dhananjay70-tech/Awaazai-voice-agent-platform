"""Tool calling for agents.

The tools themselves (definitions, secrets, SSRF protection, execution, logs) live in the Backend. VoiceAgent only
  1. asks the Backend which tools THIS agent may use (`GET /agents/{id}/tools/definitions`: enabled + assigned + owned),
  2. lets Gemini pick among exactly those, and
  3. forwards each requested call to `POST /agents/{id}/tools/call` with the signed-in user's own bearer token.

So the model never executes anything and VoiceAgent holds no privilege of its own: the Backend re-checks ownership,
enabled/assigned state, the argument schema, confirmation and rate limits on every call. The token lives only in the
in-memory session, is sent only to BACKEND_BASE_URL and is never logged.

Confirmation: a consequential tool (anything that changes data outside AwaazAI) is never run on the model's say-so. The
Backend answers `confirmation_required`; the model asks the user; the call is remembered. Only if the user's NEXT message
is a plain yes (is_affirmative) is EXACTLY that remembered call sent with confirmed=true, by VoiceAgent itself, not by
the model. Anything else forgets it. The model can neither set the flag nor change the arguments after the user agreed.

Failure policy: if the Backend is unreachable or rejects the token, the turn continues WITHOUT tools and the model is
told they were unavailable, so it cannot claim to have used one.
"""

import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from app.llm.base import ToolDef

logger = logging.getLogger(__name__)

MAX_RESULT_CHARS = 8000


@dataclass(frozen=True)
class ToolOutcome:
    status: str  # success | error | confirmation_required
    content: str = ""
    message: str | None = None
    error_code: str | None = None

    def for_model(self) -> dict[str, Any]:
        return {"status": self.status, "content": self.content, "message": self.message}


class ToolsClient:
    def __init__(
        self,
        base_url: str | None,
        *,
        timeout_seconds: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,  # tests inject a fake; production uses the network
    ) -> None:
        self._base_url = base_url.rstrip("/") if base_url else None
        self._timeout = timeout_seconds
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def configured(self) -> bool:
        return self._base_url is not None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout), transport=self._transport,
                follow_redirects=False,  # never forward the bearer token to a redirect target
                trust_env=False,
            )
        return self._client

    @staticmethod
    def _agent(agent_id: str) -> str | None:
        try:
            return str(uuid.UUID(agent_id))
        except ValueError:
            return None

    async def definitions(self, *, token: str, agent_id: str) -> list[ToolDef] | None:
        """The agent's enabled, assigned tools; [] if it has none; None if they could not be loaded."""
        agent = self._agent(agent_id)
        if self._base_url is None or agent is None:
            return None
        try:
            response = await self._http().get(f"{self._base_url}/api/v1/agents/{agent}/tools/definitions", headers={"Authorization": f"Bearer {token}"})
        except httpx.TimeoutException:
            logger.warning("Tool definitions failed: category=timeout")
            return None
        except httpx.HTTPError as exc:
            logger.warning("Tool definitions failed: category=network type=%s", type(exc).__name__)
            return None
        if response.status_code != 200:
            logger.warning("Tool definitions failed: category=http status=%d", response.status_code)
            return None
        try:
            items = response.json()
            return [
                ToolDef(str(i["name"]), str(i["description"]), dict(i["parameters"]), bool(i.get("requires_confirmation", False)))
                for i in items if isinstance(i, dict)
            ]
        except (ValueError, KeyError, TypeError):
            logger.warning("Tool definitions failed: category=bad_response")
            return None

    async def call(self, *, token: str, agent_id: str, name: str, arguments: dict, confirmed: bool) -> ToolOutcome:
        """Forward one call. Every failure becomes an error OUTCOME: the model is told the truth, nothing is faked."""
        agent = self._agent(agent_id)
        if self._base_url is None or agent is None:
            return ToolOutcome("error", message="Tools are not available right now.", error_code="unavailable")
        try:
            response = await self._http().post(
                f"{self._base_url}/api/v1/agents/{agent}/tools/call",
                headers={"Authorization": f"Bearer {token}"},
                json={"name": name, "arguments": arguments, "confirmed": confirmed},
            )
        except httpx.TimeoutException:
            logger.warning("Tool call failed: category=timeout tool=%s", name)
            return ToolOutcome("error", message="The tool took too long to answer.", error_code="timeout")
        except httpx.HTTPError as exc:
            logger.warning("Tool call failed: category=network type=%s tool=%s", type(exc).__name__, name)
            return ToolOutcome("error", message="The tool service could not be reached.", error_code="unavailable")
        if response.status_code == 429:
            return ToolOutcome("error", message="Too many tool calls right now. Try again in a minute.", error_code="rate_limited")
        if response.status_code == 404:
            return ToolOutcome("error", message="That tool is not available.", error_code="tool_not_available")
        if response.status_code != 200:
            logger.warning("Tool call failed: category=http status=%d tool=%s", response.status_code, name)
            return ToolOutcome("error", message="The tool could not be run.", error_code="http_error")
        try:
            body = response.json()
            status = body["status"]
            if status not in ("success", "error", "confirmation_required"):
                raise ValueError
            return ToolOutcome(status, content=str(body.get("content") or "")[:MAX_RESULT_CHARS], message=body.get("message"), error_code=body.get("error_code"))
        except (ValueError, KeyError, TypeError):
            logger.warning("Tool call failed: category=bad_response tool=%s", name)
            return ToolOutcome("error", message="The tool returned an unreadable answer.", error_code="bad_response")

    async def emit_event(self, *, token: str, agent_id: str, event: str, session_id: str, transcript: list[dict]) -> bool:
        """Tell the Backend a call started/ended so it can run that agent's enabled workflows. Never raises: returns False."""
        agent = self._agent(agent_id)
        if self._base_url is None or agent is None:
            return False
        try:
            response = await self._http().post(
                f"{self._base_url}/api/v1/agents/{agent}/workflows/events", headers={"Authorization": f"Bearer {token}"},
                json={"event": event, "session_id": session_id[:120], "transcript": transcript},
            )
        except httpx.TimeoutException:
            logger.warning("Workflow event failed: event=%s category=timeout", event)
            return False
        except httpx.HTTPError as exc:
            logger.warning("Workflow event failed: event=%s category=network type=%s", event, type(exc).__name__)
            return False
        if response.status_code not in (200, 202):
            logger.warning("Workflow event failed: event=%s category=http status=%d", event, response.status_code)  # e.g. 401: the token expired
            return False
        logger.info("workflow event sent: event=%s", event)
        return True

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


# ------------------------------------------------------------------ the user's "yes"

_YES = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "correct", "right", "please", "go", "proceed", "do",
    "haan", "han", "haa", "ha", "ji", "bilkul", "theek", "thik", "kar", "kardo", "karo", "karna", "हाँ", "हां", "जी", "ठीक", "बिल्कुल", "कर",
}
_NO = {"no", "nope", "not", "dont", "don't", "do not", "cancel", "stop", "wait", "never", "nahi", "nahin", "mat", "ruko", "nai", "नहीं", "मत", "रुको"}
_WORDS = re.compile(r"[\wऀ-ॿ']+", re.UNICODE)  # \w alone splits Devanagari at its vowel signs


def is_affirmative(text: str) -> bool:
    """True only for a short, plain yes ("yes please", "haan kar do", "ok go ahead"). Anything long, mixed with a
    refusal, or a question is NOT a confirmation: when in doubt the action is not run and the user is asked again."""
    words = [w.lower() for w in _WORDS.findall(text or "")]
    if not words or len(words) > 8 or "?" in text:
        return False
    if any(w in _NO for w in words):
        return False
    return words[0] in _YES and all(w in _YES or w in {"ahead", "it", "that", "this", "now", "again", "thanks", "thank", "you", "hai", "do", "to", "dena", "de"} for w in words)


@dataclass
class ToolPhase:
    """What the tool phase of one turn produced, for the system instruction of the final answer."""

    defs: list[ToolDef]
    executed: list[tuple[str, ToolOutcome]]
    problem: str | None = None  # "unavailable": the model could not be asked / "limit": further calls were not made
