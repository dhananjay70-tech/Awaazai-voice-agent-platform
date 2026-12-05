"""Analytics over data AwaazAI really stores: agents, conversations (history), test runs and tool executions.

Rules: every query filters on the owner; all aggregation happens in SQL (GROUP BY), never by loading rows and counting in Python;
all time handling is UTC (buckets are UTC hours or days); a metric with no underlying data is reported as unavailable with the
reason, never as zero or an estimate. Per-agent and per-day breakdowns come from one grouped query each (no per-row lookups).
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.models.agent import Agent
from app.models.agent_test import AgentTest, AgentTestRun
from app.models.conversation import Conversation
from app.models.tool import ToolExecution
from app.models.user import User

PRESETS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30), "90d": timedelta(days=90)}
TOP_N = 10


@dataclass(frozen=True)
class Range:
    start: datetime
    end: datetime
    bucket: str  # "hour" | "day"

    def describe(self) -> dict[str, Any]:
        return {"from": self.start.isoformat(), "to": self.end.isoformat(), "bucket": self.bucket, "timezone": "UTC"}


def make_range(preset: str, date_from: datetime | None, date_to: datetime | None, max_days: int) -> Range:
    now = datetime.now(UTC)
    if preset == "custom":
        if date_from is None or date_to is None:
            raise ValueError("A custom range needs both a start and an end date.")
        start = date_from if date_from.tzinfo else date_from.replace(tzinfo=UTC)
        end = date_to if date_to.tzinfo else date_to.replace(tzinfo=UTC)
        if end <= start:
            raise ValueError("The end of the range must be after its start.")
        if end - start > timedelta(days=max_days):
            raise ValueError(f"A range can cover at most {max_days} days.")
        if end > now:
            end = now if now > start else end
    else:
        end, start = now, now - PRESETS[preset]
    return Range(start, end, "hour" if end - start <= timedelta(days=2) else "day")


def _bucket(db: Session, column, unit: str):
    if db.get_bind().dialect.name == "postgresql":
        return func.date_trunc(unit, func.timezone("UTC", column))  # timezone('UTC', timestamptz) = naive UTC wall time
    return func.strftime("%Y-%m-%d %H:00:00" if unit == "hour" else "%Y-%m-%d 00:00:00", column)


def _as_utc(value) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _floor(moment: datetime, unit: str) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0) if unit == "hour" else moment.replace(hour=0, minute=0, second=0, microsecond=0)


def metric(value, available: bool = True, reason: str | None = None) -> dict[str, Any]:
    return {"value": value if available else None, "available": available, "reason": None if available else reason}


# ------------------------------------------------------------------ filtered selects

def _conv(user: User, rng: Range, agent_id: uuid.UUID | None) -> list:
    where = [Conversation.owner_id == user.id, Conversation.started_at >= rng.start, Conversation.started_at <= rng.end]
    return where + ([Conversation.agent_id == agent_id] if agent_id else [])


def _runs(user: User, rng: Range, agent_id: uuid.UUID | None) -> list:
    where = [AgentTestRun.owner_id == user.id, AgentTestRun.status != "running", AgentTestRun.created_at >= rng.start, AgentTestRun.created_at <= rng.end]
    return where + ([AgentTestRun.agent_id == agent_id] if agent_id else [])


def _tools(user: User, rng: Range, agent_id: uuid.UUID | None) -> list:
    where = [ToolExecution.owner_id == user.id, ToolExecution.created_at >= rng.start, ToolExecution.created_at <= rng.end]
    return where + ([ToolExecution.agent_id == agent_id] if agent_id else [])


def _rate(num: int, den: int, none_reason: str) -> dict[str, Any]:
    return metric(round(num / den, 4) if den else None, den > 0, none_reason)


# ------------------------------------------------------------------ blocks

def conversation_block(db: Session, user: User, rng: Range, agent_id: uuid.UUID | None) -> dict[str, Any]:
    where = _conv(user, rng, agent_id)
    total, messages, timed, avg, total_secs = db.execute(
        select(
            func.count(), func.coalesce(func.sum(Conversation.message_count), 0), func.count(Conversation.duration_seconds),
            func.avg(Conversation.duration_seconds), func.coalesce(func.sum(Conversation.duration_seconds), 0),
        ).where(*where)
    ).one()
    by_status = {s: 0 for s in ("in_progress", "completed", "failed", "cancelled")}
    by_status.update(dict(db.execute(select(Conversation.status, func.count()).where(*where).group_by(Conversation.status)).all()))
    no_duration = "No finished conversation with a measured duration in this period."
    return {
        "count": metric(total), "messages": metric(int(messages)), "by_status": by_status,
        "avg_duration_seconds": metric(round(float(avg), 1) if avg is not None else None, timed > 0, no_duration),
        "total_duration_seconds": metric(int(total_secs), timed > 0, no_duration), "with_duration": timed,
    }


def test_block(db: Session, user: User, rng: Range, agent_id: uuid.UUID | None) -> dict[str, Any]:
    where = _runs(user, rng, agent_id)
    dist = {s: 0 for s in ("passed", "failed", "error")}
    dist.update(dict(db.execute(select(AgentTestRun.status, func.count()).where(*where).group_by(AgentTestRun.status)).all()))
    executed = sum(dist.values())
    avg_ms = db.scalar(select(func.avg(AgentTestRun.duration_ms)).where(*where, AgentTestRun.duration_ms.is_not(None)))
    defined = db.scalar(select(func.count()).select_from(AgentTest).where(AgentTest.owner_id == user.id, *([AgentTest.agent_id == agent_id] if agent_id else []))) or 0
    return {
        "executed": metric(executed), "distribution": dist, "defined": defined,
        # Errors count against the rate: a test that could not be evaluated did not pass.
        "pass_rate": _rate(dist["passed"], executed, "No tests have been run in this period."),
        "avg_duration_ms": metric(round(float(avg_ms)) if avg_ms is not None else None, avg_ms is not None, "No completed test runs in this period."),
    }


def tool_block(db: Session, user: User, rng: Range, agent_id: uuid.UUID | None) -> dict[str, Any]:
    where = _tools(user, rng, agent_id)
    dist = {s: 0 for s in ("success", "error", "confirmation_required")}
    dist.update(dict(db.execute(select(ToolExecution.status, func.count()).where(*where).group_by(ToolExecution.status)).all()))
    by_source = dict(db.execute(select(ToolExecution.source, func.count()).where(*where).group_by(ToolExecution.source)).all())
    decided = dist["success"] + dist["error"]  # "needs confirmation" is a pause, not an outcome
    return {
        "executions": metric(sum(dist.values())), "distribution": dist, "by_source": by_source,
        "success_rate": _rate(dist["success"], decided, "No completed tool executions in this period."),
    }


def agents_block(db: Session, user: User, rng: Range) -> dict[str, Any]:
    total, active = db.execute(select(func.count(), func.count(case((Agent.is_active.is_(True), 1)))).where(Agent.owner_id == user.id)).one()
    return {"total": metric(total), "active": metric(active)}


def per_agent(db: Session, user: User, rng: Range) -> list[dict[str, Any]]:
    """Activity per agent from three grouped queries; the busiest TOP_N agents by conversations, then tests and tool calls."""
    rows: dict[uuid.UUID | None, dict[str, int]] = {}

    def slot(agent_id):
        return rows.setdefault(agent_id, {"conversations": 0, "messages": 0, "test_runs": 0, "test_passed": 0, "tool_calls": 0})

    for agent_id, n, msgs in db.execute(select(Conversation.agent_id, func.count(), func.coalesce(func.sum(Conversation.message_count), 0)).where(*_conv(user, rng, None)).group_by(Conversation.agent_id)):
        slot(agent_id).update(conversations=n, messages=int(msgs))
    for agent_id, n, ok in db.execute(select(AgentTestRun.agent_id, func.count(), func.count(case((AgentTestRun.status == "passed", 1)))).where(*_runs(user, rng, None)).group_by(AgentTestRun.agent_id)):
        slot(agent_id).update(test_runs=n, test_passed=ok)
    for agent_id, n in db.execute(select(ToolExecution.agent_id, func.count()).where(*_tools(user, rng, None), ToolExecution.source == "agent", ToolExecution.status.in_(("success", "error"))).group_by(ToolExecution.agent_id)):
        slot(agent_id)["tool_calls"] = n
    names = dict(db.execute(select(Agent.id, Agent.name).where(Agent.owner_id == user.id, Agent.id.in_([k for k in rows if k]))).all()) if any(rows) else {}
    out = [{"agent_id": str(k) if k else None, "name": names.get(k) or "No agent (deleted or not recorded)", **v} for k, v in rows.items()]
    out.sort(key=lambda r: (-r["conversations"], -r["test_runs"], -r["tool_calls"], r["name"]))
    return out[:TOP_N]


def overview(db: Session, user: User, rng: Range) -> dict[str, Any]:
    agents, convs, tests, tools = agents_block(db, user, rng), conversation_block(db, user, rng, None), test_block(db, user, rng, None), tool_block(db, user, rng, None)
    return {
        "range": rng.describe(),
        "kpis": {
            "agents_total": agents["total"], "agents_active": agents["active"], "conversations": convs["count"], "messages": convs["messages"],
            "avg_duration_seconds": convs["avg_duration_seconds"], "total_duration_seconds": convs["total_duration_seconds"],
            "tests_executed": tests["executed"], "test_pass_rate": tests["pass_rate"], "tool_executions": tools["executions"], "tool_success_rate": tools["success_rate"],
        },
        "conversations": convs, "tests": tests, "tools": tools, "agents": per_agent(db, user, rng),
    }


def activity(db: Session, user: User, rng: Range, agent_id: uuid.UUID | None) -> dict[str, Any]:
    """Zero-filled series by UTC hour/day. Messages are counted on the day their conversation STARTED."""
    points: dict[datetime, dict[str, int]] = {}
    t = _floor(rng.start, rng.bucket)
    step = timedelta(hours=1) if rng.bucket == "hour" else timedelta(days=1)
    while t <= rng.end:
        points[t] = {"conversations": 0, "messages": 0, "test_runs": 0, "test_passed": 0, "test_failed": 0, "test_error": 0, "tool_calls": 0, "tool_success": 0, "tool_error": 0}
        t += step

    def put(key, field, value):
        p = points.get(_floor(_as_utc(key), rng.bucket))
        if p is not None:
            p[field] += int(value)

    b = _bucket(db, Conversation.started_at, rng.bucket)
    for key, n, msgs in db.execute(select(b, func.count(), func.coalesce(func.sum(Conversation.message_count), 0)).where(*_conv(user, rng, agent_id)).group_by(b)):
        put(key, "conversations", n)
        put(key, "messages", msgs)
    b = _bucket(db, AgentTestRun.created_at, rng.bucket)
    for key, status, n in db.execute(select(b, AgentTestRun.status, func.count()).where(*_runs(user, rng, agent_id)).group_by(b, AgentTestRun.status)):
        put(key, "test_runs", n)
        put(key, f"test_{status}", n)
    b = _bucket(db, ToolExecution.created_at, rng.bucket)
    for key, status, n in db.execute(select(b, ToolExecution.status, func.count()).where(*_tools(user, rng, agent_id)).group_by(b, ToolExecution.status)):
        if status in ("success", "error"):
            put(key, "tool_calls", n)
            put(key, f"tool_{status}", n)
    return {"range": rng.describe(), "series": [{"t": t.isoformat(), **v} for t, v in sorted(points.items())]}


def tests_report(db: Session, user: User, rng: Range, agent_id: uuid.UUID | None) -> dict[str, Any]:
    block = test_block(db, user, rng, agent_id)
    failures = db.execute(
        select(AgentTestRun.id, AgentTestRun.status, AgentTestRun.error_code, AgentTestRun.created_at, AgentTest.name, Agent.name)
        .join(AgentTest, AgentTest.id == AgentTestRun.test_id).outerjoin(Agent, Agent.id == AgentTestRun.agent_id)
        .where(*_runs(user, rng, agent_id), AgentTestRun.status.in_(("failed", "error"))).order_by(AgentTestRun.created_at.desc()).limit(TOP_N)
    ).all()
    by_agent = db.execute(
        select(AgentTestRun.agent_id, Agent.name, func.count(), func.count(case((AgentTestRun.status == "passed", 1))))
        .outerjoin(Agent, Agent.id == AgentTestRun.agent_id).where(*_runs(user, rng, agent_id)).group_by(AgentTestRun.agent_id, Agent.name).order_by(func.count().desc()).limit(TOP_N)
    ).all()
    return {
        "range": rng.describe(), **block,
        "by_agent": [{"agent_id": str(a) if a else None, "name": n or "Deleted agent", "runs": c, "passed": p, "pass_rate": round(p / c, 4)} for a, n, c, p in by_agent],
        "recent_failures": [{"run_id": str(r), "status": s, "error_code": e, "at": at.isoformat(), "test": t, "agent": a} for r, s, e, at, t, a in failures],
    }


def tools_report(db: Session, user: User, rng: Range, agent_id: uuid.UUID | None) -> dict[str, Any]:
    block = tool_block(db, user, rng, agent_id)
    where = _tools(user, rng, agent_id)
    by_tool = db.execute(
        select(ToolExecution.tool_name, func.count(), func.count(case((ToolExecution.status == "success", 1))), func.count(case((ToolExecution.status == "error", 1))))
        .where(*where).group_by(ToolExecution.tool_name).order_by(func.count().desc(), ToolExecution.tool_name).limit(TOP_N)
    ).all()
    errors = db.execute(
        select(ToolExecution.id, ToolExecution.tool_name, ToolExecution.error_code, ToolExecution.created_at, ToolExecution.source, Agent.name)
        .outerjoin(Agent, Agent.id == ToolExecution.agent_id).where(*where, ToolExecution.status == "error").order_by(ToolExecution.created_at.desc()).limit(TOP_N)
    ).all()
    return {
        "range": rng.describe(), **block,
        "by_tool": [{"tool": n, "total": t, "success": s, "error": e} for n, t, s, e in by_tool],
        "recent_errors": [{"id": str(i), "tool": n, "error_code": c, "at": at.isoformat(), "source": src, "agent": a} for i, n, c, at, src, a in errors],
    }


def agent_report(db: Session, user: User, agent: Agent, rng: Range) -> dict[str, Any]:
    convs, tests, tools = conversation_block(db, user, rng, agent.id), test_block(db, user, rng, agent.id), tool_block(db, user, rng, agent.id)
    bad_convs = db.execute(
        select(Conversation.id, Conversation.status, Conversation.error_code, Conversation.started_at)
        .where(*_conv(user, rng, agent.id), Conversation.status.in_(("failed", "cancelled"))).order_by(Conversation.started_at.desc()).limit(TOP_N)
    ).all()
    failures = tests_report(db, user, rng, agent.id)["recent_failures"]
    errors = tools_report(db, user, rng, agent.id)["recent_errors"]
    return {
        "range": rng.describe(), "agent": {"id": str(agent.id), "name": agent.name, "is_active": agent.is_active},
        "conversations": convs, "tests": tests, "tools": tools, "activity": activity(db, user, rng, agent.id)["series"],
        "recent_failures": {
            "conversations": [{"id": str(i), "status": s, "error_code": e, "at": at.isoformat()} for i, s, e, at in bad_convs],
            "test_runs": failures, "tool_errors": errors,
        },
    }
