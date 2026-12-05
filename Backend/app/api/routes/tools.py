"""Tools: CRUD, enable/disable, validation, safe testing, agent assignment, integrations, execution history, and the two
endpoints VoiceAgent uses (definitions + call).

Every query is scoped to the signed-in user, so other users' tools, agents and connections answer 404. The runtime
endpoints take the user's own bearer token (VoiceAgent forwards it), so they enforce exactly the same ownership.
"""

import logging
import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentUser, DbDep, RateLimiterDep, SecretBoxDep, SettingsDep, ToolRunnerDep, WorkflowEngineDep
from app.core.errors import (
    AppError,
    IntegrationCredentialsError,
    NotFoundError,
    ToolConfigError,
    ToolLimitError,
    ToolNameConflictError,
    ToolNotAvailableError,
)
from app.models.agent import Agent
from app.models.tool import AgentTool, IntegrationConnection, Tool, ToolExecution
from app.models.user import User
from app.schemas.tool import (
    AgentToolCall,
    ConnectionRead,
    ConnectRequest,
    ExecutionRead,
    ToolCreate,
    ToolDefinitionRead,
    ToolRead,
    ToolResultRead,
    ToolTestRequest,
    ToolUpdate,
)
from app.services.knowledge.safe_fetch import parse_url, resolve_public
from app.services.tools import functions, integrations
from app.services.tools.definitions import check_name_and_description, normalize_definition
from app.services.tools.runner import needs_confirmation
from app.services.tools.schema import json_schema

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tools", tags=["tools"])
agent_router = APIRouter(prefix="/agents/{agent_id}/tools", tags=["tools"])

UNSUPPORTED = [
    "Running your own code is not supported: Custom Function tools can only use the approved functions listed here.",
    "Integrations other than the ones listed here are not available yet.",
]


# ------------------------------------------------------------------ helpers

def _owned_tool(db: Session, tool_id: uuid.UUID, user: User) -> Tool:
    tool = db.scalar(select(Tool).where(Tool.id == tool_id, Tool.owner_id == user.id))
    if tool is None:
        raise NotFoundError("Tool not found")
    return tool


def _owned_agent(db: Session, agent_id: uuid.UUID, user: User) -> Agent:
    agent = db.scalar(select(Agent).where(Agent.id == agent_id, Agent.owner_id == user.id))
    if agent is None:
        raise NotFoundError("Agent not found")
    return agent


def _to_read(db: Session, tools: Sequence[Tool], box) -> list[ToolRead]:
    ids = [t.id for t in tools]
    agents: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    if ids:
        for tool_id, agent_id in db.execute(select(AgentTool.tool_id, AgentTool.agent_id).where(AgentTool.tool_id.in_(ids))):
            agents[tool_id].append(agent_id)
    out = []
    for tool in tools:
        item = ToolRead.model_validate(tool)
        item.agent_ids = agents.get(tool.id, [])
        if tool.secrets_encrypted and box.available:
            try:
                item.secret_header_names = sorted(box.decrypt(tool.secrets_encrypted))  # names only, never values
            except AppError:
                item.secret_header_names = []
        out.append(item)
    return out


def _default_confirmation(tool_type: str, config: dict) -> bool:
    return tool_type == "http" and config.get("method") in ("POST", "PUT", "PATCH", "DELETE")


# ------------------------------------------------------------------ catalog + integrations

@router.get("/catalog")
def catalog(db: DbDep, user: CurrentUser, box: SecretBoxDep) -> dict:
    """What can be built: implemented functions, integration providers with THIS user's connection status."""
    connections = {c.provider: c for c in db.scalars(select(IntegrationConnection).where(IntegrationConnection.owner_id == user.id))}
    providers = []
    for provider in integrations.describe():
        connection = connections.get(provider["provider"])
        provider["connection"] = ConnectionRead.model_validate(connection).model_dump(mode="json") if connection else None
        providers.append(provider)
    return {
        "http": {"methods": ["GET", "POST", "PUT", "PATCH", "DELETE"], "ports": [80, 443]},
        "functions": functions.describe(),
        "integrations": providers,
        "secrets_configured": box.available,
        "unsupported": UNSUPPORTED,
    }


def _provider(key: str):
    provider = integrations.PROVIDERS.get(key)
    if provider is None:
        raise NotFoundError("Integration not found")
    return provider


def _validate_with_provider(provider_key: str, credentials: dict, runner) -> str:
    try:
        return integrations.implementation(provider_key).validate(credentials, {"resolver": runner._resolver, "transport": runner._transport})
    except integrations.IntegrationError as exc:
        raise IntegrationCredentialsError(exc.message) from None


@router.put("/integrations/{provider_key}", response_model=ConnectionRead)
def connect_integration(provider_key: str, payload: ConnectRequest, db: DbDep, user: CurrentUser, box: SecretBoxDep, runner: ToolRunnerDep) -> IntegrationConnection:
    """Validate the credentials with the real service FIRST; only a successful check is stored (encrypted) as connected."""
    provider = _provider(provider_key)
    wanted = {c["name"] for c in provider.credentials}
    if set(payload.credentials) != wanted or not all(v.strip() for v in payload.credentials.values()):
        raise ToolConfigError("Enter " + ", ".join(c["label"] for c in provider.credentials) + ".")
    credentials = {k: v.strip() for k, v in payload.credentials.items()}
    box.encrypt({})  # refuses with 503 BEFORE any network call if secrets cannot be stored
    label = _validate_with_provider(provider.key, credentials, runner)
    connection = db.scalar(select(IntegrationConnection).where(IntegrationConnection.owner_id == user.id, IntegrationConnection.provider == provider.key))
    if connection is None:
        connection = IntegrationConnection(owner_id=user.id, provider=provider.key)
        db.add(connection)
    connection.credentials_encrypted = box.encrypt(credentials)
    connection.status, connection.account_label, connection.error_message = "connected", label, None
    connection.validated_at = datetime.now(UTC)
    db.commit()
    db.refresh(connection)
    return connection


@router.post("/integrations/{provider_key}/validate", response_model=ConnectionRead)
def revalidate_integration(provider_key: str, db: DbDep, user: CurrentUser, box: SecretBoxDep, runner: ToolRunnerDep) -> IntegrationConnection:
    """Re-check stored credentials with the service. A failure flips the status to invalid instead of staying "connected"."""
    _provider(provider_key)
    connection = db.scalar(select(IntegrationConnection).where(IntegrationConnection.owner_id == user.id, IntegrationConnection.provider == provider_key))
    if connection is None:
        raise NotFoundError("This integration is not connected")
    try:
        label = _validate_with_provider(provider_key, box.decrypt(connection.credentials_encrypted), runner)
        connection.status, connection.account_label, connection.error_message = "connected", label, None
        connection.validated_at = datetime.now(UTC)
    except IntegrationCredentialsError as exc:
        connection.status, connection.error_message = "invalid", exc.message[:300]
    db.commit()
    db.refresh(connection)
    return connection


@router.delete("/integrations/{provider_key}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_integration(provider_key: str, db: DbDep, user: CurrentUser) -> Response:
    _provider(provider_key)
    db.execute(delete(IntegrationConnection).where(IntegrationConnection.owner_id == user.id, IntegrationConnection.provider == provider_key))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ CRUD

def _prepare(payload_type: str, name: str | None, description: str | None, config, input_schema, secret_headers, box):
    problems = check_name_and_description(name or "", description or "")
    if secret_headers and not box.available:
        from app.core.errors import ToolSecretsNotConfiguredError

        raise ToolSecretsNotConfiguredError()
    try:
        clean_config, params, secrets = normalize_definition(payload_type, config, input_schema, secret_headers)
    except ToolConfigError as exc:
        raise ToolConfigError(exc.message, details=[*problems, *(exc.details or [])]) from None
    if problems:
        raise ToolConfigError("Fix the highlighted fields and try again.", details=problems)
    return clean_config, params, secrets


@router.post("/validate")
def validate_tool(payload: ToolCreate, user: CurrentUser, box: SecretBoxDep, runner: ToolRunnerDep) -> dict:
    """Check a definition WITHOUT saving it, including whether an HTTP tool's host resolves to public addresses only."""
    config, params, _ = _prepare(payload.type, payload.name, payload.description, payload.config, payload.input_schema, payload.secret_headers, box)
    warnings = []
    if payload.type == "http":
        try:
            import re

            resolve_public(parse_url(re.sub(r"\{\{[^}]*\}\}", "x", config["url"])), runner._resolver)
        except AppError as exc:
            raise ToolConfigError("The address is not allowed.", details=[{"field": "config.url", "message": exc.message}]) from None
        if config["method"] != "GET" and payload.requires_confirmation is False:
            warnings.append("This tool changes data and will run without asking the user first.")
    return {"valid": True, "warnings": warnings, "input_schema": params}


@router.post("", response_model=ToolRead, status_code=status.HTTP_201_CREATED)
def create_tool(payload: ToolCreate, db: DbDep, user: CurrentUser, box: SecretBoxDep, settings: SettingsDep) -> ToolRead:
    config, params, secrets = _prepare(payload.type, payload.name, payload.description, payload.config, payload.input_schema, payload.secret_headers, box)
    count = db.scalar(select(func.count()).select_from(Tool).where(Tool.owner_id == user.id)) or 0
    if count >= settings.tools_max_per_user:
        raise ToolLimitError()
    tool = Tool(
        owner_id=user.id, name=payload.name, description=payload.description, type=payload.type, enabled=payload.enabled,
        requires_confirmation=_default_confirmation(payload.type, config) if payload.requires_confirmation is None else payload.requires_confirmation,
        config=config, input_schema=params, secrets_encrypted=box.encrypt(secrets) if secrets else None,
    )
    db.add(tool)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ToolNameConflictError() from None
    db.refresh(tool)
    return _to_read(db, [tool], box)[0]


@router.get("", response_model=list[ToolRead])
def list_tools(db: DbDep, user: CurrentUser, box: SecretBoxDep, limit: Annotated[int, Query(ge=1, le=200)] = 100, offset: Annotated[int, Query(ge=0)] = 0) -> list[ToolRead]:
    tools = db.scalars(select(Tool).where(Tool.owner_id == user.id).order_by(Tool.created_at.desc(), Tool.id).limit(limit).offset(offset))
    return _to_read(db, list(tools), box)


@router.get("/{tool_id}", response_model=ToolRead)
def get_tool(tool_id: uuid.UUID, db: DbDep, user: CurrentUser, box: SecretBoxDep) -> ToolRead:
    return _to_read(db, [_owned_tool(db, tool_id, user)], box)[0]


@router.patch("/{tool_id}", response_model=ToolRead)
def update_tool(tool_id: uuid.UUID, payload: ToolUpdate, db: DbDep, user: CurrentUser, box: SecretBoxDep) -> ToolRead:
    tool = _owned_tool(db, tool_id, user)
    sent = payload.model_fields_set
    name = payload.name if "name" in sent and payload.name is not None else tool.name
    description = payload.description if "description" in sent and payload.description is not None else tool.description
    config = payload.config if "config" in sent and payload.config is not None else tool.config
    schema = payload.input_schema if "input_schema" in sent and payload.input_schema is not None else tool.input_schema
    secrets_given = "secret_headers" in sent and payload.secret_headers is not None
    # Omitted = keep what is stored (decrypted only to re-validate and re-encrypt); sent = replace as a whole ({} removes).
    new_secrets = payload.secret_headers if secrets_given else (box.decrypt(tool.secrets_encrypted) if tool.secrets_encrypted else {})
    clean_config, params, secrets = _prepare(tool.type, name, description, config, schema, new_secrets, box)
    tool.name, tool.description, tool.config, tool.input_schema = name, description, clean_config, params
    tool.secrets_encrypted = box.encrypt(secrets) if secrets else None
    if "enabled" in sent and payload.enabled is not None:
        tool.enabled = payload.enabled
    if "requires_confirmation" in sent and payload.requires_confirmation is not None:
        tool.requires_confirmation = payload.requires_confirmation
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ToolNameConflictError() from None
    db.refresh(tool)
    return _to_read(db, [tool], box)[0]


@router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tool(tool_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    tool = _owned_tool(db, tool_id, user)
    db.execute(delete(AgentTool).where(AgentTool.tool_id == tool.id))  # explicit: behaves the same on every database
    db.delete(tool)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{tool_id}/enable", response_model=ToolRead)
def enable_tool(tool_id: uuid.UUID, db: DbDep, user: CurrentUser, box: SecretBoxDep) -> ToolRead:
    tool = _owned_tool(db, tool_id, user)
    tool.enabled = True
    db.commit()
    return _to_read(db, [tool], box)[0]


@router.post("/{tool_id}/disable", response_model=ToolRead)
def disable_tool(tool_id: uuid.UUID, db: DbDep, user: CurrentUser, box: SecretBoxDep) -> ToolRead:
    tool = _owned_tool(db, tool_id, user)
    tool.enabled = False
    db.commit()
    return _to_read(db, [tool], box)[0]


@router.post("/{tool_id}/test", response_model=ToolResultRead)
def test_tool(tool_id: uuid.UUID, payload: ToolTestRequest, db: DbDep, user: CurrentUser, runner: ToolRunnerDep) -> ToolResultRead:
    """Run the tool once with the arguments you give. Same validation, SSRF protection and limits as an agent call.
    Consequential tools need `confirmed: true` (the UI sets it only after you press the confirm button)."""
    tool = _owned_tool(db, tool_id, user)
    return ToolResultRead(**runner.run(db, tool=tool, agent_id=None, arguments=payload.arguments, source="test", confirmed=payload.confirmed).as_dict())


@router.get("/{tool_id}/executions", response_model=list[ExecutionRead])
def tool_executions(tool_id: uuid.UUID, db: DbDep, user: CurrentUser, limit: Annotated[int, Query(ge=1, le=100)] = 25) -> list[ToolExecution]:
    tool = _owned_tool(db, tool_id, user)
    return list(db.scalars(select(ToolExecution).where(ToolExecution.tool_id == tool.id, ToolExecution.owner_id == user.id).order_by(ToolExecution.created_at.desc()).limit(limit)))


# ------------------------------------------------------------------ agent assignment + runtime

def _agent_tools(db: Session, agent: Agent, *, enabled_only: bool = False) -> list[Tool]:
    query = (
        select(Tool).join(AgentTool, AgentTool.tool_id == Tool.id)
        .where(AgentTool.agent_id == agent.id, Tool.owner_id == agent.owner_id)
        .order_by(Tool.name)
    )
    if enabled_only:
        query = query.where(Tool.enabled.is_(True))
    return list(db.scalars(query))


@agent_router.get("", response_model=list[ToolRead])
def list_agent_tools(agent_id: uuid.UUID, db: DbDep, user: CurrentUser, box: SecretBoxDep) -> list[ToolRead]:
    return _to_read(db, _agent_tools(db, _owned_agent(db, agent_id, user)), box)


@agent_router.get("/definitions", response_model=list[ToolDefinitionRead])
def agent_tool_definitions(agent_id: uuid.UUID, db: DbDep, user: CurrentUser) -> list[ToolDefinitionRead]:
    """The tools the LLM may be offered for this agent: ONLY enabled tools that are assigned to it and owned by the user."""
    from app.api.routes.workflows import agent_action_definitions

    agent = _owned_agent(db, agent_id, user)
    tools = _agent_tools(db, agent, enabled_only=True)
    definitions = [
        ToolDefinitionRead(name=t.name, description=t.description, parameters=json_schema(t.input_schema), requires_confirmation=needs_confirmation(t))
        for t in tools
    ]
    # Enabled "agent action" workflows of this agent are offered the same way (a name a tool already uses is skipped).
    return [*definitions, *(ToolDefinitionRead(**item) for item in agent_action_definitions(db, agent, {t.name for t in tools}))]


@agent_router.post("/call", response_model=ToolResultRead)
def agent_tool_call(agent_id: uuid.UUID, payload: AgentToolCall, db: DbDep, user: CurrentUser, runner: ToolRunnerDep, engine: WorkflowEngineDep,
                    limiter: RateLimiterDep, settings: SettingsDep) -> ToolResultRead:
    """Execute a tool an agent's LLM asked for. The tool must be enabled, assigned to THIS agent and owned by the user."""
    agent = _owned_agent(db, agent_id, user)
    tool = next((t for t in _agent_tools(db, agent, enabled_only=True) if t.name == payload.name), None)
    if tool is None:
        from app.api.routes.workflows import find_agent_action, run_agent_action

        workflow = find_agent_action(db, agent, payload.name)  # enabled, owned, assigned to THIS agent, trigger = agent action
        if workflow is None:
            raise ToolNotAvailableError()
        return ToolResultRead(**run_agent_action(db, engine, limiter, settings, agent, workflow, payload.arguments, payload.confirmed))
    return ToolResultRead(**runner.run(db, tool=tool, agent_id=agent.id, arguments=payload.arguments, source="agent", confirmed=payload.confirmed).as_dict())


@agent_router.put("/{tool_id}", response_model=ToolRead)
def attach_tool(agent_id: uuid.UUID, tool_id: uuid.UUID, db: DbDep, user: CurrentUser, box: SecretBoxDep) -> ToolRead:
    agent, tool = _owned_agent(db, agent_id, user), _owned_tool(db, tool_id, user)
    if db.get(AgentTool, (agent.id, tool.id)) is None:
        db.add(AgentTool(agent_id=agent.id, tool_id=tool.id))
        db.commit()
    return _to_read(db, [tool], box)[0]


@agent_router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT)
def detach_tool(agent_id: uuid.UUID, tool_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    agent, tool = _owned_agent(db, agent_id, user), _owned_tool(db, tool_id, user)
    link = db.get(AgentTool, (agent.id, tool.id))
    if link is not None:
        db.delete(link)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
