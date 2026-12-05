import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SourceRead(BaseModel):
    """A knowledge source as shown in lists. The extracted text and the vectors are never part of this."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: Literal["file", "website"]
    name: str
    status: Literal["queued", "processing", "ready", "failed"]
    error_message: str | None
    url: str | None
    filename: str | None
    content_type: str | None
    size_bytes: int | None
    char_count: int
    chunk_count: int
    created_at: datetime
    updated_at: datetime
    processed_at: datetime | None
    agent_ids: list[uuid.UUID] = Field(default_factory=list)


class SourceDetail(SourceRead):
    preview: str = ""  # the first part of the extracted text, so the user can check what was read


class ChunkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    chunk_index: int
    content: str


class WebsiteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2048)
    name: str | None = Field(default=None, max_length=255)
    agent_id: uuid.UUID | None = None  # attach to this agent right away

    @field_validator("url")
    @classmethod
    def strip_url(cls, value: str) -> str:
        return value.strip()

    @field_validator("name")
    @classmethod
    def blank_name_is_none(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        return value or None


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=1000)
    agent_id: uuid.UUID | None = None  # search only what this agent has attached
    source_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)  # or only these sources
    top_k: int | None = Field(default=None, ge=1, le=20)

    @field_validator("query")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Must not be blank")
        return value

    @model_validator(mode="after")
    def one_scope(self) -> "SearchRequest":
        if self.agent_id is not None and self.source_ids is not None:
            raise ValueError("Send either agent_id or source_ids, not both")
        return self


class SearchHitRead(BaseModel):
    chunk_id: uuid.UUID
    source_id: uuid.UUID
    source_name: str
    chunk_index: int
    content: str  # narrowed to what the question asks about, with combined figures labelled
    score: float
    section: str | None = None  # the heading(s) the passage falls under, e.g. "Education / Skills"
    # How the passage relates to the entity the question names: specific (a figure about it), combined (only a figure
    # covering it together with others) or general (no mention). Always "general" when the question names no entity.
    evidence: str = "general"


class SearchResponse(BaseModel):
    # searched = how many ready sources were in scope. 0 means "nothing to search", not "nothing relevant".
    searched_sources: int
    results: list[SearchHitRead]
    # Sources attached to the agent (any status). attached > searched means some are still processing or failed.
    attached_sources: int = 0
    # The agent's "Use only attached knowledge" setting (True for searches that are not agent-scoped).
    strict: bool = True
    focus: list[str] = []  # the names in the question that the results were narrowed to, e.g. ["LeetCode"]
