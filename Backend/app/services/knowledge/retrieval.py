"""Similarity search over a user's own chunks.

PostgreSQL: pgvector's cosine distance (`<=>`), exact scan restricted to the owner and the chosen ready sources.
Other databases (the SQLite test database): the same maths in Python over the same owner-restricted rows.
Both return cosine similarity (1 = identical) and drop anything below `min_score`.
"""

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from pgvector.sqlalchemy import Vector
from sqlalchemy import Float, bindparam, select
from sqlalchemy.orm import Session, load_only

from app.models.agent import Agent
from app.models.knowledge import EMBEDDING_DIM, AgentKnowledgeSource, KnowledgeChunk, KnowledgeSource
from app.services.knowledge.embeddings import EmbeddingProvider


@dataclass(frozen=True)
class SearchHit:
    chunk_id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    chunk_index: int
    content: str
    score: float
    section: str | None = None


def attached_source_ids(db: Session, agent: Agent) -> list[uuid.UUID]:
    """Ready sources attached to the agent (the owner check on each source is repeated in the search itself)."""
    return list(
        db.scalars(
            select(KnowledgeSource.id)
            .join(AgentKnowledgeSource, AgentKnowledgeSource.source_id == KnowledgeSource.id)
            .where(
                AgentKnowledgeSource.agent_id == agent.id,
                KnowledgeSource.owner_id == agent.owner_id,
                KnowledgeSource.status == "ready",
            )
        )
    )


def search_chunks(
    db: Session,
    embedder: EmbeddingProvider,
    *,
    owner_id: uuid.UUID,
    source_ids: Sequence[uuid.UUID],
    query: str,
    top_k: int,
    min_score: float,
    agent_id: uuid.UUID | None = None,
) -> list[SearchHit]:
    """Top matches for `query` among READY sources in `source_ids` that belong to `owner_id`.

    With `agent_id`, the chunk query itself also requires an attachment row for that agent, so even a wrong `source_ids`
    list can never return a chunk the agent is not attached to."""
    if not source_ids:
        return []
    vector = embedder.embed_query(query)  # may raise Embedding*Error: surfaced to the caller, never faked
    names = select(KnowledgeSource.id, KnowledgeSource.name).where(
        KnowledgeSource.owner_id == owner_id,
        KnowledgeSource.id.in_(list(source_ids)),
        KnowledgeSource.status == "ready",
    )
    name_by_id = {row.id: row.name for row in db.execute(names)}
    if not name_by_id:
        return []

    base = (KnowledgeChunk.owner_id == owner_id, KnowledgeChunk.source_id.in_(list(name_by_id)))
    if agent_id is not None:
        base += (
            KnowledgeChunk.source_id.in_(
                select(AgentKnowledgeSource.source_id).where(AgentKnowledgeSource.agent_id == agent_id)
            ),
        )
    if db.get_bind().dialect.name == "postgresql":
        # `<=>` is pgvector's cosine distance. The column type is a JSON/Vector variant, so spell the operator out.
        query_vector = bindparam("query_vector", vector, type_=Vector(EMBEDDING_DIM))
        distance = KnowledgeChunk.embedding.op("<=>", return_type=Float)(query_vector)
        rows = db.execute(
            select(KnowledgeChunk, distance.label("distance"))
            .options(load_only(KnowledgeChunk.id, KnowledgeChunk.source_id, KnowledgeChunk.chunk_index, KnowledgeChunk.content, KnowledgeChunk.section))
            .where(*base)
            .order_by(distance)
            .limit(top_k)
        ).all()
        scored = [(chunk, 1.0 - float(dist)) for chunk, dist in rows]
    else:
        chunks = db.scalars(select(KnowledgeChunk).where(*base)).all()
        scored = sorted(((chunk, _cosine(vector, chunk.embedding)) for chunk in chunks), key=lambda pair: -pair[1])[:top_k]

    return [
        SearchHit(chunk.id, chunk.source_id, name_by_id[chunk.source_id], chunk.chunk_index, chunk.content, round(score, 4), chunk.section)
        for chunk, score in scored
        if score >= min_score
    ]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0
