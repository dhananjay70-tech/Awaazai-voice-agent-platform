"""One turn of an AUTOMATED agent test. The Backend binds a test session (POST /voice/session with test_mode) and then sends
the scripted user messages here, one per turn. The reply comes from the same ChatService as a real conversation (the agent's
prompt, its knowledge retrieval and its enabled tools), and the answer carries what the knowledge and tool phases did so the
Backend can check expectations: source NAMES and tool names + statuses only, never passages, arguments or results.

Only sessions created with test_mode can be driven from here, so this cannot be used to read or extend a real conversation.
"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.prompts import Language
from app.schemas import MAX_MESSAGE_CHARS, SESSION_ID_PATTERN

router = APIRouter(tags=["agent-test"])


class TestTurnRequest(BaseModel):
    __test__ = False  # not a pytest class

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    message: str = Field(max_length=MAX_MESSAGE_CHARS)
    language: Language = "english"

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message must contain non-whitespace text")
        return value


class TestTurnResponse(BaseModel):
    __test__ = False

    reply: str
    model: str | None
    knowledge: dict
    tools: dict


@router.post("/agent-test/turn", response_model=TestTurnResponse)
async def agent_test_turn(payload: TestTurnRequest, request: Request) -> TestTurnResponse:
    service = request.app.state.chat_service
    session = service._store.get(payload.session_id)
    if session is None or not session.test_mode:
        raise HTTPException(status_code=404, detail="Test session not found")
    reply = await service.chat(message=payload.message, session_id=payload.session_id, language=payload.language)
    knowledge = session.last_knowledge or {"enabled": False}
    tools = session.last_tools or {"enabled": False}
    return TestTurnResponse(
        reply=reply,
        model=service.model,
        knowledge={
            "enabled": bool(knowledge.get("enabled")), "ok": knowledge.get("ok"), "passages": knowledge.get("passages", 0),
            "sources": [str(item.get("name")) for item in knowledge.get("sources", []) if isinstance(item, dict) and item.get("name")],
        },
        tools={
            "enabled": bool(tools.get("enabled")), "ok": tools.get("ok"),
            "calls": [{"name": str(c.get("name")), "status": str(c.get("status"))} for c in tools.get("calls", []) if isinstance(c, dict)],
        },
    )
