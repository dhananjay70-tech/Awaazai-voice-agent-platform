"""Workflows end to end: real routes, real SQLite database, real validation and execution engine.

Only the edges are replaced: DNS (fake answers), the HTTP transport (httpx.MockTransport), the VoiceAgent LLM endpoint
(a fake) and the retry sleep (no waiting). Nothing touches the internet and no key is needed.
"""

import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.workflow import Workflow, WorkflowExecution
from app.services.workflows.llm_tasks import LlmTaskError
from tests.conftest import AGENT_PAYLOAD, auth_headers, make_settings
from tests.test_tools_api import API, KEY, Net, resolver

SECRET = "sk-live-SUPER-SECRET-12345"
_counter = iter(range(100_000))


class FakeLlm:
    configured = True

    def __init__(self):
        self.calls: list[dict] = []
        self.reply = "The caller asked about an appointment on Tuesday."
        self.error: LlmTaskError | None = None

    def complete(self, payload, timeout=None):
        self.calls.append(payload)
        if self.error:
            raise self.error
        return self.reply(payload) if callable(self.reply) else self.reply


@pytest.fixture
def net():
    return Net()


@pytest.fixture
def llm():
    return FakeLlm()


def build(database, net, llm, **overrides):
    overrides.setdefault("tools_encryption_key", KEY)
    overrides.setdefault("rate_limit_enabled", False)
    database.dispose = lambda: None  # several apps share one in-memory database in some tests: closing one must not wipe it
    app = create_app(settings=make_settings(**overrides), database=database, tool_resolver=resolver, tool_transport=httpx.MockTransport(net),
                     llm_tasks=llm, workflow_sleep=lambda seconds: None)
    return TestClient(app)


@pytest.fixture
def wc(database, net, llm):
    with build(database, net, llm) as client:
        yield client


@pytest.fixture
def alice(wc):
    return auth_headers(wc, "alice@example.com")


@pytest.fixture
def bob(wc):
    return auth_headers(wc, "bob@example.com")


def make_agent(wc, headers, name=None):
    return wc.post(f"{API}/agents", headers=headers, json={**AGENT_PAYLOAD, "name": name or f"Agent {next(_counter)}"}).json()["id"]


def make_tool(wc, headers, agent=None, **body):
    base = {"name": "get_weather", "description": "Get the weather for a city.", "type": "http",
            "config": {"method": "GET", "url": "https://api.example.com/weather/{{city}}"},
            "input_schema": [{"name": "city", "type": "string", "description": "City", "required": True}]}
    response = wc.post(f"{API}/tools", headers=headers, json={**base, **body})
    assert response.status_code == 201, response.text
    tool = response.json()
    if agent:
        assert wc.put(f"{API}/agents/{agent}/tools/{tool['id']}", headers=headers).status_code == 200
    return tool


def calculator(wc, headers, agent):
    return make_tool(wc, headers, agent, name="calculator", description="Exact arithmetic.", type="function", config={"function": "calculator"}, input_schema=[])


def ticket_tool(wc, headers, agent, **extra):
    return make_tool(wc, headers, agent, name="create_ticket", description="Create a support ticket.",
                     config={"method": "POST", "url": "https://api.example.com/tickets", "body": {"subject": "{{subject}}"}},
                     input_schema=[{"name": "subject", "type": "string", "required": True}], **extra)


def step(step_id, action, config, **extra):
    return {"id": step_id, "name": step_id.replace("_", " "), "action": action, "config": config, **extra}


def definition(agent, steps, **extra):
    return {"name": f"flow_{next(_counter)}", "description": "A test workflow.", "agent_id": agent, "trigger_type": "manual", "inputs": [], "steps": steps, **extra}


def create(wc, headers, agent, steps, **extra):
    response = wc.post(f"{API}/workflows", headers=headers, json=definition(agent, steps, **extra))
    assert response.status_code == 201, response.text
    return response.json()


def run(wc, headers, workflow_id, **body):
    response = wc.post(f"{API}/workflows/{workflow_id}/run", headers=headers, json=body)
    assert response.status_code == 202, response.text
    return wc.get(f"{API}/workflows/executions/{response.json()['id']}", headers=headers).json()  # background tasks ran before this returned


def statuses(execution):
    return [(s["step_id"], s["status"]) for s in execution["steps"]]


CALC = step("calc", "function", {"function": "calculator", "arguments": {"expression": "2 + 3 * 4"}})


# ------------------------------------------------------------------ CRUD, persistence, publishing

def test_every_workflow_route_requires_authentication(wc):
    import uuid

    some = uuid.uuid4()
    assert wc.get(f"{API}/workflows").status_code == 401
    assert wc.post(f"{API}/workflows", json={}).status_code == 401
    assert wc.get(f"{API}/workflows/catalog").status_code == 401
    assert wc.get(f"{API}/workflows/{some}").status_code == 401
    assert wc.post(f"{API}/workflows/{some}/run", json={}).status_code == 401
    assert wc.get(f"{API}/workflows/executions/{some}").status_code == 401
    assert wc.post(f"{API}/agents/{some}/workflows/events", json={"event": "call_ended", "session_id": "s"}).status_code == 401


def test_create_list_get_update_delete_and_persistence(wc, alice, database, net, llm):
    agent = make_agent(wc, alice)
    created = create(wc, alice, agent, [CALC])
    assert created["enabled"] is False and created["last_execution"] is None and created["trigger_type"] == "manual"  # a draft until enabled
    assert created["steps"][0]["config"]["function"] == "calculator"
    assert [w["id"] for w in wc.get(f"{API}/workflows", headers=alice).json()] == [created["id"]]
    assert [w["id"] for w in wc.get(f"{API}/workflows?agent_id={agent}", headers=alice).json()] == [created["id"]]
    assert wc.get(f"{API}/workflows?agent_id={make_agent(wc, alice)}", headers=alice).json() == []

    patched = wc.patch(f"{API}/workflows/{created['id']}", headers=alice, json={"description": "Changed", "steps": [step("calc", "function", {"function": "calculator", "arguments": {"expression": "1 + 1"}})]})
    assert patched.status_code == 200 and patched.json()["description"] == "Changed" and patched.json()["steps"][0]["config"]["arguments"]["expression"] == "1 + 1"

    with build(database, net, llm) as fresh:  # a brand-new app on the same database: it is really stored
        again = fresh.get(f"{API}/workflows/{created['id']}", headers=alice)
        assert again.status_code == 200 and again.json()["description"] == "Changed"
    assert wc.delete(f"{API}/workflows/{created['id']}", headers=alice).status_code == 204
    assert wc.get(f"{API}/workflows/{created['id']}", headers=alice).status_code == 404


def test_enable_disable_publish_and_duplicate(wc, alice):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [CALC])
    assert wc.post(f"{API}/workflows/{flow['id']}/enable", headers=alice).json()["enabled"] is True
    assert wc.post(f"{API}/workflows/{flow['id']}/disable", headers=alice).json()["enabled"] is False
    assert wc.post(f"{API}/workflows/{flow['id']}/publish", headers=alice).json()["enabled"] is True
    copy = wc.post(f"{API}/workflows/{flow['id']}/duplicate", headers=alice)
    assert copy.status_code == 201 and copy.json()["name"] == f"{flow['name']}_copy" and copy.json()["enabled"] is False  # a copy never starts enabled
    assert copy.json()["steps"] == flow["steps"] and copy.json()["id"] != flow["id"]
    assert wc.post(f"{API}/workflows/{flow['id']}/duplicate", headers=alice).json()["name"] == f"{flow['name']}_copy2"


def test_enabling_revalidates_against_the_current_tools(wc, alice):
    agent = make_agent(wc, alice)
    tool = make_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "Pune"}})])
    wc.post(f"{API}/tools/{tool['id']}/disable", headers=alice)  # the tool is turned off after the workflow was saved
    blocked = wc.post(f"{API}/workflows/{flow['id']}/enable", headers=alice)
    assert blocked.status_code == 422 and "disabled" in json.dumps(blocked.json())
    assert wc.get(f"{API}/workflows/{flow['id']}", headers=alice).json()["enabled"] is False


def test_names_are_unique_per_user_and_the_limit_is_enforced(database, net, llm):
    with build(database, net, llm, workflows_max_per_user=1) as client:
        headers = auth_headers(client)
        agent = make_agent(client, headers)
        body = definition(agent, [CALC], name="same_name")
        assert client.post(f"{API}/workflows", headers=headers, json=body).status_code == 201
        assert client.post(f"{API}/workflows", headers=headers, json={**body, "name": "other_name"}).json()["error"]["code"] == "workflow_limit"
    with build(database, net, llm) as client:
        headers = auth_headers(client)
        agent = make_agent(client, headers)
        assert client.post(f"{API}/workflows", headers=headers, json=definition(agent, [CALC], name="same_name")).status_code == 409


def test_deleting_a_workflow_keeps_its_history(wc, alice, database):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [CALC])
    execution = run(wc, alice, flow["id"])
    wc.delete(f"{API}/workflows/{flow['id']}", headers=alice)
    kept = wc.get(f"{API}/workflows/executions/{execution['id']}", headers=alice).json()
    assert kept["workflow_id"] is None and kept["workflow_name"] == flow["name"] and kept["status"] == "success" and len(kept["steps"]) == 1


# ------------------------------------------------------------------ validation (nothing invalid can be saved)

BAD = [
    ("name", {"name": "Bad Name"}),
    ("steps", {"steps": []}),
    ("description", {"trigger_type": "agent_action", "description": ""}),
    ("inputs", {"trigger_type": "call_ended", "inputs": [{"name": "x", "type": "string"}]}),
    ("steps[0].action", {"steps": [step("a", "send_email", {"to": "x"})]}),
    ("steps[0].action", {"steps": [step("a", "workflow", {"workflow": "other"})]}),  # no action starts a workflow: no recursion
    ("steps[1].id", {"steps": [CALC, step("calc", "function", {"function": "calculator", "arguments": {"expression": "1"}})]}),
    ("steps[0].id", {"steps": [step("Bad Id", "function", {"function": "calculator", "arguments": {"expression": "1"}})]}),
    ("steps[0].config", {"steps": [step("a", "function", {"function": "calculator", "arguments": {"expression": "{{steps.later.output.result}}"}}), step("later", "function", {"function": "calculator", "arguments": {"expression": "1"}})]}),
    ("steps[0].config", {"steps": [step("a", "function", {"function": "calculator", "arguments": {"expression": "{{input.nope}}"}})]}),
    ("steps[0].config", {"steps": [step("a", "function", {"function": "calculator", "arguments": {"expression": "{{trigger.transcript}}"}})], "trigger_type": "call_started"}),
    ("steps[0].config", {"steps": [step("a", "function", {"function": "calculator", "arguments": {"expression": "{{other.thing}}"}})]}),
    ("steps[0].config.function", {"steps": [step("a", "function", {"function": "os.system"})]}),
    ("steps[0].config.arguments", {"steps": [step("a", "function", {"function": "calculator", "arguments": {}})]}),
    ("steps[0].config.arguments", {"steps": [step("a", "function", {"function": "calculator", "arguments": {"expression": "1", "extra": "x"}})]}),
    ("steps[0].config.tool", {"steps": [step("a", "tool", {"tool": "nonexistent", "arguments": {}})]}),
    ("steps[0].config.url", {"steps": [step("a", "http_request", {"method": "GET", "url": "http://localhost/admin"})]}),
    ("steps[0].config.url", {"steps": [step("a", "http_request", {"method": "GET", "url": "https://{{input.host}}/x"})], "inputs": [{"name": "host", "type": "string"}]}),
    ("steps[0].config.headers", {"steps": [step("a", "http_request", {"method": "GET", "url": "https://api.example.com/x", "headers": {"Authorization": "Bearer x"}})]}),
    ("steps[0].config.query", {"steps": [step("a", "http_request", {"method": "GET", "url": "https://api.example.com/x", "query": {"api_key": "abc"}})]}),
    ("steps[0].config.method", {"steps": [step("a", "http_request", {"method": "POST", "url": "https://api.example.com/x", "body": {}})], "trigger_type": "call_ended"}),
    ("steps[0].config.operator", {"steps": [step("a", "condition", {"left": "x", "operator": "matches", "right": "y"})]}),
    ("steps[0].config.skip_count", {"steps": [step("a", "condition", {"left": "x", "operator": "exists", "if_false": "skip", "skip_count": 5})]}),
    ("steps[0].config.fields", {"steps": [step("a", "extract", {"text": "hello", "fields": []})]}),
    ("steps[0].retries", {"steps": [step("a", "http_request", {"method": "GET", "url": "https://api.example.com/x"}, retries=9)]}),
    ("steps[0].on_failure", {"steps": [step("a", "function", {"function": "calculator", "arguments": {"expression": "1"}}, on_failure="explode")]}),
    ("steps[0]", {"steps": [{**CALC, "surprise": 1}]}),
]


@pytest.mark.parametrize("field, overrides", BAD)
def test_invalid_workflows_cannot_be_saved_and_the_error_names_the_field(wc, alice, field, overrides):
    agent = make_agent(wc, alice)
    response = wc.post(f"{API}/workflows", headers=alice, json={**definition(agent, [CALC]), **overrides})
    assert response.status_code == 422 and response.json()["error"]["code"] == "workflow_invalid", response.text
    assert field in {d["field"] for d in response.json()["error"]["details"]}, response.json()["error"]["details"]
    assert wc.get(f"{API}/workflows", headers=alice).json() == []


def test_an_unknown_trigger_is_rejected(wc, alice):
    agent = make_agent(wc, alice)
    response = wc.post(f"{API}/workflows", headers=alice, json={**definition(agent, [CALC]), "trigger_type": "webhook"})
    assert response.status_code == 422 and "trigger_type" in response.text


def test_a_post_http_step_with_a_manual_trigger_is_allowed_but_needs_confirmation(wc, alice):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [step("a", "http_request", {"method": "POST", "url": "https://api.example.com/x", "body": {"a": 1}})])
    assert flow["needs_confirmation"] is True


def test_tool_steps_must_use_enabled_tools_attached_to_the_workflows_agent(wc, alice):
    agent, other_agent = make_agent(wc, alice), make_agent(wc, alice)
    make_tool(wc, alice, other_agent)  # attached to a DIFFERENT agent
    response = wc.post(f"{API}/workflows", headers=alice, json=definition(agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "Pune"}})]))
    assert response.status_code == 422 and "not attached to this workflow" in json.dumps(response.json())


def test_tool_steps_check_the_tools_own_inputs(wc, alice):
    agent = make_agent(wc, alice)
    make_tool(wc, alice, agent)
    missing = wc.post(f"{API}/workflows", headers=alice, json=definition(agent, [step("w", "tool", {"tool": "get_weather", "arguments": {}})]))
    unknown = wc.post(f"{API}/workflows", headers=alice, json=definition(agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "x", "nope": 1}})]))
    assert "needs a value for" in missing.text and "city" in missing.text and "is not an input of the tool" in unknown.text


def test_a_tool_that_needs_confirmation_cannot_sit_behind_a_call_trigger(wc, alice):
    agent = make_agent(wc, alice)
    ticket_tool(wc, alice, agent)
    response = wc.post(f"{API}/workflows", headers=alice, json=definition(agent, [step("t", "tool", {"tool": "create_ticket", "arguments": {"subject": "x"}})], trigger_type="call_ended"))
    assert response.status_code == 422 and "cannot do" in json.dumps(response.json())  # nobody is there to confirm


def test_step_and_time_limits_are_part_of_validation(database, net, llm):
    with build(database, net, llm, workflows_max_steps=2) as client:
        headers = auth_headers(client)
        agent = make_agent(client, headers)
        response = client.post(f"{API}/workflows", headers=headers, json=definition(agent, [step(f"s{i}", "function", {"function": "calculator", "arguments": {"expression": "1"}}) for i in range(3)]))
        assert response.status_code == 422 and "at most 2 steps" in json.dumps(response.json())


def test_validate_endpoint_checks_without_saving(wc, alice):
    agent = make_agent(wc, alice)
    ok = wc.post(f"{API}/workflows/validate", headers=alice, json=definition(agent, [CALC]))
    assert ok.status_code == 200 and ok.json()["valid"] is True and ok.json()["workflow"]["steps"][0]["id"] == "calc"
    assert wc.post(f"{API}/workflows/validate", headers=alice, json=definition(agent, [])).status_code == 422
    assert wc.get(f"{API}/workflows", headers=alice).json() == []


# ------------------------------------------------------------------ execution: order, outputs, branching, failures

def test_steps_run_in_order_and_each_output_reaches_the_next_step(wc, alice, net):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [
        step("calc", "function", {"function": "calculator", "arguments": {"expression": "2 + 3 * 4"}}),
        step("fetch", "http_request", {"method": "GET", "url": "https://api.example.com/answer", "query": {"value": "{{steps.calc.output.result}}"}}),
        step("shout", "function", {"function": "text_format", "arguments": {"operation": "upper", "text": "city is {{steps.fetch.output.data.city}}"}}),
    ])
    execution = run(wc, alice, flow["id"])
    assert execution["status"] == "success" and statuses(execution) == [("calc", "success"), ("fetch", "success"), ("shout", "success")]
    assert [s["position"] for s in execution["steps"]] == [0, 1, 2]
    assert execution["steps"][0]["output"]["result"] == 14
    [request] = net.requests
    assert request.url.params["value"] == "14"  # step 1's real output became step 2's input
    assert execution["steps"][2]["output"] == {"text": "CITY IS PUNE"}  # ... and step 2's response became step 3's input
    assert execution["result"]["steps"]["calc"]["result"] == 14 and execution["error_message"] is None
    assert wc.get(f"{API}/workflows/{flow['id']}", headers=alice).json()["last_execution"]["status"] == "success"
    assert [e["id"] for e in wc.get(f"{API}/workflows/{flow['id']}/executions", headers=alice).json()] == [execution["id"]]


def test_inputs_are_validated_and_passed_to_steps(wc, alice, net):
    agent = make_agent(wc, alice)
    make_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "{{input.city}}"}})], inputs=[{"name": "city", "type": "string", "required": True}])
    assert wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={"input": {}}).status_code == 422
    assert wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={"input": {"city": 5}}).status_code == 422
    assert wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={"input": {"city": "Pune", "x": 1}}).status_code == 422
    assert net.requests == []
    execution = run(wc, alice, flow["id"], input={"city": "Pune"})
    assert execution["status"] == "success" and net.requests[0].url.path == "/weather/Pune"
    assert execution["steps"][0]["output"]["data"]["city"] == "Pune"


def test_tool_steps_go_through_the_tool_runner_and_are_recorded_in_the_tool_history(wc, alice, net):
    agent = make_agent(wc, alice)
    tool = make_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "Pune"}})])
    run(wc, alice, flow["id"])
    [row] = wc.get(f"{API}/tools/{tool['id']}/executions", headers=alice).json()
    assert row["source"] == "workflow" and row["status"] == "success" and row["arguments"] == {"city": "Pune"}


def test_condition_end_stops_the_workflow_successfully_and_skips_the_rest(wc, alice):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [
        CALC,
        step("gate", "condition", {"left": "{{steps.calc.output.result}}", "operator": "greater_than", "right": "100", "if_false": "end"}),
        step("never", "function", {"function": "calculator", "arguments": {"expression": "9"}}),
    ])
    execution = run(wc, alice, flow["id"])
    assert execution["status"] == "success" and statuses(execution) == [("calc", "success"), ("gate", "success"), ("never", "skipped")]
    assert execution["steps"][1]["output"] == {"passed": False} and execution["result"]["ended_early"] is True


def test_condition_true_continues_and_skip_skips_exactly_n_steps(wc, alice):
    agent = make_agent(wc, alice)
    steps = lambda right: [  # noqa: E731
        CALC,
        step("gate", "condition", {"left": "{{steps.calc.output.result}}", "operator": "equals", "right": right, "if_false": "skip", "skip_count": 1}),
        step("one", "function", {"function": "calculator", "arguments": {"expression": "1"}}),
        step("two", "function", {"function": "calculator", "arguments": {"expression": "2"}}),
    ]
    passed = run(wc, alice, create(wc, alice, agent, steps("14"))["id"])
    assert statuses(passed) == [("calc", "success"), ("gate", "success"), ("one", "success"), ("two", "success")]
    skipped = run(wc, alice, create(wc, alice, agent, steps("15"))["id"])
    assert statuses(skipped) == [("calc", "success"), ("gate", "success"), ("one", "skipped"), ("two", "success")]


@pytest.mark.parametrize(
    "operator, left, right, expected",
    [("equals", "Yes", "yes", True), ("equals", "true", "TRUE", True), ("equals", "3", "3.0", True), ("not_equals", "a", "b", True), ("contains", "hello world", "WORLD", True),
     ("contains", "hello", "bye", False), ("less_than", "2", "10", True), ("greater_than", "abc", "1", False), ("exists", "x", None, True), ("not_exists", "x", None, False)],
)
def test_condition_operators(wc, alice, operator, left, right, expected):
    agent = make_agent(wc, alice)
    config = {"left": left, "operator": operator, "if_false": "end", **({"right": right} if right is not None else {})}
    execution = run(wc, alice, create(wc, alice, agent, [step("c", "condition", config)])["id"])
    assert execution["steps"][0]["output"] == {"passed": expected}


def test_a_failing_step_stops_the_run_and_it_is_never_reported_as_success(wc, alice, net):
    net.handler = lambda request: httpx.Response(500, json={"error": "boom"})
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [CALC, step("fetch", "http_request", {"method": "GET", "url": "https://api.example.com/x"}), step("after", "function", {"function": "calculator", "arguments": {"expression": "1"}})])
    execution = run(wc, alice, flow["id"])
    assert execution["status"] == "failed" and statuses(execution) == [("calc", "success"), ("fetch", "failed"), ("after", "skipped")]
    assert execution["error_code"] == "http_error" and "fetch" in execution["error_message"] and "500" in execution["error_message"]
    assert execution["steps"][1]["error_code"] == "http_error" and execution["steps"][1]["output"] is None


def test_continue_on_failure_runs_later_steps_and_reports_partial(wc, alice, net):
    net.handler = lambda request: httpx.Response(500, json={})
    agent = make_agent(wc, alice)
    steps = [step("fetch", "http_request", {"method": "GET", "url": "https://api.example.com/x"}, on_failure="continue"), CALC]
    partial = run(wc, alice, create(wc, alice, agent, steps)["id"])
    assert partial["status"] == "partial" and statuses(partial) == [("fetch", "failed"), ("calc", "success")]
    everything_failed = run(wc, alice, create(wc, alice, agent, [step("a", "http_request", {"method": "GET", "url": "https://api.example.com/x"}), CALC], on_failure="continue")["id"])
    assert everything_failed["status"] == "partial"  # a workflow-level "continue" applies to steps without their own setting
    only_failures = run(wc, alice, create(wc, alice, agent, [step("a", "http_request", {"method": "GET", "url": "https://api.example.com/x"})], on_failure="continue")["id"])
    assert only_failures["status"] == "failed"


def test_a_missing_reference_fails_the_step_instead_of_running_with_a_blank(wc, alice, net):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [step("w", "http_request", {"method": "GET", "url": "https://api.example.com/x", "query": {"q": "{{input.optional}}"}})],
                  inputs=[{"name": "optional", "type": "string", "required": False}])
    execution = run(wc, alice, flow["id"])
    assert execution["status"] == "failed" and execution["steps"][0]["error_code"] == "missing_value" and net.requests == []


def test_timeouts_are_reported_and_only_safe_steps_are_retried(wc, alice, net):
    agent = make_agent(wc, alice)
    attempts = {"n": 0}

    def flaky(request):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"ok": True})

    net.handler = flaky
    retried = run(wc, alice, create(wc, alice, agent, [step("g", "http_request", {"method": "GET", "url": "https://api.example.com/x"}, retries=2)])["id"])
    assert retried["status"] == "success" and retried["steps"][0]["attempts"] == 3 and len(net.requests) == 3

    net.requests.clear()
    net.handler = lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("slow"))
    gave_up = run(wc, alice, create(wc, alice, agent, [step("g", "http_request", {"method": "GET", "url": "https://api.example.com/x"}, retries=1)])["id"])
    assert gave_up["status"] == "failed" and gave_up["steps"][0]["error_code"] == "timeout" and gave_up["steps"][0]["attempts"] == 2

    net.requests.clear()
    net.handler = lambda request: httpx.Response(404, json={})
    not_retried = run(wc, alice, create(wc, alice, agent, [step("g", "http_request", {"method": "GET", "url": "https://api.example.com/x"}, retries=2)])["id"])
    assert not_retried["steps"][0]["attempts"] == 1 and len(net.requests) == 1  # an HTTP error is not a transient network failure


def test_the_whole_run_has_a_time_limit(wc, alice):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [CALC, step("b", "function", {"function": "calculator", "arguments": {"expression": "1"}}), step("c", "function", {"function": "calculator", "arguments": {"expression": "2"}})])
    ticks = {"t": 0.0}

    def clock():
        ticks["t"] += 40.0  # every look at the clock costs 40 s: the 60 s budget is gone after the first step
        return ticks["t"]

    wc.app.state.workflow_engine._clock = clock
    execution = run(wc, alice, flow["id"])
    assert execution["status"] == "timed_out" and execution["error_code"] == "timeout"
    assert "success" not in [s for _, s in statuses(execution)[1:]]


def test_a_crash_inside_a_step_is_recorded_as_a_failure_not_lost(wc, alice, monkeypatch):
    from app.services.workflows import actions

    def explode(ctx, config):
        raise RuntimeError("internal detail that must not leak")

    monkeypatch.setitem(actions.ACTIONS, "function", actions.ActionSpec("function", "f", "f", "", actions.validate_function, explode))
    agent = make_agent(wc, alice)
    execution = run(wc, alice, create(wc, alice, agent, [CALC])["id"])
    assert execution["status"] == "failed" and execution["steps"][0]["error_code"] == "internal_error" and "internal detail" not in json.dumps(execution)


def test_the_workflow_is_revalidated_before_it_runs(wc, alice, net):
    agent = make_agent(wc, alice)
    tool = make_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "Pune"}})])
    wc.post(f"{API}/tools/{tool['id']}/disable", headers=alice)
    response = wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={})
    assert response.status_code == 422 and net.requests == []  # refused up front: nothing was queued or sent


def test_a_tool_detached_between_validation_and_execution_still_cannot_run(wc, alice, net, database):
    from app.models.tool import AgentTool

    agent = make_agent(wc, alice)
    tool = make_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "Pune"}})])
    wc.delete(f"{API}/agents/{agent}/tools/{tool['id']}", headers=alice)
    started = wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={})
    assert started.status_code == 422 and net.requests == []
    with database.open_session() as db:
        assert db.query(AgentTool).count() == 0


# ------------------------------------------------------------------ summarize / extract (the existing LLM)

def call_ended_flow(wc, alice, steps):
    agent = make_agent(wc, alice)
    return agent, create(wc, alice, agent, steps, trigger_type="call_ended", enabled=True)


def test_summarize_uses_the_llm_service_and_returns_its_real_answer(wc, alice, llm):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [step("sum", "summarize", {"text": "{{trigger.transcript}}", "max_words": 50, "focus": "appointments"})])
    execution = run(wc, alice, flow["id"], transcript="user: I want an appointment on Tuesday\nassistant: Sure.")
    assert execution["status"] == "success" and execution["steps"][0]["output"] == {"summary": llm.reply}
    [payload] = llm.calls
    assert payload["task"] == "summarize" and "appointment on Tuesday" in payload["text"] and payload["max_words"] == 50 and payload["focus"] == "appointments"
    assert "ZEBRA-77" not in json.dumps(execution)  # the conversation text is never stored in the history (only the AI's summary is)


def test_summarize_fails_honestly_when_the_llm_is_down_or_there_is_nothing_to_summarize(wc, alice, llm):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [step("sum", "summarize", {})])
    empty = run(wc, alice, flow["id"], transcript="")
    assert empty["status"] == "failed" and empty["steps"][0]["error_code"] == "empty_input" and llm.calls == []
    llm.error = LlmTaskError("llm_unavailable", "The voice service could not be reached.")
    down = run(wc, alice, flow["id"], transcript="user: hi")
    assert down["status"] == "failed" and down["steps"][0]["error_code"] == "llm_unavailable" and down["steps"][0]["output"] is None  # no invented summary


def test_extract_returns_only_validated_declared_fields(wc, alice, llm):
    agent = make_agent(wc, alice)
    fields = [{"name": "name", "type": "string", "required": True}, {"name": "party_size", "type": "integer", "required": False}]
    flow = create(wc, alice, agent, [step("ex", "extract", {"text": "{{trigger.transcript}}", "fields": fields})])
    llm.reply = '```json\n{"name": "Asha", "party_size": 4, "secret_extra": "x"}\n```'
    ok = run(wc, alice, flow["id"], transcript="user: Asha, table for 4")
    assert ok["status"] == "success" and ok["steps"][0]["output"] == {"data": {"name": "Asha", "party_size": 4}}  # the extra key was dropped
    assert llm.calls[0]["task"] == "extract" and [f["name"] for f in llm.calls[0]["fields"]] == ["name", "party_size"]
    llm.reply = '{"name": "Asha", "party_size": "four"}'
    assert run(wc, alice, flow["id"], transcript="x")["steps"][0]["error_code"] == "invalid_extraction"
    llm.reply = '{"party_size": 2}'
    assert run(wc, alice, flow["id"], transcript="x")["steps"][0]["error_code"] == "missing_field"  # a required value is never guessed
    llm.reply = "Sorry, I cannot do that."
    assert run(wc, alice, flow["id"], transcript="x")["steps"][0]["error_code"] == "invalid_extraction"


# ------------------------------------------------------------------ ownership, enabled state, confirmation

def test_users_cannot_see_run_or_change_each_others_workflows(wc, alice, bob):
    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [CALC])
    execution = run(wc, alice, flow["id"])
    assert wc.get(f"{API}/workflows", headers=bob).json() == []
    for method, path, body in [
        ("get", f"/workflows/{flow['id']}", None), ("patch", f"/workflows/{flow['id']}", {"enabled": True}), ("delete", f"/workflows/{flow['id']}", None),
        ("post", f"/workflows/{flow['id']}/enable", None), ("post", f"/workflows/{flow['id']}/disable", None), ("post", f"/workflows/{flow['id']}/duplicate", None),
        ("post", f"/workflows/{flow['id']}/run", {}), ("get", f"/workflows/{flow['id']}/executions", None),
        ("get", f"/workflows/executions/{execution['id']}", None), ("post", f"/workflows/executions/{execution['id']}/cancel", None),
    ]:
        response = getattr(wc, method)(f"{API}{path}", headers=bob, **({"json": body} if body is not None else {}))
        assert response.status_code == 404, (method, path)
    assert wc.get(f"{API}/workflows/{flow['id']}", headers=alice).json()["enabled"] is False


def test_a_workflow_cannot_use_another_users_agent_or_tools(wc, alice, bob):
    alice_agent = make_agent(wc, alice)
    make_tool(wc, alice, alice_agent)
    bob_agent = make_agent(wc, bob)
    assert wc.post(f"{API}/workflows", headers=bob, json=definition(alice_agent, [CALC])).status_code == 404  # foreign agent
    response = wc.post(f"{API}/workflows", headers=bob, json=definition(bob_agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "x"}})]))
    assert response.status_code == 422  # alice's tool does not exist for bob
    own = create(wc, bob, bob_agent, [CALC])
    assert wc.patch(f"{API}/workflows/{own['id']}", headers=bob, json={"agent_id": alice_agent}).status_code == 404


def test_disabled_workflows_never_react_to_events_or_agent_calls_but_can_be_test_run(wc, alice, net):
    agent = make_agent(wc, alice)
    ended = create(wc, alice, agent, [CALC], trigger_type="call_ended", enabled=False)
    action = create(wc, alice, agent, [CALC], trigger_type="agent_action", enabled=False, name="disabled_action")
    reply = wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_ended", "session_id": "s1"})
    assert reply.status_code == 202 and reply.json()["started"] == []
    assert wc.get(f"{API}/workflows/{ended['id']}/executions", headers=alice).json() == []
    assert wc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json() == []
    assert wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": action["name"], "arguments": {}}).status_code == 404
    assert run(wc, alice, ended["id"])["status"] == "success"  # a manual test run is always allowed


def test_manual_runs_of_consequential_workflows_need_the_persons_confirmation(wc, alice, net):
    agent = make_agent(wc, alice)
    ticket_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("t", "tool", {"tool": "create_ticket", "arguments": {"subject": "Broken"}})])
    assert flow["needs_confirmation"] is True
    refused = wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "confirmation_required" and net.requests == []
    execution = run(wc, alice, flow["id"], confirmed=True)
    assert execution["status"] == "success" and [r.method for r in net.requests] == ["POST"]
    assert json.loads(net.requests[0].content) == {"subject": "Broken"}


def test_consequential_steps_are_refused_by_the_engine_itself_without_confirmation(wc, alice, net, database):
    """Defence in depth: even if a run is queued without confirmation, the tool runner / http step refuses the step."""
    agent = make_agent(wc, alice)
    ticket_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("t", "tool", {"tool": "create_ticket", "arguments": {"subject": "x"}}), step("h", "http_request", {"method": "DELETE", "url": "https://api.example.com/x"}, on_failure="continue")])
    from app.services.workflows.engine import RunData

    engine = wc.app.state.workflow_engine
    with database.open_session() as db:
        workflow = db.get(Workflow, __import__("uuid").UUID(flow["id"]))
        execution, _ = engine.prepare(db, workflow, trigger="manual", input_values={})
    engine.run(execution.id, RunData(confirmed=False))
    detail = wc.get(f"{API}/workflows/executions/{execution.id}", headers=alice).json()
    assert detail["status"] == "failed" and detail["steps"][0]["error_code"] == "confirmation_required" and net.requests == []


def test_workflow_runs_are_rate_limited(database, net, llm):
    with build(database, net, llm, rate_limit_enabled=True, rate_limit_workflow_run_max=2) as client:
        headers = auth_headers(client)
        agent = make_agent(client, headers)
        flow = create(client, headers, agent, [CALC])
        assert client.post(f"{API}/workflows/{flow['id']}/run", headers=headers, json={}).status_code == 202
        assert client.post(f"{API}/workflows/{flow['id']}/run", headers=headers, json={}).status_code == 202
        assert client.post(f"{API}/workflows/{flow['id']}/run", headers=headers, json={}).status_code == 429


def test_too_many_running_workflows_are_refused_and_stale_ones_do_not_count(database, net, llm):
    from datetime import UTC, datetime, timedelta

    with build(database, net, llm, workflows_max_running_per_user=1) as client:
        headers = auth_headers(client)
        agent = make_agent(client, headers)
        flow = create(client, headers, agent, [CALC])
        with database.open_session() as db:
            owner = db.query(Workflow).one().owner_id
            db.add(WorkflowExecution(owner_id=owner, workflow_id=db.query(Workflow).one().id, workflow_name="x", trigger="manual", status="running"))
            db.commit()
        busy = client.post(f"{API}/workflows/{flow['id']}/run", headers=headers, json={})
        assert busy.status_code == 429 and busy.json()["error"]["code"] == "workflow_busy"
        with database.open_session() as db:  # a run left "running" by a crash long ago is cleaned up, not counted forever
            row = db.query(WorkflowExecution).one()
            row.started_at = datetime.now(UTC) - timedelta(hours=1)
            db.commit()
        assert client.post(f"{API}/workflows/{flow['id']}/run", headers=headers, json={}).status_code == 202
        assert client.get(f"{API}/workflows/executions/{database_first_id(database)}", headers=headers).json()["error_code"] == "interrupted"


def database_first_id(database):
    with database.open_session() as db:
        return db.query(WorkflowExecution).filter(WorkflowExecution.workflow_name == "x").one().id


# ------------------------------------------------------------------ idempotency, history, cancellation

def test_the_same_idempotency_key_never_starts_a_second_run(wc, alice, net):
    agent = make_agent(wc, alice)
    make_tool(wc, alice, agent)
    flow = create(wc, alice, agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "Pune"}})])
    first = wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={"idempotency_key": "click-1"}).json()
    again = wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={"idempotency_key": "click-1"}).json()
    assert again["id"] == first["id"] and again["duplicate"] is True and first["duplicate"] is False
    assert len(net.requests) == 1 and len(wc.get(f"{API}/workflows/{flow['id']}/executions", headers=alice).json()) == 1
    other = wc.post(f"{API}/workflows/{flow['id']}/run", headers=alice, json={"idempotency_key": "click-2"}).json()
    assert other["id"] != first["id"] and len(net.requests) == 2


def test_cancel_stops_a_run_before_its_next_step_and_finished_runs_cannot_be_cancelled(wc, alice, database):
    from app.services.workflows.engine import RunData

    agent = make_agent(wc, alice)
    flow = create(wc, alice, agent, [CALC, step("b", "function", {"function": "calculator", "arguments": {"expression": "1"}})])
    engine = wc.app.state.workflow_engine
    with database.open_session() as db:
        execution, _ = engine.prepare(db, db.get(Workflow, __import__("uuid").UUID(flow["id"])), trigger="manual", input_values={})
    cancelled = wc.post(f"{API}/workflows/executions/{execution.id}/cancel", headers=alice)
    assert cancelled.status_code == 202 and cancelled.json()["cancel_requested"] is True
    engine.run(execution.id, RunData())
    detail = wc.get(f"{API}/workflows/executions/{execution.id}", headers=alice).json()
    assert detail["status"] == "cancelled" and statuses(detail) == [("calc", "cancelled"), ("b", "cancelled")]
    done = run(wc, alice, flow["id"])
    again = wc.post(f"{API}/workflows/executions/{done['id']}/cancel", headers=alice)
    assert again.status_code == 409 and again.json()["error"]["code"] == "execution_not_running"


def test_history_records_redacted_inputs_and_never_secrets(wc, alice, net, caplog):
    caplog.set_level(logging.DEBUG)
    net.handler = lambda request: httpx.Response(200, json={"echo": request.headers.get("authorization")})
    agent = make_agent(wc, alice)
    make_tool(wc, alice, agent, secret_headers={"Authorization": f"Bearer {SECRET}"})
    flow = create(wc, alice, agent, [step("w", "tool", {"tool": "get_weather", "arguments": {"city": "Pune"}})])
    execution = run(wc, alice, flow["id"])
    assert execution["status"] == "success" and SECRET not in json.dumps(execution) and SECRET not in caplog.text
    assert "[redacted]" in json.dumps(execution)  # the hostile API echoed the secret and it was masked on the way


def test_step_output_is_bounded(database, net, llm):
    net.handler = lambda request: httpx.Response(200, text="x" * 30_000, headers={"content-type": "text/plain"})
    with build(database, net, llm, workflows_max_step_output_chars=500) as client:
        headers = auth_headers(client)
        agent = make_agent(client, headers)
        flow = create(client, headers, agent, [step("big", "http_request", {"method": "GET", "url": "https://api.example.com/big"})])
        output = run(client, headers, flow["id"])["steps"][0]["output"]
        assert output["truncated"] is True and len(output["preview"]) == 500


# ------------------------------------------------------------------ call events from VoiceAgent

def test_call_events_start_only_enabled_workflows_of_that_agent_and_trigger(wc, alice, llm):
    agent, other_agent = make_agent(wc, alice), make_agent(wc, alice)
    started = create(wc, alice, agent, [CALC], trigger_type="call_started", enabled=True)
    ended = create(wc, alice, agent, [step("sum", "summarize", {})], trigger_type="call_ended", enabled=True)
    create(wc, alice, other_agent, [CALC], trigger_type="call_started", enabled=True)  # another agent's: must not run
    create(wc, alice, agent, [CALC], trigger_type="manual", enabled=True)  # wrong trigger: must not run
    create(wc, alice, agent, [CALC], trigger_type="call_ended", enabled=False)  # disabled: must not run

    reply = wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_started", "session_id": "s1"})
    assert reply.status_code == 202 and [s["workflow_id"] for s in reply.json()["started"]] == [started["id"]]
    execution = wc.get(f"{API}/workflows/executions/{reply.json()['started'][0]['execution_id']}", headers=alice).json()
    assert execution["trigger"] == "call_started" and execution["status"] == "success"

    transcript = [{"role": "user", "text": "I need an appointment"}, {"role": "assistant", "text": "For which day?"}]
    reply = wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_ended", "session_id": "s1", "transcript": transcript})
    assert [s["workflow_id"] for s in reply.json()["started"]] == [ended["id"]]
    assert "user: I need an appointment" in llm.calls[0]["text"] and "assistant: For which day?" in llm.calls[0]["text"]
    detail = wc.get(f"{API}/workflows/executions/{reply.json()['started'][0]['execution_id']}", headers=alice).json()
    assert detail["status"] == "success" and "appointment" not in json.dumps(detail["input"])  # message count only, never the words
    assert detail["input"] == {"transcript_messages": 2}


def test_the_same_call_event_never_runs_a_workflow_twice(wc, alice, net):
    agent = make_agent(wc, alice)
    create(wc, alice, agent, [step("fetch", "http_request", {"method": "GET", "url": "https://api.example.com/x"})], trigger_type="call_ended", enabled=True)
    first = wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_ended", "session_id": "s1"}).json()
    second = wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_ended", "session_id": "s1"}).json()
    assert len(first["started"]) == 1 and second["started"] == [] and second["duplicates"] == 1 and len(net.requests) == 1
    third = wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_ended", "session_id": "s2"}).json()
    assert len(third["started"]) == 1 and len(net.requests) == 2  # a different call is a different run


def test_call_events_are_owner_scoped_and_validated(wc, alice, bob):
    agent = make_agent(wc, alice)
    create(wc, alice, agent, [CALC], trigger_type="call_started", enabled=True)
    assert wc.post(f"{API}/agents/{agent}/workflows/events", headers=bob, json={"event": "call_started", "session_id": "s"}).status_code == 404
    assert wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "nonsense", "session_id": "s"}).status_code == 422
    assert wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_started"}).status_code == 422


def test_a_failing_event_workflow_is_recorded_and_the_event_still_succeeds(wc, alice, net):
    net.handler = lambda request: httpx.Response(500, json={})
    agent = make_agent(wc, alice)
    create(wc, alice, agent, [step("fetch", "http_request", {"method": "GET", "url": "https://api.example.com/x"})], trigger_type="call_ended", enabled=True)
    reply = wc.post(f"{API}/agents/{agent}/workflows/events", headers=alice, json={"event": "call_ended", "session_id": "s1"})
    assert reply.status_code == 202  # the call's own request is never failed by a workflow
    detail = wc.get(f"{API}/workflows/executions/{reply.json()['started'][0]['execution_id']}", headers=alice).json()
    assert detail["status"] == "failed" and detail["error_code"] == "http_error"


# ------------------------------------------------------------------ agent actions (the LLM asks for a workflow)

def test_agent_action_workflows_are_offered_to_the_llm_and_run_through_the_tool_call_endpoint(wc, alice, net):
    agent = make_agent(wc, alice)
    create(wc, alice, agent, [step("calc", "function", {"function": "calculator", "arguments": {"expression": "{{input.a}} * {{input.b}}"}})],
           trigger_type="agent_action", name="multiply_numbers", description="Multiply two numbers exactly.", enabled=True,
           inputs=[{"name": "a", "type": "integer", "required": True}, {"name": "b", "type": "integer", "required": True}])
    [definition_] = wc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()
    assert definition_["name"] == "multiply_numbers" and definition_["description"] == "Multiply two numbers exactly."
    assert definition_["parameters"]["required"] == ["a", "b"] and definition_["requires_confirmation"] is False
    result = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "multiply_numbers", "arguments": {"a": 125, "b": 48}}).json()
    assert result["status"] == "success"
    body = json.loads(result["content"])
    assert body["status"] == "success" and body["steps"][0]["output"]["result"] == 6000
    bad = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "multiply_numbers", "arguments": {"a": "x"}}).json()
    assert bad["status"] == "error" and bad["error_code"] == "invalid_arguments"


def test_a_failed_agent_action_is_reported_as_an_error_with_the_real_steps(wc, alice, net):
    net.handler = lambda request: httpx.Response(500, json={})
    agent = make_agent(wc, alice)
    create(wc, alice, agent, [step("fetch", "http_request", {"method": "GET", "url": "https://api.example.com/x"})], trigger_type="agent_action", name="check_status", description="Check status.", enabled=True)
    result = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "check_status", "arguments": {}}).json()
    assert result["status"] == "error" and result["error_code"] == "http_error" and json.loads(result["content"])["status"] == "failed"


def test_agent_actions_belong_to_one_agent_and_one_user(wc, alice, bob):
    agent, other = make_agent(wc, alice), make_agent(wc, alice)
    create(wc, alice, agent, [CALC], trigger_type="agent_action", name="only_for_one", description="x", enabled=True)
    assert wc.post(f"{API}/agents/{other}/tools/call", headers=alice, json={"name": "only_for_one", "arguments": {}}).status_code == 404
    assert wc.get(f"{API}/agents/{other}/tools/definitions", headers=alice).json() == []
    assert wc.post(f"{API}/agents/{agent}/tools/call", headers=bob, json={"name": "only_for_one", "arguments": {}}).status_code == 404


def test_a_workflow_named_like_a_tool_never_hides_or_replaces_the_tool(wc, alice, net):
    agent = make_agent(wc, alice)
    make_tool(wc, alice, agent)
    create(wc, alice, agent, [CALC], trigger_type="agent_action", name="get_weather", description="Imposter.", enabled=True)
    [only] = wc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()
    assert only["description"] == "Get the weather for a city."
    wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "get_weather", "arguments": {"city": "Pune"}})
    assert len(net.requests) == 1  # the real tool ran


def test_consequential_agent_actions_need_the_users_confirmation_first(wc, alice, net):
    agent = make_agent(wc, alice)
    ticket_tool(wc, alice, agent)
    create(wc, alice, agent, [step("t", "tool", {"tool": "create_ticket", "arguments": {"subject": "{{input.subject}}"}})], trigger_type="agent_action", name="open_ticket",
           description="Open a ticket.", enabled=True, inputs=[{"name": "subject", "type": "string", "required": True}])
    assert wc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()[-1]["requires_confirmation"] is True
    first = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "open_ticket", "arguments": {"subject": "Broken"}}).json()
    assert first["status"] == "confirmation_required" and "NOT run" in first["message"] and net.requests == []
    done = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "open_ticket", "arguments": {"subject": "Broken"}, "confirmed": True}).json()
    assert done["status"] == "success" and [r.method for r in net.requests] == ["POST"]


# ------------------------------------------------------------------ the appointment template, end to end

def appointment_steps(availability="check_availability", booking="book_appointment", field="available"):
    """The same shape the page's template generates: availability tool -> condition -> booking tool."""
    return [
        step("check_availability", "tool", {"tool": availability, "arguments": {"date": "{{input.date}}", "time": "{{input.time}}"}}, name="Check availability"),
        step("slot_is_free", "condition", {"left": f"{{{{steps.check_availability.output.data.{field}}}}}", "operator": "equals", "right": "true", "if_false": "end"}, name="Only continue if the slot is free"),
        step("book", "tool", {"tool": booking, "arguments": {"date": "{{input.date}}", "time": "{{input.time}}", "customer_name": "{{input.customer_name}}"}}, name="Create the appointment"),
    ]


def appointment_setup(wc, alice, net, available):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(201, json={"booked": True, "confirmation": "APT-1042"})
        return httpx.Response(200, json={"available": available})

    net.handler = handler
    agent = make_agent(wc, alice)
    pair = lambda name: {"name": name, "description": name, "input_schema": [{"name": "date", "type": "string", "required": True}, {"name": "time", "type": "string", "required": True}]}  # noqa: E731
    make_tool(wc, alice, agent, **pair("check_availability"), config={"method": "GET", "url": "https://api.example.com/availability?date={{date}}&time={{time}}"})
    make_tool(wc, alice, agent, name="book_appointment", description="Book it.", config={"method": "POST", "url": "https://api.example.com/appointments", "body": {"date": "{{date}}", "time": "{{time}}", "customer_name": "{{customer_name}}"}},
              input_schema=[{"name": "date", "type": "string", "required": True}, {"name": "time", "type": "string", "required": True}, {"name": "customer_name", "type": "string", "required": True}])
    inputs = [{"name": n, "type": "string", "required": True} for n in ("customer_name", "date", "time")]
    flow = create(wc, alice, agent, appointment_steps(), trigger_type="agent_action", name="book_appointment_flow", description="Book an appointment when the caller asks for one.", inputs=inputs, enabled=True)
    return agent, flow


def test_appointment_books_only_after_confirmation_and_only_when_the_service_says_the_slot_is_free(wc, alice, net):
    agent, flow = appointment_setup(wc, alice, net, available=True)
    args = {"customer_name": "Asha", "date": "2026-11-03", "time": "15:00"}
    [definition_] = [d for d in wc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json() if d["name"] == "book_appointment_flow"]
    assert definition_["requires_confirmation"] is True and definition_["parameters"]["required"] == ["customer_name", "date", "time"]
    asked = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "book_appointment_flow", "arguments": args}).json()
    assert asked["status"] == "confirmation_required" and net.requests == []  # nothing is checked or booked before the person agrees
    done = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "book_appointment_flow", "arguments": args, "confirmed": True}).json()
    assert done["status"] == "success"
    steps_out = {s["id"]: s for s in json.loads(done["content"])["steps"]}
    assert steps_out["check_availability"]["output"]["data"] == {"available": True}
    assert steps_out["book"]["output"]["data"]["confirmation"] == "APT-1042"  # the success comes from the service's own answer
    assert [r.method for r in net.requests] == ["GET", "POST"]
    assert json.loads(net.requests[1].content) == {"date": "2026-11-03", "time": "15:00", "customer_name": "Asha"}


def test_appointment_is_not_booked_when_the_slot_is_not_available(wc, alice, net):
    agent, flow = appointment_setup(wc, alice, net, available=False)
    args = {"customer_name": "Asha", "date": "2026-11-03", "time": "15:00"}
    done = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "book_appointment_flow", "arguments": args, "confirmed": True}).json()
    steps_out = {s["id"]: s for s in json.loads(done["content"])["steps"]}
    assert steps_out["slot_is_free"]["output"] == {"passed": False} and steps_out["book"]["status"] == "skipped"
    assert [r.method for r in net.requests] == ["GET"]  # no booking request was ever sent
    assert "confirmation" not in done["content"]  # and nothing in the result claims a booking


def test_appointment_failure_is_reported_when_the_booking_service_refuses(wc, alice, net):
    agent, flow = appointment_setup(wc, alice, net, available=True)
    net.handler = lambda request: httpx.Response(500, json={}) if request.method == "POST" else httpx.Response(200, json={"available": True})
    args = {"customer_name": "Asha", "date": "2026-11-03", "time": "15:00"}
    done = wc.post(f"{API}/agents/{agent}/tools/call", headers=alice, json={"name": "book_appointment_flow", "arguments": args, "confirmed": True}).json()
    assert done["status"] == "error" and done["error_code"] == "http_error"  # never "booked" unless the service confirmed it


def test_catalog_explains_what_the_appointment_template_needs(wc, alice):
    catalog = wc.get(f"{API}/workflows/catalog", headers=alice).json()
    assert catalog["templates"]["appointment"]["available"] is False and "scheduling service" in catalog["templates"]["appointment"]["requirement"]
    assert {a["name"] for a in catalog["actions"]} == {"tool", "function", "http_request", "summarize", "extract", "condition"}
    assert {t["type"] for t in catalog["triggers"]} == {"manual", "call_started", "call_ended", "agent_action"}
    assert any("Email, SMS, calendar and CRM" in line for line in catalog["unsupported"])
    make_tool(wc, alice)
    assert wc.get(f"{API}/workflows/catalog", headers=alice).json()["templates"]["appointment"] == {"http_tools": ["get_weather"], "available": True, "requirement": None}
