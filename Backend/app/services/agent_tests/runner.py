"""Runs one saved test case against the agent's CURRENT saved configuration, for real.

The conversation goes through VoiceAgent's real pipeline: a test-mode session bound to the agent (its saved prompt, the user's own
bearer token so knowledge retrieval and tools are checked and scoped exactly as in a live call), then one turn per scripted user
message. Nothing is hard-coded: the result is whatever the agent actually said, evaluated by checks.py and saved. A test session
is not recorded in Conversations and does not trigger the agent's workflows. If anything needed is unavailable the run is an
ERROR with a clear reason, never a pass. No arbitrary code is executed; the model and tools only do what the live agent would.
"""

import hashlib
import logging
import threading
import time
from datetime import UTC, datetime

import anyio.from_thread
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, NotFoundError
from app.models.agent import Agent
from app.models.agent_test import AgentTest, AgentTestRun
from app.models.knowledge import AgentKnowledgeSource, KnowledgeSource
from app.models.tool import AgentTool, Tool
from app.models.user import User
from app.services.agent_tests.checks import evaluate, judge_check, judge_input, summarize
from app.services.voice_agent_client import VoiceAgentClient, VoiceAgentTestError
from app.services.workflows.llm_tasks import LlmTaskError

logger = logging.getLogger(__name__)

STALE_RUN_MINUTES = 15
VOICE_LANGUAGES = (("hi-latn", "hinglish"), ("hi", "hindi"), ("en", "english"))


class TestsBusyError(AppError):
    __test__ = False
    status_code = 429
    code = "tests_busy"
    message = "Too many tests are running right now. Try again in a moment."


class TestRunningError(AppError):
    __test__ = False
    status_code = 409
    code = "test_running"
    message = "This test is already running."


def voice_language(tag: str) -> str | None:
    lowered = (tag or "").lower()
    for prefix, mode in VOICE_LANGUAGES:
        if lowered == prefix or lowered.startswith(prefix + "-"):
            return mode
    return None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def test_config(test: AgentTest) -> dict:
    return {
        "turns": list(test.turns), "expected_behavior": test.expected_behavior, "required_phrases": list(test.required_phrases),
        "forbidden_phrases": list(test.forbidden_phrases), "expected_sources": list(test.expected_sources),
        "expected_tools": dict(test.expected_tools or {}), "criteria": dict(test.criteria or {}),
    }


def close_stale_runs(db: Session, owner_id) -> int:
    """A run still 'running' long after it began lost its worker (server restart): record that honestly as an error."""
    cutoff = _utcnow().timestamp() - STALE_RUN_MINUTES * 60
    rows = db.scalars(select(AgentTestRun).where(AgentTestRun.owner_id == owner_id, AgentTestRun.status == "running")).all()
    count = 0
    for row in rows:
        created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
        if created.timestamp() < cutoff:
            row.status, row.error_code, row.error_message = "error", "interrupted", "The run did not finish (the server stopped or restarted)."
            row.completed_at = _utcnow()
            count += 1
    if count:
        db.commit()
    return count


class AgentTestRunner:
    def __init__(self, voice: VoiceAgentClient, llm_tasks, settings: Settings) -> None:
        self._voice = voice
        self._llm_tasks = llm_tasks
        self._s = settings
        self._slots = threading.BoundedSemaphore(settings.agent_tests_max_concurrent)  # provider calls stay bounded across users

    def _snapshot(self, db: Session, agent: Agent, test: AgentTest, model: str | None = None) -> dict:
        sources = db.scalars(
            select(KnowledgeSource.name).join(AgentKnowledgeSource, AgentKnowledgeSource.source_id == KnowledgeSource.id)
            .where(AgentKnowledgeSource.agent_id == agent.id, KnowledgeSource.owner_id == agent.owner_id).order_by(KnowledgeSource.name)
        ).all()
        tools = db.scalars(
            select(Tool.name).join(AgentTool, AgentTool.tool_id == Tool.id)
            .where(AgentTool.agent_id == agent.id, Tool.owner_id == agent.owner_id, Tool.enabled.is_(True)).order_by(Tool.name)
        ).all()
        return {
            "agent": {
                "id": str(agent.id), "name": agent.name, "language": agent.language, "knowledge_strict": agent.knowledge_strict,
                "is_active": agent.is_active, "system_prompt": agent.system_prompt,
                "system_prompt_sha256": hashlib.sha256(agent.system_prompt.encode("utf-8")).hexdigest(),
                "agent_updated_at": agent.updated_at.isoformat() if agent.updated_at else None,
            },
            "knowledge_sources": list(sources), "enabled_tools": list(tools), "test": test_config(test),
        }

    def run(self, db: Session, user: User, token: str, test: AgentTest) -> AgentTestRun:
        agent = db.get(Agent, test.agent_id)
        if agent is None or agent.owner_id != user.id or test.owner_id != user.id:
            raise NotFoundError("Test not found")
        close_stale_runs(db, user.id)
        if db.scalar(select(AgentTestRun.id).where(AgentTestRun.test_id == test.id, AgentTestRun.status == "running")) is not None:
            raise TestRunningError()
        if not self._slots.acquire(timeout=5):
            raise TestsBusyError()
        try:
            return self._execute(db, user, token, test, agent)
        finally:
            self._slots.release()

    def _execute(self, db: Session, user: User, token: str, test: AgentTest, agent: Agent) -> AgentTestRun:
        run = AgentTestRun(owner_id=user.id, test_id=test.id, agent_id=agent.id, status="running", snapshot=self._snapshot(db, agent, test), created_at=_utcnow())
        db.add(run)
        db.commit()
        started = time.monotonic()
        transcript: list[dict] = []
        error: tuple[str, str] | None = None
        model = None
        session_id = None
        try:
            language = voice_language(agent.language)
            if language is None:
                raise VoiceAgentTestError("unsupported_language", f"The agent's language “{agent.language}” has no voice mode, so it cannot be tested.")
            session_id = anyio.from_thread.run(self._voice.open_test_session, token, agent, language)
            for message in test.turns:
                out = anyio.from_thread.run(self._voice.send_test_turn, session_id, message, language)
                model = out.get("model") or model
                transcript.append({"user": message, "assistant": out["reply"], "knowledge": out["knowledge"], "tools": out["tools"]})
        except VoiceAgentTestError as exc:
            error = (exc.code, exc.message)
        except Exception as exc:  # contained: the run is recorded as an error, details are not exposed
            logger.warning("agent test crashed: type=%s", type(exc).__name__)
            error = ("internal_error", "The test could not be run because of an unexpected error.")
        finally:
            if session_id is not None:
                try:
                    anyio.from_thread.run(self._voice.close_test_session, session_id)
                except Exception:  # best effort: the session also expires by itself
                    pass

        checks: list[dict] = []
        if error is None:
            config = test_config(test)
            checks = evaluate(config, transcript)
            if (test.criteria or {}).get("use_judge"):
                checks.append(self._judge(config, transcript))
            status, score, reasons = summarize(checks)
        else:
            status, score, reasons = "error", None, [error[1]]

        run.transcript, run.checks, run.failure_reasons = transcript, checks, reasons
        run.actual_response = transcript[-1]["assistant"] if transcript else None
        run.status, run.score, run.model = status, score, model
        run.error_code, run.error_message = (error[0], error[1][:300]) if error else (None, None)
        run.snapshot = {**run.snapshot, "model": model}
        run.completed_at = _utcnow()
        run.duration_ms = int((time.monotonic() - started) * 1000)
        test.status, test.last_run_id, test.last_run_at, test.last_score = status, run.id, run.completed_at, score
        db.commit()
        db.refresh(run)
        return run

    def _judge(self, config: dict, transcript: list[dict]) -> dict:
        """An extra AI opinion. Any problem leaves it 'not evaluated'; it can add a failure but is never the only check."""
        try:
            raw = self._llm_tasks.complete({"task": "judge", "text": judge_input(config, transcript)}, timeout=self._s.agent_tests_turn_timeout_seconds)
        except LlmTaskError as exc:
            return judge_check(None, exc.message if hasattr(exc, "message") else "the AI model was unavailable")
        except Exception:
            return judge_check(None, "the AI model was unavailable")
        return judge_check(raw)
