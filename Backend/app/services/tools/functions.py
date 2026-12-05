"""Registry of approved custom functions.

There is deliberately NO way to run user-supplied code: no eval/exec, no subprocess, no imports. A "custom function"
is one of the pure, bounded, read-only functions registered below. Each declares its input parameters, what it
returns, a timeout and a permission policy. To add a function, write it here and add it to REGISTRY; nothing else
can become callable.
"""

import ast
import json
import math
import operator
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PERMISSION_READ_ONLY = "read_only"  # no network, no files, no state: the only policy a registered function may have


class FunctionError(Exception):
    """A safe, user-presentable failure (bad input)."""


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    title: str
    description: str
    params: list[dict[str, Any]]
    output: str  # what the result contains (documentation shown in the UI)
    run: Callable[[dict[str, Any]], Any]
    timeout_seconds: float = 2.0
    permission: str = PERMISSION_READ_ONLY
    tags: list[str] = field(default_factory=list)


def _p(name, type_, description, required=False, enum=None):
    item = {"name": name, "type": type_, "description": description, "required": required}
    if enum:
        item["enum"] = enum
    return item


# ------------------------------------------------------------------ calculator (AST walk, no eval)

_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_CALLS = {"sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max, "floor": math.floor, "ceil": math.ceil}
MAX_EXPRESSION_CHARS = 200


def _evaluate(node: ast.AST, depth: int = 0) -> float:
    if depth > 30:
        raise FunctionError("The expression is too deeply nested.")
    if isinstance(node, ast.Expression):
        return _evaluate(node.body, depth + 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _evaluate(node.left, depth + 1), _evaluate(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(right) > 1000 or abs(left) > 1e6):
            raise FunctionError("That power is too large to calculate.")
        try:
            return _BINARY[type(node.op)](left, right)
        except ZeroDivisionError:
            raise FunctionError("Division by zero.") from None
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_evaluate(node.operand, depth + 1))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _CALLS and not node.keywords and len(node.args) <= 10:
        try:
            return _CALLS[node.func.id](*[_evaluate(arg, depth + 1) for arg in node.args])
        except (ValueError, TypeError):
            raise FunctionError(f"{node.func.id}() was given values it cannot use.") from None
    raise FunctionError("Only numbers, + - * / // % **, parentheses and sqrt/abs/round/min/max/floor/ceil are allowed.")


def calculator(args: dict[str, Any]) -> Any:
    expression = args["expression"].strip()
    if not expression or len(expression) > MAX_EXPRESSION_CHARS:
        raise FunctionError(f"Give an expression of 1 to {MAX_EXPRESSION_CHARS} characters.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        raise FunctionError("That is not a valid arithmetic expression.") from None
    result = _evaluate(tree)
    if isinstance(result, float) and (math.isnan(result) or math.isinf(result)):
        raise FunctionError("The result is not a finite number.")
    return {"expression": expression, "result": result}


# ------------------------------------------------------------------ date and time

def _zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise FunctionError(f"Unknown time zone “{name}”. Use a name like Asia/Kolkata or UTC.") from None


def _parse_dt(value: str | None, zone: ZoneInfo) -> datetime:
    if not value:
        raise FunctionError("This operation needs a date/time value (ISO format, e.g. 2026-11-01T09:30:00).")
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        raise FunctionError("Dates must be in ISO format, e.g. 2026-11-01 or 2026-11-01T09:30:00.") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=zone)


def datetime_utils(args: dict[str, Any]) -> Any:
    op, tz = args["operation"], args.get("timezone")
    zone = _zone(tz)
    if op == "now":
        now = datetime.now(zone)
        return {"iso": now.isoformat(timespec="seconds"), "weekday": now.strftime("%A"), "timezone": str(zone)}
    if op == "convert":
        moment = _parse_dt(args.get("value"), _zone(args.get("from_timezone") or "UTC")).astimezone(zone)
        return {"iso": moment.isoformat(timespec="seconds"), "timezone": str(zone)}
    if op == "days_between":
        start, end = _parse_dt(args.get("value"), zone), _parse_dt(args.get("value2"), zone)
        return {"days": (end - start).days}
    if op == "add_days":
        days = args.get("days")
        if not isinstance(days, int) or abs(days) > 36_500:
            raise FunctionError("days must be a whole number between -36500 and 36500.")
        moment = _parse_dt(args.get("value"), zone) + timedelta(days=days)
        return {"iso": moment.isoformat(timespec="seconds"), "weekday": moment.strftime("%A")}
    raise FunctionError("Unknown operation.")


# ------------------------------------------------------------------ text formatting

def text_format(args: dict[str, Any]) -> Any:
    op, text = args["operation"], args["text"]
    if op == "upper":
        return {"text": text.upper()}
    if op == "lower":
        return {"text": text.lower()}
    if op == "title":
        return {"text": text.title()}
    if op == "slug":
        return {"text": re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")}
    if op == "word_count":
        return {"words": len(text.split()), "characters": len(text)}
    if op == "truncate":
        limit = args.get("max_length")
        if not isinstance(limit, int) or not 1 <= limit <= 2000:
            raise FunctionError("max_length must be a whole number between 1 and 2000.")
        return {"text": text if len(text) <= limit else text[: max(limit - 1, 0)] + "…"}
    raise FunctionError("Unknown operation.")


# ------------------------------------------------------------------ JSON parsing and validation

def json_tools(args: dict[str, Any]) -> Any:
    try:
        data = json.loads(args["json_text"])
    except (ValueError, RecursionError):
        raise FunctionError("That is not valid JSON.") from None
    op = args["operation"]
    if op == "validate":
        kind = "object" if isinstance(data, dict) else "array" if isinstance(data, list) else type(data).__name__
        return {"valid": True, "type": kind, "keys": sorted(data)[:50] if isinstance(data, dict) else None}
    if op == "extract":
        path = (args.get("path") or "").strip()
        if not path:
            raise FunctionError("extract needs a path such as user.name or items.0.id.")
        current = data
        for part in path.split("."):
            if isinstance(current, dict) and part in current:
                current = current[part]
            elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
                current = current[int(part)]
            else:
                raise FunctionError(f"Nothing found at “{path}”.")
        return {"path": path, "value": current}
    raise FunctionError("Unknown operation.")


REGISTRY: dict[str, FunctionSpec] = {
    spec.name: spec
    for spec in (
        FunctionSpec(
            "calculator", "Calculator", "Evaluate an arithmetic expression exactly (+ - * / // % **, parentheses, sqrt, abs, round, min, max).",
            [_p("expression", "string", "The arithmetic expression, e.g. (12.5 * 4) + 3", True)],
            "{expression, result}", calculator, tags=["math"],
        ),
        FunctionSpec(
            "datetime_utils", "Date and time", "Get the current date/time in a time zone, convert between zones, count days between dates or add days to a date.",
            [
                _p("operation", "string", "What to do", True, ["now", "convert", "days_between", "add_days"]),
                _p("timezone", "string", "IANA time zone, e.g. Asia/Kolkata (default UTC)"),
                _p("from_timezone", "string", "Zone of the input value for convert (default UTC)"),
                _p("value", "string", "ISO date or date-time"),
                _p("value2", "string", "Second ISO date for days_between"),
                _p("days", "integer", "Days to add (may be negative) for add_days"),
            ],
            "{iso, weekday, timezone} or {days}", datetime_utils, tags=["time"],
        ),
        FunctionSpec(
            "text_format", "Text formatting", "Change the case of text, make a URL slug, count words, or truncate text.",
            [
                _p("operation", "string", "What to do", True, ["upper", "lower", "title", "slug", "word_count", "truncate"]),
                _p("text", "string", "The text", True),
                _p("max_length", "integer", "Maximum length for truncate"),
            ],
            "{text} or {words, characters}", text_format, tags=["text"],
        ),
        FunctionSpec(
            "json_tools", "JSON parsing and validation", "Check that text is valid JSON, or extract a value from it by a dotted path.",
            [
                _p("operation", "string", "What to do", True, ["validate", "extract"]),
                _p("json_text", "string", "The JSON text", True),
                _p("path", "string", "Dotted path for extract, e.g. items.0.name"),
            ],
            "{valid, type, keys} or {path, value}", json_tools, tags=["json"],
        ),
    )
}

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool-fn")


def run_function(name: str, args: dict[str, Any]) -> Any:
    """Run a registered function with its timeout. Raises FunctionError (safe message) or TimeoutError."""
    spec = REGISTRY[name]
    future = _POOL.submit(spec.run, args)
    try:
        return future.result(timeout=spec.timeout_seconds)
    except FutureTimeout:
        future.cancel()
        raise TimeoutError from None


def describe() -> list[dict[str, Any]]:
    return [
        {"name": s.name, "title": s.title, "description": s.description, "input_schema": s.params, "output": s.output,
         "timeout_seconds": s.timeout_seconds, "permission": s.permission}
        for s in REGISTRY.values()
    ]
