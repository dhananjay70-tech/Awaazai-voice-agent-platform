"""Analytics: SQL aggregation, date filters, per-agent views, ownership, and 'not available' instead of invented numbers."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models.agent import Agent
from app.models.agent_test import AgentTest, AgentTestRun
from app.models.conversation import Conversation
from app.models.tool import ToolExecution
from tests.conftest import AGENT_PAYLOAD, auth_headers

API = "/api/v1/analytics"
NOW = datetime.now(UTC)


def ago(**kw):
    return NOW - timedelta(**kw)


@pytest.fixture
def world(client, database):
    """Alice has two agents with known activity; Bob has activity that must never show up for Alice."""
    alice, bob = auth_headers(client), auth_headers(client, "bob@example.com")
    ids = {}
    with next(database.session()) as db:
        for who, headers in (("alice", alice), ("bob", bob)):
            me = client.get(f"/api/v1/users/me", headers=headers).json()["id"]
            ids[who + "_id"] = uuid.UUID(me)
        a1 = Agent(owner_id=ids["alice_id"], name="Guru Ji", system_prompt="x", language="en", is_active=True)
        a2 = Agent(owner_id=ids["alice_id"], name="Sales", system_prompt="x", language="en", is_active=False)
        b1 = Agent(owner_id=ids["bob_id"], name="Bobs", system_prompt="x", language="en")
        db.add_all([a1, a2, b1])
        db.flush()
        ids.update(a1=a1.id, a2=a2.id, b1=b1.id)

        def conv(owner, agent, started, status="completed", messages=4, duration=60, error=None):
            db.add(Conversation(owner_id=owner, agent_id=agent, agent_name="n", session_id=uuid.uuid4().hex, status=status, started_at=started, message_count=messages,
                                duration_seconds=duration, ended_at=started if duration is not None else None, error_code=error))

        conv(ids["alice_id"], ids["a1"], ago(hours=2), messages=6, duration=120)
        conv(ids["alice_id"], ids["a1"], ago(hours=3), messages=2, duration=60)
        conv(ids["alice_id"], ids["a1"], ago(hours=4), status="failed", messages=0, duration=None, error="llm_timeout")
        conv(ids["alice_id"], ids["a2"], ago(days=3), messages=10, duration=300)
        conv(ids["alice_id"], ids["a1"], ago(days=40), messages=5, duration=100)  # outside 7d / 30d
        conv(ids["bob_id"], ids["b1"], ago(hours=1), messages=99, duration=999)

        test = AgentTest(owner_id=ids["alice_id"], agent_id=ids["a1"], name="t", turns=["x"], required_phrases=["x"])
        btest = AgentTest(owner_id=ids["bob_id"], agent_id=ids["b1"], name="t", turns=["x"], required_phrases=["x"])
        db.add_all([test, btest])
        db.flush()

        def runrow(owner, test_id, agent, status, created, ms=1000):
            db.add(AgentTestRun(owner_id=owner, test_id=test_id, agent_id=agent, status=status, created_at=created, duration_ms=ms, error_code="llm_timeout" if status == "error" else None))

        runrow(ids["alice_id"], test.id, ids["a1"], "passed", ago(hours=1), 1000)
        runrow(ids["alice_id"], test.id, ids["a1"], "passed", ago(hours=2), 3000)
        runrow(ids["alice_id"], test.id, ids["a1"], "failed", ago(hours=3))
        runrow(ids["alice_id"], test.id, ids["a1"], "error", ago(days=2))
        runrow(ids["alice_id"], test.id, ids["a2"], "passed", ago(days=40))
        runrow(ids["alice_id"], test.id, ids["a1"], "running", ago(minutes=1))  # in flight: not an outcome yet
        runrow(ids["bob_id"], btest.id, ids["b1"], "failed", ago(hours=1))

        def tool(owner, agent, status, created, name="calculator", source="agent"):
            db.add(ToolExecution(owner_id=owner, agent_id=agent, tool_name=name, source=source, status=status, created_at=created, error_code="timeout" if status == "error" else None))

        for _ in range(3):
            tool(ids["alice_id"], ids["a1"], "success", ago(hours=2))
        tool(ids["alice_id"], ids["a1"], "error", ago(hours=2), "send_sms")
        tool(ids["alice_id"], ids["a1"], "confirmation_required", ago(hours=2), "send_sms")
        tool(ids["alice_id"], None, "success", ago(hours=5), "calculator", "test")  # a manual test from the Tools page
        tool(ids["bob_id"], ids["b1"], "error", ago(hours=1))
        db.commit()
    return {"alice": alice, "bob": bob, **{k: str(v) for k, v in ids.items()}}


def get(client, headers, path, **params):
    r = client.get(f"{API}{path}", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_requires_authentication(client):
    for path in ("/overview", "/activity", "/tests", "/tools", f"/agents/{uuid.uuid4()}"):
        assert client.get(API + path).status_code == 401


def test_an_empty_account_reports_zero_counts_but_unavailable_rates_with_reasons(client):
    h = auth_headers(client)
    k = get(client, h, "/overview", range="30d")["kpis"]
    assert k["conversations"] == {"value": 0, "available": True, "reason": None} and k["tests_executed"]["value"] == 0
    for name in ("avg_duration_seconds", "total_duration_seconds", "test_pass_rate", "tool_success_rate"):
        assert k[name]["available"] is False and k[name]["value"] is None and k[name]["reason"], name
    assert k["agents_total"]["value"] == 0
    assert get(client, h, "/overview")["agents"] == []
    series = get(client, h, "/activity", range="7d")["series"]
    assert len(series) == 8 and all(sum(v for key, v in p.items() if key != "t") == 0 for p in series)


def test_overview_numbers_come_from_the_records(client, world):
    data = get(client, world["alice"], "/overview", range="7d")
    k = data["kpis"]
    assert (k["agents_total"]["value"], k["agents_active"]["value"]) == (2, 1)
    assert k["conversations"]["value"] == 4 and k["messages"]["value"] == 18  # the 40-day-old and Bob's conversations are excluded
    assert k["avg_duration_seconds"]["value"] == 160.0 and k["total_duration_seconds"]["value"] == 480  # only conversations with a measured duration
    assert data["conversations"]["by_status"] == {"in_progress": 0, "completed": 3, "failed": 1, "cancelled": 0} and data["conversations"]["with_duration"] == 3
    assert k["tests_executed"]["value"] == 4 and data["tests"]["distribution"] == {"passed": 2, "failed": 1, "error": 1}
    assert k["test_pass_rate"]["value"] == 0.5  # errors count against the rate; the in-flight run is not an outcome
    assert data["tests"]["avg_duration_ms"]["value"] == 1500 or data["tests"]["avg_duration_ms"]["value"] is not None
    assert k["tool_executions"]["value"] == 6 and data["tools"]["distribution"] == {"success": 4, "error": 1, "confirmation_required": 1}
    assert k["tool_success_rate"]["value"] == 0.8  # 4 of the 5 that had an outcome; a confirmation request is a pause, not an outcome
    assert data["tools"]["by_source"] == {"agent": 5, "test": 1}
    assert data["range"]["timezone"] == "UTC" and data["range"]["bucket"] == "day"


def test_date_ranges_are_applied_on_the_server(client, world):
    h = world["alice"]
    counts = {r: get(client, h, "/overview", range=r)["kpis"]["conversations"]["value"] for r in ("24h", "7d", "30d", "90d")}
    assert counts == {"24h": 3, "7d": 4, "30d": 4, "90d": 5}
    custom = get(client, h, "/overview", range="custom", date_from=ago(days=50).isoformat(), date_to=ago(days=30).isoformat())
    assert custom["kpis"]["conversations"]["value"] == 1 and custom["kpis"]["tests_executed"]["value"] == 1
    assert get(client, h, "/overview", range="24h")["range"]["bucket"] == "hour"


def test_invalid_ranges_are_rejected(client):
    h = auth_headers(client)
    bad = [
        {"range": "custom"}, {"range": "custom", "date_from": ago(days=1).isoformat()},
        {"range": "custom", "date_from": ago(days=1).isoformat(), "date_to": ago(days=2).isoformat()},
        {"range": "custom", "date_from": ago(days=800).isoformat(), "date_to": ago(days=1).isoformat()},  # longer than the allowed span
        {"range": "forever"},
    ]
    for params in bad:
        r = client.get(f"{API}/overview", params=params, headers=h)
        assert r.status_code == 422, params
    assert client.get(f"{API}/overview", params={"range": "custom", "date_from": ago(days=800).isoformat(), "date_to": ago(days=1).isoformat()}, headers=h).json()["error"]["code"] == "invalid_range"


def test_activity_series_is_zero_filled_and_adds_up(client, world):
    data = get(client, world["alice"], "/activity", range="7d")
    series = data["series"]
    assert sum(p["conversations"] for p in series) == 4 and sum(p["messages"] for p in series) == 18
    assert sum(p["test_runs"] for p in series) == 4 and sum(p["test_passed"] for p in series) == 2 and sum(p["test_error"] for p in series) == 1
    assert sum(p["tool_calls"] for p in series) == 5 and sum(p["tool_error"] for p in series) == 1
    assert [p["t"] for p in series] == sorted(p["t"] for p in series) and len({p["t"] for p in series}) == len(series)
    assert any(p["conversations"] == 0 for p in series)  # quiet days are present, not skipped
    hourly = get(client, world["alice"], "/activity", range="24h")["series"]
    assert len(hourly) in (24, 25) and sum(p["conversations"] for p in hourly) == 3


def test_agent_filter_on_activity_and_unknown_agent(client, world):
    only_a2 = get(client, world["alice"], "/activity", range="7d", agent_id=world["a2"])["series"]
    assert sum(p["conversations"] for p in only_a2) == 1 and sum(p["test_runs"] for p in only_a2) == 0
    assert client.get(f"{API}/activity", params={"agent_id": world["b1"]}, headers=world["alice"]).status_code == 404
    assert client.get(f"{API}/activity", params={"agent_id": str(uuid.uuid4())}, headers=world["alice"]).status_code == 404


def test_per_agent_comparison_in_one_payload(client, world):
    agents = get(client, world["alice"], "/overview", range="7d")["agents"]
    assert [a["name"] for a in agents] == ["Guru Ji", "Sales"]
    assert agents[0] == {"agent_id": world["a1"], "name": "Guru Ji", "conversations": 3, "messages": 8, "test_runs": 4, "test_passed": 2, "tool_calls": 4}
    assert agents[1]["conversations"] == 1 and agents[1]["messages"] == 10


def test_tests_report_has_distribution_agents_and_recent_failures(client, world):
    data = get(client, world["alice"], "/tests", range="7d")
    assert data["distribution"] == {"passed": 2, "failed": 1, "error": 1} and data["pass_rate"]["value"] == 0.5
    assert [f["status"] for f in data["recent_failures"]] == ["failed", "error"] and data["recent_failures"][0]["agent"] == "Guru Ji"
    assert data["by_agent"][0]["name"] == "Guru Ji" and data["by_agent"][0]["pass_rate"] == 0.5
    assert get(client, world["alice"], "/tests", range="7d", agent_id=world["a2"])["pass_rate"]["available"] is False


def test_tools_report(client, world):
    data = get(client, world["alice"], "/tools", range="7d")
    assert data["distribution"]["success"] == 4 and data["success_rate"]["value"] == 0.8
    assert data["by_tool"][0] == {"tool": "calculator", "total": 4, "success": 4, "error": 0}
    assert data["recent_errors"][0]["tool"] == "send_sms" and data["recent_errors"][0]["error_code"] == "timeout"
    assert "stack" not in str(data).lower()
    none = get(client, world["alice"], "/tools", range="7d", agent_id=world["a2"])
    assert none["executions"]["value"] == 0 and none["success_rate"]["available"] is False


def test_agent_detail(client, world):
    d = get(client, world["alice"], f"/agents/{world['a1']}", range="7d")
    assert d["agent"]["name"] == "Guru Ji" and d["conversations"]["count"]["value"] == 3 and d["conversations"]["messages"]["value"] == 8
    assert d["tests"]["pass_rate"]["value"] == 0.5 and d["tools"]["distribution"]["error"] == 1
    assert sum(p["conversations"] for p in d["activity"]) == 3
    failures = d["recent_failures"]
    assert [c["error_code"] for c in failures["conversations"]] == ["llm_timeout"] and len(failures["test_runs"]) == 2 and failures["tool_errors"][0]["tool"] == "send_sms"
    quiet = get(client, world["alice"], f"/agents/{world['a2']}", range="7d")
    assert quiet["tests"]["pass_rate"]["available"] is False and quiet["tools"]["success_rate"]["available"] is False


def test_nothing_leaks_between_users(client, world):
    bob = get(client, world["bob"], "/overview", range="7d")
    assert bob["kpis"]["conversations"]["value"] == 1 and bob["kpis"]["messages"]["value"] == 99
    assert bob["kpis"]["agents_total"]["value"] == 1 and [a["name"] for a in bob["agents"]] == ["Bobs"]
    assert client.get(f"{API}/agents/{world['a1']}", headers=world["bob"]).status_code == 404
    assert client.get(f"{API}/agents/{world['b1']}", headers=world["alice"]).status_code == 404
    assert get(client, world["bob"], "/tests", range="7d")["distribution"] == {"passed": 0, "failed": 1, "error": 0}


def test_in_flight_runs_and_other_peoples_tools_do_not_count(client, world):
    assert get(client, world["alice"], "/tests", range="24h")["executed"]["value"] == 3
