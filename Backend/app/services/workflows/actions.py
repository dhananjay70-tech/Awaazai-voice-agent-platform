"""The action registry: what a workflow step can do.

Each action declares how its configuration is VALIDATED (at save / enable / run time) and how it RUNS. Adding an action means
writing these two functions and registering them in ACTIONS; nothing else can become runnable. Actions never hold their own
network or tool code: tools go through ToolRunner (ownership, enabled, argument schema, confirmation, rate limit, SSRF
protection, secret scrubbing) and raw requests through the same `send_request` the HTTP tools use.

Supported: tool, function, http_request, summarize, extract, condition.
NOT supported (and not claimed): email, calendar, CRM or messaging actions. Reach those through an HTTP tool you configure.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.tool import AgentTool, Tool
from app.services.knowledge.safe_fetch import parse_url
from app.services.tools import functions
from app.services.tools.http_exec import FORBIDDEN_HEADERS, METHODS, HttpToolError, send_request
from app.services.tools.runner import needs_confirmation, sanitize
from app.services.tools.schema import normalize_params, validate_arguments
from app.services.workflows.llm_tasks import LlmTaskError
from app.services.workflows.templating import MISSING, REF_RE, TRIGGER_FIELDS, TemplateError, lookup, refs, render
from app.services.workflows.templating import _text as to_text

HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
STEP_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
OPERATORS = ("equals", "not_equals", "contains", "greater_than", "less_than", "exists", "not_exists")
RETRYABLE_CODES = {"timeout", "connect_failed", "unavailable", "llm_unavailable", "dns_failed"}
AUTOMATIC_TRIGGERS = ("call_started", "call_ended")  # nobody is there to confirm anything
MAX_TEXT = 30_000
CREDENTIAL_NAME = re.compile(r"auth|cookie|token|secret|key|password|bearer|credential", re.I)


@dataclass
class VCtx:
    """What validation needs to know about the workflow and the user's tools."""

    db: Session
    owner_id: Any
    agent_id: Any
    trigger_type: str
    input_names: set[str]
    earlier_ids: set[str]
    tools: dict[str, Tool]
    assigned_tool_ids: set[Any]
    remaining_steps: int = 0  # how many steps follow the one being validated


@dataclass
class StepResult:
    ok: bool
    output: dict[str, Any] | None = None
    code: str | None = None
    message: str | None = None
    control: tuple[str, int] | None = None  # ("end", 0) | ("skip", n): set by condition steps


@dataclass
class ActionSpec:
    name: str
    title: str
    description: str
    config_help: str
    validate: Callable[[dict, VCtx, str], list[dict[str, str]]]
    run: Callable[[Any, dict], StepResult]
    retry_safe: Callable[[dict, VCtx], bool] = lambda config, vctx: False
    consequential: Callable[[dict, VCtx], bool] = lambda config, vctx: False  # changes something outside AwaazAI


def problem(field_name: str, message: str) -> dict[str, str]:
    return {"field": field_name, "message": message}


def check_refs(config: Any, vctx: VCtx, path: str) -> list[dict[str, str]]:
    problems = []
    for ref in sorted(refs(config)):
        parts = ref.split(".")
        root = parts[0]
        if root == "input":
            if len(parts) < 2 or parts[1] not in vctx.input_names:
                problems.append(problem(path, f"“{{{{{ref}}}}}” uses an input that is not declared."))
        elif root == "trigger":
            if len(parts) != 2 or parts[1] not in TRIGGER_FIELDS:
                problems.append(problem(path, f"“{{{{{ref}}}}}” is not a trigger field. Use: {', '.join(TRIGGER_FIELDS)}."))
            elif parts[1] == "transcript" and vctx.trigger_type not in ("call_ended", "manual"):
                problems.append(problem(path, "The transcript only exists for the “call ended” trigger (and manual test runs)."))
        elif root == "steps":
            if len(parts) < 3 or parts[1] not in vctx.earlier_ids or parts[2] not in ("output", "status"):
                problems.append(problem(path, f"“{{{{{ref}}}}}” must point to the output or status of an EARLIER step, e.g. steps.step_1.output.data."))
        else:
            problems.append(problem(path, f"“{{{{{ref}}}}}” is not a known reference (input, trigger or steps)."))
    return problems


def _arguments(config: dict, path: str) -> tuple[dict, list[dict[str, str]]]:
    args = config.get("arguments", {})
    if args is None:
        args = {}
    if not isinstance(args, dict) or not all(isinstance(k, str) for k in args):
        return {}, [problem(f"{path}.arguments", "Arguments must be a list of name / value pairs.")]
    return args, []


# ------------------------------------------------------------------ tool

def validate_tool(config: dict, vctx: VCtx, path: str) -> list[dict[str, str]]:
    problems = check_refs(config, vctx, path)
    name = config.get("tool")
    tool = vctx.tools.get(name) if isinstance(name, str) else None
    if tool is None:
        return [*problems, problem(f"{path}.tool", "Choose one of your tools.")]
    if not tool.enabled:
        problems.append(problem(f"{path}.tool", f"“{name}” is disabled. Enable it on the Tools page."))
    if tool.id not in vctx.assigned_tool_ids:
        problems.append(problem(f"{path}.tool", f"“{name}” is not attached to this workflow’s agent. Attach it in the agent’s Tools tab."))
    args, bad = _arguments(config, path)
    problems += bad
    declared = {p["name"]: p for p in tool.input_schema}
    for key in args:
        if key not in declared:
            problems.append(problem(f"{path}.arguments", f"“{key}” is not an input of the tool “{name}”."))
    for key, spec in declared.items():
        if spec.get("required") and key not in args:
            problems.append(problem(f"{path}.arguments", f"The tool “{name}” needs a value for “{key}”."))
    if needs_confirmation(tool) and vctx.trigger_type in AUTOMATIC_TRIGGERS:
        problems.append(problem(f"{path}.tool", f"“{name}” changes data and needs a person to confirm it, which an automatic trigger cannot do. Use the manual or agent-action trigger."))
    return problems


def _tool_for_run(ctx, name: str) -> Tool | StepResult:
    tool = ctx.db.scalar(select(Tool).where(Tool.owner_id == ctx.owner_id, Tool.name == name))
    if tool is None:
        return StepResult(False, code="tool_not_found", message=f"The tool “{name}” no longer exists.")
    if not tool.enabled:
        return StepResult(False, code="tool_disabled", message=f"The tool “{name}” is disabled.")
    if ctx.db.get(AgentTool, (ctx.agent_id, tool.id)) is None:
        return StepResult(False, code="tool_not_assigned", message=f"The tool “{name}” is not attached to this agent.")
    return tool


def _parsed(content: str) -> Any:
    if content[:1] in ("{", "[") and len(content) <= 50_000:
        try:
            return json.loads(content)
        except ValueError:
            return None
    return None


def run_tool(ctx, config: dict) -> StepResult:
    tool = _tool_for_run(ctx, config["tool"])
    if isinstance(tool, StepResult):
        return tool
    args = render(config.get("arguments") or {}, ctx.context, drop_missing=True)
    result = ctx.runner.run(ctx.db, tool=tool, agent_id=ctx.agent_id, arguments=args, source="workflow", confirmed=ctx.confirmed)
    if result.status == "success":
        return StepResult(True, {"content": result.content, "data": _parsed(result.content)})
    if result.status == "confirmation_required":
        return StepResult(False, code="confirmation_required", message="This step changes data and was not confirmed, so it was not run.")
    return StepResult(False, code=result.error_code or "error", message=result.message)


def tool_retry_safe(config: dict, vctx: VCtx) -> bool:
    tool = vctx.tools.get(config.get("tool"))
    if tool is None or needs_confirmation(tool):
        return False
    return not (tool.type == "http" and tool.config.get("method", "GET") != "GET")


def tool_consequential(config: dict, vctx: VCtx) -> bool:
    tool = vctx.tools.get(config.get("tool"))
    return bool(tool and needs_confirmation(tool))


# ------------------------------------------------------------------ function

def validate_function(config: dict, vctx: VCtx, path: str) -> list[dict[str, str]]:
    problems = check_refs(config, vctx, path)
    spec = functions.REGISTRY.get(config.get("function"))
    if spec is None:
        return [*problems, problem(f"{path}.function", "Choose one of the approved functions: " + ", ".join(functions.REGISTRY) + ".")]
    args, bad = _arguments(config, path)
    problems += bad
    declared = {p["name"]: p for p in spec.params}
    problems += [problem(f"{path}.arguments", f"“{key}” is not an input of {spec.name}.") for key in args if key not in declared]
    problems += [problem(f"{path}.arguments", f"{spec.name} needs a value for “{key}”.") for key, p in declared.items() if p.get("required") and key not in args]
    return problems


def run_function(ctx, config: dict) -> StepResult:
    spec = functions.REGISTRY[config["function"]]
    args = render(config.get("arguments") or {}, ctx.context, drop_missing=True)
    clean, problems = validate_arguments(spec.params, args)
    if problems:
        return StepResult(False, code="invalid_arguments", message=" ".join(problems))
    try:
        value = functions.run_function(spec.name, clean)
    except functions.FunctionError as exc:
        return StepResult(False, code="invalid_input", message=str(exc))
    except TimeoutError:
        return StepResult(False, code="timeout", message="The function took too long.")
    return StepResult(True, value if isinstance(value, dict) else {"result": value})


# ------------------------------------------------------------------ http_request (the same secure executor the HTTP tools use)

def validate_http(config: dict, vctx: VCtx, path: str) -> list[dict[str, str]]:
    problems = check_refs(config, vctx, path)
    method = str(config.get("method", "GET")).upper()
    if method not in METHODS:
        problems.append(problem(f"{path}.method", "Method must be GET, POST, PUT, PATCH or DELETE."))
    url = str(config.get("url", "")).strip()
    authority = url.split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0]
    if not url or len(url) > 2048:
        problems.append(problem(f"{path}.url", "Enter the API address (https://…)."))
    elif "{{" in authority or "{{" in url.split("://", 1)[0]:
        problems.append(problem(f"{path}.url", "References are not allowed in the host: they may only be used in the path, query or body."))
    else:
        try:
            parse_url(re.sub(r"\{\{[^}]*\}\}", "x", url))
        except AppError as exc:
            problems.append(problem(f"{path}.url", exc.message))
    for key in ("query", "headers"):
        value = config.get(key) or {}
        if not (isinstance(value, dict) and len(value) <= 20 and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())):
            problems.append(problem(f"{path}.{key}", f"{key.title()} must be text pairs (at most 20)."))
    for name in (config.get("headers") or {}) if isinstance(config.get("headers") or {}, dict) else []:
        if not HEADER_NAME_RE.match(name) or name.lower() in FORBIDDEN_HEADERS:
            problems.append(problem(f"{path}.headers", f"“{name}” is not an allowed header name."))
    for key in ("headers", "query"):
        for name in (config.get(key) or {}) if isinstance(config.get(key) or {}, dict) else []:
            if CREDENTIAL_NAME.search(str(name)):
                problems.append(problem(f"{path}.{key}", f"“{name}” looks like a credential. Workflows do not store secrets: put the API key in an HTTP API tool (stored encrypted) and use a “Run a tool” step."))
    body = config.get("body")
    if body is not None and (method == "GET" or not isinstance(body, (dict, list))):
        problems.append(problem(f"{path}.body", "A GET request has no body; otherwise the body must be a JSON object or array."))
    timeout = config.get("timeout_seconds", 8)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 1 <= timeout <= 15:
        problems.append(problem(f"{path}.timeout_seconds", "Timeout must be 1 to 15 seconds."))
    if method != "GET" and vctx.trigger_type in AUTOMATIC_TRIGGERS:
        problems.append(problem(f"{path}.method", f"{method} changes data and needs a person to confirm it, which an automatic trigger cannot do."))
    return problems


def run_http(ctx, config: dict) -> StepResult:
    method = str(config.get("method", "GET")).upper()
    if method != "GET" and not ctx.confirmed:
        return StepResult(False, code="confirmation_required", message=f"A {method} request changes data and was not confirmed, so it was not sent.")
    ctx.runner.limiter.check_tool_call(str(ctx.owner_id))
    rendered = render({k: config.get(k) for k in ("query", "headers", "body")}, ctx.context)
    url = _render_url(config["url"], ctx.context)
    response = send_request(
        method=method, url=url, headers={k: str(v) for k, v in (rendered.get("headers") or {}).items() if "\n" not in str(v) and "\r" not in str(v)},
        params={k: str(v) for k, v in (rendered.get("query") or {}).items()}, json_body=rendered.get("body"),
        timeout=min(float(config.get("timeout_seconds", 8)), max(ctx.remaining(), 1.0)), max_bytes=32 * 1024,
        resolver=ctx.runner.resolver, transport=ctx.runner.transport,
    )
    text = sanitize(response.text, [], 20_000)
    if response.truncated:
        text += "\n[response truncated at the size limit]"
    if response.status_code >= 400:
        return StepResult(False, code="http_error", message=f"The API answered HTTP {response.status_code}.")
    return StepResult(True, {"status_code": response.status_code, "content": text, "data": _parsed(text)})


def _render_url(url: str, context: dict) -> str:
    """Fill references in a URL. Values are percent-encoded, so a value can never add a slash, query or fragment."""
    from urllib.parse import quote

    def fill(match):
        value = lookup(match.group(1), context)
        if value is MISSING:
            raise TemplateError(match.group(1))
        return quote(to_text(value), safe="")

    return REF_RE.sub(fill, url)


def http_retry_safe(config: dict, vctx: VCtx) -> bool:
    return str(config.get("method", "GET")).upper() == "GET"


def http_consequential(config: dict, vctx: VCtx) -> bool:
    return str(config.get("method", "GET")).upper() != "GET"


# ------------------------------------------------------------------ summarize / extract (the existing LLM, via VoiceAgent)

def validate_summarize(config: dict, vctx: VCtx, path: str) -> list[dict[str, str]]:
    problems = check_refs(config, vctx, path)
    words = config.get("max_words", 120)
    if not isinstance(words, int) or isinstance(words, bool) or not 20 <= words <= 300:
        problems.append(problem(f"{path}.max_words", "Length must be 20 to 300 words."))
    if not isinstance(config.get("text", "{{trigger.transcript}}"), str):
        problems.append(problem(f"{path}.text", "Text must be a template such as {{trigger.transcript}}."))
    if len(str(config.get("focus") or "")) > 200:
        problems.append(problem(f"{path}.focus", "Focus must be at most 200 characters."))
    return problems


def _llm_text(ctx, config: dict) -> str | StepResult:
    text = render(config.get("text", "{{trigger.transcript}}"), ctx.context)
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    if not text.strip():
        return StepResult(False, code="empty_input", message="There is no text to work on (the conversation was empty).")
    return text[:MAX_TEXT]


def run_summarize(ctx, config: dict) -> StepResult:
    text = _llm_text(ctx, config)
    if isinstance(text, StepResult):
        return text
    try:
        summary = ctx.llm.complete({"task": "summarize", "text": text, "max_words": config.get("max_words", 120), "focus": config.get("focus") or None}, timeout=ctx.remaining())
    except LlmTaskError as exc:
        return StepResult(False, code=exc.code, message=exc.message)
    return StepResult(True, {"summary": sanitize(summary, [], 4000)})


def validate_extract(config: dict, vctx: VCtx, path: str) -> list[dict[str, str]]:
    problems = check_refs(config, vctx, path)
    fields, bad = normalize_params(config.get("fields", []))
    problems += [problem(f"{path}.fields", b["message"]) for b in bad]
    if not fields:
        problems.append(problem(f"{path}.fields", "Define at least one field to extract."))
    if len(fields) > 15:
        problems.append(problem(f"{path}.fields", "At most 15 fields."))
    return problems


def _json_object(text: str) -> dict | None:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def run_extract(ctx, config: dict) -> StepResult:
    fields, _ = normalize_params(config.get("fields", []))
    text = _llm_text(ctx, config)
    if isinstance(text, StepResult):
        return text
    try:
        raw = ctx.llm.complete({"task": "extract", "text": text, "fields": fields}, timeout=ctx.remaining())
    except LlmTaskError as exc:
        return StepResult(False, code=exc.code, message=exc.message)
    parsed = _json_object(raw)
    if parsed is None:
        return StepResult(False, code="invalid_extraction", message="The AI model did not return a JSON object, so nothing was extracted.")
    data: dict[str, Any] = {}
    for spec in fields:
        value = parsed.get(spec["name"])
        if value is None or value == "":
            if spec.get("required"):
                return StepResult(False, code="missing_field", message=f"“{spec['name']}” was not found in the conversation.")
            data[spec["name"]] = None
            continue
        ok = {"string": isinstance(value, str), "boolean": isinstance(value, bool), "integer": isinstance(value, int) and not isinstance(value, bool),
              "number": isinstance(value, (int, float)) and not isinstance(value, bool)}[spec["type"]]
        if not ok:
            return StepResult(False, code="invalid_extraction", message=f"“{spec['name']}” was not a valid {spec['type']}.")
        data[spec["name"]] = value[:500] if isinstance(value, str) else value
    return StepResult(True, {"data": data})  # only the declared fields: anything else the model added is dropped


# ------------------------------------------------------------------ condition

def validate_condition(config: dict, vctx: VCtx, path: str) -> list[dict[str, str]]:
    problems = check_refs(config, vctx, path)
    operator = config.get("operator")
    if operator not in OPERATORS:
        problems.append(problem(f"{path}.operator", "Choose one of: " + ", ".join(OPERATORS) + "."))
    if not isinstance(config.get("left"), str) or not config.get("left", "").strip():
        problems.append(problem(f"{path}.left", "Enter the value to check, e.g. {{steps.check.output.data.available}}."))
    if operator not in ("exists", "not_exists") and config.get("right") in (None, ""):
        problems.append(problem(f"{path}.right", "Enter the value to compare with."))
    if config.get("if_false", "end") not in ("end", "skip"):
        problems.append(problem(f"{path}.if_false", "If false: end the workflow, or skip the next steps."))
    if config.get("if_false") == "skip":
        count = config.get("skip_count", 1)
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= max(vctx.remaining_steps, 1):
            problems.append(problem(f"{path}.skip_count", "Skip at least 1 and at most the number of steps that follow."))
    return problems


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return str(a).lower() == str(b).lower()
    na, nb = _number(a), _number(b)
    if na is not None and nb is not None:
        return na == nb
    return str(a).strip().lower() == str(b).strip().lower()


def run_condition(ctx, config: dict) -> StepResult:
    operator = config["operator"]
    left_ref = config["left"]
    try:
        left = render(left_ref, ctx.context)
    except TemplateError:
        left = MISSING
    present = left is not MISSING and left not in (None, "")
    if operator in ("exists", "not_exists"):
        passed = present if operator == "exists" else not present
    elif not present and operator != "not_equals":
        passed = False  # a missing value never satisfies a comparison (it cannot be silently treated as equal to anything)
    else:
        right = render(config.get("right"), ctx.context)
        if operator == "equals":
            passed = present and _equal(left, right)
        elif operator == "not_equals":
            passed = not (present and _equal(left, right))
        elif operator == "contains":
            passed = (str(right).lower() in str(left).lower()) if not isinstance(left, list) else any(_equal(item, right) for item in left)
        else:
            a, b = _number(left), _number(right)
            passed = a is not None and b is not None and (a > b if operator == "greater_than" else a < b)
    control = None
    if not passed:
        control = ("end", 0) if config.get("if_false", "end") == "end" else ("skip", int(config.get("skip_count", 1)))
    return StepResult(True, {"passed": bool(passed)}, control=control)


ACTIONS: dict[str, ActionSpec] = {
    spec.name: spec
    for spec in (
        ActionSpec("tool", "Run a tool", "Run one of this agent's enabled tools through the Backend (permissions, confirmation and limits apply).",
                   'tool, arguments: {name: value or {{reference}}}', validate_tool, run_tool, tool_retry_safe, tool_consequential),
        ActionSpec("function", "Run an approved function", "Calculator, date and time, text formatting or JSON tools. Read-only; your own code cannot be run.",
                   'function, arguments', validate_function, run_function, lambda c, v: True),
        ActionSpec("http_request", "HTTP request", "Call an API through the same secure executor the HTTP tools use (public addresses only, size and time limits). No secrets: use a tool for authenticated APIs.",
                   'method, url, query, headers, body, timeout_seconds', validate_http, run_http, http_retry_safe, http_consequential),
        ActionSpec("summarize", "Summarize the conversation", "Write a short summary with the AI model.",
                   'text (default {{trigger.transcript}}), max_words, focus', validate_summarize, run_summarize, lambda c, v: True),
        ActionSpec("extract", "Extract structured data", "Pull named, typed fields out of text with the AI model. Missing or malformed values fail the step instead of being guessed.",
                   'text, fields: [{name, type, description, required}]', validate_extract, run_extract, lambda c, v: True),
        ActionSpec("condition", "Condition", "Continue only if a value matches; otherwise end the workflow or skip the next steps.",
                   'left, operator, right, if_false, skip_count', validate_condition, run_condition),
    )
}


def describe() -> list[dict[str, Any]]:
    return [{"name": a.name, "title": a.title, "description": a.description, "config": a.config_help} for a in ACTIONS.values()]

