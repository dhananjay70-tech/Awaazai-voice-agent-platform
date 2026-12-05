"""Validation and normalisation of a tool definition (create, update and the "validate" endpoint).

Returns clean data or raises ToolConfigError with one entry per problem, so the form can point at each field.
"""

import json
import re
from typing import Any

from app.core.errors import AppError, ToolConfigError
from app.services.knowledge.safe_fetch import parse_url
from app.services.tools import functions, integrations
from app.services.tools.http_exec import FORBIDDEN_HEADERS, METHODS
from app.services.tools.schema import TOOL_NAME_RE, normalize_params, placeholders

HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
MAX_URL = 2048
MAX_PAIRS = 20
MAX_BODY_BYTES = 16 * 1024
TIMEOUT_RANGE = (1.0, 15.0)
RESPONSE_RANGE = (1024, 200 * 1024)
DEFAULT_TIMEOUT, DEFAULT_RESPONSE = 8.0, 32 * 1024


def _fail(problems: list[dict[str, str]]):
    if problems:
        raise ToolConfigError("Fix the highlighted fields and try again.", details=problems)


def _refs(node: Any) -> set[str]:
    if isinstance(node, str):
        return placeholders(node)
    if isinstance(node, dict):
        return set().union(*[_refs(v) for v in node.values()]) if node else set()
    if isinstance(node, list):
        return set().union(*[_refs(v) for v in node]) if node else set()
    return set()


def check_name_and_description(name: str, description: str) -> list[dict[str, str]]:
    problems = []
    if not TOOL_NAME_RE.match(name or ""):
        problems.append({"field": "name", "message": "Use lowercase letters, digits and underscores, starting with a letter (2-48 characters), e.g. get_order_status."})
    if not (description or "").strip():
        problems.append({"field": "description", "message": "Describe when the agent should use this tool: the AI decides from this text."})
    return problems


def normalize_definition(
    tool_type: str, config: Any, input_schema: Any, secret_headers: dict[str, str] | None
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    """-> (config, params, secret_headers). Raises ToolConfigError."""
    if not isinstance(config, dict):
        _fail([{"field": "config", "message": "Configuration must be an object."}])
    if tool_type == "http":
        return _http(config, input_schema, secret_headers or {})
    if tool_type == "function":
        name = config.get("function")
        if name not in functions.REGISTRY:
            _fail([{"field": "config.function", "message": "Choose one of the available functions: " + ", ".join(functions.REGISTRY) + "."}])
        return {"function": name}, [dict(p) for p in functions.REGISTRY[name].params], {}
    if tool_type == "integration":
        provider = integrations.PROVIDERS.get(config.get("provider"))
        if provider is None:
            _fail([{"field": "config.provider", "message": "Unknown integration."}])
        action = provider.actions.get(config.get("action"))
        if action is None:
            _fail([{"field": "config.action", "message": "Choose one of: " + ", ".join(provider.actions) + "."}])
        clean = {"provider": provider.key, "action": action.name}
        if provider.needs_repo:
            repo = str(config.get("repo", "")).strip()
            if not integrations.REPO_RE.match(repo):
                _fail([{"field": "config.repo", "message": "Enter the repository as owner/name."}])
            clean["repo"] = repo
        return clean, [dict(p) for p in action.params], {}
    _fail([{"field": "type", "message": "Type must be http, function or integration."}])
    raise AssertionError  # unreachable


def _http(config: dict[str, Any], raw_params: Any, secret_headers: dict[str, str]):
    problems: list[dict[str, str]] = []
    params, param_problems = normalize_params(raw_params if raw_params is not None else [])
    problems += param_problems
    declared = {p["name"]: p for p in params}

    method = str(config.get("method", "GET")).upper()
    if method not in METHODS:
        problems.append({"field": "config.method", "message": "Method must be GET, POST, PUT, PATCH or DELETE."})
    url = str(config.get("url", "")).strip()
    if not url or len(url) > MAX_URL:
        problems.append({"field": "config.url", "message": "Enter the API address (https://…)."})
    else:
        authority = url.split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0]
        if "{{" in authority or "{{" in url.split("://", 1)[0]:
            problems.append({"field": "config.url", "message": "Placeholders are not allowed in the host. They may only appear in the path, query or body, so arguments can never choose where a request goes."})
        else:
            try:
                parse_url(re.sub(r"\{\{[^}]*\}\}", "x", url))  # syntax, scheme, port, internal-name and IP checks
            except AppError as exc:
                problems.append({"field": "config.url", "message": exc.message})

    query = config.get("query") or {}
    headers = config.get("headers") or {}
    if not (isinstance(query, dict) and len(query) <= MAX_PAIRS and all(isinstance(k, str) and isinstance(v, str) for k, v in query.items())):
        problems.append({"field": "config.query", "message": f"Query parameters must be text pairs (at most {MAX_PAIRS})."})
        query = {}
    if not (isinstance(headers, dict) and len(headers) <= MAX_PAIRS and all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items())):
        problems.append({"field": "config.headers", "message": f"Headers must be text pairs (at most {MAX_PAIRS})."})
        headers = {}
    for name, value in {**headers, **secret_headers}.items():
        if not HEADER_NAME_RE.match(name) or name.lower() in FORBIDDEN_HEADERS:
            problems.append({"field": "config.headers", "message": f"“{name}” is not an allowed header name."})
        if not isinstance(value, str) or "\r" in value or "\n" in value or len(value) > 2000:
            problems.append({"field": "config.headers", "message": f"The value of header “{name}” is not valid."})
    if len(secret_headers) > 10:
        problems.append({"field": "secret_headers", "message": "At most 10 secret headers."})
    overlap = {n.lower() for n in headers} & {n.lower() for n in secret_headers}
    if overlap:
        problems.append({"field": "secret_headers", "message": f"Header “{sorted(overlap)[0]}” is listed as both normal and secret."})

    body = config.get("body")
    if body is not None:
        if method == "GET":
            problems.append({"field": "config.body", "message": "A GET request cannot have a body."})
        elif not isinstance(body, (dict, list)):
            problems.append({"field": "config.body", "message": "The body must be a JSON object or array."})
        else:
            try:
                if len(json.dumps(body)) > MAX_BODY_BYTES:
                    problems.append({"field": "config.body", "message": "The body template is too large."})
            except (TypeError, ValueError):
                problems.append({"field": "config.body", "message": "The body must be valid JSON."})

    timeout = config.get("timeout_seconds", DEFAULT_TIMEOUT)
    limit = config.get("max_response_bytes", DEFAULT_RESPONSE)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not TIMEOUT_RANGE[0] <= timeout <= TIMEOUT_RANGE[1]:
        problems.append({"field": "config.timeout_seconds", "message": f"Timeout must be {TIMEOUT_RANGE[0]:g}-{TIMEOUT_RANGE[1]:g} seconds."})
        timeout = DEFAULT_TIMEOUT
    if not isinstance(limit, int) or isinstance(limit, bool) or not RESPONSE_RANGE[0] <= limit <= RESPONSE_RANGE[1]:
        problems.append({"field": "config.max_response_bytes", "message": f"Response limit must be {RESPONSE_RANGE[0]}-{RESPONSE_RANGE[1]} bytes."})
        limit = DEFAULT_RESPONSE

    used = placeholders(url) | _refs(query) | _refs(headers) | _refs(body)
    for name in sorted(used - set(declared)):
        problems.append({"field": "input_schema", "message": f"“{{{{{name}}}}}” is used but no input parameter called “{name}” is defined."})
    path_names = placeholders(url.split("?", 1)[0])
    for name in sorted(path_names & set(declared)):
        if not declared[name]["required"]:
            problems.append({"field": "input_schema", "message": f"“{name}” is used in the URL path, so it must be required."})
    _fail(problems)
    clean = {"method": method, "url": url, "query": query, "headers": headers, "body": body,
             "timeout_seconds": float(timeout), "max_response_bytes": int(limit)}
    return clean, params, secret_headers
