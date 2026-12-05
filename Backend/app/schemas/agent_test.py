import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Status = Literal["draft", "passed", "failed", "error"]
RunStatus = Literal["running", "passed", "failed", "error"]
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _clean_list(values: list[str], *, max_items: int, max_len: int, what: str) -> list[str]:
    out: list[str] = []
    for raw in values:
        text = " ".join(str(raw).split())  # trims and collapses whitespace
        if not text:
            continue
        if len(text) > max_len:
            raise ValueError(f"Each {what} must be at most {max_len} characters")
        if text.casefold() not in {item.casefold() for item in out}:
            out.append(text)
    if len(out) > max_items:
        raise ValueError(f"At most {max_items} {what}s are allowed")
    return out


class ExpectedTools(BaseModel):
    model_config = ConfigDict(extra="forbid")

    must_use: list[str] = Field(default_factory=list, max_length=20)
    must_not_use: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("must_use", "must_not_use")
    @classmethod
    def tool_names(cls, values: list[str]) -> list[str]:
        cleaned = _clean_list(values, max_items=10, max_len=64, what="tool name")
        if any(not _TOOL_NAME.match(name) for name in cleaned):
            raise ValueError("Tool names may contain only letters, digits, '_', '-' and '.'")
        return cleaned


class Criteria(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_sensitive: bool = False
    # Where required phrases / sources / tools are looked for: the final reply only, or any reply of the conversation.
    # Forbidden phrases are ALWAYS checked in every reply.
    scope: Literal["final", "any"] = "final"
    use_judge: bool = False  # add an AI-judged check of the expected behaviour (labelled as such; never the only check)


class AgentTestBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    agent_id: uuid.UUID
    turns: list[str] = Field(min_length=1, max_length=10)  # ordered user messages (one = single-turn)
    expected_behavior: str = Field(default="", max_length=2000)
    required_phrases: list[str] = Field(default_factory=list, max_length=40)
    forbidden_phrases: list[str] = Field(default_factory=list, max_length=40)
    expected_sources: list[str] = Field(default_factory=list, max_length=20)
    expected_tools: ExpectedTools = Field(default_factory=ExpectedTools)
    criteria: Criteria = Field(default_factory=Criteria)
    enabled: bool = True

    @field_validator("name", "description", "expected_behavior")
    @classmethod
    def strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        if not value:
            raise ValueError("Must not be blank")
        return value

    @field_validator("turns")
    @classmethod
    def turns_ok(cls, values: list[str]) -> list[str]:
        out = [v.strip() for v in values]
        if any(not v for v in out):
            raise ValueError("Every user message must contain text")
        if any(len(v) > 2000 for v in out):
            raise ValueError("Each user message must be at most 2000 characters")
        return out

    @field_validator("required_phrases", "forbidden_phrases")
    @classmethod
    def phrases(cls, values: list[str]) -> list[str]:
        return _clean_list(values, max_items=20, max_len=200, what="phrase")

    @field_validator("expected_sources")
    @classmethod
    def sources(cls, values: list[str]) -> list[str]:
        return _clean_list(values, max_items=10, max_len=200, what="source name")

    @model_validator(mode="after")
    def has_a_deterministic_expectation(self) -> "AgentTestBase":
        """A test must be decidable without the AI judge, which is only ever an extra opinion."""
        tools = self.expected_tools
        if not (self.required_phrases or self.forbidden_phrases or self.expected_sources or tools.must_use or tools.must_not_use):
            raise ValueError("Add at least one required phrase, forbidden phrase, expected knowledge source or tool expectation. The AI judge can add an opinion but cannot be the only check.")
        if self.criteria.use_judge and not self.expected_behavior:
            raise ValueError("The AI judge needs the expected behaviour written out")
        return self


class AgentTestCreate(AgentTestBase):
    pass


class AgentTestUpdate(BaseModel):
    """Partial update; the merged result is re-validated by the route."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    agent_id: uuid.UUID | None = None
    turns: list[str] | None = None
    expected_behavior: str | None = None
    required_phrases: list[str] | None = None
    forbidden_phrases: list[str] | None = None
    expected_sources: list[str] | None = None
    expected_tools: ExpectedTools | None = None
    criteria: Criteria | None = None
    enabled: bool | None = None


class AgentTestRead(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_name: str | None
    name: str
    description: str
    turns: list[str]
    expected_behavior: str
    required_phrases: list[str]
    forbidden_phrases: list[str]
    expected_sources: list[str]
    expected_tools: ExpectedTools
    criteria: Criteria
    enabled: bool
    status: Status
    last_run_id: uuid.UUID | None
    last_run_at: datetime | None
    last_score: float | None
    run_count: int
    created_at: datetime
    updated_at: datetime


class AgentTestList(BaseModel):
    items: list[AgentTestRead]
    total: int
    limit: int
    offset: int


class CheckResult(BaseModel):
    id: str
    type: str
    label: str
    source: Literal["deterministic", "llm_judge"]
    passed: bool | None  # None = could not be evaluated
    detail: str


class RunRead(BaseModel):
    id: uuid.UUID
    test_id: uuid.UUID
    test_name: str | None = None
    agent_id: uuid.UUID | None
    agent_name: str | None = None
    status: RunStatus
    score: float | None
    transcript: list[dict[str, Any]]
    actual_response: str | None
    checks: list[CheckResult]
    failure_reasons: list[str]
    error_code: str | None
    error_message: str | None
    snapshot: dict[str, Any]
    model: str | None
    duration_ms: int | None
    created_at: datetime
    completed_at: datetime | None


class RunList(BaseModel):
    items: list[RunRead]
    total: int
    limit: int
    offset: int


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    test_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)  # None = every enabled test (of agent_id, if given)
    agent_id: uuid.UUID | None = None


class BatchItem(BaseModel):
    test_id: uuid.UUID
    run_id: uuid.UUID | None
    status: Literal["passed", "failed", "error", "skipped"]
    detail: str | None = None


class BatchSummary(BaseModel):
    total: int
    passed: int
    failed: int
    errors: int
    skipped: int


class BatchResult(BaseModel):
    summary: BatchSummary
    results: list[BatchItem]
