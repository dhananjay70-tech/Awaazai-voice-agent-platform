from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.prompts import build_task_instruction

router = APIRouter(tags=["llm"])


class ProviderStatus(BaseModel):
    provider: str
    model: str | None
    priority: int | None
    configured: bool
    state: str  # available | cooling_down | not_configured
    cooldown_remaining_seconds: int
    last_failure: str | None  # a category such as rate_limit, auth, timeout; never a provider message


class LlmStatus(BaseModel):
    providers: list[ProviderStatus]


@router.get("/llm/status", response_model=LlmStatus)
def llm_status(request: Request) -> LlmStatus:
    """Which AI providers are configured and healthy, in the order they are tried.

    Names, model ids and failure categories only: no keys, no provider messages, no prompts. VoiceAgent has no
    authentication of its own (bind it to 127.0.0.1); the Backend serves this to signed-in users only.
    """
    return LlmStatus(providers=[ProviderStatus(**item) for item in request.app.state.chat_service.provider_status()])


class CompleteRequest(BaseModel):
    """A one-shot task for the Backend's workflows. The Backend picks the TASK and supplies DATA; the instruction is written
    here, so a workflow cannot inject its own system prompt."""

    model_config = ConfigDict(extra="forbid")

    task: Literal["summarize", "extract", "judge"]
    text: str = Field(min_length=1, max_length=30_000)
    max_words: int = Field(default=120, ge=20, le=300)
    focus: str | None = Field(default=None, max_length=200)
    fields: list[dict] | None = Field(default=None, max_length=15)


class CompleteResponse(BaseModel):
    text: str
    model: str | None


@router.post("/llm/complete", response_model=CompleteResponse)
async def llm_complete(payload: CompleteRequest, request: Request) -> CompleteResponse:
    """Stateless model call (no session, no history) used by workflow steps. Same providers and fallback as conversations."""
    chat = request.app.state.chat_service
    instruction = build_task_instruction(payload.task, max_words=payload.max_words, focus=payload.focus, fields=payload.fields or [])
    text = await chat.complete(system_instruction=instruction, text=f"<data>\n{payload.text.replace('</data>', '')}\n</data>")
    return CompleteResponse(text=text, model=chat.model)

