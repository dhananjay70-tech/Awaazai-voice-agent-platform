"""Conversation history. Every query is scoped to the signed-in user, so other users' conversations answer 404.

The voice service writes through these same endpoints with the signed-in user's OWN bearer token (the one it already holds
for knowledge and tools). The owner is therefore always taken from the verified token and never from the request body, so
the voice service cannot write a record that belongs to somebody else.
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import String, case, cast, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.dependencies import CurrentUser, DbDep, SettingsDep
from app.core.errors import ConversationClosedError, ConversationFullError, InvalidConversationTransitionError, NotFoundError
from app.models.agent import Agent
from app.models.conversation import FINAL_STATUSES, OUTCOMES, STATUSES, Conversation, ConversationMessage
from app.models.user import User
from app.models.workflow import WorkflowExecution
from app.schemas.conversation import (
    ConversationDetail, ConversationList, ConversationRead, ConversationRegister, ConversationStats, FinalizeRequest, MessageCreate,
    MessageRead, MessageWriteResult, SummaryRequest, ToolCallRead, WorkflowRunRead,
)
from app.services.conversations import aware, close_stale

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _owned(db: Session, conversation_id: uuid.UUID, user: User) -> Conversation:
    conversation = db.scalar(select(Conversation).where(Conversation.id == conversation_id, Conversation.owner_id == user.id))
    if conversation is None:
        raise NotFoundError("Conversation not found")
    return conversation


def _messages(db: Session, conversation: Conversation) -> list[ConversationMessage]:
    return list(db.scalars(
        select(ConversationMessage).where(ConversationMessage.conversation_id == conversation.id).order_by(ConversationMessage.sequence_number)
    ))


# ------------------------------------------------------------------ register / write (used by the voice service)

@router.post("", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
def register_conversation(payload: ConversationRegister, response: Response, db: DbDep, user: CurrentUser) -> Conversation:
    """Register a voice session as a conversation. Registering the same session again returns the same conversation (200)."""
    existing = db.scalar(select(Conversation).where(Conversation.owner_id == user.id, Conversation.session_id == payload.session_id))
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return existing
    agent = None
    if payload.agent_id is not None:
        agent = db.scalar(select(Agent).where(Agent.id == payload.agent_id, Agent.owner_id == user.id))
        if agent is None:
            raise NotFoundError("Agent not found")
    conversation = Conversation(
        owner_id=user.id, agent_id=agent.id if agent else None, agent_name=agent.name if agent else None,
        session_id=payload.session_id, status="in_progress", started_at=payload.started_at or datetime.now(UTC),
        message_count=0, meta=payload.metadata,
    )
    db.add(conversation)
    try:
        db.commit()
    except IntegrityError:  # two registrations raced: the other one won
        db.rollback()
        response.status_code = status.HTTP_200_OK
        return db.scalar(select(Conversation).where(Conversation.owner_id == user.id, Conversation.session_id == payload.session_id))
    db.refresh(conversation)
    return conversation


@router.post("/{conversation_id}/messages", response_model=MessageWriteResult, status_code=status.HTTP_201_CREATED)
def add_message(conversation_id: uuid.UUID, payload: MessageCreate, response: Response, db: DbDep, user: CurrentUser, settings: SettingsDep) -> MessageWriteResult:
    """Save one message. Idempotent on `client_key`: sending the same key again returns the saved message (200), never a copy."""
    conversation = _owned(db, conversation_id, user)

    def saved() -> ConversationMessage | None:
        return db.scalar(select(ConversationMessage).where(
            ConversationMessage.conversation_id == conversation.id, ConversationMessage.client_key == payload.client_key))

    existing = saved()
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return MessageWriteResult(message=MessageRead.model_validate(existing), duplicate=True)
    if conversation.status in FINAL_STATUSES:
        raise ConversationClosedError()
    if conversation.message_count >= settings.conversations_max_messages:
        raise ConversationFullError()
    for attempt in (1, 2):
        last = db.scalar(select(func.max(ConversationMessage.sequence_number)).where(ConversationMessage.conversation_id == conversation.id))
        message = ConversationMessage(
            conversation_id=conversation.id, sequence_number=(last or 0) + 1, client_key=payload.client_key, role=payload.role,
            content=payload.content, timestamp=payload.timestamp or datetime.now(UTC), message_type=payload.message_type, meta=payload.metadata,
        )
        db.add(message)
        conversation.message_count = message.sequence_number
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            existing = saved()
            if existing is not None:  # the same key raced in: that one is the saved copy
                response.status_code = status.HTTP_200_OK
                return MessageWriteResult(message=MessageRead.model_validate(existing), duplicate=True)
            if attempt == 2:
                raise
            conversation = _owned(db, conversation_id, user)
    db.refresh(message)
    return MessageWriteResult(message=MessageRead.model_validate(message), duplicate=False)


@router.post("/{conversation_id}/finalize", response_model=ConversationRead)
def finalize_conversation(conversation_id: uuid.UUID, payload: FinalizeRequest, db: DbDep, user: CurrentUser) -> Conversation:
    """End a conversation: in_progress -> completed | failed | cancelled. Repeating the same final status is harmless;
    changing an ended conversation to a different status is refused."""
    conversation = _owned(db, conversation_id, user)
    if conversation.status in FINAL_STATUSES:
        if conversation.status == payload.status:
            return conversation
        raise InvalidConversationTransitionError()
    started = aware(conversation.started_at)
    ended = max(aware(payload.ended_at) if payload.ended_at else datetime.now(UTC), started)
    conversation.status = payload.status
    conversation.ended_at = ended
    conversation.duration_seconds = int((ended - started).total_seconds())
    conversation.error_code = payload.error_code if payload.status == "failed" else None
    if payload.metadata:
        conversation.meta = {**(conversation.meta or {}), **payload.metadata}
    db.commit()
    db.refresh(conversation)
    return conversation


@router.put("/{conversation_id}/summary", response_model=ConversationRead)
def set_summary(conversation_id: uuid.UUID, payload: SummaryRequest, db: DbDep, user: CurrentUser) -> Conversation:
    """Store the generated summary (kept apart from the transcript) and, only when the transcript showed one, the outcome."""
    conversation = _owned(db, conversation_id, user)
    conversation.summary = payload.summary.strip()
    if payload.outcome is not None:
        conversation.outcome = payload.outcome
    db.commit()
    db.refresh(conversation)
    return conversation


# ------------------------------------------------------------------ read

SortKey = Literal["recent", "oldest", "duration"]


@router.get("", response_model=ConversationList)
def list_conversations(
    db: DbDep, user: CurrentUser, settings: SettingsDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    agent_id: uuid.UUID | None = None,
    status_filter: Annotated[Literal["in_progress", "completed", "failed", "cancelled"] | None, Query(alias="status")] = None,
    outcome: Annotated[Literal["resolved", "unresolved", "escalated", "abandoned", "none"] | None, Query()] = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    sort: SortKey = "recent",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ConversationList:
    close_stale(db, user.id, settings.conversations_stale_after_seconds)
    where = [Conversation.owner_id == user.id]
    if q and q.strip():
        term = q.strip().lower().replace("%", r"\%").replace("_", r"\_")
        bare = term.replace("-", "")
        where.append(or_(
            func.lower(func.coalesce(Conversation.agent_name, "")).like(f"%{term}%", escape="\\"),
            func.lower(Conversation.session_id).like(f"%{term}%", escape="\\"),
            func.replace(func.lower(cast(Conversation.id, String)), "-", "").like(f"{bare}%", escape="\\"),
        ))
    if agent_id is not None:
        where.append(Conversation.agent_id == agent_id)
    if status_filter:
        where.append(Conversation.status == status_filter)
    if outcome == "none":
        where.append(Conversation.outcome.is_(None))
    elif outcome:
        where.append(Conversation.outcome == outcome)
    if date_from is not None:
        where.append(Conversation.started_at >= aware(date_from))
    if date_to is not None:
        where.append(Conversation.started_at <= aware(date_to))
    order = {
        "recent": [Conversation.started_at.desc(), Conversation.id],
        "oldest": [Conversation.started_at.asc(), Conversation.id],
        "duration": [case((Conversation.duration_seconds.is_(None), 1), else_=0), Conversation.duration_seconds.desc(), Conversation.started_at.desc()],
    }[sort]
    total = db.scalar(select(func.count()).select_from(Conversation).where(*where)) or 0
    items = db.scalars(select(Conversation).where(*where).order_by(*order).limit(limit).offset(offset)).all()
    return ConversationList(items=[ConversationRead.model_validate(c) for c in items], total=total, limit=limit, offset=offset)


@router.get("/stats", response_model=ConversationStats)
def conversation_stats(db: DbDep, user: CurrentUser, settings: SettingsDep) -> ConversationStats:
    close_stale(db, user.id, settings.conversations_stale_after_seconds)
    mine = Conversation.owner_id == user.id
    by_status = {s: 0 for s in STATUSES}
    for name, count in db.execute(select(Conversation.status, func.count()).where(mine).group_by(Conversation.status)):
        by_status[name] = count
    by_outcome = {o: 0 for o in OUTCOMES}
    for name, count in db.execute(select(Conversation.outcome, func.count()).where(mine, Conversation.outcome.is_not(None)).group_by(Conversation.outcome)):
        by_outcome[name] = count
    messages = db.scalar(select(func.coalesce(func.sum(Conversation.message_count), 0)).where(mine)) or 0
    average = db.scalar(select(func.avg(Conversation.duration_seconds)).where(mine, Conversation.duration_seconds.is_not(None)))
    return ConversationStats(
        total=sum(by_status.values()), by_status=by_status, by_outcome=by_outcome, total_messages=int(messages),
        average_duration_seconds=None if average is None else round(float(average), 1),
    )


@router.get("/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: uuid.UUID, db: DbDep, user: CurrentUser, settings: SettingsDep) -> ConversationDetail:
    close_stale(db, user.id, settings.conversations_stale_after_seconds)
    conversation = _owned(db, conversation_id, user)
    messages = _messages(db, conversation)
    tool_calls = [
        ToolCallRead(message_sequence=m.sequence_number, name=str(t.get("name", ""))[:64], status=str(t.get("status", ""))[:24])
        for m in messages if m.role == "assistant" for t in (m.meta or {}).get("tools", {}).get("calls", []) if isinstance(t, dict)
    ]
    runs = db.scalars(
        select(WorkflowExecution).where(WorkflowExecution.owner_id == user.id, WorkflowExecution.session_id == conversation.session_id)
        .order_by(WorkflowExecution.started_at)
    ).all()
    return ConversationDetail(
        **ConversationRead.model_validate(conversation).model_dump(),
        messages=[MessageRead.model_validate(m) for m in messages],
        tool_calls=tool_calls,
        workflow_runs=[
            WorkflowRunRead(id=r.id, workflow_name=r.workflow_name, trigger=r.trigger, status=r.status, started_at=r.started_at,
                            duration_ms=r.duration_ms, error_code=r.error_code)
            for r in runs
        ],
    )


@router.get("/{conversation_id}/export")
def export_conversation(conversation_id: uuid.UUID, db: DbDep, user: CurrentUser, fmt: Annotated[Literal["json", "txt"], Query(alias="format")] = "json") -> Response:
    """The transcript as a downloadable JSON or TXT file. Only saved messages are exported."""
    conversation = _owned(db, conversation_id, user)
    messages = _messages(db, conversation)
    short = str(conversation.id)[:8]
    if fmt == "json":
        body = json.dumps(
            {
                "conversation": ConversationRead.model_validate(conversation).model_dump(mode="json"),
                "messages": [MessageRead.model_validate(m).model_dump(mode="json") for m in messages],
            },
            ensure_ascii=False, indent=2,
        )
        media = "application/json"
    else:
        head = [
            f"Conversation {conversation.id}", f"Agent: {conversation.agent_name or '-'}", f"Status: {conversation.status}",
            f"Started: {aware(conversation.started_at).isoformat()}", f"Ended: {aware(conversation.ended_at).isoformat() if conversation.ended_at else '-'}", "",
        ]
        lines = [f"[{aware(m.timestamp).isoformat(timespec='seconds')}] {'User' if m.role == 'user' else 'Assistant'}: {m.content}" for m in messages]
        body = "\n".join(head + lines) + "\n"
        media = "text/plain"
    return Response(
        content=body.encode("utf-8"), media_type=f"{media}; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="conversation-{short}.{fmt}"', "Cache-Control": "no-store"},
    )


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(conversation_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    """Permanently delete a conversation and its messages (the user's right to erase a transcript)."""
    conversation = _owned(db, conversation_id, user)
    db.query(ConversationMessage).filter(ConversationMessage.conversation_id == conversation.id).delete(synchronize_session=False)
    db.delete(conversation)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
