"""The workflow execution engine.

For every run it: (1) re-validates the workflow against the CURRENT tools and agent, (2) runs the steps in order, passing each
step's bounded output to the later ones through {{steps.<id>.output...}}, (3) stops at the first failure unless the step (or
the workflow) says to continue, (4) enforces a whole-run time limit and a step limit, (5) retries only steps that validation
already proved safe to repeat and only for network-type failures, and (6) records the run and every step with redacted,
bounded data. A run is never reported as successful if any step failed.

Safety properties:
  * No recursion: no action starts a workflow, so a workflow can never trigger itself or another one.
  * Duplicate protection: a run with an idempotency key (`call_ended:<session>` for events, a client key for manual runs)
    is created at most once per workflow; the database's unique constraint is the arbiter, not a check-then-insert race.
  * Consequential steps (tools that change data, non-GET requests) run only with `confirmed=True`, which only a person can
    supply (the UI's confirm button, or the user's spoken yes through the agent). Automatic triggers cannot confirm, so
    validation refuses to save such a workflow with a call trigger.
"""

import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, WorkflowBusyError, WorkflowConfigError
from app.db.session import Database
from app.models.agent import Agent
from app.models.workflow import Workflow, WorkflowExecution, WorkflowStepExecution
from app.services.tools.http_exec import HttpToolError
from app.services.tools.runner import ToolRunner
from app.services.workflows.actions import ACTIONS, RETRYABLE_CODES, StepResult
from app.services.workflows.llm_tasks import LlmTaskClient
from app.services.workflows.templating import TemplateError
from app.services.workflows.validation import validate_workflow

logger = logging.getLogger(__name__)

_SENSITIVE = re.compile(r"pass|secret|token|key|auth|cookie|credential|bearer", re.I)
STALE_AFTER_SECONDS = 600  # a run still "running" after this was lost (process restart): it no longer counts as running


def _utcnow() -> datetime:
    return datetime.now(UTC)


def redact_tree(node: Any, limit: int = 200, depth: int = 0) -> Any:
    """Mask values under sensitive-looking keys and cut long strings, so history never stores secrets or whole documents."""
    if depth > 6:
        return "[nested]"
    if isinstance(node, dict):
        return {str(k)[:60]: ("[redacted]" if _SENSITIVE.search(str(k)) else redact_tree(v, limit, depth + 1)) for k, v in list(node.items())[:40]}
    if isinstance(node, list):
        return [redact_tree(v, limit, depth + 1) for v in node[:20]]
    if isinstance(node, str):
        return node if len(node) <= limit else node[:limit] + "…"
    return node


def bound_output(output: dict[str, Any] | None, limit: int) -> dict[str, Any] | None:
    if output is None:
        return None
    text = json.dumps(output, default=str, ensure_ascii=False)
    return output if len(text) <= limit else {"truncated": True, "preview": text[:limit]}


@dataclass
class RunData:
    """What a run needs that is not stored in the database (the conversation text is never persisted)."""

    confirmed: bool = False
    input: dict[str, Any] = field(default_factory=dict)
    trigger: dict[str, Any] = field(default_factory=dict)  # type, session_id, transcript, message_count, agent_name


class ExecCtx:
    def __init__(self, db: Session, owner_id, agent_id, runner: ToolRunner, llm: LlmTaskClient, confirmed: bool, context: dict[str, Any],
                 deadline: float, clock: Callable[[], float]) -> None:
        self.db, self.owner_id, self.agent_id, self.runner, self.llm = db, owner_id, agent_id, runner, llm
        self.confirmed, self.context, self._deadline, self._clock = confirmed, context, deadline, clock

    def remaining(self) -> float:
        return max(self._deadline - self._clock(), 0.0)


class WorkflowEngine:
    def __init__(self, settings: Settings, database: Database, runner: ToolRunner, llm: LlmTaskClient, *,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self._s, self._database, self._runner, self._llm, self._sleep, self._clock = settings, database, runner, llm, sleep, clock

    # ------------------------------------------------------------------ creating a run

    def prepare(self, db: Session, workflow: Workflow, *, trigger: str, input_values: dict[str, Any], idempotency_key: str | None = None,
                session_id: str | None = None) -> tuple[WorkflowExecution, bool]:
        """Create the execution row. Returns (execution, created). created=False means this key already ran: nothing new starts."""
        self._expire_stale(db, workflow.owner_id)
        if idempotency_key:
            existing = db.scalar(select(WorkflowExecution).where(WorkflowExecution.workflow_id == workflow.id, WorkflowExecution.idempotency_key == idempotency_key))
            if existing is not None:
                return existing, False
        running = db.scalar(select(func.count()).select_from(WorkflowExecution).where(WorkflowExecution.owner_id == workflow.owner_id, WorkflowExecution.status == "running")) or 0
        if running >= self._s.workflows_max_running_per_user:
            raise WorkflowBusyError()
        execution = WorkflowExecution(
            owner_id=workflow.owner_id, workflow_id=workflow.id, agent_id=workflow.agent_id, workflow_name=workflow.name, trigger=trigger, status="running",
            idempotency_key=idempotency_key, session_id=session_id, input=redact_tree(input_values),
        )
        db.add(execution)
        try:
            db.commit()
        except IntegrityError:  # a concurrent request with the same key won the race
            db.rollback()
            existing = db.scalar(select(WorkflowExecution).where(WorkflowExecution.workflow_id == workflow.id, WorkflowExecution.idempotency_key == idempotency_key))
            if existing is None:
                raise
            return existing, False
        db.refresh(execution)
        return execution, True

    def _expire_stale(self, db: Session, owner_id) -> None:
        cutoff = _utcnow().timestamp() - STALE_AFTER_SECONDS
        for row in db.scalars(select(WorkflowExecution).where(WorkflowExecution.owner_id == owner_id, WorkflowExecution.status == "running")):
            started = row.started_at if row.started_at.tzinfo else row.started_at.replace(tzinfo=UTC)
            if started.timestamp() < cutoff:
                row.status, row.error_code, row.error_message, row.finished_at = "failed", "interrupted", "The run was interrupted (the server restarted).", _utcnow()
        db.commit()

    # ------------------------------------------------------------------ running

    def run(self, execution_id: uuid.UUID, run_data: RunData, max_seconds: float | None = None) -> None:
        """Run to completion in its own database session. Never raises: any failure is recorded on the execution."""
        with self._database.open_session() as db:
            try:
                self._run(db, execution_id, run_data, max_seconds or self._s.workflows_max_seconds)
            except Exception:
                logger.exception("Workflow run crashed: execution=%s", execution_id)
                db.rollback()
                execution = db.get(WorkflowExecution, execution_id)
                if execution is not None and execution.status == "running":
                    self._finish(db, execution, "failed", "internal_error", "The workflow failed unexpectedly.", None)

    def _run(self, db: Session, execution_id, run_data: RunData, max_seconds: float) -> None:
        started = self._clock()
        execution = db.get(WorkflowExecution, execution_id)
        if execution is None or execution.status != "running":
            return
        workflow = db.get(Workflow, execution.workflow_id) if execution.workflow_id else None
        agent = db.get(Agent, workflow.agent_id) if workflow else None
        if workflow is None or agent is None:
            return self._finish(db, execution, "failed", "workflow_not_found", "The workflow no longer exists.", None, started)
        try:  # the definition is checked against the CURRENT tools, agent and settings before anything runs
            validate_workflow(db, self._s, workflow.owner_id, agent, {
                "name": workflow.name, "description": workflow.description, "trigger_type": workflow.trigger_type, "inputs": workflow.inputs,
                "steps": workflow.steps, "on_failure": workflow.on_failure})
        except WorkflowConfigError as exc:
            first = (exc.details or [{"message": exc.message}])[0]
            return self._finish(db, execution, "failed", "invalid_workflow", f"The workflow is no longer valid: {first['message']}", None, started)

        context: dict[str, Any] = {"input": run_data.input, "trigger": {"type": run_data.trigger.get("type", execution.trigger), "session_id": execution.session_id or "",
                                   "transcript": run_data.trigger.get("transcript", ""), "message_count": run_data.trigger.get("message_count", 0),
                                   "agent_name": agent.name}, "steps": {}}
        ctx = ExecCtx(db, workflow.owner_id, agent.id, self._runner, self._llm, run_data.confirmed, context, self._clock() + max_seconds, self._clock)
        limit = self._s.workflows_max_step_output_chars
        status, error_code, error_message = "success", None, None
        any_failed = any_success = ended_early = stopped = False
        skip_until = 0
        outputs: dict[str, Any] = {}

        steps = workflow.steps
        for index, step in enumerate(steps):
            if self._cancelled(db, execution):
                status, error_code, error_message = "cancelled", "cancelled", "The run was cancelled."
                self._record_rest(db, execution, steps, index, "cancelled", "Cancelled before it started.")
                break
            if ctx.remaining() <= 0:
                status, error_code, error_message = "timed_out", "timeout", f"The workflow took longer than {int(max_seconds)} seconds."
                self._record_rest(db, execution, steps, index, "skipped", "Not run: the workflow ran out of time.")
                break
            if index < skip_until:
                self._record(db, execution, index, step, "skipped", 0, None, None, StepResult(True, message="Skipped by a condition."), 0)
                continue
            began = self._clock()
            result, attempts = self._run_step(ctx, step)
            took = int((self._clock() - began) * 1000)
            output = bound_output(result.output, limit) if result.ok else None
            self._record(db, execution, index, step, "success" if result.ok else "failed", attempts, redact_tree(step["config"]), output, result, took)
            context["steps"][step["id"]] = {"status": "success" if result.ok else "failed", **({"output": result.output} if result.ok and result.output is not None else {})}
            if result.ok:
                any_success = True
                outputs[step["id"]] = output
                if result.control and result.control[0] == "end":
                    ended_early = True
                    self._record_rest(db, execution, steps, index + 1, "skipped", "Skipped: a condition ended the workflow here.")
                    break
                if result.control and result.control[0] == "skip":
                    skip_until = index + 1 + result.control[1]
                continue
            any_failed = True
            error_code = error_code or result.code
            error_message = error_message or f"Step “{step.get('name') or step['id']}” failed: {result.message}"
            if (step.get("on_failure") or workflow.on_failure) == "stop":
                stopped = True
                self._record_rest(db, execution, steps, index + 1, "skipped", "Not run: an earlier step failed.")
                break
        if status == "success" and any_failed:
            # A failure is never reported as success: "partial" only when later steps were told to carry on and some worked.
            status = "failed" if stopped or not any_success else "partial"
        self._finish(db, execution, status, error_code, error_message, {"steps": outputs, "ended_early": ended_early}, started)

    def _run_step(self, ctx: ExecCtx, step: dict[str, Any]) -> tuple[StepResult, int]:
        action = ACTIONS[step["action"]]
        retries = step.get("retries", 0)
        attempts = 0
        while True:
            attempts += 1
            try:
                result = action.run(ctx, step["config"])
            except TemplateError as exc:
                result = StepResult(False, code="missing_value", message=str(exc))
            except HttpToolError as exc:
                result = StepResult(False, code=exc.code, message=exc.message)
            except AppError as exc:  # rate limit, secrets not configured, ...
                result = StepResult(False, code=exc.code, message=exc.message)
            except Exception:
                logger.exception("Workflow step crashed: action=%s", step["action"])
                result = StepResult(False, code="internal_error", message="The step failed unexpectedly.")
            if result.ok or attempts > retries or result.code not in RETRYABLE_CODES or ctx.remaining() <= 1.0:
                return result, attempts
            self._sleep(min(0.5 * attempts, 2.0))

    # ------------------------------------------------------------------ records

    @staticmethod
    def _cancelled(db: Session, execution: WorkflowExecution) -> bool:
        db.refresh(execution)
        return bool(execution.cancel_requested)

    def _record(self, db: Session, execution, index: int, step: dict, status: str, attempts: int, config, output, result: StepResult, took: int) -> None:
        db.add(WorkflowStepExecution(
            execution_id=execution.id, position=index, step_id=step["id"], name=step.get("name") or "", action=step["action"], status=status,
            attempts=attempts, input={"config": config} if config is not None else {}, output=output,
            error_code=result.code if status == "failed" else None, error_message=(result.message or "")[:500] if status in ("failed", "skipped") and result.message else None,
            duration_ms=took,
        ))
        db.commit()

    def _record_rest(self, db: Session, execution, steps: list[dict], start: int, status: str, message: str) -> None:
        for index in range(start, len(steps)):
            self._record(db, execution, index, steps[index], status, 0, None, None, StepResult(True, message=message), 0)

    def _finish(self, db: Session, execution: WorkflowExecution, status: str, code: str | None, message: str | None, result, started: float | None = None) -> None:
        execution.status, execution.error_code = status, code
        execution.error_message = (message or "")[:500] or None
        execution.result = result
        execution.finished_at = _utcnow()
        execution.duration_ms = int((self._clock() - started) * 1000) if started is not None else 0
        db.commit()
        logger.info("workflow finished: workflow=%s trigger=%s status=%s code=%s ms=%s", execution.workflow_name, execution.trigger, status, code, execution.duration_ms)


def agent_result(execution: WorkflowExecution, steps: list[WorkflowStepExecution], limit: int = 6000) -> str:
    """What an agent's LLM is told after it ran a workflow: real statuses and outputs only, bounded."""
    body = {
        "status": execution.status,
        "steps": [
            {"id": s.step_id, "status": s.status, **({"output": s.output} if s.output is not None else {}), **({"error": s.error_message} if s.error_message and s.status == "failed" else {})}
            for s in steps
        ],
    }
    text = json.dumps(body, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "… [truncated]"
