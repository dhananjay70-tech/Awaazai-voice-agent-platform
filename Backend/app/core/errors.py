"""Application errors and the handlers that turn every failure into one JSON shape:

    {"error": {"code": "...", "message": "...", "details": ..., "request_id": "..."}}
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.security_headers import apply_security_headers

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base class for errors that should become a clean API response."""

    status_code = 500
    code = "internal_error"
    message = "Internal server error"

    headers: dict[str, str] | None = None

    def __init__(self, message: str | None = None, details: Any = None) -> None:
        self.message = message or self.message
        self.details = details
        super().__init__(self.message)


class InvalidCredentialsError(AppError):
    status_code = 401
    code = "invalid_credentials"
    message = "Invalid email or password"  # deliberately does not say which one was wrong


class InvalidTokenError(AppError):
    status_code = 401
    code = "invalid_token"
    message = "Could not validate credentials"


class EmailAlreadyRegisteredError(AppError):
    status_code = 409
    code = "email_already_registered"
    message = "An account with this email already exists"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    message = "Resource not found"


class AgentNameConflictError(AppError):
    status_code = 409
    code = "agent_name_conflict"
    message = "You already have an agent with this name"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"
    message = "Too many requests. Please try again later."

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(details={"retry_after_seconds": retry_after_seconds})
        self.headers = {"Retry-After": str(retry_after_seconds)}


class DatabaseUnavailableError(AppError):
    status_code = 503
    code = "database_unavailable"
    message = "The database is not available"


class AuthConfigError(AppError):
    status_code = 503
    code = "auth_not_configured"
    message = "Authentication is not configured on this server"


class VoiceAgentUnavailableError(AppError):
    status_code = 503
    code = "voice_agent_unavailable"
    message = "The VoiceAgent service is not available"


class VoiceAgentTimeoutError(AppError):
    status_code = 504
    code = "voice_agent_timeout"
    message = "The VoiceAgent service did not respond in time"


class VoiceAgentUpstreamError(AppError):
    """The VoiceAgent service answered, but the request failed (bad voice, TTS not configured, provider error...).

    The upstream code/message are written to be shown to users, so they are passed through (length-capped).
    """

    status_code = 502
    code = "voice_agent_error"
    message = "The voice service could not generate the audio."

    def __init__(self, upstream_status: int, code: str | None, message: str | None) -> None:
        safe_code = code if code and code.replace("_", "").isalnum() and len(code) <= 40 else "voice_agent_error"
        safe_message = (message or self.message)[:200]
        super().__init__(safe_message, details={"upstream_status": upstream_status, "code": safe_code})
        if 400 <= upstream_status < 500:
            self.status_code = upstream_status
        self.code = safe_code if safe_code != "voice_agent_error" else self.code


class EmbeddingNotConfiguredError(AppError):
    status_code = 503
    code = "embedding_not_configured"
    message = "Knowledge base embeddings are not configured. Set GEMINI_API_KEY in Backend/.env and restart the backend."


class EmbeddingProviderError(AppError):
    status_code = 502
    code = "embedding_failed"
    message = "The embedding provider failed. Please try again."


class EmbeddingRateLimitedError(EmbeddingProviderError):
    status_code = 503
    code = "embedding_rate_limited"
    message = "The embedding provider is rate limiting requests. Please try again in a minute."


class SourceLimitError(AppError):
    status_code = 409
    code = "knowledge_source_limit"
    message = "You have reached the maximum number of knowledge sources. Delete one before adding another."


class SourceBusyError(AppError):
    status_code = 409
    code = "knowledge_source_busy"
    message = "This source is still being processed."


class SourceConflictError(AppError):
    status_code = 409
    code = "knowledge_source_exists"
    message = "This website has already been added."


class FileTooLargeError(AppError):
    status_code = 413
    code = "file_too_large"
    message = "The file is too large."


class UnsupportedFileError(AppError):
    status_code = 415
    code = "unsupported_file_type"
    message = "Unsupported file. Upload a PDF, TXT or CSV file."


class InvalidFileError(AppError):
    status_code = 422
    code = "invalid_file"
    message = "The file could not be read."


class UnsafeUrlError(AppError):
    status_code = 422
    code = "url_not_allowed"
    message = "This URL is not allowed."


class WebsiteFetchError(AppError):
    status_code = 422
    code = "website_fetch_failed"
    message = "The website could not be fetched."


class ToolConfigError(AppError):
    status_code = 422
    code = "tool_config_invalid"
    message = "The tool configuration is not valid."


class ToolNameConflictError(AppError):
    status_code = 409
    code = "tool_name_conflict"
    message = "You already have a tool with this name."


class ToolLimitError(AppError):
    status_code = 409
    code = "tool_limit"
    message = "You have reached the maximum number of tools. Delete one before adding another."


class ToolSecretsNotConfiguredError(AppError):
    status_code = 503
    code = "tools_secrets_not_configured"
    message = (
        "Secrets cannot be stored because TOOLS_ENCRYPTION_KEY is not set in Backend/.env. Generate one with: "
        'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" '
        "and restart the backend."
    )


class ToolNotAvailableError(AppError):
    status_code = 404
    code = "tool_not_available"
    message = "This tool is not available to this agent."


class IntegrationCredentialsError(AppError):
    status_code = 422
    code = "integration_credentials_invalid"
    message = "The credentials were not accepted."


class WorkflowNameConflictError(AppError):
    status_code = 409
    code = "workflow_name_conflict"
    message = "You already have a workflow with this name."


class WorkflowLimitError(AppError):
    status_code = 409
    code = "workflow_limit"
    message = "You have reached the maximum number of workflows. Delete one before adding another."


class WorkflowBusyError(AppError):
    status_code = 429
    code = "workflow_busy"
    message = "Too many workflows are running right now. Wait for one to finish and try again."
    headers = {"Retry-After": "5"}


class WorkflowConfigError(AppError):
    status_code = 422
    code = "workflow_invalid"
    message = "The workflow is not valid."


def _error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": getattr(request.state, "request_id", None),
    }
    if details is not None:
        body["details"] = details
    return JSONResponse({"error": body}, status_code=status_code, headers=headers)


def _find_database_error(exc: BaseException) -> SQLAlchemyError | None:
    """Find a SQLAlchemy error in an exception's cause/context chain (it may have been wrapped)."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, SQLAlchemyError):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return None


def _log_database_error(request: Request, exc: SQLAlchemyError) -> None:
    """Log only the error types. str(exc) contains the SQL statement, which can embed user data."""
    driver_error = getattr(exc, "orig", None)
    logger.error(
        "Database error on %s %s [%s]: %s (driver: %s)",
        request.method,
        request.url.path,
        getattr(request.state, "request_id", None),
        exc.__class__.__name__,
        driver_error.__class__.__name__ if driver_error is not None else "n/a",
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        headers = dict(exc.headers or {})
        if exc.status_code == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return _error_response(request, exc.status_code, exc.code, exc.message, exc.details, headers or None)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Only field locations and messages are returned; submitted values (e.g. passwords) are not echoed.
        details = [
            {"field": ".".join(str(part) for part in err["loc"] if part != "body"), "message": err["msg"]}
            for err in exc.errors()
        ]
        return _error_response(request, 422, "validation_error", "Request validation failed", details)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error_response(request, exc.status_code, f"http_{exc.status_code}", str(exc.detail), headers=exc.headers)

    @app.exception_handler(OperationalError)
    async def handle_db_operational_error(request: Request, exc: OperationalError) -> JSONResponse:
        logger.error("Database operational error: %s", exc.__class__.__name__)
        err = DatabaseUnavailableError()
        return _error_response(request, err.status_code, err.code, err.message)

    @app.exception_handler(SQLAlchemyError)
    async def handle_db_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        _log_database_error(request, exc)
        return _error_response(request, 500, "internal_error", "Internal server error")

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # Unhandled errors are answered by Starlette's outermost layer, which bypasses our middleware,
        # so the request id and security headers must be added here.
        request_id = getattr(request.state, "request_id", None)
        db_error = _find_database_error(exc)
        if db_error is not None:
            _log_database_error(request, db_error)
        else:
            logger.exception("Unhandled error on %s %s [%s]", request.method, request.url.path, request_id)
        response = _error_response(request, 500, "internal_error", "Internal server error")
        apply_security_headers(response, request, request.app.state.settings)
        return response


class ConversationClosedError(AppError):
    status_code = 409
    code = "conversation_closed"
    message = "This conversation has already ended, so no more messages can be added."


class InvalidConversationTransitionError(AppError):
    status_code = 409
    code = "invalid_state_transition"
    message = "That conversation has already ended with a different status."


class ConversationFullError(AppError):
    status_code = 409
    code = "conversation_full"
    message = "This conversation has reached its maximum number of saved messages."


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"
    message = "You do not have permission to do that in this workspace."


class EmailNotConfiguredError(AppError):
    status_code = 503
    code = "email_not_configured"
    message = "Email delivery is not configured on this server, so invitations cannot be sent. Set SMTP_HOST and SMTP_FROM in Backend/.env."


class EmailDeliveryFailedError(AppError):
    status_code = 502
    code = "email_delivery_failed"
    message = "The invitation email could not be delivered. No invitation was created."


class InvitationInvalidError(AppError):
    status_code = 400
    code = "invitation_invalid"
    message = "This invitation is no longer valid. Ask for a new one."


class InvitationExpiredError(AppError):
    status_code = 410
    code = "invitation_expired"
    message = "This invitation has expired. Ask for a new one."


class InvitationWrongAccountError(AppError):
    status_code = 403
    code = "invitation_wrong_account"
    message = "This invitation was sent to a different email address. Sign in with the invited account."


class InvitationExistsError(AppError):
    status_code = 409
    code = "invitation_exists"
    message = "There is already a pending invitation for this email. Resend or cancel it instead."


class AlreadyMemberError(AppError):
    status_code = 409
    code = "already_member"
    message = "This person is already a member of the workspace."


class LastOwnerError(AppError):
    status_code = 409
    code = "last_owner"
    message = "A workspace must keep at least one owner. Make someone else an owner first."


class PersonalWorkspaceError(AppError):
    status_code = 409
    code = "personal_workspace"
    message = "A personal workspace cannot have other members. Create a team workspace to collaborate."


class WorkspaceLimitError(AppError):
    status_code = 409
    code = "workspace_limit"
    message = "You have reached the maximum number of workspaces."
