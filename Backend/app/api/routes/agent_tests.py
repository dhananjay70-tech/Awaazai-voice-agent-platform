"""Automated agent tests: saved test cases, real runs against the agent, and the history of every run.

Everything is scoped to the signed-in user: someone else's test, run or agent answers 404. A run talks to the agent through
VoiceAgent's real pipeline (see app/services/agent_tests/runner.py) and always ends as passed, failed or error, never as an
invented pass.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import BearerTokenDep, CurrentUser, DbDep, RateLimiterDep, SettingsDep, TestRunnerDep
from app.core.errors import AppError, NotFoundError, RateLimitedError
from app.models.agent import Agent
from app.models.agent_test import AgentTest, AgentTestRun
from app.models.user import User
from app.schemas.agent_test import (
    AgentTestBase, AgentTestCreate, AgentTestList, AgentTestRead, AgentTestUpdate, BatchItem, BatchRequest, BatchResult, BatchSummary, RunList, RunRead,
)
from app.services.agent_tests.runner import close_stale_runs
from app.services.workspaces import aware

router = APIRouter(prefix="/tests", tags=["tests"])

# Changing any of these makes the last result describe a different test, so the test goes back to "draft" until it is run again.
MATERIAL = ("agent_id", "turns", "expected_behavior", "required_phrases", "forbidden_phrases", "expected_sources", "expected_tools", "criteria")


class TestNameConflictError(AppError):
    __test__ = False
    status_code = 409
    code = "test_name_conflict"
    message = "You already have a test with this name."


class TestLimitError(AppError):
    __test__ = False
    status_code = 409
    code = "test_limit"
    message = "You have reached the maximum number of saved tests."


class TestValidationError(AppError):
    __test__ = False
    status_code = 422
    code = "validation_error"
    message = "Request validation failed"


class BatchTooLargeError(AppError):
    status_code = 422
    code = "batch_too_large"
    message = "Too many tests for one batch."


def _owned_agent(db: Session, agent_id: uuid.UUID, user: User) -> Agent:
    agent = db.scalar(select(Agent).where(Agent.id == agent_id, Agent.owner_id == user.id))
    if agent is None:
        raise NotFoundError("Agent not found")
    return agent


def _owned_test(db: Session, test_id: uuid.UUID, user: User) -> AgentTest:
    test = db.scalar(select(AgentTest).where(AgentTest.id == test_id, AgentTest.owner_id == user.id))
    if test is None:
        raise NotFoundError("Test not found")
    return test


def _reads(db: Session, tests: list[AgentTest]) -> list[AgentTestRead]:
    """Agent names and run counts for a whole page in two queries (no per-row lookups)."""
    ids = [t.id for t in tests]
    names = dict(db.execute(select(Agent.id, Agent.name).where(Agent.id.in_({t.agent_id for t in tests}))).all()) if tests else {}
    counts = dict(db.execute(select(AgentTestRun.test_id, func.count()).where(AgentTestRun.test_id.in_(ids)).group_by(AgentTestRun.test_id)).all()) if ids else {}
    return [
        AgentTestRead(
            id=t.id, agent_id=t.agent_id, agent_name=names.get(t.agent_id), name=t.name, description=t.description, turns=t.turns,
            expected_behavior=t.expected_behavior, required_phrases=t.required_phrases, forbidden_phrases=t.forbidden_phrases,
            expected_sources=t.expected_sources, expected_tools=t.expected_tools or {}, criteria=t.criteria or {}, enabled=t.enabled,
            status=t.status, last_run_id=t.last_run_id, last_run_at=t.last_run_at, last_score=t.last_score, run_count=counts.get(t.id, 0),
            created_at=t.created_at, updated_at=t.updated_at,
        )
        for t in tests
    ]


def _run_read(run: AgentTestRun, test_name: str | None, agent_name: str | None) -> RunRead:
    return RunRead(
        id=run.id, test_id=run.test_id, test_name=test_name, agent_id=run.agent_id, agent_name=agent_name, status=run.status, score=run.score,
        transcript=run.transcript or [], actual_response=run.actual_response, checks=run.checks or [], failure_reasons=run.failure_reasons or [],
        error_code=run.error_code, error_message=run.error_message, snapshot=run.snapshot or {}, model=run.model, duration_ms=run.duration_ms,
        created_at=run.created_at, completed_at=run.completed_at,
    )


def _commit_unique(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise TestNameConflictError() from None


# ------------------------------------------------------------------ cases

@router.post("", response_model=AgentTestRead, status_code=status.HTTP_201_CREATED)
def create_test(payload: AgentTestCreate, db: DbDep, user: CurrentUser, settings: SettingsDep) -> AgentTestRead:
    _owned_agent(db, payload.agent_id, user)
    if (db.scalar(select(func.count()).select_from(AgentTest).where(AgentTest.owner_id == user.id)) or 0) >= settings.agent_tests_max_per_user:
        raise TestLimitError()
    data = payload.model_dump()
    test = AgentTest(owner_id=user.id, status="draft", **data)
    db.add(test)
    _commit_unique(db)
    db.refresh(test)
    return _reads(db, [test])[0]


@router.get("", response_model=AgentTestList)
def list_tests(
    db: DbDep, user: CurrentUser,
    q: Annotated[str | None, Query(max_length=100)] = None,
    agent_id: uuid.UUID | None = None,
    test_status: Annotated[Literal["draft", "passed", "failed", "error"] | None, Query(alias="status")] = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AgentTestList:
    """Your tests. `date_from` / `date_to` filter on the time of the last run (draft tests have none, so any date filter hides them)."""
    where = [AgentTest.owner_id == user.id]
    if q and q.strip():
        term = f"%{q.strip().lower().replace('%', chr(92) + '%').replace('_', chr(92) + '_')}%"
        where.append(or_(func.lower(AgentTest.name).like(term, escape="\\"), func.lower(AgentTest.description).like(term, escape="\\")))
    if agent_id:
        where.append(AgentTest.agent_id == agent_id)
    if test_status:
        where.append(AgentTest.status == test_status)
    if date_from is not None:
        where.append(AgentTest.last_run_at >= aware(date_from))
    if date_to is not None:
        where.append(AgentTest.last_run_at <= aware(date_to))
    total = db.scalar(select(func.count()).select_from(AgentTest).where(*where)) or 0
    rows = db.scalars(select(AgentTest).where(*where).order_by(AgentTest.created_at.desc(), AgentTest.id).limit(limit).offset(offset)).all()
    return AgentTestList(items=_reads(db, list(rows)), total=total, limit=limit, offset=offset)


# fixed paths first, so they are never read as a {test_id}
@router.post("/run-batch", response_model=BatchResult)
def run_batch(
    payload: BatchRequest, db: DbDep, user: CurrentUser, token: BearerTokenDep, runner: TestRunnerDep, limiter: RateLimiterDep, settings: SettingsDep,
) -> BatchResult:
    """Run several of YOUR tests one after another (never in parallel). A failing or erroring test does not stop the rest; each gets
    its own saved run. With no ids, every enabled test (of `agent_id`, if given) runs. At most AGENT_TESTS_MAX_BATCH per request."""
    if payload.test_ids:
        ids = list(dict.fromkeys(payload.test_ids))
        tests = db.scalars(select(AgentTest).where(AgentTest.owner_id == user.id, AgentTest.id.in_(ids))).all()
        if len(tests) != len(ids):
            raise NotFoundError("Test not found")  # one id is not yours: nothing is run
        by_id = {t.id: t for t in tests}
        tests = [by_id[i] for i in ids]
    else:
        query = select(AgentTest).where(AgentTest.owner_id == user.id, AgentTest.enabled.is_(True))
        if payload.agent_id:
            query = query.where(AgentTest.agent_id == payload.agent_id)
        tests = list(db.scalars(query.order_by(AgentTest.name)))
    if len(tests) > settings.agent_tests_max_batch:
        raise BatchTooLargeError(f"A batch can run at most {settings.agent_tests_max_batch} tests; {len(tests)} were selected.")
    results: list[BatchItem] = []
    stop: str | None = None
    for test in tests:
        if stop:
            results.append(BatchItem(test_id=test.id, run_id=None, status="skipped", detail=stop))
            continue
        try:
            limiter.check_agent_test_run(str(user.id))
            run = runner.run(db, user, token, test)
            results.append(BatchItem(test_id=test.id, run_id=run.id, status=run.status))
        except RateLimitedError:
            stop = "Skipped: the hourly limit of test runs was reached."
            results.append(BatchItem(test_id=test.id, run_id=None, status="skipped", detail=stop))
        except AppError as exc:
            results.append(BatchItem(test_id=test.id, run_id=None, status="skipped", detail=exc.message))
    counts = {s: sum(1 for r in results if r.status == s) for s in ("passed", "failed", "error", "skipped")}
    return BatchResult(summary=BatchSummary(total=len(results), passed=counts["passed"], failed=counts["failed"], errors=counts["error"], skipped=counts["skipped"]), results=results)


@router.get("/runs/{run_id}", response_model=RunRead)
def get_run(run_id: uuid.UUID, db: DbDep, user: CurrentUser) -> RunRead:
    close_stale_runs(db, user.id)
    row = db.execute(
        select(AgentTestRun, AgentTest.name, Agent.name)
        .join(AgentTest, AgentTest.id == AgentTestRun.test_id).outerjoin(Agent, Agent.id == AgentTestRun.agent_id)
        .where(AgentTestRun.id == run_id, AgentTestRun.owner_id == user.id)
    ).first()
    if row is None:
        raise NotFoundError("Run not found")
    return _run_read(*row)


@router.get("/{test_id}", response_model=AgentTestRead)
def get_test(test_id: uuid.UUID, db: DbDep, user: CurrentUser) -> AgentTestRead:
    return _reads(db, [_owned_test(db, test_id, user)])[0]


@router.patch("/{test_id}", response_model=AgentTestRead)
def update_test(test_id: uuid.UUID, payload: AgentTestUpdate, db: DbDep, user: CurrentUser) -> AgentTestRead:
    test = _owned_test(db, test_id, user)
    changes = payload.model_dump(exclude_unset=True)
    current = {
        "name": test.name, "description": test.description, "agent_id": test.agent_id, "turns": test.turns, "expected_behavior": test.expected_behavior,
        "required_phrases": test.required_phrases, "forbidden_phrases": test.forbidden_phrases, "expected_sources": test.expected_sources,
        "expected_tools": test.expected_tools or {}, "criteria": test.criteria or {}, "enabled": test.enabled,
    }
    try:
        merged = AgentTestBase(**{**current, **changes}).model_dump()  # the merged test must be valid as a whole
    except ValidationError as exc:  # same shape as every other 422, without echoing submitted values
        raise TestValidationError(details=[{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors()]) from None
    if "agent_id" in changes and changes["agent_id"] != test.agent_id:
        _owned_agent(db, merged["agent_id"], user)
    reset = any(merged[k] != current[k] for k in MATERIAL)
    for key, value in merged.items():
        setattr(test, key, value)
    if reset:
        test.status = "draft"  # the last result belongs to the old definition; it stays in the history
    _commit_unique(db)
    db.refresh(test)
    return _reads(db, [test])[0]


@router.delete("/{test_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_test(test_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    test = _owned_test(db, test_id, user)
    db.query(AgentTestRun).filter(AgentTestRun.test_id == test.id).delete(synchronize_session=False)  # SQLite does not cascade
    db.delete(test)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ runs

@router.post("/{test_id}/run", response_model=RunRead)
def run_test(test_id: uuid.UUID, db: DbDep, user: CurrentUser, token: BearerTokenDep, runner: TestRunnerDep, limiter: RateLimiterDep) -> RunRead:
    """Run this test now against the agent's current saved configuration. Always answers with the persisted result (passed, failed
    or error); an unavailable AI model or voice service is an `error` run with the reason, never a pass."""
    test = _owned_test(db, test_id, user)
    limiter.check_agent_test_run(str(user.id))
    run = runner.run(db, user, token, test)
    agent = db.get(Agent, run.agent_id) if run.agent_id else None
    return _run_read(run, test.name, agent.name if agent else None)


@router.get("/{test_id}/runs", response_model=RunList)
def list_runs(
    test_id: uuid.UUID, db: DbDep, user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0)] = 0,
) -> RunList:
    test = _owned_test(db, test_id, user)
    close_stale_runs(db, user.id)
    total = db.scalar(select(func.count()).select_from(AgentTestRun).where(AgentTestRun.test_id == test.id)) or 0
    runs = db.scalars(select(AgentTestRun).where(AgentTestRun.test_id == test.id).order_by(AgentTestRun.created_at.desc()).limit(limit).offset(offset)).all()
    agent = db.get(Agent, test.agent_id)
    return RunList(items=[_run_read(r, test.name, agent.name if agent else None) for r in runs], total=total, limit=limit, offset=offset)
