"""Application factory. Run with: uvicorn app.main:app --reload"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import api_router
from app.api.routes import health
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.security_headers import apply_security_headers
from app.db.session import Database
from app.services.knowledge.embeddings import EmbeddingProvider, build_embedding_provider
from app.services.knowledge.ingest import Ingestor
from app.services.knowledge.safe_fetch import SafeFetcher, system_resolver
from app.services.tools.runner import ToolRunner
from app.services.tools.secrets import SecretBox
from app.services.workflows.engine import WorkflowEngine
from app.services.workflows.llm_tasks import LlmTaskClient
from app.services.agent_tests.runner import AgentTestRunner
from app.services.conversations import purge_expired
from app.services.email import EmailSender
from app.services.telephony import ExotelProvider, PlivoClient, PlivoProvider, SipProvider, TelephonyRegistry, TwilioClient, TwilioProvider
from app.services.rate_limiter import RateLimiter
from app.services.voice_agent_client import VoiceAgentClient

logger = logging.getLogger("app.request")


async def _retention_loop(app: FastAPI) -> None:
    """Delete conversations past CONVERSATIONS_RETENTION_DAYS (off when 0): once at startup, then every 6 hours."""
    days = app.state.settings.conversations_retention_days
    while days > 0:
        try:
            await asyncio.to_thread(purge_expired, app.state.database, days)
        except Exception as exc:  # never takes the API down; the next round tries again
            logger.warning("conversation retention failed: %s", type(exc).__name__)
        await asyncio.sleep(6 * 3600)


def create_app(
    settings: Settings | None = None,
    database: Database | None = None,
    voice_agent_client: VoiceAgentClient | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    fetcher: SafeFetcher | None = None,
    email_sender=None,
    plivo_client=None,
    twilio_client=None,
    tool_resolver=None,
    tool_transport=None,
    llm_tasks=None,
    workflow_sleep=None,
) -> FastAPI:
    """Build the app. The optional arguments let tests inject their own dependencies."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info("Starting %s (%s)", settings.app_name, settings.environment)
        if settings.jwt_secret is None:
            logger.warning("JWT_SECRET is not set: register/login will return 503 until it is configured")
        if not app.state.database.configured:
            logger.warning("No database configured: database-backed endpoints will return 503")
        if not app.state.embedding_provider.configured:
            logger.warning("GEMINI_API_KEY is not set: the knowledge base will return 503 until it is configured")
        retention = asyncio.create_task(_retention_loop(app), name="conversation-retention")
        yield
        retention.cancel()
        await app.state.voice_agent_client.aclose()
        app.state.database.dispose()
        logger.info("Shutdown complete")

    # Interactive docs and the OpenAPI schema describe every endpoint: only expose them outside production.
    docs_enabled = not settings.is_production
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = settings
    app.state.database = database or Database(
        settings.sqlalchemy_database_url,
        settings.db_connect_timeout_seconds,
        settings.db_pool_size,
        settings.db_max_overflow,
    )
    app.state.rate_limiter = RateLimiter(app.state.database, settings)
    app.state.email_sender = email_sender or EmailSender(settings)
    app.state.voice_agent_client = voice_agent_client or VoiceAgentClient(
        settings.voice_agent_base_url,
        settings.voice_agent_timeout_seconds,
        internal_secret=(
            settings.telephony_internal_secret.get_secret_value() if settings.telephony_internal_secret else None
        ),
    )

    app.state.embedding_provider = embedding_provider or build_embedding_provider(settings)
    app.state.fetcher = fetcher or SafeFetcher(
        timeout_seconds=settings.knowledge_website_timeout_seconds,
        max_bytes=settings.knowledge_website_max_bytes,
        max_redirects=settings.knowledge_website_max_redirects,
    )
    app.state.secret_box = SecretBox(settings.tools_encryption_key.get_secret_value() if settings.tools_encryption_key else None)
    app.state.tool_runner = ToolRunner(
        settings, app.state.secret_box, app.state.rate_limiter,
        resolver=tool_resolver or system_resolver, transport=tool_transport,  # tests inject both; production uses the network
    )
    app.state.llm_tasks = llm_tasks or LlmTaskClient(settings.voice_agent_base_url)
    app.state.workflow_engine = WorkflowEngine(
        settings, app.state.database, app.state.tool_runner, app.state.llm_tasks, **({"sleep": workflow_sleep} if workflow_sleep else {}),
    )
    app.state.plivo = plivo_client or PlivoClient(settings.telephony_plivo_api_base, settings.telephony_api_timeout_seconds)
    app.state.twilio = twilio_client or TwilioClient(settings.telephony_twilio_api_base, settings.telephony_api_timeout_seconds)
    app.state.telephony_registry = TelephonyRegistry([
        PlivoProvider(app.state.plivo),
        TwilioProvider(app.state.twilio),
        ExotelProvider(),
        SipProvider(),
    ])
    app.state.test_runner = AgentTestRunner(app.state.voice_agent_client, app.state.llm_tasks, settings)
    app.state.ingestor = Ingestor(app.state.database, app.state.embedding_provider, settings, app.state.fetcher)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,  # auth uses the Authorization header, not cookies
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    upload_limit = settings.knowledge_max_upload_bytes + 64 * 1024  # file + multipart framing

    @app.middleware("http")
    async def limit_upload_size(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # Refuse an oversized upload from its declared length BEFORE the body is read, so it is never buffered.
        if request.method == "POST" and request.url.path.endswith("/knowledge/sources/upload"):
            declared = request.headers.get("content-length")
            if declared is None or not declared.isdigit():
                return _early_error(request, 411, "length_required", "Content-Length is required for uploads.")
            if int(declared) > upload_limit:
                return _early_error(
                    request, 413, "file_too_large",
                    f"The file is too large. The limit is {settings.knowledge_max_upload_bytes // (1024 * 1024)} MB.",
                )
        return await call_next(request)

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # Always generate the id server-side: a client-supplied one could inject fake log lines.
        request.state.request_id = uuid.uuid4().hex[:16]
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "%s %s -> %d (%.1f ms) [%s]",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            request.state.request_id,
        )
        apply_security_headers(response, request, settings)
        return response

    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app


def _early_error(request: Request, status_code: int, code: str, message: str) -> Response:
    response = JSONResponse(
        {"error": {"code": code, "message": message, "request_id": getattr(request.state, "request_id", None)}},
        status_code=status_code,
    )
    apply_security_headers(response, request, request.app.state.settings)
    return response


app = create_app()
