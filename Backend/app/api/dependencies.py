"""FastAPI dependencies shared by the route modules."""

import uuid
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.client_ip import resolve_client_ip
from app.core.config import Settings
from app.core.errors import InvalidTokenError
from app.core.security import decode_access_token
from app.db.session import Database
from app.models.user import User
from app.services.knowledge.embeddings import EmbeddingProvider
from app.services.knowledge.ingest import Ingestor
from app.services.knowledge.safe_fetch import SafeFetcher
from app.services.email import EmailSender
from app.services.rate_limiter import RateLimiter
from app.services.tools.runner import ToolRunner
from app.services.workflows.engine import WorkflowEngine
from app.services.tools.secrets import SecretBox
from app.services.voice_agent_client import VoiceAgentClient

bearer_scheme = HTTPBearer(auto_error=False)  # auto_error=False so we return our own error shape


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    database: Database = request.app.state.database
    yield from database.session()


def get_voice_agent_client(request: Request) -> VoiceAgentClient:
    return request.app.state.voice_agent_client


def get_rate_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def get_email_sender(request: Request) -> EmailSender:
    return request.app.state.email_sender


def get_test_runner(request: Request):
    return request.app.state.test_runner


def get_bearer_token(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)]) -> str:
    if credentials is None:
        raise InvalidTokenError("Not authenticated")
    return credentials.credentials


def get_plivo(request: Request):
    return request.app.state.plivo


def get_telephony(request: Request):
    return request.app.state.telephony_registry


def get_embedder(request: Request) -> EmbeddingProvider:
    return request.app.state.embedding_provider


def get_ingestor(request: Request) -> Ingestor:
    return request.app.state.ingestor


def get_fetcher(request: Request) -> SafeFetcher:
    return request.app.state.fetcher


def get_secret_box(request: Request) -> SecretBox:
    return request.app.state.secret_box


def get_tool_runner(request: Request) -> ToolRunner:
    return request.app.state.tool_runner


def get_workflow_engine(request: Request) -> WorkflowEngine:
    return request.app.state.workflow_engine


def get_client_ip(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> str:
    peer = request.client.host if request.client else None
    return resolve_client_ip(peer, request.headers.get("x-forwarded-for"), settings.trusted_proxy_count)


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbDep = Annotated[Session, Depends(get_db)]
VoiceAgentDep = Annotated[VoiceAgentClient, Depends(get_voice_agent_client)]
RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
EmailSenderDep = Annotated[EmailSender, Depends(get_email_sender)]
TestRunnerDep = Annotated[Any, Depends(get_test_runner)]
BearerTokenDep = Annotated[str, Depends(get_bearer_token)]
PlivoDep = Annotated[Any, Depends(get_plivo)]
TelephonyDep = Annotated[Any, Depends(get_telephony)]
EmbedderDep = Annotated[EmbeddingProvider, Depends(get_embedder)]
IngestorDep = Annotated[Ingestor, Depends(get_ingestor)]
FetcherDep = Annotated[SafeFetcher, Depends(get_fetcher)]
SecretBoxDep = Annotated[SecretBox, Depends(get_secret_box)]
ToolRunnerDep = Annotated[ToolRunner, Depends(get_tool_runner)]
WorkflowEngineDep = Annotated[WorkflowEngine, Depends(get_workflow_engine)]
ClientIpDep = Annotated[str, Depends(get_client_ip)]


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbDep,
    settings: SettingsDep,
) -> User:
    """Protected-route dependency: resolve the user from the Bearer token."""
    if credentials is None:
        raise InvalidTokenError("Not authenticated")
    subject = decode_access_token(credentials.credentials, settings)
    try:
        user_id = uuid.UUID(subject)
    except ValueError as exc:
        raise InvalidTokenError() from exc
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise InvalidTokenError()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
