"""Validation of a whole workflow definition. It runs when a workflow is saved, enabled, published and again right before
every execution, because a tool can be disabled or detached after the workflow was saved. Every problem names its field
(`steps[2].config.tool`) so the editor can point at it.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import WorkflowConfigError
from app.models.agent import Agent
from app.models.tool import AgentTool, Tool
from app.models.workflow import TRIGGERS
from app.services.tools.schema import TOOL_NAME_RE, normalize_params
from app.services.workflows.actions import ACTIONS, AUTOMATIC_TRIGGERS, STEP_ID_RE, VCtx, problem

MAX_STEP_NAME = 100
MAX_RETRIES = 2
STEP_KEYS = {"id", "name", "action", "config", "on_failure", "retries"}


def build_context(db: Session, owner_id, agent_id, trigger_type: str, input_names: set[str], earlier: set[str], remaining: int = 0) -> VCtx:
    tools = {t.name: t for t in db.scalars(select(Tool).where(Tool.owner_id == owner_id))}
    assigned = set(db.scalars(select(AgentTool.tool_id).where(AgentTool.agent_id == agent_id)))
    return VCtx(db, owner_id, agent_id, trigger_type, input_names, earlier, tools, assigned, remaining)


def validate_workflow(db: Session, settings: Settings, owner_id, agent: Agent, data: dict[str, Any]) -> dict[str, Any]:
    """Return the normalised definition or raise WorkflowConfigError(details=[{field, message}, ...])."""
    problems: list[dict[str, str]] = []
    name = str(data.get("name", "")).strip()
    description = str(data.get("description") or "").strip()
    trigger = data.get("trigger_type")
    on_failure = data.get("on_failure", "stop")
    if not TOOL_NAME_RE.match(name):
        problems.append(problem("name", "Use lowercase letters, digits and underscores, starting with a letter (2-48 characters), e.g. book_appointment."))
    if trigger not in TRIGGERS:
        problems.append(problem("trigger_type", "Choose a trigger: " + ", ".join(TRIGGERS) + "."))
    if on_failure not in ("stop", "continue"):
        problems.append(problem("on_failure", "On failure: stop, or continue with the next step."))
    if trigger == "agent_action" and not description:
        problems.append(problem("description", "Describe when the agent should run this workflow: the AI decides from this text."))

    inputs, input_problems = normalize_params(data.get("inputs") or [])
    problems += [problem("inputs", p["message"]) for p in input_problems]
    if inputs and trigger in AUTOMATIC_TRIGGERS:
        problems.append(problem("inputs", "Call triggers start without anyone supplying values, so they cannot declare inputs. Use trigger fields such as {{trigger.transcript}}."))
    input_names = {p["name"] for p in inputs}

    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        problems.append(problem("steps", "Add at least one step."))
        raw_steps = []
    if len(raw_steps) > settings.workflows_max_steps:
        problems.append(problem("steps", f"A workflow can have at most {settings.workflows_max_steps} steps."))
        raw_steps = raw_steps[: settings.workflows_max_steps]

    steps: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_steps):
        base = f"steps[{index}]"
        if not isinstance(raw, dict):
            problems.append(problem(base, "Each step must be an object."))
            continue
        unknown = set(raw) - STEP_KEYS
        if unknown:
            problems.append(problem(base, f"Unknown step setting: {', '.join(sorted(unknown))}."))
        step_id = str(raw.get("id", "")).strip()
        if not STEP_ID_RE.match(step_id):
            problems.append(problem(f"{base}.id", "Step id: lowercase letters, digits and underscores, starting with a letter (max 32)."))
        elif step_id in seen:
            problems.append(problem(f"{base}.id", f"The id “{step_id}” is used twice."))
        seen.add(step_id)
        action_name = raw.get("action")
        action = ACTIONS.get(action_name)
        config = raw.get("config") if isinstance(raw.get("config"), dict) else {}
        if action is None:
            problems.append(problem(f"{base}.action", "Unsupported step type. Use: " + ", ".join(ACTIONS) + "."))
            continue
        if not isinstance(raw.get("config"), dict):
            problems.append(problem(f"{base}.config", "The step needs a configuration."))
        vctx = build_context(db, owner_id, agent.id, trigger or "manual", input_names, set(s["id"] for s in steps), len(raw_steps) - index - 1)
        problems += action.validate(config, vctx, f"{base}.config")
        step_failure = raw.get("on_failure")
        if step_failure not in (None, "stop", "continue"):
            problems.append(problem(f"{base}.on_failure", "On failure: stop or continue (or leave it to follow the workflow)."))
        retries = raw.get("retries", 0)
        if not isinstance(retries, int) or isinstance(retries, bool) or not 0 <= retries <= MAX_RETRIES:
            problems.append(problem(f"{base}.retries", f"Retries: 0 to {MAX_RETRIES}."))
        elif retries and not action.retry_safe(config, vctx):
            problems.append(problem(f"{base}.retries", "Only steps that are safe to repeat (read-only) can be retried. This one could do its work twice."))
        steps.append({"id": step_id, "name": str(raw.get("name") or "").strip()[:MAX_STEP_NAME], "action": action_name, "config": config,
                      "on_failure": step_failure, "retries": retries if isinstance(retries, int) and not isinstance(retries, bool) else 0})
    if problems:
        raise WorkflowConfigError("Fix the highlighted fields and try again.", details=problems)
    return {"name": name, "description": description, "trigger_type": trigger, "inputs": inputs, "steps": steps, "on_failure": on_failure}


def needs_confirmation_to_run(db: Session, owner_id, agent_id, steps: list[dict[str, Any]], trigger_type: str) -> bool:
    """True if running this workflow changes something outside AwaazAI, so a person must confirm it first."""
    vctx = build_context(db, owner_id, agent_id, trigger_type, set(), set())
    return any(ACTIONS[s["action"]].consequential(s["config"], vctx) for s in steps if s["action"] in ACTIONS)
