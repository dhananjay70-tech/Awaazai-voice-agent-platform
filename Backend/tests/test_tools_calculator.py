"""The exact request from the bug report, on the Backend side: an agent calls the calculator for 125 x 48.

"Use the calculator tool to calculate 125 multiplied by 48" -> Gemini asks for calculator(expression="125 * 48") -> the
Backend validates ownership / assignment / enabled / arguments, evaluates the expression with the real calculator and
records the run. (VoiceAgent's side, including Gemini's function-call round trip, is tested in
VoiceAgent/tests/test_tools_gemini3.py.)
"""

import json

from tests.test_tools_api import API, alice, bob, call, make_agent, net, tc  # noqa: F401  (fixtures)


def calculator_for(tc, headers, agent_name="Guru Ji", **overrides):
    body = {"name": "calculator", "description": "Evaluate an arithmetic expression exactly.", "type": "function", "config": {"function": "calculator"}, **overrides}
    tool = tc.post(f"{API}/tools", headers=headers, json=body).json()
    agent = make_agent(tc, headers, agent_name)
    assert tc.put(f"{API}/agents/{agent}/tools/{tool['id']}", headers=headers).status_code == 200
    return tool["id"], agent


def test_the_agent_call_evaluates_the_real_expression_and_the_run_is_recorded(tc, alice):
    tool_id, agent = calculator_for(tc, alice)
    assert tc.get(f"{API}/tools/{tool_id}", headers=alice).json()["requires_confirmation"] is False  # read-only: runs without asking
    [definition] = tc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()
    assert definition["name"] == "calculator" and definition["parameters"]["required"] == ["expression"]
    assert definition["parameters"]["properties"]["expression"]["type"] == "string"

    result = call(tc, alice, agent, "calculator", {"expression": "125 * 48"}).json()
    assert result["status"] == "success" and json.loads(result["content"]) == {"expression": "125 * 48", "result": 6000}

    [row] = tc.get(f"{API}/tools/{tool_id}/executions", headers=alice).json()
    assert row["source"] == "agent" and row["status"] == "success" and row["agent_id"] == agent  # recorded as an AGENT call
    assert row["arguments"] == {"expression": "125 * 48"} and "6000" in row["result_preview"]


def test_disabled_and_unassigned_calculators_are_rejected_and_never_run(tc, alice, bob):
    tool_id, agent = calculator_for(tc, alice)
    other_agent = make_agent(tc, alice, "Unrelated agent")  # the calculator is not attached to this one
    assert call(tc, alice, other_agent, "calculator", {"expression": "1 + 1"}).status_code == 404

    tc.post(f"{API}/tools/{tool_id}/disable", headers=alice)
    assert tc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json() == []
    assert call(tc, alice, agent, "calculator", {"expression": "1 + 1"}).status_code == 404

    tc.post(f"{API}/tools/{tool_id}/enable", headers=alice)
    assert call(tc, bob, agent, "calculator", {"expression": "1 + 1"}).status_code == 404  # another user's agent
    runs = tc.get(f"{API}/tools/{tool_id}/executions", headers=alice).json()
    assert runs == []  # none of the rejected calls executed anything


def test_a_bad_expression_is_an_error_result_not_a_crash_and_not_a_success(tc, alice):
    tool_id, agent = calculator_for(tc, alice)
    bad = call(tc, alice, agent, "calculator", {"expression": "__import__('os').system('x')"}).json()
    assert bad["status"] == "error" and bad["error_code"] == "invalid_input" and bad["content"] == ""
    missing = call(tc, alice, agent, "calculator", {}).json()
    assert missing["status"] == "error" and missing["error_code"] == "invalid_arguments"
    assert [r["status"] for r in tc.get(f"{API}/tools/{tool_id}/executions", headers=alice).json()] == ["error", "error"]


def test_confirmation_is_still_enforced_when_a_user_turns_it_on_for_the_calculator(tc, alice):
    """A calculator that is set to 'ask first' is NOT run until the confirmed flag arrives from the user's own yes."""
    tool_id, agent = calculator_for(tc, alice, requires_confirmation=True)
    first = call(tc, alice, agent, "calculator", {"expression": "125 * 48"}).json()
    assert first["status"] == "confirmation_required" and first["content"] == ""
    assert tc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()[0]["requires_confirmation"] is True
    second = call(tc, alice, agent, "calculator", {"expression": "125 * 48"}, confirmed=True).json()
    assert second["status"] == "success" and json.loads(second["content"])["result"] == 6000
