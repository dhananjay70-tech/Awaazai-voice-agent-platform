"""Turn a stored source into searchable chunks: (fetch) -> chunk -> embed -> replace chunks -> mark ready.

Runs in a background task with its OWN database session. The status moves queued -> processing -> ready | failed,
and a failure stores only a safe message for the user (never a stack trace, provider text or a secret).
"""

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, InvalidFileError, SourceBusyError
from app.db.session import Database
from app.models.knowledge import KnowledgeChunk, KnowledgeSource
from app.services.knowledge.chunking import normalize_text, split_with_sections
from app.services.knowledge.embeddings import EmbeddingProvider
from app.services.knowledge.extract import html_to_text
from app.services.knowledge.safe_fetch import SafeFetcher

logger = logging.getLogger(__name__)

STALE_PROCESSING = timedelta(minutes=10)  # a "processing" source older than this was lost (e.g. server restart)
GENERIC_FAILURE = "Processing failed unexpectedly. Please try again."


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)  # SQLite returns naive datetimes


def claim_for_processing(db: Session, source: KnowledgeSource) -> None:
    """Mark a source queued for (re)processing, unless a run is genuinely in progress. Caller commits."""
    if source.status == "processing" and _aware(source.updated_at) > _now() - STALE_PROCESSING:
        raise SourceBusyError()
    source.status = "queued"
    source.error_message = None


class Ingestor:
    def __init__(self, database: Database, embedder: EmbeddingProvider, settings: Settings, fetcher: SafeFetcher) -> None:
        self._database = database
        self._embedder = embedder
        self._settings = settings
        self._fetcher = fetcher

    def process(self, source_id: uuid.UUID) -> None:
        """Process one source to completion. Never raises: every outcome is recorded on the source."""
        try:
            with self._database.open_session() as db:
                self._process(db, source_id)
        except Exception:  # noqa: BLE001 - last resort, e.g. the database vanished mid-way
            logger.exception("Knowledge ingestion crashed")

    # ------------------------------------------------------------------ internals

    def _process(self, db: Session, source_id: uuid.UUID) -> None:
        # Atomically take the source: only one worker can move it queued -> processing.
        claimed = db.execute(
            update(KnowledgeSource)
            .where(KnowledgeSource.id == source_id, KnowledgeSource.status == "queued")
            .values(status="processing", error_message=None)
        )
        db.commit()
        if claimed.rowcount != 1:
            return  # deleted, or already being processed elsewhere
        source = db.get(KnowledgeSource, source_id)
        if source is None:
            return
        try:
            text = self._load_text(source)
            sectioned = split_with_sections(text, self._settings.knowledge_chunk_size, self._settings.knowledge_chunk_overlap)
            chunks = [chunk for chunk, _ in sectioned]
            sections = [section for _, section in sectioned]
            if not chunks:
                raise InvalidFileError("There was no text to index.")
            if len(chunks) > self._settings.knowledge_max_chunks_per_source:
                raise InvalidFileError(
                    f"This source is too large to index ({len(chunks):,} sections; "
                    f"the limit is {self._settings.knowledge_max_chunks_per_source:,})."
                )
            # The heading is embedded with the text (so "Awards" questions find the awards section) but stored separately.
            to_embed = [f"{section}\n{chunk}" if section else chunk for chunk, section in sectioned]
            vectors = self._embedder.embed_documents(to_embed)  # before touching the old chunks: a failure keeps them
            self._store(db, source, text, chunks, vectors, sections)
            # Counts only: lets an operator see that the whole document was read and every chunk was embedded.
            logger.info(
                "knowledge indexed: source=%s kind=%s text_chars=%d chunks=%d vectors=%d dims=%d",
                source.id, source.kind, len(text), len(chunks), len(vectors), len(vectors[0]) if vectors else 0,
            )
        except AppError as exc:
            self._fail(db, source_id, exc.message)
        except Exception as exc:  # noqa: BLE001
            logger.error("Knowledge ingestion failed: %s", type(exc).__name__)
            self._fail(db, source_id, GENERIC_FAILURE)

    def _load_text(self, source: KnowledgeSource) -> str:
        if source.kind == "website":
            page = self._fetcher.fetch(source.url or "")
            if page.content_type == "text/plain":
                title, text = "", normalize_text(page.body)[: self._settings.knowledge_max_text_chars]
                if not text:
                    raise InvalidFileError("The page contains no text.")
            else:
                title, text = html_to_text(page.body, self._settings.knowledge_max_text_chars)
            source.content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            source.size_bytes = page.size_bytes
            source.content_type = page.content_type
            if title and source.name == source.url:
                source.name = title[:255]  # a readable name instead of the raw URL, unless the user chose one
            source.content_text = text
            return text
        if not source.content_text:
            raise InvalidFileError("The stored text for this file is missing. Upload it again.")
        return source.content_text

    def _store(
        self, db: Session, source: KnowledgeSource, text: str, chunks: list[str], vectors: list[list[float]], sections: list[str | None]
    ) -> None:
        db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == source.id))
        db.add_all(
            KnowledgeChunk(
                source_id=source.id, owner_id=source.owner_id, chunk_index=index, content=chunk, embedding=vector, section=section
            )
            for index, (chunk, vector, section) in enumerate(zip(chunks, vectors, sections, strict=True))
        )
        source.status = "ready"
        source.error_message = None
        source.char_count = len(text)
        source.chunk_count = len(chunks)
        source.processed_at = _now()
        db.commit()

    def _fail(self, db: Session, source_id: uuid.UUID, message: str) -> None:
        db.rollback()
        db.execute(
            update(KnowledgeSource)
            .where(KnowledgeSource.id == source_id)
            .values(status="failed", error_message=message[:500])
        )
        db.commit()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def count_user_sources(db: Session, owner_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(KnowledgeSource).where(KnowledgeSource.owner_id == owner_id)) or 0
