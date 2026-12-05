"""Knowledge base API: sources (files / websites), their chunks, search, and attaching sources to agents.

Every query is scoped to the signed-in user. Another user's source or agent looks exactly like a missing one (404),
so ids cannot be probed. Processing (chunk + embed) runs after the response in a background task, and the source's
`status` (queued -> processing -> ready | failed) is what the UI polls.
"""

import logging
import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Form, Query, Response, UploadFile, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, load_only

from app.api.dependencies import (
    CurrentUser,
    DbDep,
    EmbedderDep,
    FetcherDep,
    IngestorDep,
    RateLimiterDep,
    SettingsDep,
)
from app.core.errors import (
    EmbeddingNotConfiguredError,
    FileTooLargeError,
    NotFoundError,
    SourceConflictError,
    SourceLimitError,
    UnsupportedFileError,
)
from app.models.agent import Agent
from app.models.knowledge import EMBEDDING_DIM, AgentKnowledgeSource, KnowledgeChunk, KnowledgeSource
from app.models.user import User
from app.schemas.knowledge import (
    ChunkRead,
    SearchHitRead,
    SearchRequest,
    SearchResponse,
    SourceDetail,
    SourceRead,
    WebsiteCreate,
)
from app.services.knowledge.evidence import refine
from app.services.knowledge.extract import ALLOWED_EXTENSIONS, clean_filename, extract_file_text, file_extension
from app.services.knowledge.ingest import claim_for_processing, count_user_sources, sha256
from app.services.knowledge.retrieval import attached_source_ids, search_chunks

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
agent_router = APIRouter(prefix="/agents/{agent_id}/knowledge", tags=["knowledge"])

PREVIEW_CHARS = 3000
READ_BLOCK = 1024 * 1024


# ------------------------------------------------------------------ helpers

def _owned_source(db: Session, source_id: uuid.UUID, user: User) -> KnowledgeSource:
    source = db.scalar(select(KnowledgeSource).where(KnowledgeSource.id == source_id, KnowledgeSource.owner_id == user.id))
    if source is None:
        raise NotFoundError("Knowledge source not found")
    return source


def _owned_agent(db: Session, agent_id: uuid.UUID, user: User) -> Agent:
    agent = db.scalar(select(Agent).where(Agent.id == agent_id, Agent.owner_id == user.id))
    if agent is None:
        raise NotFoundError("Agent not found")
    return agent


def _agent_ids_by_source(db: Session, source_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    result: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    if source_ids:
        rows = db.execute(
            select(AgentKnowledgeSource.source_id, AgentKnowledgeSource.agent_id).where(
                AgentKnowledgeSource.source_id.in_(list(source_ids))
            )
        )
        for source_id, agent_id in rows:
            result[source_id].append(agent_id)
    return result


def _to_read(db: Session, sources: Sequence[KnowledgeSource]) -> list[SourceRead]:
    agents = _agent_ids_by_source(db, [source.id for source in sources])
    out = []
    for source in sources:
        item = SourceRead.model_validate(source)
        item.agent_ids = agents.get(source.id, [])
        out.append(item)
    return out


def _require_embeddings(embedder) -> None:
    if not getattr(embedder, "configured", True):
        raise EmbeddingNotConfiguredError()


def _enforce_quota(db: Session, user: User, settings) -> None:
    if count_user_sources(db, user.id) >= settings.knowledge_max_sources_per_user:
        raise SourceLimitError()


def _read_limited(file: UploadFile, limit: int) -> bytes:
    """Read the upload in blocks and stop as soon as it exceeds `limit` (the size the client claims is not trusted)."""
    parts: list[bytes] = []
    total = 0
    while block := file.file.read(READ_BLOCK):
        total += len(block)
        if total > limit:
            raise FileTooLargeError(f"The file is too large. The limit is {limit // (1024 * 1024)} MB.")
        parts.append(block)
    return b"".join(parts)


# ------------------------------------------------------------------ setup status

@router.get("/status")
def knowledge_status(user: CurrentUser, embedder: EmbedderDep) -> dict:
    """Is the knowledge base usable? Lets the UI explain a missing GEMINI_API_KEY before anything is attempted."""
    configured = bool(getattr(embedder, "configured", True))
    return {
        "embeddings_configured": configured,
        "embedding_model": embedder.model if configured else None,
        "dimensions": EMBEDDING_DIM,
        "setup_hint": None if configured else EmbeddingNotConfiguredError.message,
    }


# ------------------------------------------------------------------ sources

@router.post("/sources/upload", response_model=SourceRead, status_code=status.HTTP_202_ACCEPTED)
def upload_source(
    file: UploadFile,
    background: BackgroundTasks,
    db: DbDep,
    user: CurrentUser,
    settings: SettingsDep,
    embedder: EmbedderDep,
    ingestor: IngestorDep,
    limiter: RateLimiterDep,
    agent_id: Annotated[uuid.UUID | None, Form()] = None,
) -> SourceRead:
    """Upload a PDF, TXT or CSV file. The text is extracted and validated now; indexing continues in the background."""
    _require_embeddings(embedder)
    limiter.check_knowledge_write(str(user.id))
    _enforce_quota(db, user, settings)
    agent = _owned_agent(db, agent_id, user) if agent_id else None

    filename = clean_filename(file.filename) or "upload"
    if file_extension(filename) not in ALLOWED_EXTENSIONS:
        raise UnsupportedFileError()
    data = _read_limited(file, settings.knowledge_max_upload_bytes)
    file_type, text = extract_file_text(
        filename, data, max_pdf_pages=settings.knowledge_max_pdf_pages, max_chars=settings.knowledge_max_text_chars
    )

    source = KnowledgeSource(
        owner_id=user.id,
        kind="file",
        name=filename,
        status="queued",
        filename=filename,
        content_type=ALLOWED_EXTENSIONS["." + file_type],
        size_bytes=len(data),
        content_hash=sha256(data),
        content_text=text,
        char_count=len(text),
    )
    db.add(source)
    db.flush()
    if agent is not None:
        db.add(AgentKnowledgeSource(agent_id=agent.id, source_id=source.id))
    db.commit()
    background.add_task(ingestor.process, source.id)
    return _to_read(db, [source])[0]


@router.post("/sources/website", response_model=SourceRead, status_code=status.HTTP_202_ACCEPTED)
def add_website(
    payload: WebsiteCreate,
    background: BackgroundTasks,
    db: DbDep,
    user: CurrentUser,
    settings: SettingsDep,
    embedder: EmbedderDep,
    ingestor: IngestorDep,
    fetcher: FetcherDep,
    limiter: RateLimiterDep,
) -> SourceRead:
    """Add a web page by URL. The address is checked now (public addresses only); fetching continues in the background."""
    _require_embeddings(embedder)
    limiter.check_knowledge_write(str(user.id))
    _enforce_quota(db, user, settings)
    agent = _owned_agent(db, payload.agent_id, user) if payload.agent_id else None

    target = fetcher.check(payload.url)  # raises UnsafeUrlError / WebsiteFetchError
    default_port = 443 if target.scheme == "https" else 80
    netloc = target.host if target.port == default_port else f"{target.host}:{target.port}"
    url = f"{target.scheme}://{netloc}{target.path_and_query}"
    if db.scalar(select(KnowledgeSource.id).where(KnowledgeSource.owner_id == user.id, KnowledgeSource.url == url)):
        raise SourceConflictError()

    source = KnowledgeSource(owner_id=user.id, kind="website", name=(payload.name or url)[:255], url=url, status="queued")
    db.add(source)
    db.flush()
    if agent is not None:
        db.add(AgentKnowledgeSource(agent_id=agent.id, source_id=source.id))
    db.commit()
    background.add_task(ingestor.process, source.id)
    return _to_read(db, [source])[0]


@router.get("/sources", response_model=list[SourceRead])
def list_sources(
    db: DbDep,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    agent_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[SourceRead]:
    """Your sources, newest first. `agent_id` keeps only the ones attached to that agent; `q` filters by name."""
    query = select(KnowledgeSource).where(KnowledgeSource.owner_id == user.id)
    if agent_id is not None:
        _owned_agent(db, agent_id, user)
        query = query.join(AgentKnowledgeSource, AgentKnowledgeSource.source_id == KnowledgeSource.id).where(
            AgentKnowledgeSource.agent_id == agent_id
        )
    if q and q.strip():
        pattern = "%" + q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(func.lower(KnowledgeSource.name).like(pattern, escape="\\"))
    sources = db.scalars(query.order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id).limit(limit).offset(offset))
    return _to_read(db, list(sources))


@router.get("/sources/{source_id}", response_model=SourceDetail)
def get_source(source_id: uuid.UUID, db: DbDep, user: CurrentUser) -> SourceDetail:
    source = _owned_source(db, source_id, user)
    detail = SourceDetail.model_validate(_to_read(db, [source])[0].model_dump())
    detail.preview = (source.content_text or "")[:PREVIEW_CHARS]
    return detail


@router.get("/sources/{source_id}/chunks", response_model=list[ChunkRead])
def list_chunks(
    source_id: uuid.UUID,
    db: DbDep,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[KnowledgeChunk]:
    source = _owned_source(db, source_id, user)
    return list(
        db.scalars(
            select(KnowledgeChunk)
            .options(load_only(KnowledgeChunk.id, KnowledgeChunk.chunk_index, KnowledgeChunk.content))  # not the vectors
            .where(KnowledgeChunk.source_id == source.id, KnowledgeChunk.owner_id == user.id)
            .order_by(KnowledgeChunk.chunk_index)
            .limit(limit)
            .offset(offset)
        )
    )


@router.post("/sources/{source_id}/reprocess", response_model=SourceRead, status_code=status.HTTP_202_ACCEPTED)
def reprocess_source(
    source_id: uuid.UUID,
    background: BackgroundTasks,
    db: DbDep,
    user: CurrentUser,
    embedder: EmbedderDep,
    ingestor: IngestorDep,
    limiter: RateLimiterDep,
) -> SourceRead:
    """Index a source again: files are re-chunked and re-embedded from the stored text, websites are fetched again."""
    _require_embeddings(embedder)
    limiter.check_knowledge_write(str(user.id))
    source = _owned_source(db, source_id, user)
    claim_for_processing(db, source)  # 409 if it is being processed right now
    db.commit()
    background.add_task(ingestor.process, source.id)
    return _to_read(db, [source])[0]


@router.delete("/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(source_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    source = _owned_source(db, source_id, user)
    # Explicit deletes (the foreign keys also cascade in PostgreSQL) so every database behaves the same.
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.source_id == source.id))
    db.execute(delete(AgentKnowledgeSource).where(AgentKnowledgeSource.source_id == source.id))
    db.delete(source)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ search

@router.post("/search", response_model=SearchResponse)
def search(
    payload: SearchRequest,
    db: DbDep,
    user: CurrentUser,
    settings: SettingsDep,
    embedder: EmbedderDep,
    limiter: RateLimiterDep,
) -> SearchResponse:
    """Semantic search over your indexed sources: all of them, one agent's attached ones, or an explicit list."""
    limiter.check_knowledge_search(str(user.id))
    agent: Agent | None = None
    if payload.agent_id is not None:
        agent = _owned_agent(db, payload.agent_id, user)
        source_ids = attached_source_ids(db, agent)
    elif payload.source_ids is not None:
        owned = set(db.scalars(select(KnowledgeSource.id).where(KnowledgeSource.owner_id == user.id, KnowledgeSource.id.in_(payload.source_ids))))
        if owned != set(payload.source_ids):
            raise NotFoundError("Knowledge source not found")
        source_ids = list(owned)
    else:
        source_ids = list(db.scalars(select(KnowledgeSource.id).where(KnowledgeSource.owner_id == user.id, KnowledgeSource.status == "ready")))

    ready = list(db.scalars(select(KnowledgeSource.id).where(KnowledgeSource.id.in_(source_ids), KnowledgeSource.status == "ready"))) if source_ids else []
    top_k = payload.top_k or settings.knowledge_search_top_k
    # Hybrid retrieval. Step 1 (semantic): rank a wider pool than will be returned, without the relevance floor. A short
    # or vague question ("leetcode total Q no") can score below the floor against the one chunk that holds the answer.
    # Step 2 (entity): the question's named entities are found in that pool and passages that mention them are kept even
    # when their semantic score is low. Everything else must still clear the floor.
    pool = search_chunks(
        db,
        embedder,
        owner_id=user.id,
        source_ids=ready,
        query=payload.query,
        top_k=min(max(top_k * 2, 12), 40),
        min_score=0.0,
        agent_id=agent.id if agent else None,
    )
    hits = pool
    refinement = refine(payload.query, hits)  # question-aware precision step on top of the semantic search
    refinement.hits = [
        item for item in refinement.hits if item.hit.score >= settings.knowledge_min_score or item.evidence != "general"
    ][:top_k]
    logger.info(
        "knowledge search: scope=%s ready_sources=%d pool=%d kept=%d focus=%d dropped_statements=%d evidence=%s "
        "source_ids=%s scores=%s min_score=%.2f",
        "agent" if payload.agent_id else "sources" if payload.source_ids is not None else "all", len(ready), len(hits),
        len(refinement.hits), len(refinement.focus), refinement.dropped_statements, [item.evidence for item in refinement.hits],
        sorted({str(item.hit.source_id) for item in refinement.hits}), [item.hit.score for item in refinement.hits],
        settings.knowledge_min_score,
    )
    results = [
        SearchHitRead(**{**item.hit.__dict__, "content": item.content, "evidence": item.evidence}) for item in refinement.hits
    ]
    attached = (
        db.scalar(select(func.count()).select_from(AgentKnowledgeSource).where(AgentKnowledgeSource.agent_id == agent.id))
        if agent else len(ready)
    )
    return SearchResponse(
        searched_sources=len(ready), attached_sources=attached or 0, strict=agent.knowledge_strict if agent else True,
        results=results, focus=refinement.focus,
    )


# ------------------------------------------------------------------ agent attachments

@agent_router.get("", response_model=list[SourceRead])
def list_agent_sources(agent_id: uuid.UUID, db: DbDep, user: CurrentUser) -> list[SourceRead]:
    agent = _owned_agent(db, agent_id, user)
    sources = db.scalars(
        select(KnowledgeSource)
        .join(AgentKnowledgeSource, AgentKnowledgeSource.source_id == KnowledgeSource.id)
        .where(AgentKnowledgeSource.agent_id == agent.id, KnowledgeSource.owner_id == user.id)
        .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id)
    )
    return _to_read(db, list(sources))


@agent_router.put("/{source_id}", response_model=SourceRead)
def attach_source(agent_id: uuid.UUID, source_id: uuid.UUID, db: DbDep, user: CurrentUser) -> SourceRead:
    """Let the agent use this source. Safe to repeat."""
    agent = _owned_agent(db, agent_id, user)
    source = _owned_source(db, source_id, user)
    link = db.get(AgentKnowledgeSource, (agent.id, source.id))
    if link is None:
        db.add(AgentKnowledgeSource(agent_id=agent.id, source_id=source.id))
        db.commit()
    return _to_read(db, [source])[0]


@agent_router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def detach_source(agent_id: uuid.UUID, source_id: uuid.UUID, db: DbDep, user: CurrentUser) -> Response:
    agent = _owned_agent(db, agent_id, user)
    source = _owned_source(db, source_id, user)
    link = db.get(AgentKnowledgeSource, (agent.id, source.id))
    if link is not None:
        db.delete(link)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
