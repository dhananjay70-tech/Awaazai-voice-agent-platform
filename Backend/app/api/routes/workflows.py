"""Workflows: CRUD, validate / publish, manual runs, history, cancellation, and the endpoint VoiceAgent uses to report call
events. Every query is scoped to the signed-in user, so other users' workflows, agents and runs answer 404. The event
endpoint takes the user's own bearer token (VoiceAgent forwards it), so it enforces exactly the same ownership.
"""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentUser, DbDep, RateLimiterDep, SettingsDep, WorkflowEngineDep
from app.core.errors import AppError, NotFoundError, WorkflowConfigError, WorkflowLimitError, WorkflowNameConflictError
from app.models.agent import Agent
from app.models.tool import Tool
from app.models.user import User
from app.models.workflow import Workflow, WorkflowExecution, WorkflowStepExecution
from app.schemas.workflow import (
    EventRequest, EventResponse, ExecutionDetail, ExecutionRead, LastExecution, RunRequest, WorkflowCreate, WorkflowRead, WorkflowUpdate,
)
from app.services.tools.schema import validate_arguments
from app.services.workflows import actions
from app.services.workflows.engine import RunData, WorkflowEngine, agent_result
from app.services.workflows.validation import needs_confirmation_to_run, validate_workflow

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workflows", tags=["workflows"])
agent_router = APIRouter(prefix="/agents/{agent_id}/workflows", tags=["workflows"])

TRIGGER_HELP = {
    "manual": "Run it yourself, to test. Nothing starts it automatically.",
    "call_started": "Runs when a conversation with the agent starts (the voice service binds the session).",
    "call_ended": "Runs after a conversation ends (the user ends it, or it goes idle). Never delays the caller.",
    "agent_action": "The agent can run it during a conversation when its description fits what the caller asked for.",
}
MAX_TRANSCRIPT_CHARS = 20_000


class ConfirmationRequired(AppError):
    status_code = 409
    code = "confirmation_required"
    message = "This workflow changes something outside AwaazAI. Confirm to run it."


# ------------------------------------------------------------------ helpers

def _owned_workflow(db: Session, workflow_id: uuid.UUID, user: User) -> Workflow:
    workflow = db.scalar(select(Workflow).where(Workflow.id == workflow_id, Workflow.owner_id == user.id))
    if workflow is None:
        raise NotFoundError("Workflow not found")
    return workflow


def _owned_agent(db: Session, agent_id: uuid.UUID, user: User) -> Agent:
    agent = db.scalar(select(Agent).where(Agent.id == agent_id, Agent.owner_id == user.id))
    if agent is None:
        raise NotFoundError("Agent not found")
    return agent


def _owned_execution(db: Session, execution_id: uuid.UUID, user: User) -> WorkflowExecution:
    execution = db.scalar(select(WorkflowExecution).where(WorkflowExecution.id == execution_id, WorkflowExecution.owner_id == user.id))
    if execution is None:
        raise NotFoundError("Execution not found")
    return execution


def _definition(workflow: Workflow) -> dict:
    return {"name": workflow.name, "description": workflow.description, "trigger_type": workflow.trigger_type, "inputs": workflow.inputs,
            "steps": workflow.steps, "on_failure": workflow.on_failure}


def _to_read(db: Session, workflows: list[Workflow]) -> list[WorkflowRead]:
    out = []
    for workflow in workflows:
        item = WorkflowRead.model_validate(workflow)
        last = db.scalar(select(WorkflowExecution).where(WorkflowExecution.workflow_id == workflow.id).order_by(WorkflowExecution.started_at.desc()).limit(1))
        item.last_execution = LastExecution(id=last.id, status=last.status, trigger=last.trigger, started_at=last.started_at, duration_ms=last.duration_ms) if last else None
        item.needs_confirmation = needs_confirmation_to_run(db, workflow.owner_id, workflow.agent_id, workflow.steps, workflow.trigger_type)
        out.append(item)
    return out


def _detail(db: Session, execution: WorkflowExecution, duplicate: bool = False) -> ExecutionDetail:
    steps = list(db.scalars(select(WorkflowStepExecution).where(WorkflowStepExecution.execution_id == execution.id).order_by(WorkflowStepExecution.position)))
    detail = ExecutionDetail.model_validate({**ExecutionRead.model_validate(execution).model_dump(), "result": execution.result, "steps": steps})
    detail.duplicate = duplicate
    return detail


def _commit_unique(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise WorkflowNameConflictError() from None


# ------------------------------------------------------------------ catalog + validation

@router.get("/catalog")
def catalog(db: DbDep, user: CurrentUser, request_settings: SettingsDep, engine: WorkflowEngineDep) -> dict:
    """What can be built, which actions exist, and what the appointment template needs from you."""
    http_tools = [t.name for t in db.scalars(select(Tool).where(Tool.owner_id == user.id, Tool.type == "http").order_by(Tool.name))]
    return {
        "triggers": [{"type": key, "description": text} for key, text in TRIGGER_HELP.items()],
        "actions": actions.describe(),
        "operators": list(actions.OPERATORS),
        "limits": {"max_steps": request_settings.workflows_max_steps, "max_seconds": request_settings.workflows_max_seconds, "max_retries": 2},
        "llm_configured": engine._llm.configured,
        "unsupported": [
            "Email, SMS, calendar and CRM actions are not built in. To reach one, add an HTTP API tool for its API and use it in a “Run a tool” step.",
            "A workflow cannot start another workflow.",
        ],
        "templates": {"appointment": {"http_tools": http_tools, "available": bool(http_tools),
                                      "requirement": None if http_tools else "Create at least one HTTP API tool for your scheduling service (a tool to check availability and one to book) on the Tools page first."}},
    }


@router.post("/validate")
def validate(payload: WorkflowCreate, db: DbDep, user: CurrentUser, settings: SettingsDep) -> dict:
    agent = _owned_agent(db, payload.agent_id, user)
    clean = validate_workflow(db, settings, user.id, agent, payload.model_dump())
    return {"valid": True, "workflow": clean, "needs_confirmation": needs_confirmation_to_run(db, user.id, agent.id, clean["steps"], clean["trigger_type"])}


# ------------------------------------------------------------------ CRUD

@router.post("", response_model=WorkflowRead, status_code=status.HTTP_201_CREATED)
def create_workflow(payload: WorkflowCreate, db: DbDep, user: CurrentUser, settings: SettingsDep) -> WorkflowRead:
    agent = _owned_agent(db, payload.agent_id, user)
    clean = validate_workflow(db, settings, user.id, agent, payload.model_dump())
    if (db.scalar(select(func.count()).select_from(Workflow).where(Workflow.owner_id == user.id)) or 0) >= settings.workflows_max_per_user:
        raise WorkflowLimitError()
    workflow = Workflow(owner_id=user.id, agent_id=agent.id, enabled=payload.enabled, **clean)
    db.add(workflow)
    _commit_unique(db)
    db.refresh(workflow)
    return _to_read(db, [workflow])[0]


@router.get("", response_model=list[WorkflowRead])
def list_workflows(db: DbDep, user: CurrentUser, agent_id: uuid.UUID | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 100, offset: Annotated[int, Query(ge=0)] = 0) -> list[WorkflowRead]:
    query = select(Workflow).where(Workflow.owner_id == user.id)
    if agent_id is not None:
        query = query.where(Workflow.agent_id == agent_id)
    return _to_read(db, list(db.scalars(query.order_by(Workflow.created_at.desc(), Workflow.id).limit(limit).offset(offset))))


@router.get("/executions/{execution_id}", response_model=ExecutionDetail)
def get_execution(execution_id: uuid.UUID, db: DbDep, user: CurrentUser) -> ExecutionDetail:
    return _detail(db, _owned_execution(db, execution_id, user))


@router.post("/executions/{execution_id}/cancel", response_model=ExecutionDetail, status_code=status.HTTP_202_ACCEPTED)
def cancel_execution(execution_id: uuid.UUID, db: DbDep, user: CurrentUser) -> ExecutionDetail:
    """Cooperative cancel: the run stops BEFORE its next step. A step already in flight (an HTTP call) finishes first,
    because abandoning it half-way could leave an external action half-done."""
    execution = _owned_execution(db, execution_id, user)
    if execution.status != "running":
        raise _NotRunning()
    execution.cancel_requested = True
    db.commit()
    return _detail(db, execution)


class _NotRunning(AppError):
    status_code = 409
    code = "execution_not_running"
    message = "This run has already finished, so it cannot be cancelled."


@router.get("/{workflow_id}", response_model=WorkflowRead)
def get_workflow(workflow_id: uuid.UUID, db: DbDep, user: CurrentUser) -> WorkflowRead:
    return _to_read(db, [_owned_workflow(db, workflow_id, user)])[0]


@router.patch("/{workflow_id}", response_model=WorkflowRead)
def update_workflow(workflow_id: uuid.UUID, payload: WorkflowUpdate, db: DbDep, user: CurrentUser, settings: SettingsDep) -> WorkflowRead:
    workflow = _owned_workflow(db, workflow_id, user)
    sent = {key: getattr(payload, key) for key in payload.model_fields_set if getattr(payload, key) is not None}
    merged = {**_definition(workflow), **{k: v for k, v in sent.items() if k in _definition(workflow)}}
    agent = _owned_agent(db, sent.get("agent_id", workflow.agent_id), user)
    clean = validate_workflow(db, settings, user.id, agent, merged)  # every save is fully validated
    for key, value in clean.items():
        setattr(workflow, key, value)
    workflow.agent_id = agent.id
    if "enabled" in sent:
        workflow.enabled = sent["enabled"]
    _commit_unique(db)
    db.refresh(workflow)
    return _to_read(db, [workflow])[0]


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workflow(workflow_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    workflow = _owned_workflow(db, workflow_id, user)
    # Its run history is kept: the link is cleared explicitly so every database behaves the same (PostgreSQL would also do it).
    db.execute(update(WorkflowExecution).where(WorkflowExecution.workflow_id == workflow.id).values(workflow_id=None))
    db.delete(workflow)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _publish(db: Session, workflow: Workflow, user: User, settings) -> None:
    """Enable = publish: the CURRENT definition must pass full validation against the CURRENT tools and agent."""
    validate_workflow(db, settings, user.id, _owned_agent(db, workflow.agent_id, user), _definition(workflow))
    workflow.enabled = True


@router.post("/{workflow_id}/enable", response_model=WorkflowRead)
def enable_workflow(workflow_id: uuid.UUID, db: DbDep, user: CurrentUser, settings: SettingsDep) -> WorkflowRead:
    workflow = _owned_workflow(db, workflow_id, user)
    _publish(db, workflow, user, settings)
    db.commit()
    return _to_read(db, [workflow])[0]


router.add_api_route("/{workflow_id}/publish", enable_workflow, methods=["POST"], response_model=WorkflowRead)


@router.post("/{workflow_id}/disable", response_model=WorkflowRead)
def disable_workflow(workflow_id: uuid.UUID, db: DbDep, user: CurrentUser) -> WorkflowRead:
    workflow = _owned_workflow(db, workflow_id, user)
    workflow.enabled = False
    db.commit()
    return _to_read(db, [workflow])[0]


@router.post("/{workflow_id}/duplicate", response_model=WorkflowRead, status_code=status.HTTP_201_CREATED)
def duplicate_workflow(workflow_id: uuid.UUID, db: DbDep, user: CurrentUser, settings: SettingsDep) -> WorkflowRead:
    source = _owned_workflow(db, workflow_id, user)
    if (db.scalar(select(func.count()).select_from(Workflow).where(Workflow.owner_id == user.id)) or 0) >= settings.workflows_max_per_user:
        raise WorkflowLimitError()
    taken = set(db.scalars(select(Workflow.name).where(Workflow.owner_id == user.id)))
    base, number = source.name[:56], 1
    name = f"{base}_copy"
    while name in taken:
        number += 1
        name = f"{base}_copy{number}"
    copy = Workflow(owner_id=user.id, agent_id=source.agent_id, name=name, description=source.description, trigger_type=source.trigger_type,
                    inputs=source.inputs, steps=source.steps, on_failure=source.on_failure, enabled=False)  # a copy never starts enabled
    db.add(copy)
    _commit_unique(db)
    db.refresh(copy)
    return _to_read(db, [copy])[0]


# ------------------------------------------------------------------ running

@router.post("/{workflow_id}/run", response_model=ExecutionRead, status_code=status.HTTP_202_ACCEPTED)
def run_workflow(workflow_id: uuid.UUID, payload: RunRequest, background: BackgroundTasks, db: DbDep, user: CurrentUser, settings: SettingsDep,
                 engine: WorkflowEngineDep, limiter: RateLimiterDep) -> ExecutionRead:
    """Start a manual (test) run. It is validated first, needs your confirmation if it changes data, and runs in the background:
    poll GET /workflows/executions/{id}. A workflow may be test-run while disabled; only enabled ones react to triggers."""
    workflow = _owned_workflow(db, workflow_id, user)
    agent = _owned_agent(db, workflow.agent_id, user)
    validate_workflow(db, settings, user.id, agent, _definition(workflow))
    values, problems = validate_arguments(workflow.inputs, payload.input)
    if problems:
        raise WorkflowConfigError("The inputs are not valid.", details=[{"field": "input", "message": p} for p in problems])
    if needs_confirmation_to_run(db, user.id, agent.id, workflow.steps, "manual") and not payload.confirmed:
        raise ConfirmationRequired()
    limiter.check_workflow_run(str(user.id))
    execution, created = engine.prepare(db, workflow, trigger="manual", input_values=values, idempotency_key=payload.idempotency_key)
    if created:
        transcript = payload.transcript or ""
        run_data = RunData(confirmed=payload.confirmed, input=values, trigger={"type": "manual", "transcript": transcript, "message_count": 0})
        background.add_task(engine.run, execution.id, run_data)
    read = ExecutionRead.model_validate(execution)
    read.duplicate = not created
    return read


@router.get("/{workflow_id}/executions", response_model=list[ExecutionRead])
def workflow_executions(workflow_id: uuid.UUID, db: DbDep, user: CurrentUser, limit: Annotated[int, Query(ge=1, le=100)] = 25) -> list[WorkflowExecution]:
    workflow = _owned_workflow(db, workflow_id, user)
    return list(db.scalars(select(WorkflowExecution).where(WorkflowExecution.workflow_id == workflow.id, WorkflowExecution.owner_id == user.id)
                           .order_by(WorkflowExecution.started_at.desc()).limit(limit)))


# ------------------------------------------------------------------ call events (from VoiceAgent) and agent actions

@agent_router.post("/events", response_model=EventResponse, status_code=status.HTTP_202_ACCEPTED)
def conversation_event(agent_id: uuid.UUID, payload: EventRequest, background: BackgroundTasks, db: DbDep, user: CurrentUser,
                       engine: WorkflowEngineDep, limiter: RateLimiterDep) -> EventResponse:
    """A call started or ended. Every ENABLED workflow of this agent with that trigger is started in the background and the
    answer is immediate, so a call never waits for a workflow. The same session+event never starts a workflow twice."""
    agent = _owned_agent(db, agent_id, user)
    workflows = list(db.scalars(select(Workflow).where(Workflow.owner_id == user.id, Workflow.agent_id == agent.id, Workflow.trigger_type == payload.event, Workflow.enabled.is_(True)).order_by(Workflow.name)))
    transcript = "\n".join(f"{m.role}: {m.text}" for m in payload.transcript)[-MAX_TRANSCRIPT_CHARS:]
    started: list[dict[str, str]] = []
    duplicates = busy = 0
    for workflow in workflows:
        try:
            limiter.check_workflow_run(str(user.id))
            execution, created = engine.prepare(db, workflow, trigger=payload.event, input_values={"transcript_messages": len(payload.transcript)},
                                                idempotency_key=f"{payload.event}:{payload.session_id}", session_id=payload.session_id)
        except AppError as exc:
            if exc.code in ("workflow_busy", "rate_limited"):
                busy += 1
                continue
            raise
        if not created:
            duplicates += 1
            continue
        run_data = RunData(confirmed=False, input={}, trigger={"type": payload.event, "transcript": transcript, "message_count": len(payload.transcript)})
        background.add_task(engine.run, execution.id, run_data)
        started.append({"workflow_id": str(workflow.id), "execution_id": str(execution.id)})
    return EventResponse(started=started, duplicates=duplicates, skipped_busy=busy)


def agent_action_definitions(db: Session, agent: Agent, tool_names: set[str]) -> list[dict]:
    """Enabled agent_action workflows of this agent, as tool definitions for the LLM (a name already used by a tool is skipped)."""
    from app.services.tools.schema import json_schema

    out = []
    for workflow in db.scalars(select(Workflow).where(Workflow.owner_id == agent.owner_id, Workflow.agent_id == agent.id, Workflow.trigger_type == "agent_action", Workflow.enabled.is_(True)).order_by(Workflow.name)):
        if workflow.name in tool_names:
            continue
        out.append({"name": workflow.name, "description": workflow.description, "parameters": json_schema(workflow.inputs),
                    "requires_confirmation": needs_confirmation_to_run(db, agent.owner_id, agent.id, workflow.steps, "agent_action")})
    return out


def find_agent_action(db: Session, agent: Agent, name: str) -> Workflow | None:
    return db.scalar(select(Workflow).where(Workflow.owner_id == agent.owner_id, Workflow.agent_id == agent.id, Workflow.name == name,
                                            Workflow.trigger_type == "agent_action", Workflow.enabled.is_(True)))


def run_agent_action(db: Session, engine: WorkflowEngine, limiter, settings, agent: Agent, workflow: Workflow, arguments: dict, confirmed: bool) -> dict:
    """Run an agent_action workflow for the LLM and return a tool-result dict. Same gates as every tool: arguments validated,
    confirmation for anything that changes data, rate limit; the run is recorded like any other."""
    values, problems = validate_arguments(workflow.inputs, arguments)
    if problems:
        return {"status": "error", "content": "", "message": " ".join(problems), "error_code": "invalid_arguments", "duration_ms": 0}
    if needs_confirmation_to_run(db, agent.owner_id, agent.id, workflow.steps, "agent_action") and not confirmed:
        return {"status": "confirmation_required", "content": "", "error_code": "confirmation_required", "duration_ms": 0,
                "message": "This workflow changes something outside AwaazAI. It was NOT run. Ask the user to confirm, then call it again."}
    limiter.check_workflow_run(str(agent.owner_id))
    execution, _ = engine.prepare(db, workflow, trigger="agent_action", input_values=values)
    engine.run(execution.id, RunData(confirmed=confirmed, input=values, trigger={"type": "agent_action"}), max_seconds=settings.workflows_agent_action_seconds)
    db.refresh(execution)
    steps = list(db.scalars(select(WorkflowStepExecution).where(WorkflowStepExecution.execution_id == execution.id).order_by(WorkflowStepExecution.position)))
    ok = execution.status == "success"
    return {"status": "success" if ok else "error", "content": agent_result(execution, steps), "duration_ms": execution.duration_ms or 0,
            "message": None if ok else (execution.error_message or f"The workflow ended as {execution.status}."), "error_code": None if ok else (execution.error_code or execution.status)}
