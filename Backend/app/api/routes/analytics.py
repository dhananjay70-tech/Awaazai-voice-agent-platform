"""Analytics endpoints. Read-only, owner-scoped, aggregated in SQL (see app/services/analytics.py).

Common query parameters: `range` = 24h | 7d | 30d | 90d | custom (custom needs `date_from` and `date_to`, UTC unless an offset is
given, at most ANALYTICS_MAX_RANGE_DAYS long); `agent_id` limits to one of your agents.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.dependencies import CurrentUser, DbDep, SettingsDep
from app.core.errors import AppError, NotFoundError
from app.models.agent import Agent
from app.services import analytics

router = APIRouter(prefix="/analytics", tags=["analytics"])


class InvalidRangeError(AppError):
    status_code = 422
    code = "invalid_range"
    message = "That date range is not valid."


def _range(settings, preset, date_from, date_to) -> analytics.Range:
    try:
        return analytics.make_range(preset, date_from, date_to, settings.analytics_max_range_days)
    except ValueError as exc:
        raise InvalidRangeError(str(exc)) from None


Preset = Annotated[Literal["24h", "7d", "30d", "90d", "custom"], Query(alias="range")]


def _agent_filter(db, user, agent_id: uuid.UUID | None) -> uuid.UUID | None:
    if agent_id is not None and db.scalar(select(Agent.id).where(Agent.id == agent_id, Agent.owner_id == user.id)) is None:
        raise NotFoundError("Agent not found")
    return agent_id


@router.get("/overview")
def overview(db: DbDep, user: CurrentUser, settings: SettingsDep, preset: Preset = "7d", date_from: datetime | None = None, date_to: datetime | None = None) -> dict[str, Any]:
    return analytics.overview(db, user, _range(settings, preset, date_from, date_to))


@router.get("/activity")
def activity(db: DbDep, user: CurrentUser, settings: SettingsDep, preset: Preset = "7d", date_from: datetime | None = None, date_to: datetime | None = None, agent_id: uuid.UUID | None = None) -> dict[str, Any]:
    return analytics.activity(db, user, _range(settings, preset, date_from, date_to), _agent_filter(db, user, agent_id))


@router.get("/tests")
def tests(db: DbDep, user: CurrentUser, settings: SettingsDep, preset: Preset = "7d", date_from: datetime | None = None, date_to: datetime | None = None, agent_id: uuid.UUID | None = None) -> dict[str, Any]:
    return analytics.tests_report(db, user, _range(settings, preset, date_from, date_to), _agent_filter(db, user, agent_id))


@router.get("/tools")
def tools(db: DbDep, user: CurrentUser, settings: SettingsDep, preset: Preset = "7d", date_from: datetime | None = None, date_to: datetime | None = None, agent_id: uuid.UUID | None = None) -> dict[str, Any]:
    return analytics.tools_report(db, user, _range(settings, preset, date_from, date_to), _agent_filter(db, user, agent_id))


@router.get("/agents/{agent_id}")
def agent_detail(agent_id: uuid.UUID, db: DbDep, user: CurrentUser, settings: SettingsDep, preset: Preset = "7d", date_from: datetime | None = None, date_to: datetime | None = None) -> dict[str, Any]:
    agent = db.scalar(select(Agent).where(Agent.id == agent_id, Agent.owner_id == user.id))
    if agent is None:
        raise NotFoundError("Agent not found")
    return analytics.agent_report(db, user, agent, _range(settings, preset, date_from, date_to))
