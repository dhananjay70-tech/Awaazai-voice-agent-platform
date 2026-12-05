"""Executes a tool for the backend, in this order, every time:

  ownership (the tool belongs to the user) -> enabled -> assigned to the agent (agent calls) -> arguments validated
  against the declared schema -> confirmation for consequential actions -> per-user rate limit -> execute -> log.

The LLM never executes anything: VoiceAgent forwards its request here with the user's own token and the answer is a
bounded, sanitised, secret-scrubbed string. Failures come back as a result with status "error" and a safe message;
nothing here ever reports success unless the tool really succeeded.
"""

import json
import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.models.tool import IntegrationConnection, Tool, ToolExecution
from app.services.knowledge.safe_fetch import Resolver, system_resolver
from app.services.rate_limiter import RateLimiter
from app.services.tools import functions, integrations
from app.services.tools.http_exec import HttpToolError, send_request
from app.services.tools.schema import MISSING, render_json, render_string, validate_arguments
from app.services.tools.secrets import SecretBox

logger = logging.getLogger(__name__)

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SENSITIVE_NAME = re.compile(r"pass|secret|token|key|auth|cookie|credential|bearer", re.I)
_MAX_LOGGED_VALUE = 200
_MAX_PREVIEW = 500


@dataclass
class ToolRunResult:
    status: str  # success | error | confirmation_required
    content: str = ""
    message: str | None = None  # a short safe explanation for errors / confirmation
    error_code: str | None = None
    duration_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "content": self.content, "message": self.message, "error_code": self.error_code, "duration_ms": self.duration_ms}


def sanitize(text: str, secrets: list[str], limit: int) -> str:
    """Control characters out, every known secret value masked, hard length cap."""
    text = _CONTROL.sub("", text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "[redacted]")
    return text if len(text) <= limit else text[:limit] + "… [truncated]"


def redact_arguments(arguments: dict[str, Any], secrets: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, value in list(arguments.items())[:30]:
        if _SENSITIVE_NAME.search(str(name)):
            out[str(name)[:40]] = "[redacted]"
        elif isinstance(value, str):
            out[str(name)[:40]] = sanitize(value, secrets, _MAX_LOGGED_VALUE)
        else:
            out[str(name)[:40]] = value if isinstance(value, (int, float, bool)) or value is None else "[unsupported]"
    return out


def needs_confirmation(tool: Tool) -> bool:
    if tool.requires_confirmation:
        return True
    if tool.type == "integration":
        provider = integrations.PROVIDERS.get(tool.config.get("provider", ""))
        action = provider.actions.get(tool.config.get("action", "")) if provider else None
        return bool(action and action.consequential)  # consequential integration actions ALWAYS ask
    return False


class ToolRunner:
    def __init__(self, settings: Settings, box: SecretBox, limiter: RateLimiter, *, resolver: Resolver = system_resolver,
                 transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._box = box
        self._limiter = limiter
        self._resolver = resolver
        self._transport = transport

    @property
    def resolver(self) -> Resolver:
        return self._resolver

    @property
    def transport(self) -> httpx.BaseTransport | None:
        return self._transport

    @property
    def limiter(self) -> RateLimiter:
        return self._limiter

    # ------------------------------------------------------------------ entry point

    def run(self, db: Session, *, tool: Tool, agent_id: uuid.UUID | None, arguments: Any, source: str, confirmed: bool) -> ToolRunResult:
        """Callers have ALREADY checked ownership (and, for agent calls, enabled + assigned); this is the last gate."""
        started = time.monotonic()
        secrets: list[str] = []
        clean: dict[str, Any] = {}
        try:
            if source == "agent" and not tool.enabled:
                raise _Stop("tool_disabled", "This tool is turned off.")
            clean, problems = validate_arguments(tool.input_schema, arguments)
            if problems:
                raise _Stop("invalid_arguments", " ".join(problems))
            if needs_confirmation(tool) and not confirmed:
                result = ToolRunResult(
                    "confirmation_required", message="This action changes something outside AwaazAI. It was NOT run. Ask the user to confirm, then call it again.",
                    error_code="confirmation_required",
                )
                return self._finish(db, tool, agent_id, source, result, clean, secrets, started)
            self._limiter.check_tool_call(str(tool.owner_id))  # raises RateLimitedError (429)
            secrets = self._secret_values(db, tool)
            content = self._execute(db, tool, clean, secrets)
            result = ToolRunResult("success", content=sanitize(content, secrets, self._settings.tools_max_response_chars))
        except _Stop as stop:
            result = ToolRunResult("error", message=stop.message, error_code=stop.code)
        except HttpToolError as exc:
            result = ToolRunResult("error", message=exc.message, error_code=exc.code)
        except functions.FunctionError as exc:
            result = ToolRunResult("error", message=str(exc), error_code="invalid_input")
        except TimeoutError:
            result = ToolRunResult("error", message="The function took too long.", error_code="timeout")
        except integrations.IntegrationError as exc:
            result = ToolRunResult("error", message=exc.message, error_code="integration_error")
        except AppError:
            raise  # rate limit, secrets not configured, ...: real HTTP errors for the caller
        except Exception:
            logger.exception("Tool execution crashed: tool=%s type=%s", tool.name, tool.type)  # details stay in the log
            result = ToolRunResult("error", message="The tool failed unexpectedly.", error_code="internal_error")
        return self._finish(db, tool, agent_id, source, result, clean, secrets, started)

    # ------------------------------------------------------------------ pieces

    def _secret_values(self, db: Session, tool: Tool) -> list[str]:
        values: list[str] = []
        if tool.secrets_encrypted:
            values += [str(v) for v in self._box.decrypt(tool.secrets_encrypted).values()]
        if tool.type == "integration":
            connection = self._connection(db, tool)
            values += [str(v) for v in self._box.decrypt(connection.credentials_encrypted).values()]
        return values

    @staticmethod
    def _connection(db: Session, tool: Tool) -> IntegrationConnection:
        connection = db.query(IntegrationConnection).filter_by(owner_id=tool.owner_id, provider=tool.config.get("provider")).one_or_none()
        if connection is None or connection.status != "connected":
            raise _Stop("integration_not_connected", "The integration this tool uses is not connected.")
        return connection

    def _execute(self, db: Session, tool: Tool, args: dict[str, Any], secrets: list[str]) -> str:
        if tool.type == "function":
            return json.dumps(functions.run_function(tool.config["function"], args), default=str)
        if tool.type == "integration":
            connection = self._connection(db, tool)
            credentials = self._box.decrypt(connection.credentials_encrypted)
            impl = integrations.implementation(tool.config["provider"])
            return impl.run(tool.config["action"], tool.config, credentials, args, {"resolver": self._resolver, "transport": self._transport})
        if tool.type == "http":
            return self._http(tool, args)
        raise _Stop("unsupported_type", "This tool type cannot be run.")

    def _http(self, tool: Tool, args: dict[str, Any]) -> str:
        config = tool.config
        url = self._render_url(config["url"], args)
        query = {k: v for k, v in ((k, render_string(v, args)) for k, v in (config.get("query") or {}).items()) if v is not MISSING}
        headers = {k: v for k, v in ((k, render_string(v, args)) for k, v in (config.get("headers") or {}).items()) if v is not MISSING}
        headers = {k: str(v) for k, v in headers.items() if "\n" not in str(v) and "\r" not in str(v)}
        if tool.secrets_encrypted:
            headers.update({k: str(v) for k, v in self._box.decrypt(tool.secrets_encrypted).items()})
        body = render_json(config["body"], args) if config.get("body") is not None else None
        response = send_request(
            method=config["method"], url=url, headers=headers, params={k: _query_text(v) for k, v in query.items()}, json_body=body,
            timeout=float(config.get("timeout_seconds", 8)), max_bytes=int(config.get("max_response_bytes", 32 * 1024)),
            resolver=self._resolver, transport=self._transport,
        )
        text = response.text
        if "json" in response.content_type:
            try:
                text = json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=False) if not response.truncated else text
            except ValueError:
                pass
        if response.truncated:
            text += "\n[response truncated at the tool's size limit]"
        if response.status_code >= 400:
            raise _Stop("http_error", f"The API answered HTTP {response.status_code}. " + text[:300])
        return text

    @staticmethod
    def _render_url(template: str, args: dict[str, Any]) -> str:
        from urllib.parse import quote
        from app.services.tools.schema import PLACEHOLDER_RE

        path, sep, query = template.partition("?")
        quoted = {k: quote(str(v).lower() if isinstance(v, bool) else str(v), safe="") for k, v in args.items()}
        rendered = PLACEHOLDER_RE.sub(lambda m: quoted.get(m.group(1), ""), path)
        return rendered + (sep + _drop_unresolved(query, quoted) if sep else "")

    def _finish(self, db: Session, tool: Tool, agent_id, source, result: ToolRunResult, args, secrets, started) -> ToolRunResult:
        result.duration_ms = int((time.monotonic() - started) * 1000)
        try:
            db.add(ToolExecution(
                owner_id=tool.owner_id, tool_id=tool.id, agent_id=agent_id, tool_name=tool.name, source=source, status=result.status,
                error_code=result.error_code, duration_ms=result.duration_ms, arguments=redact_arguments(args, secrets),
                result_preview=sanitize(result.content or result.message or "", secrets, _MAX_PREVIEW) or None,
            ))
            db.commit()
        except Exception:  # a log failure must not turn a finished call into an error
            db.rollback()
            logger.exception("Could not record tool execution")
        logger.info("tool executed: tool=%s type=%s source=%s status=%s code=%s ms=%d", tool.name, tool.type, source, result.status, result.error_code, result.duration_ms)
        return result


def _query_text(value: Any) -> str:
    return "true" if value is True else "false" if value is False else str(value)


def _drop_unresolved(query: str, quoted: dict[str, str]) -> str:
    """Query pairs that use an argument which was not supplied are left out; supplied values are URL-encoded."""
    from app.services.tools.schema import PLACEHOLDER_RE

    kept = [part for part in query.split("&") if part and all(n in quoted for n in PLACEHOLDER_RE.findall(part))]
    return "&".join(PLACEHOLDER_RE.sub(lambda m: quoted[m.group(1)], part) for part in kept)


class _Stop(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message
