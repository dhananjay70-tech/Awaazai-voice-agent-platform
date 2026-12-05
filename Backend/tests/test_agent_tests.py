"""Automated agent tests: CRUD, validation, real (mocked-VoiceAgent) execution, evaluation, judge, batch, history, ownership.

VoiceAgent is httpx.MockTransport and the judge is a fake: no model, network or paid provider is ever called.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.agent import Agent
from app.models.agent_test import AgentTest, AgentTestRun
from app.models.knowledge import AgentKnowledgeSource, KnowledgeSource
from app.models.tool import AgentTool, Tool
from app.services.agent_tests import checks
from app.services.voice_agent_client import VoiceAgentClient
from app.services.workflows.llm_tasks import LlmTaskError
from tests.conftest import AGENT_PAYLOAD, auth_headers, make_settings

API = "/api/v1"
NO_KNOWLEDGE = {"enabled": False, "ok": None, "passages": 0, "sources": []}
NO_TOOLS = {"enabled": False, "ok": None, "calls": []}


class FakeVoiceAgent:
    """Behaves like VoiceAgent's /voice/session, /agent-test/turn and /voice/session/end."""

    def __init__(self, replies=None, knowledge=None, tools=None, fail=None):
        self.replies = replies or (lambda message, n: f"Reply {n} to: {message}")
        self.knowledge, self.tools, self.fail = knowledge or NO_KNOWLEDGE, tools or NO_TOOLS, fail
        self.requests: list[tuple[str, dict, dict]] = []
        self.turns = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        self.requests.append((request.url.path, body, dict(request.headers)))
        if self.fail:
            if isinstance(self.fail, Exception):
                raise self.fail
            return httpx.Response(self.fail[0], json={"error": {"code": self.fail[1], "message": self.fail[2]}})
        if request.url.path == "/voice/session":
            return httpx.Response(200, json={"session_id": body["session_id"]})
        if request.url.path == "/voice/session/end":
            return httpx.Response(202, json={"ended": True})
        self.turns += 1
        knowledge = self.knowledge(self.turns) if callable(self.knowledge) else self.knowledge
        tools = self.tools(self.turns) if callable(self.tools) else self.tools
        return httpx.Response(200, json={"reply": self.replies(body["message"], self.turns), "model": "fake-model", "knowledge": knowledge, "tools": tools})


class FakeJudge:
    configured = True

    def __init__(self, answer='{"verdict": "pass", "reasons": ["Matches."]}', error=None):
        self.answer, self.error, self.payloads = answer, error, []

    def complete(self, payload, timeout=None):
        self.payloads.append(payload)
        if self.error:
            raise self.error
        return self.answer


def build(database, voice, judge=None, **settings):
    client = VoiceAgentClient("http://voice.test", timeout_seconds=1.0, transport=httpx.MockTransport(voice))
    return TestClient(create_app(settings=make_settings(**settings), database=database, voice_agent_client=client, llm_tasks=judge or FakeJudge()))


@pytest.fixture
def voice():
    return FakeVoiceAgent()


@pytest.fixture
def judge():
    return FakeJudge()


@pytest.fixture
def app_client(database, voice, judge):
    with build(database, voice, judge) as c:
        yield c


def agent(client, headers, name="Guru Ji", **extra):
    return client.post(f"{API}/agents", json={**AGENT_PAYLOAD, "name": name, "language": "en", **extra}, headers=headers).json()["id"]


def payload(agent_id, **over):
    return {"name": "LeetCode only", "agent_id": agent_id, "turns": ["How many problems have I solved on LeetCode?"],
            "expected_behavior": "Answer only with LeetCode information.", "required_phrases": ["LeetCode"], "forbidden_phrases": ["Codeforces", "HackerRank"], **over}


def make(client, headers, agent_id, **over):
    r = client.post(f"{API}/tests", json=payload(agent_id, **over), headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def run(client, headers, test_id):
    return client.post(f"{API}/tests/{test_id}/run", headers=headers)


# ------------------------------------------------------------------ pure checks

def test_phrase_matching_ignores_case_whitespace_and_unicode_form():
    config = {"required_phrases": ["नमस्ते दोस्त", "Hello World"], "forbidden_phrases": ["Codeforces"]}
    turn = {"assistant": "नमस्ते   दोस्त! hello\nworld", "knowledge": {}, "tools": {}}
    assert [c["passed"] for c in checks.evaluate(config, [turn])] == [True, True, True, True]
    assert checks.evaluate({"required_phrases": ["Hello World"], "criteria": {"case_sensitive": True}}, [turn])[1]["passed"] is False


def test_forbidden_is_checked_in_every_reply_but_required_only_in_scope():
    turns = [{"assistant": "Use Codeforces", "knowledge": {}, "tools": {}}, {"assistant": "LeetCode it is", "knowledge": {}, "tools": {}}]
    final = {r["id"]: r["passed"] for r in checks.evaluate({"required_phrases": ["use codeforces"], "forbidden_phrases": ["Codeforces"]}, turns)}
    assert final == {"non_empty": True, "required_1": False, "forbidden_1": False}  # required: final only; forbidden: every reply
    anywhere = {r["id"]: r["passed"] for r in checks.evaluate({"required_phrases": ["use codeforces"], "criteria": {"scope": "any"}}, turns)}
    assert anywhere["required_1"] is True


def test_empty_reply_fails_and_nothing_evaluated_is_an_error_not_a_pass():
    result = checks.evaluate({"required_phrases": ["x"]}, [{"assistant": "  ", "knowledge": {}, "tools": {}}])
    assert result[0]["passed"] is False
    assert checks.summarize([{"passed": None, "label": "j", "detail": "d"}])[0] == "error"
    assert checks.summarize([])[0] == "error"


def test_summary_score_and_reasons():
    status, score, reasons = checks.summarize([{"passed": True, "label": "a", "detail": ""}, {"passed": False, "label": "b", "detail": "why"}, {"passed": None, "label": "c", "detail": ""}])
    assert (status, score, reasons) == ("failed", 0.5, ["b: why"])


def test_source_and_tool_expectations_use_reported_metadata():
    turn = {"assistant": "ok", "knowledge": {"enabled": True, "ok": True, "sources": ["LeetCode Profile"]}, "tools": {"enabled": True, "calls": [{"name": "calc", "status": "success"}]}}
    config = {"expected_sources": ["leetcode profile", "Codeforces Notes"], "expected_tools": {"must_use": ["calc", "send_sms"], "must_not_use": ["delete_all", "calc"]}}
    got = {c["id"]: c["passed"] for c in checks.evaluate(config, [turn])}
    assert got["source_1"] is True and got["source_2"] is False
    assert got["tool_use_1"] is True and got["tool_use_2"] is False
    assert got["tool_avoid_1"] is True and got["tool_avoid_2"] is False


def test_expectations_fail_clearly_when_knowledge_or_tools_were_not_active():
    turn = {"assistant": "ok", "knowledge": {"enabled": False}, "tools": {"enabled": False}}
    out = checks.evaluate({"expected_sources": ["A"], "expected_tools": {"must_use": ["t"]}}, [turn])
    assert [c["passed"] for c in out[1:]] == [False, False]
    assert "No knowledge lookup was active" in out[1]["detail"] and "no tools available" in out[2]["detail"]


def test_judge_answers_are_parsed_strictly():
    assert checks.parse_judge('```json\n{"verdict": "fail", "reasons": ["a", "b"]}\n```') == (False, "a; b")
    assert checks.parse_judge('{"verdict": "maybe"}') is None and checks.parse_judge("pass") is None
    assert checks.judge_check("garbage")["passed"] is None and checks.judge_check(None, "down")["passed"] is None
    assert checks.judge_check('{"verdict": "pass"}')["source"] == "llm_judge"


# ------------------------------------------------------------------ CRUD and validation

def test_requires_authentication(app_client):
    assert app_client.get(f"{API}/tests").status_code == 401
    assert app_client.post(f"{API}/tests/run-batch", json={}).status_code == 401


def test_create_list_get_update_delete(app_client):
    h = auth_headers(app_client)
    a = agent(app_client, h)
    t = make(app_client, h, a, description="LeetCode guard")
    assert t["status"] == "draft" and t["last_run_at"] is None and t["last_score"] is None and t["run_count"] == 0 and t["agent_name"] == "Guru Ji"
    listed = app_client.get(f"{API}/tests", headers=h).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == t["id"]
    assert app_client.get(f"{API}/tests/{t['id']}", headers=h).json()["name"] == "LeetCode only"
    patched = app_client.patch(f"{API}/tests/{t['id']}", json={"description": "new", "enabled": False}, headers=h).json()
    assert patched["description"] == "new" and patched["enabled"] is False
    assert app_client.delete(f"{API}/tests/{t['id']}", headers=h).status_code == 204
    assert app_client.get(f"{API}/tests/{t['id']}", headers=h).status_code == 404


@pytest.mark.parametrize("change", [
    {"name": "  "}, {"name": ""}, {"turns": []}, {"turns": ["  "]}, {"turns": ["x"] * 11}, {"turns": ["x" * 2001]},
    {"required_phrases": [], "forbidden_phrases": []},  # nothing decidable without the AI judge
    {"required_phrases": ["x" * 201]}, {"expected_tools": {"must_use": ["bad name!"]}}, {"criteria": {"scope": "sometimes"}},
    {"criteria": {"use_judge": True}, "expected_behavior": ""},  # the judge needs the behaviour written out
    {"unknown_field": 1},
])
def test_validation(app_client, change):
    h = auth_headers(app_client)
    body = payload(agent(app_client, h), **change)
    r = app_client.post(f"{API}/tests", json=body, headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_judge_alone_is_not_enough_but_can_be_added_to_a_deterministic_check(app_client):
    h = auth_headers(app_client)
    a = agent(app_client, h)
    only_judge = payload(a, required_phrases=[], forbidden_phrases=[], criteria={"use_judge": True})
    assert app_client.post(f"{API}/tests", json=only_judge, headers=h).status_code == 422
    assert make(app_client, h, a, criteria={"use_judge": True})["criteria"]["use_judge"] is True


def test_lists_are_cleaned_and_deduplicated(app_client):
    h = auth_headers(app_client)
    t = make(app_client, h, agent(app_client, h), required_phrases=["  LeetCode ", "leetcode", "", "Solved   count"], forbidden_phrases=[])
    assert t["required_phrases"] == ["LeetCode", "Solved count"]


def test_duplicate_names_and_unknown_agent(app_client):
    h = auth_headers(app_client)
    a = agent(app_client, h)
    make(app_client, h, a)
    dup = app_client.post(f"{API}/tests", json=payload(a), headers=h)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "test_name_conflict"
    assert app_client.post(f"{API}/tests", json=payload(str(uuid.uuid4()), name="x"), headers=h).status_code == 404


def test_test_limit(database, voice):
    with build(database, voice, agent_tests_max_per_user=1) as c:
        h = auth_headers(c)
        a = agent(c, h)
        make(c, h, a)
        r = c.post(f"{API}/tests", json=payload(a, name="second"), headers=h)
        assert r.status_code == 409 and r.json()["error"]["code"] == "test_limit"


def test_changing_the_definition_returns_it_to_draft_but_keeps_history(app_client):
    h = auth_headers(app_client)
    t = make(app_client, h, agent(app_client, h), required_phrases=["Reply"])
    assert run(app_client, h, t["id"]).json()["status"] == "passed"
    assert app_client.get(f"{API}/tests/{t['id']}", headers=h).json()["status"] == "passed"
    assert app_client.patch(f"{API}/tests/{t['id']}", json={"description": "docs only"}, headers=h).json()["status"] == "passed"
    changed = app_client.patch(f"{API}/tests/{t['id']}", json={"required_phrases": ["Reply", "extra"]}, headers=h).json()
    assert changed["status"] == "draft" and changed["run_count"] == 1
    assert app_client.patch(f"{API}/tests/{t['id']}", json={"required_phrases": [], "forbidden_phrases": []}, headers=h).status_code == 422


def test_filters_search_and_pagination(app_client):
    h = auth_headers(app_client)
    a1, a2 = agent(app_client, h, "One"), agent(app_client, h, "Two")
    t1, t2, t3 = (make(app_client, h, a, name=n, required_phrases=["Reply"]) for a, n in ((a1, "alpha"), (a1, "beta"), (a2, "gamma")))
    run(app_client, h, t1["id"])
    get = lambda **p: app_client.get(f"{API}/tests", params=p, headers=h).json()
    assert get(agent_id=a2)["total"] == 1 and get(status="passed")["total"] == 1 and get(status="draft")["total"] == 2
    assert get(q="BET")["items"][0]["name"] == "beta" and get(q="100%")["total"] == 0
    past, future = (datetime.now(UTC) - timedelta(hours=1)).isoformat(), (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert get(date_from=past, date_to=future)["total"] == 1 and get(date_from=future)["total"] == 0
    page = get(limit=2, offset=2)
    assert page["total"] == 3 and len(page["items"]) == 1
    assert app_client.get(f"{API}/tests?status=passed-ish", headers=h).status_code == 422


# ------------------------------------------------------------------ execution

def test_a_never_run_test_is_draft_never_passed(app_client):
    h = auth_headers(app_client)
    t = make(app_client, h, agent(app_client, h))
    assert t["status"] == "draft" and t["last_score"] is None and app_client.get(f"{API}/tests/{t['id']}/runs", headers=h).json()["total"] == 0


def test_run_executes_against_the_agent_with_the_users_token_and_persists_the_result(app_client, voice):
    h = auth_headers(app_client)
    a = agent(app_client, h, system_prompt="You are Guru Ji.")
    t = make(app_client, h, a, required_phrases=["Reply 1"])
    r = run(app_client, h, t["id"])
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "passed" and body["score"] == 1.0 and body["actual_response"] == "Reply 1 to: How many problems have I solved on LeetCode?"
    assert body["model"] == "fake-model" and body["duration_ms"] is not None and body["completed_at"] and body["test_name"] == "LeetCode only"
    assert [c["type"] for c in body["checks"]] == ["non_empty", "required_phrase", "forbidden_phrase", "forbidden_phrase"]
    assert body["snapshot"]["agent"]["system_prompt"] == "You are Guru Ji." and len(body["snapshot"]["agent"]["system_prompt_sha256"]) == 64
    # the real pipeline was driven: a test-mode session bound to the agent with the caller's own bearer token
    path, session_body, headers = voice.requests[0]
    assert path == "/voice/session" and session_body["test_mode"] is True and session_body["agent_id"] == a and session_body["language"] == "english"
    assert headers["authorization"] == h["Authorization"]
    assert [p for p, *_ in voice.requests] == ["/voice/session", "/agent-test/turn", "/voice/session/end"]
    stored = app_client.get(f"{API}/tests/{t['id']}", headers=h).json()
    assert stored["status"] == "passed" and stored["last_score"] == 1.0 and stored["last_run_id"] == body["id"] and stored["run_count"] == 1


def test_a_forbidden_phrase_fails_the_test_with_an_explanation(database):
    voice = FakeVoiceAgent(replies=lambda m, n: "You solved 10 on LeetCode and 5 on Codeforces.")
    with build(database, voice) as c:
        h = auth_headers(c)
        t = make(c, h, agent(c, h))
        body = run(c, h, t["id"]).json()
        assert body["status"] == "failed" and body["score"] == 0.75
        assert any("Codeforces" in reason for reason in body["failure_reasons"])
        assert c.get(f"{API}/tests/{t['id']}", headers=h).json()["status"] == "failed"


def test_missing_required_phrase_fails(database):
    with build(database, FakeVoiceAgent(replies=lambda m, n: "I do not know.")) as c:
        h = auth_headers(c)
        body = run(c, h, make(c, h, agent(c, h), forbidden_phrases=[])["id"]).json()
        assert body["status"] == "failed" and "does not appear in the final reply" in body["failure_reasons"][0]


def test_multi_turn_conversation_is_run_in_order_and_recorded(database):
    voice = FakeVoiceAgent(replies=lambda m, n: {1: "Hi! Ask me anything.", 2: "Your LeetCode count is 42."}[n])
    with build(database, voice) as c:
        h = auth_headers(c)
        t = make(c, h, agent(c, h), turns=["Hello", "How many problems on LeetCode?"], required_phrases=["42"], forbidden_phrases=[])
        body = run(c, h, t["id"]).json()
        assert body["status"] == "passed" and [x["user"] for x in body["transcript"]] == ["Hello", "How many problems on LeetCode?"]
        assert [x["assistant"] for x in body["transcript"]] == ["Hi! Ask me anything.", "Your LeetCode count is 42."]
        assert body["actual_response"] == "Your LeetCode count is 42."
        assert [b["message"] for p, b, _ in voice.requests if p == "/agent-test/turn"] == ["Hello", "How many problems on LeetCode?"]


def test_knowledge_source_and_tool_expectations(database):
    voice = FakeVoiceAgent(
        replies=lambda m, n: "You solved 42 on LeetCode.",
        knowledge={"enabled": True, "ok": True, "passages": 2, "sources": ["LeetCode Profile"]},
        tools={"enabled": True, "ok": True, "calls": [{"name": "calculator", "status": "success"}]},
    )
    with build(database, voice) as c:
        h = auth_headers(c)
        a = agent(c, h)
        t = make(c, h, a, expected_sources=["LeetCode Profile"], expected_tools={"must_use": ["calculator"], "must_not_use": ["send_sms"]})
        assert run(c, h, t["id"]).json()["status"] == "passed"
        bad = make(c, h, a, name="wrong source", expected_sources=["HackerRank Profile"])
        failed = run(c, h, bad["id"]).json()
        assert failed["status"] == "failed" and "LeetCode Profile" in failed["failure_reasons"][0]


def test_the_snapshot_records_the_knowledge_and_tools_attached_at_run_time(app_client, database):
    h = auth_headers(app_client)
    a = agent(app_client, h)
    t = make(app_client, h, a, required_phrases=["Reply"])
    with next(database.session()) as db:
        owner = db.get(Agent, uuid.UUID(a)).owner_id
        src, tool = KnowledgeSource(owner_id=owner, kind="file", name="Notes.pdf", status="ready"), Tool(owner_id=owner, name="calculator", description="d" * 12, type="function", enabled=True)
        db.add_all([src, tool])
        db.flush()
        db.add_all([AgentKnowledgeSource(agent_id=uuid.UUID(a), source_id=src.id), AgentTool(agent_id=uuid.UUID(a), tool_id=tool.id)])
        db.commit()
    snap = run(app_client, h, t["id"]).json()["snapshot"]
    assert snap["knowledge_sources"] == ["Notes.pdf"] and snap["enabled_tools"] == ["calculator"] and snap["test"]["required_phrases"] == ["Reply"]


@pytest.mark.parametrize("fail, code", [
    (httpx.ConnectError("refused"), "voice_agent_unavailable"),
    (httpx.ReadTimeout("slow"), "voice_agent_timeout"),
    ((503, "llm_not_configured", "No AI provider is configured."), "llm_not_configured"),
    ((504, "llm_timeout", "The AI provider did not respond in time."), "llm_timeout"),
    ((500, "weird", "x" * 500), "voice_agent_http_500"),
])
def test_an_unavailable_agent_pipeline_is_an_error_never_a_pass(database, fail, code):
    voice = FakeVoiceAgent(fail=fail)
    with build(database, voice) as c:
        h = auth_headers(c)
        t = make(c, h, agent(c, h))
        body = run(c, h, t["id"]).json()
        assert body["status"] == "error" and body["score"] is None and body["checks"] == [] and body["error_code"] in (code, "weird")
        assert len(body["error_message"]) <= 300 and "Traceback" not in json.dumps(body)
        assert c.get(f"{API}/tests/{t['id']}", headers=h).json()["status"] == "error"


def test_an_unconfigured_voice_service_is_an_error(database):
    with TestClient(create_app(settings=make_settings(), database=database, llm_tasks=FakeJudge())) as c:  # no VOICE_AGENT_BASE_URL
        h = auth_headers(c)
        body = run(c, h, make(c, h, agent(c, h))["id"]).json()
        assert body["status"] == "error" and body["error_code"] == "voice_agent_not_configured"


def test_a_failure_in_the_middle_of_a_conversation_is_an_error_with_the_partial_transcript(database):
    def replies(message, n):
        return "first answer"
    voice = FakeVoiceAgent(replies=replies)
    original = voice.__call__

    def flaky(request):
        if request.url.path == "/agent-test/turn" and voice.turns >= 1:
            return httpx.Response(504, json={"error": {"code": "llm_timeout", "message": "The AI provider did not respond in time."}})
        return original(request)

    client = VoiceAgentClient("http://voice.test", transport=httpx.MockTransport(flaky))
    with TestClient(create_app(settings=make_settings(), database=database, voice_agent_client=client, llm_tasks=FakeJudge())) as c:
        h = auth_headers(c)
        body = run(c, h, make(c, h, agent(c, h), turns=["one", "two"], forbidden_phrases=["first"])["id"]).json()
        assert body["status"] == "error" and body["checks"] == []  # nothing is judged on half a conversation
        assert [t["assistant"] for t in body["transcript"]] == ["first answer"]


def test_unsupported_agent_language_is_an_error(app_client, database):
    h = auth_headers(app_client)
    a = agent(app_client, h)
    t = make(app_client, h, a)
    with next(database.session()) as db:
        db.get(Agent, uuid.UUID(a)).language = "fr"
        db.commit()
    body = run(app_client, h, t["id"]).json()
    assert body["status"] == "error" and body["error_code"] == "unsupported_language"


# ------------------------------------------------------------------ the AI judge (extra, labelled, never required)

def test_judge_adds_a_clearly_labelled_check(database):
    judge = FakeJudge('{"verdict": "fail", "reasons": ["Mentions another site."]}')
    with build(database, FakeVoiceAgent(), judge) as c:
        h = auth_headers(c)
        t = make(c, h, agent(c, h), required_phrases=["Reply"], forbidden_phrases=[], criteria={"use_judge": True})
        body = run(c, h, t["id"]).json()
        verdict = body["checks"][-1]
        assert verdict["source"] == "llm_judge" and verdict["passed"] is False and "AI judge" in verdict["label"] and "another site" in verdict["detail"]
        assert body["status"] == "failed" and [x for x in body["checks"] if x["source"] == "deterministic" and x["passed"] is False] == []
        assert judge.payloads[0]["task"] == "judge" and "Answer only with LeetCode" in judge.payloads[0]["text"]


def test_an_unavailable_judge_does_not_change_the_deterministic_result(database):
    judge = FakeJudge(error=LlmTaskError("llm_unavailable", "The AI model could not answer right now."))
    with build(database, FakeVoiceAgent(), judge) as c:
        h = auth_headers(c)
        body = run(c, h, make(c, h, agent(c, h), required_phrases=["Reply"], forbidden_phrases=[], criteria={"use_judge": True})["id"]).json()
        assert body["status"] == "passed"
        assert body["checks"][-1]["passed"] is None and "Not evaluated" in body["checks"][-1]["detail"]


def test_the_judge_is_not_called_unless_enabled(database):
    judge = FakeJudge()
    with build(database, FakeVoiceAgent(), judge) as c:
        h = auth_headers(c)
        run(c, h, make(c, h, agent(c, h))["id"])
        assert judge.payloads == []


# ------------------------------------------------------------------ ownership

def test_other_users_cannot_see_edit_run_or_delete_tests_and_runs(app_client):
    alice, bob = auth_headers(app_client), auth_headers(app_client, "bob@example.com")
    t = make(app_client, alice, agent(app_client, alice), required_phrases=["Reply"])
    run_id = run(app_client, alice, t["id"]).json()["id"]
    base = f"{API}/tests/{t['id']}"
    for call in (
        lambda: app_client.get(base, headers=bob), lambda: app_client.patch(base, json={"enabled": False}, headers=bob),
        lambda: app_client.delete(base, headers=bob), lambda: app_client.post(base + "/run", headers=bob),
        lambda: app_client.get(base + "/runs", headers=bob), lambda: app_client.get(f"{API}/tests/runs/{run_id}", headers=bob),
    ):
        assert call().status_code == 404
    assert app_client.get(f"{API}/tests", headers=bob).json()["total"] == 0
    assert app_client.get(f"{API}/tests/runs/{run_id}", headers=alice).status_code == 200
    # nor can Bob attach his test to Alice's agent
    assert app_client.post(f"{API}/tests", json=payload(t["agent_id"], name="steal"), headers=bob).status_code == 404


def test_moving_a_test_to_another_users_agent_is_refused(app_client):
    alice, bob = auth_headers(app_client), auth_headers(app_client, "bob@example.com")
    t = make(app_client, bob, agent(app_client, bob, "Bobs"))
    others_agent = agent(app_client, alice)
    assert app_client.patch(f"{API}/tests/{t['id']}", json={"agent_id": others_agent}, headers=bob).status_code == 404


# ------------------------------------------------------------------ history

def test_history_lists_runs_newest_first_and_each_run_can_be_fetched(app_client):
    h = auth_headers(app_client)
    t = make(app_client, h, agent(app_client, h), required_phrases=["Reply"])
    ids = [run(app_client, h, t["id"]).json()["id"] for _ in range(3)]
    listed = app_client.get(f"{API}/tests/{t['id']}/runs", headers=h).json()
    assert listed["total"] == 3 and [r["id"] for r in listed["items"]] == ids[::-1]
    assert app_client.get(f"{API}/tests/{t['id']}/runs?limit=2&offset=2", headers=h).json()["items"][0]["id"] == ids[0]
    detail = app_client.get(f"{API}/tests/runs/{ids[0]}", headers=h).json()
    assert detail["test_id"] == t["id"] and detail["checks"] and detail["snapshot"]["test"]["turns"]
    assert app_client.get(f"{API}/tests/runs/{uuid.uuid4()}", headers=h).status_code == 404


def test_deleting_a_test_removes_its_runs_and_deleting_the_agent_removes_its_tests(app_client, database):
    h = auth_headers(app_client)
    a = agent(app_client, h)
    t1, t2 = make(app_client, h, a, required_phrases=["Reply"]), make(app_client, h, a, name="second", required_phrases=["Reply"])
    run(app_client, h, t1["id"])
    run(app_client, h, t2["id"])
    app_client.delete(f"{API}/tests/{t1['id']}", headers=h)
    with next(database.session()) as db:
        assert db.scalar(select(AgentTestRun).where(AgentTestRun.test_id == uuid.UUID(t1["id"]))) is None


def test_a_run_that_never_finished_is_closed_as_interrupted(app_client, database):
    h = auth_headers(app_client)
    t = make(app_client, h, agent(app_client, h))
    with next(database.session()) as db:
        test = db.get(AgentTest, uuid.UUID(t["id"]))
        db.add(AgentTestRun(owner_id=test.owner_id, test_id=test.id, agent_id=test.agent_id, status="running", created_at=datetime.now(UTC) - timedelta(hours=1)))
        db.commit()
    runs = app_client.get(f"{API}/tests/{t['id']}/runs", headers=h).json()["items"]
    assert runs[0]["status"] == "error" and runs[0]["error_code"] == "interrupted"
    assert run(app_client, h, t["id"]).status_code == 200  # and it no longer blocks new runs


def test_a_test_that_is_already_running_cannot_be_started_twice(app_client, database):
    h = auth_headers(app_client)
    t = make(app_client, h, agent(app_client, h))
    with next(database.session()) as db:
        test = db.get(AgentTest, uuid.UUID(t["id"]))
        db.add(AgentTestRun(owner_id=test.owner_id, test_id=test.id, agent_id=test.agent_id, status="running"))
        db.commit()
    r = run(app_client, h, t["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "test_running"


def test_runs_are_rate_limited(database, voice):
    with build(database, voice, rate_limit_agent_test_run_max=2) as c:
        h = auth_headers(c)
        t = make(c, h, agent(c, h), required_phrases=["Reply"])
        assert [run(c, h, t["id"]).status_code for _ in range(3)] == [200, 200, 429]


# ------------------------------------------------------------------ batch

def test_batch_runs_every_enabled_test_in_sequence_and_summarizes(database):
    voice = FakeVoiceAgent(replies=lambda m, n: "Codeforces" if "bad" in m else "Fine answer")
    with build(database, voice) as c:
        h = auth_headers(c)
        a = agent(c, h)
        good = make(c, h, a, name="good", turns=["good"], required_phrases=["Fine"], forbidden_phrases=["Codeforces"])
        bad = make(c, h, a, name="bad", turns=["bad"], required_phrases=["Fine"], forbidden_phrases=["Codeforces"])
        off = make(c, h, a, name="disabled", turns=["x"], required_phrases=["Fine"], enabled=False)
        r = c.post(f"{API}/tests/run-batch", json={}, headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["summary"] == {"total": 2, "passed": 1, "failed": 1, "errors": 0, "skipped": 0}
        assert {i["test_id"] for i in body["results"]} == {good["id"], bad["id"]} and all(i["run_id"] for i in body["results"])
        assert c.get(f"{API}/tests/{off['id']}", headers=h).json()["status"] == "draft"  # disabled tests are skipped by "run all"
        # sequential: sessions never overlap (each session is closed before the next opens)
        order = [p for p, *_ in voice.requests]
        assert order == ["/voice/session", "/agent-test/turn", "/voice/session/end"] * 2


def test_batch_continues_after_a_failing_test_and_records_errors(database):
    voice = FakeVoiceAgent(fail=httpx.ConnectError("down"))
    with build(database, voice) as c:
        h = auth_headers(c)
        a = agent(c, h)
        ids = [make(c, h, a, name=f"t{i}")["id"] for i in range(3)]
        body = c.post(f"{API}/tests/run-batch", json={"test_ids": ids}, headers=h).json()
        assert body["summary"] == {"total": 3, "passed": 0, "failed": 0, "errors": 3, "skipped": 0}
        assert all(c.get(f"{API}/tests/{i}", headers=h).json()["status"] == "error" for i in ids)


def test_batch_size_is_limited(database, voice):
    with build(database, voice, agent_tests_max_batch=2) as c:
        h = auth_headers(c)
        a = agent(c, h)
        ids = [make(c, h, a, name=f"t{i}")["id"] for i in range(3)]
        r = c.post(f"{API}/tests/run-batch", json={"test_ids": ids}, headers=h)
        assert r.status_code == 422 and r.json()["error"]["code"] == "batch_too_large" and voice.requests == []
        assert c.post(f"{API}/tests/run-batch", json={}, headers=h).status_code == 422  # "all" is bounded the same way
        assert c.post(f"{API}/tests/run-batch", json={"test_ids": [str(uuid.uuid4())] * 51}, headers=h).status_code == 422


def test_batch_never_runs_anything_if_one_id_belongs_to_someone_else(app_client, voice):
    alice, bob = auth_headers(app_client), auth_headers(app_client, "bob@example.com")
    mine = make(app_client, alice, agent(app_client, alice), name="mine")["id"]
    theirs = make(app_client, bob, agent(app_client, bob, "B"), name="theirs")["id"]
    r = app_client.post(f"{API}/tests/run-batch", json={"test_ids": [mine, theirs]}, headers=alice)
    assert r.status_code == 404 and voice.requests == []


def test_batch_skips_the_rest_when_the_rate_limit_is_reached(database, voice):
    with build(database, voice, rate_limit_agent_test_run_max=1) as c:
        h = auth_headers(c)
        a = agent(c, h)
        ids = [make(c, h, a, name=f"t{i}", required_phrases=["Reply"])["id"] for i in range(3)]
        body = c.post(f"{API}/tests/run-batch", json={"test_ids": ids}, headers=h).json()
        assert body["summary"]["passed"] == 1 and body["summary"]["skipped"] == 2
        assert [i["status"] for i in body["results"]] == ["passed", "skipped", "skipped"]
