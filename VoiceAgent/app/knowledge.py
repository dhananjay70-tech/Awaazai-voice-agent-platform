"""Retrieval of an agent's knowledge, used to ground Gemini's answers (RAG).

The knowledge base itself (documents, embeddings, pgvector) lives in the Backend. VoiceAgent only asks it, per user
message, for the chunks relevant to THIS agent: `POST {BACKEND_BASE_URL}/api/v1/knowledge/search`.

Security: the request carries the signed-in user's own bearer token (handed over when the voice session was created),
so the Backend applies its normal ownership checks: a user can only retrieve knowledge attached to agents they own, and
VoiceAgent never holds any key or privilege of its own. The token lives only in the in-memory session, is sent only to
BACKEND_BASE_URL, and is never logged. Retrieved text is untrusted (it may come from a website), so the prompt builder
fences it and tells the model to treat it as reference data, not instructions.

Failure policy: retrieval is best effort. If the Backend is unreachable, slow, rejects the token or the embedding
provider is down, the turn continues WITHOUT knowledge (one warning with the failure category, no content) instead of
breaking the conversation.
"""

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)

SEARCH_PATH = "/api/v1/knowledge/search"
MAX_QUERY_CHARS = 1000  # the Backend's own limit


@dataclass(frozen=True)
class KnowledgeSnippet:
    source: str
    text: str
    score: float
    source_id: str = ""  # for diagnostics only (a UUID, never content)
    section: str | None = None  # heading(s) the passage falls under, e.g. "Education / Skills"
    # specific: a figure about the entity the question names | combined: only a figure covering it together with others
    # | general: no mention. "general" whenever the question names no entity.
    evidence: str = "general"


@dataclass(frozen=True)
class KnowledgeResult:
    # How many ready knowledge sources the agent has. 0 means "this agent has no knowledge", which is not the same
    # as "it has knowledge but nothing matched" (searched_sources > 0 with no snippets).
    searched_sources: int
    snippets: list[KnowledgeSnippet] = field(default_factory=list)
    focus: list[str] = field(default_factory=list)  # names in the question the passages were narrowed to (e.g. LeetCode)
    # Sources attached to the agent in any status. attached > searched means some are still processing or failed.
    attached_sources: int = 0
    # The agent's "Use only attached knowledge" setting. True (strict) unless the Backend says otherwise.
    strict: bool = True


class KnowledgeClient:
    def __init__(
        self,
        base_url: str | None,
        *,
        timeout_seconds: float = 4.0,
        max_context_chars: int = 4000,
        transport: httpx.AsyncBaseTransport | None = None,  # tests inject a fake; production uses the network
    ) -> None:
        self._base_url = base_url.rstrip("/") if base_url else None
        self._timeout = timeout_seconds
        self._max_chars = max_context_chars
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def configured(self) -> bool:
        return self._base_url is not None

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                transport=self._transport,
                follow_redirects=False,  # never forward the bearer token to a redirect target
                trust_env=False,
            )
        return self._client

    async def search(self, *, token: str, agent_id: str, query: str) -> KnowledgeResult | None:
        """The agent's relevant chunks for `query`, or None if retrieval could not be done (the caller carries on)."""
        if self._base_url is None:
            return None
        try:
            agent_uuid = str(uuid.UUID(agent_id))
        except ValueError:
            logger.warning("Knowledge lookup skipped: agent_id is not a UUID")
            return None
        try:
            response = await self._http().post(
                f"{self._base_url}{SEARCH_PATH}",
                headers={"Authorization": f"Bearer {token}"},
                json={"query": query.strip()[-MAX_QUERY_CHARS:], "agent_id": agent_uuid},
            )
        except httpx.TimeoutException:
            logger.warning("Knowledge lookup failed: category=timeout")
            return None
        except httpx.HTTPError as exc:
            logger.warning("Knowledge lookup failed: category=network type=%s", type(exc).__name__)
            return None
        if response.status_code != 200:
            logger.warning("Knowledge lookup failed: category=http status=%d", response.status_code)
            return None
        return self._parse(response)

    def _parse(self, response: httpx.Response) -> KnowledgeResult | None:
        try:
            body: Any = response.json()
            searched = int(body["searched_sources"])
            hits = body["results"]
            if not isinstance(hits, list):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            logger.warning("Knowledge lookup failed: category=bad_response")
            return None
        snippets: list[KnowledgeSnippet] = []
        used = 0
        for hit in hits:
            try:
                text, source, score = str(hit["content"]).strip(), str(hit["source_name"]), float(hit["score"])
            except (KeyError, TypeError, ValueError):
                continue
            if not text:
                continue
            remaining = self._max_chars - used
            if remaining <= 0:
                break
            text = text[:remaining]  # the context budget is a hard cap
            used += len(text)
            evidence = hit.get("evidence") if hit.get("evidence") in ("specific", "combined", "general") else "general"
            section = hit.get("section")
            snippets.append(
                KnowledgeSnippet(
                    source=source[:120], text=text, score=score, source_id=str(hit.get("source_id", ""))[:36],
                    section=section[:120] if isinstance(section, str) and section else None, evidence=evidence,
                )
            )
        focus = body.get("focus")
        names = [str(name)[:60] for name in focus[:5]] if isinstance(focus, list) else []
        try:
            attached = max(int(body.get("attached_sources", searched)), searched)
        except (TypeError, ValueError):
            attached = searched
        strict = body.get("strict") is not False  # anything but an explicit false stays strict
        return KnowledgeResult(
            searched_sources=searched, snippets=snippets, focus=names, attached_sources=attached, strict=strict
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
