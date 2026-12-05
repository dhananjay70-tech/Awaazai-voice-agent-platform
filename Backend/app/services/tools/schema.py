"""Tool input parameters: validation of definitions, validation of the arguments the LLM supplies, JSON schema, and
{{placeholder}} substitution.

The LLM only ever supplies VALUES for declared parameters. It cannot add parameters, and (see definitions.py) a
placeholder can never sit in the host part of a URL, so arguments cannot choose where a request goes.
"""

import re
from typing import Any

PARAM_TYPES = ("string", "number", "integer", "boolean")
TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
PARAM_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z][A-Za-z0-9_]*)\s*\}\}")
MAX_PARAMS = 20
MAX_STRING_ARG = 2000
MISSING = object()


def normalize_params(raw: Any) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Clean a list of parameter definitions. Returns (params, problems)."""
    problems: list[dict[str, str]] = []
    params: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return [], [{"field": "input_schema", "message": "Input parameters must be a list."}]
    if len(raw) > MAX_PARAMS:
        problems.append({"field": "input_schema", "message": f"At most {MAX_PARAMS} input parameters are allowed."})
    seen: set[str] = set()
    for index, item in enumerate(raw[:MAX_PARAMS]):
        label = f"input_schema[{index}]"
        if not isinstance(item, dict):
            problems.append({"field": label, "message": "Each parameter must be an object."})
            continue
        name = str(item.get("name", "")).strip()
        kind = item.get("type", "string")
        if not PARAM_NAME_RE.match(name):
            problems.append({"field": f"{label}.name", "message": "Use letters, digits and underscores, starting with a letter (max 40)."})
            continue
        if name in seen:
            problems.append({"field": f"{label}.name", "message": f"Parameter “{name}” is listed twice."})
            continue
        seen.add(name)
        if kind not in PARAM_TYPES:
            problems.append({"field": f"{label}.type", "message": f"Type must be one of {', '.join(PARAM_TYPES)}."})
            continue
        description = str(item.get("description") or "").strip()[:300]
        enum = item.get("enum")
        if enum is not None:
            if not (isinstance(enum, list) and 1 <= len(enum) <= 20 and all(isinstance(v, (str, int, float)) and not isinstance(v, bool) for v in enum)):
                problems.append({"field": f"{label}.enum", "message": "Allowed values must be a short list of text or numbers."})
                continue
        param = {"name": name, "type": kind, "description": description, "required": bool(item.get("required", False))}
        if enum is not None:
            param["enum"] = list(enum)
        params.append(param)
    return params, problems


def validate_arguments(params: list[dict[str, Any]], arguments: Any) -> tuple[dict[str, Any], list[str]]:
    """Check the LLM's arguments against the declared parameters. Returns (clean arguments, problems)."""
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return {}, ["Arguments must be an object."]
    declared = {p["name"]: p for p in params}
    problems: list[str] = []
    clean: dict[str, Any] = {}
    for name in arguments:
        if name not in declared:
            problems.append(f"Unknown argument “{name}”.")
    for name, param in declared.items():
        if name not in arguments or arguments[name] is None:
            if param.get("required"):
                problems.append(f"Missing required argument “{name}”.")
            continue
        value, kind = arguments[name], param["type"]
        ok = (
            (kind == "string" and isinstance(value, str) and len(value) <= MAX_STRING_ARG)
            or (kind == "boolean" and isinstance(value, bool))
            or (kind == "integer" and isinstance(value, int) and not isinstance(value, bool))
            or (kind == "number" and isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float("inf"))
        )
        if not ok:
            problems.append(f"Argument “{name}” must be a {kind}" + (f" of at most {MAX_STRING_ARG} characters." if kind == "string" else "."))
            continue
        if "enum" in param and value not in param["enum"]:
            problems.append(f"Argument “{name}” must be one of: {', '.join(map(str, param['enum']))}.")
            continue
        clean[name] = value
    return clean, problems


def json_schema(params: list[dict[str, Any]]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for param in params:
        entry: dict[str, Any] = {"type": param["type"]}
        if param.get("description"):
            entry["description"] = param["description"]
        if "enum" in param:
            entry["enum"] = param["enum"]
        properties[param["name"]] = entry
    return {"type": "object", "properties": properties, "required": [p["name"] for p in params if p.get("required")]}


def placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER_RE.findall(text))


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def render_string(text: str, args: dict[str, Any]) -> Any:
    """A string that is exactly one placeholder becomes the typed value; otherwise placeholders are interpolated.
    Returns MISSING when it references an argument that was not supplied."""
    names = placeholders(text)
    if not names:
        return text
    if any(name not in args for name in names):
        return MISSING
    full = PLACEHOLDER_RE.fullmatch(text.strip())
    if full:
        return args[full.group(1)]
    return PLACEHOLDER_RE.sub(lambda m: _text(args[m.group(1)]), text)


def render_json(node: Any, args: dict[str, Any]) -> Any:
    if isinstance(node, str):
        return render_string(node, args)
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            rendered = render_json(value, args)
            if rendered is not MISSING:
                out[key] = rendered
        return out
    if isinstance(node, list):
        return [item for item in (render_json(v, args) for v in node) if item is not MISSING]
    return node
