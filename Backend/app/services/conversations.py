"""Housekeeping for conversation history: closing interrupted conversations and the retention policy."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.session import Database
from app.models.conversation import Conversation, ConversationMessage

logger = logging.getLogger(__name__)


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)  # SQLite hands back naive datetimes


def close_stale(db: Session, owner_id: uuid.UUID, stale_after_seconds: int) -> int:
    """Mark this user's conversations that stopped receiving writes long ago as interrupted (never as completed).

    A voice service that crashed or was restarted cannot report the end, so the record would otherwise stay "in progress"
    forever. The end time is the last write, so the duration is not inflated by the wait.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=stale_after_seconds)
    rows = db.scalars(
        select(Conversation).where(Conversation.owner_id == owner_id, Conversation.status == "in_progress", Conversation.updated_at < cutoff)
    ).all()
    for row in rows:
        row.status = "cancelled"
        row.error_code = "interrupted"
        row.ended_at = aware(row.updated_at)
        row.duration_seconds = max(0, int((row.ended_at - aware(row.started_at)).total_seconds()))
    if rows:
        db.commit()
    return len(rows)


def purge_expired(database: Database, retention_days: int) -> int:
    """Retention policy: delete whole conversations (messages included) that started more than `retention_days` ago.
    0 disables it. Returns how many conversations were deleted."""
    if retention_days <= 0 or not database.configured:
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    for db in database.session():
        ids = list(db.scalars(select(Conversation.id).where(Conversation.started_at < cutoff)))
        if not ids:
            return 0
        # Explicit message delete first: SQLite (tests) does not enforce ON DELETE CASCADE, PostgreSQL would.
        db.execute(delete(ConversationMessage).where(ConversationMessage.conversation_id.in_(ids)))
        db.execute(delete(Conversation).where(Conversation.id.in_(ids)))
        db.commit()
        logger.info("conversation retention: deleted %d conversations older than %d days", len(ids), retention_days)
        return len(ids)
    return 0
