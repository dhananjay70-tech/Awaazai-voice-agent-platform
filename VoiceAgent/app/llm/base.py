"""Provider-independent LLM interface. Routes and services depend on this, never on a vendor SDK."""

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True)
class ToolDef:
    """A tool the model may ask for. Comes from the Backend, already limited to this agent's enabled tools."""

    name: str
    description: str
    parameters: dict  # JSON schema: {"type": "object", "properties": {...}, "required": [...]}
    requires_confirmation: bool = False


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict


@dataclass(frozen=True)
class ToolDecision:
    """What the model did when offered tools: asked for calls, or answered in text (which is then ignored)."""

    calls: list[ToolCall]
    text: str = ""
    # The provider's own message that contained the calls, to be replayed UNCHANGED next round. Gemini 3 attaches a
    # `thought_signature` to its function calls and rejects (HTTP 400) a history where it is missing, so a call rebuilt
    # from just its name and arguments cannot be sent back.
    raw: object | None = None


@dataclass(frozen=True)
class ToolTurn:
    """One round of an in-progress tool conversation: the calls the model made and what the Backend answered."""

    calls: list[ToolCall]
    results: list[dict]  # same order as calls: {"status", "content", "message"}
    raw: object | None = None  # ToolDecision.raw of the round these calls came from


class LLMProvider(Protocol):
    model: str

    async def generate(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> str:
        """Return the assistant's reply to the conversation.

        `system_instruction` is trusted, server-written text and is passed separately from `messages`
        (which contain user-supplied text). Implementations must raise the LLM*Error types from
        app.errors for every failure and must never return an empty or fabricated reply.
        """
        ...

    def stream(self, *, system_instruction: str, messages: Sequence[ChatMessage]) -> AsyncIterator[str]:
        """Yield the reply as text chunks, as soon as the provider produces them (an async generator).

        Same contract as generate(): failures raise the LLM*Error types and an empty reply raises
        LLMBadResponseError. Closing the iterator (aclose) or cancelling the consuming task must stop the
        upstream request, so no generation keeps running for a client that is gone.
        """
        ...

    async def aclose(self) -> None:
        """Release network resources."""
        ...
