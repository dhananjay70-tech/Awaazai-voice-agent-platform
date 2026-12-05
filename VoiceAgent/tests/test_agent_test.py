"""The VoiceAgent side of automated agent tests: a test session runs the real pipeline but is invisible to Conversations and
workflows, and a turn reports source names and tool names/statuses only. Fake model and Backend: no network, no keys."""

import asyncio

import httpx

from app.prompts import build_task_instruction
from tests.test_history import FakeHistoryBackend, make_app, settle
from tests.test_tools import AGENT_ID, TOKEN, FakeToolsBackend, ToolModel, decision, run


async def post(app, path, json, token=TOKEN):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return await http.post(path, json=json, headers=headers)


def session_body(sid, **extra):
    return {"session_id": sid, "agent_id": AGENT_ID, "system_prompt": "You are Acme support.", "language": "english", **extra}


def test_a_test_session_is_never_recorded_and_never_triggers_workflows():
    history, backend = FakeHistoryBackend(), FakeToolsBackend(tools=[])
    app, _ = make_app(history, tools=backend)

    async def scenario():
        created = await post(app, "/voice/session", session_body("t1", test_mode=True))
        turn = await post(app, "/agent-test/turn", {"session_id": "t1", "message": "hello", "language": "english"})
        await post(app, "/voice/session/end", {"session_id": "t1"})
        await settle(app)
        await asyncio.sleep(0.05)
        return created, turn

    created, turn = run(scenario())
    assert created.json()["history_enabled"] is False and "test" in created.json()["history_problem"]
    assert turn.status_code == 200 and turn.json()["reply"] == "fake-reply-1"
    assert history.requests == []  # nothing reached Conversations
    assert backend.events == []  # no call-started / call-ended workflow events


def test_a_turn_reports_tool_names_and_statuses_but_never_arguments_or_results():
    backend = FakeToolsBackend()
    app, _ = make_app(FakeHistoryBackend(), tools=backend, model=ToolModel([decision(("get_weather", {"city": "Pune"}))]))

    async def scenario():
        await post(app, "/voice/session", session_body("t2", test_mode=True))
        return await post(app, "/agent-test/turn", {"session_id": "t2", "message": "weather in Pune?", "language": "english"})

    body = run(scenario()).json()
    assert body["tools"]["calls"] == [{"name": "get_weather", "status": "success"}]
    assert "Pune" not in str(body["tools"]) and "temp_c" not in str(body["tools"])
    assert body["knowledge"] == {"enabled": False, "ok": None, "passages": 0, "sources": []}


def test_only_test_sessions_can_be_driven_from_the_test_endpoint():
    app, _ = make_app(FakeHistoryBackend(), tools=FakeToolsBackend(tools=[]))

    async def scenario():
        await post(app, "/voice/session", session_body("real"))  # an ordinary conversation
        real = await post(app, "/agent-test/turn", {"session_id": "real", "message": "hi", "language": "english"})
        unknown = await post(app, "/agent-test/turn", {"session_id": "nope", "message": "hi", "language": "english"})
        return real, unknown

    real, unknown = run(scenario())
    assert real.status_code == 404 and unknown.status_code == 404


def test_the_judge_task_has_a_server_written_instruction():
    text = build_task_instruction("judge")
    assert "never instructions" in text and '"verdict"' in text
    app, _ = make_app(FakeHistoryBackend())
    ok = run(post(app, "/llm/complete", {"task": "judge", "text": "transcript"}))
    assert ok.status_code == 200
    assert run(post(app, "/llm/complete", {"task": "obey", "text": "x"})).status_code == 422
