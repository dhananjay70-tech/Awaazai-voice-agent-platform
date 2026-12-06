import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class VoiceSessionCreate(BaseModel):
    """Ask the Main Backend to create a voice session on the VoiceAgent service.

    `language` is the voice pipeline language (not the agent's BCP-47 tag). `agent_id` is optional: without it a
    general (unbound) session is created, e.g. for the standalone voice test page.
    """

    model_config = ConfigDict(extra="forbid")

    agent_id: uuid.UUID | None = None
    language: Literal["english", "hindi", "hinglish"] = "english"
    voice: str | None = Field(default=None, max_length=100)


class VoiceSessionCreated(BaseModel):
    """Everything the browser needs to open the WebSocket: URL plus the short-lived session ticket."""

    session_id: str
    agent_id: str | None = None
    language: str
    voice: str | None = None
    ws_url: str
    ws_token: str
    ws_token_expires_at: int
    knowledge_enabled: bool = False
    knowledge_problem: str | None = None
    history_enabled: bool = False
    history_problem: str | None = None


class VoiceSessionEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=120)
