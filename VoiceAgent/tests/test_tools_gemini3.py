"""Regression: why an agent with an enabled calculator answered "6000" itself and said the tool was unavailable.

Live finding (real gemini-3.5-flash): Gemini attaches a `thought_signature` to every function call and answers HTTP 400
("Function call is missing a thought_signature in functionCall parts") when the history sent back has that call rebuilt
from just its name and arguments. The tool had already run, but the follow-up Gemini request failed, so the turn was
reported as "tools unavailable" and the model did the arithmetic itself.

The fake SDK below enforces that same rule, so these tests fail if the model's own message is ever dropped again.
"""

import json

import pytest
from google.genai import errors as genai_errors
from google.genai import types

from app.chat_service import ChatService
from app.errors import LLMProviderError, LLMUnavailableError
from app.llm.base import ChatMessage, ToolCall, ToolDef, ToolTurn
from app.llm.gemini import GeminiProvider
from app.main import create_app
from app.prompts import build_system_instruction
from app.tools import ToolPhase
from tests.conftest import make_settings
from tests.stt_fakes import FakeSTTProvider
from tests.test_tools import FakeToolsBackend, FakeSDK, ToolModel, WEATHER, TOKEN, ask, bind, decision, make_app, run
from tests.tts_fakes import FakeTTSProvider

SIGNATURE = b"opaque-signature-bytes"
CALC_PARAMS = {"type": "object", "properties": {"expression": {"type": "string", "description": "The expression"}}, "required": ["expression"]}
CALC_TOOLS = [ToolDef("calculator", "Evaluate an arithmetic expression exactly.", CALC_PARAMS)]
CALC_DEFINITION = {"name": "calculator", "description": "Evaluate an arithmetic expression exactly.", "requires_confirmation": False, "parameters": CALC_PARAMS}


def calc_call_response(expression="125 * 48"):
    call = types.FunctionCall(id="call_1", name="calculator", args={"expression": expression})
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(function_call=call, thought_signature=SIGNATURE)]))])


def text_response(text):
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text=text)]))])


class Gemini3Models:
    """Scripted Gemini that enforces the real rule: every function_call in a request needs its thought_signature."""

    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    async def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        for content in kwargs["contents"]:
            for part in content.parts or []:
                if part.function_call is not None and not part.thought_signature:
                    raise genai_errors.ClientError(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "Function call is missing a thought_signature in functionCall parts."}})
        return self.responses.pop(0)


def gemini3(*responses):
    sdk = FakeSDK(None)
    sdk.models = Gemini3Models(*responses)
    sdk.aio.models = sdk.models
    provider = GeminiProvider(api_key="k" * 20, model="gemini-3.5-flash", timeout_seconds=5, temperature=0.7, max_output_tokens=256, client=sdk)
    return provider, sdk


def test_calculator_definitions_reach_gemini_as_native_function_declarations():
    provider, sdk = gemini3(calc_call_response())
    result = run(provider.select_tools(system_instruction="You are Guru Ji.", messages=[ChatMessage("user", "Use the calculator tool to calculate 125 multiplied by 48.")], tools=CALC_TOOLS))
    config = sdk.models.calls[0]["config"]
    [declaration] = config.tools[0].function_declarations
    assert declaration.name == "calculator" and "arithmetic" in declaration.description
    assert declaration.parameters.required == ["expression"] and declaration.parameters.properties["expression"].type == types.Type.STRING
    assert config.automatic_function_calling.disable is True  # manual handling: nothing runs inside the SDK
    assert result.calls == [ToolCall("calculator", {"expression": "125 * 48"})]  # a structured function_call part, never parsed text


def test_the_models_own_message_with_its_signature_is_replayed_so_round_two_succeeds():
    provider, sdk = gemini3(calc_call_response(), text_response("The result is 6000."))
    messages = [ChatMessage("user", "Use the calculator tool to calculate 125 multiplied by 48.")]
    first = run(provider.select_tools(system_instruction="s", messages=messages, tools=CALC_TOOLS))
    assert first.raw is not None and first.raw.parts[0].thought_signature == SIGNATURE
    result = '{"expression": "125 * 48", "result": 6000}'
    turn = ToolTurn(first.calls, [{"status": "success", "content": result, "message": None}], first.raw)
    second = run(provider.select_tools(system_instruction="s", messages=messages, tools=CALC_TOOLS, tool_turns=[turn]))
    assert second.calls == [] and second.text == "The result is 6000."
    contents = sdk.models.calls[1]["contents"]
    assert contents[-2].parts[0].function_call.name == "calculator" and contents[-2].parts[0].thought_signature == SIGNATURE
    assert contents[-1].parts[0].function_response.name == "calculator"
    assert contents[-1].parts[0].function_response.response["content"] == result  # the real result goes back to Gemini


def test_a_call_rebuilt_without_its_signature_is_what_gemini_rejects():
    """Pins the root cause: dropping the raw message makes Gemini 3 answer 400 and the provider report an error."""
    provider, _ = gemini3(calc_call_response(), text_response("never reached"))
    messages = [ChatMessage("user", "calculate")]
    first = run(provider.select_tools(system_instruction="s", messages=messages, tools=CALC_TOOLS))
    stripped = ToolTurn(first.calls, [{"status": "success", "content": "6000", "message": None}], None)  # the old behaviour
    with pytest.raises(LLMProviderError):
        run(provider.select_tools(system_instruction="s", messages=messages, tools=CALC_TOOLS, tool_turns=[stripped]))


def test_full_turn_gemini_calls_calculator_backend_runs_it_and_the_final_answer_uses_the_result():
    """The exact request from the bug report, through the real chat service and the real GeminiProvider."""
    backend = FakeToolsBackend(
        tools=[CALC_DEFINITION],
        answer=lambda name, args, confirmed: {"status": "success", "content": json.dumps({"expression": args["expression"], "result": 6000}), "message": None, "error_code": None},
    )
    provider, sdk = gemini3(calc_call_response(), text_response(""), text_response("125 multiplied by 48 is exactly 6000."))
    app = create_app(make_settings(), llm_provider=provider, stt_provider=FakeSTTProvider(), tts_provider=FakeTTSProvider([b"A"]), tools_client=backend.client())

    async def scenario():
        await bind(app, "g1")
        return await ask(app, "g1", "Use the calculator tool to calculate 125 multiplied by 48. Tell me the exact result.")

    assert run(scenario()) == "125 multiplied by 48 is exactly 6000."
    assert backend.calls == [{"name": "calculator", "arguments": {"expression": "125 * 48"}, "confirmed": False}]
    assert [r.headers["authorization"] for r in backend.requests] == [f"Bearer {TOKEN}"] * 2  # the signed-in user's own token
    assert sdk.models.calls[0]["config"].tools[0].function_declarations[0].name == "calculator"  # request 1: declaration
    assert sdk.models.calls[1]["contents"][-1].parts[0].function_response.response["status"] == "success"  # request 2: result
    final = sdk.models.calls[2]["config"].system_instruction
    assert "calculator — status: success" in final and '"result": 6000' in final  # request 3: the answer is grounded in it


def test_tool_results_survive_a_later_gemini_failure_and_are_not_reported_as_unavailable():
    class Flaky(ToolModel):
        async def select_tools(self, **kwargs):
            self.select_calls.append(kwargs)
            if len(self.select_calls) == 1:
                return decision(("get_weather", {"city": "Pune"}))
            raise LLMUnavailableError()  # the follow-up round fails AFTER the tool already ran

    backend = FakeToolsBackend(tools=[WEATHER])
    model = Flaky()
    app, _ = make_app(backend, model)

    async def scenario():
        await bind(app, "s1")
        await ask(app, "s1", "weather in Pune?")
        return app.state.chat_service._store.get("s1").last_tools

    report = run(scenario())
    instruction = model.calls[0][0]
    assert "get_weather — status: success" in instruction and "could not be used for this message" not in instruction
    assert report["ok"] is True and report["calls"] == [{"name": "get_weather", "status": "success"}]


def test_when_nothing_ran_a_failed_selection_is_still_reported_honestly():
    model = ToolModel()
    model.select_error = LLMUnavailableError()
    app, _ = make_app(FakeToolsBackend(tools=[WEATHER]), model)

    async def scenario():
        await bind(app, "s1")
        await ask(app, "s1", "weather in Pune?")

    run(scenario())
    assert "could not be used for this message" in model.calls[0][0]


def test_instructions_say_tools_are_available_and_in_scope_even_for_a_documents_only_agent():
    phase = ToolPhase([ToolDef("calculator", "Exact arithmetic.", {})], [])
    text = " ".join(build_system_instruction("hinglish", "Stay focused on my resume.", None, phase).split())
    assert "These tools ARE available to you right now" in text and "always in scope" in text
    assert "prefer the tool over calculating yourself" in text
    assert "unavailable" not in text  # no contradictory claim when tools were supplied and nothing failed


def test_the_decision_rules_use_a_tool_when_asked_but_not_for_everything():
    rules = " ".join(ChatService._decision_rules([]).split())
    assert "asks you to use a tool" in rules and "instead of doing the work yourself" in rules
    assert "call nothing" in rules  # greetings and questions the documents answer do not trigger tools
