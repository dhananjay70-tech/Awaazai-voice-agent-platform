"""Application factory. Run with: uvicorn app.main:app --port 8001"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.chat_service import ChatService
from app.config import Settings, get_settings
from app.errors import register_exception_handlers
from app.knowledge import KnowledgeClient
from app.call_events import CallEvents
from app.history import HistoryClient, HistoryRecorder
from app.integrations import RuntimeIntegrationsClient
from app import runtime_providers
from app.tools import ToolsClient
from app.llm.base import LLMProvider
from app.llm.fallback import FallbackProvider
from app.llm.gemini import GeminiProvider
from app.llm.openai_compat import OpenAICompatProvider
from app.logging_setup import configure_logging
from app.routes import agent_test, chat, health, llm, stt, telephony, tts, voice
from app.security_headers import apply_security_headers
from app.sessions import SessionStore
from app.stt.base import STTProvider
from app.stt.deepgram import DeepgramProvider
from app.stt.service import SttStreamService
from app.tts.base import TTSProvider
from app.tts.deepgram import DeepgramTtsProvider
from app.tts.sarvam import SarvamTtsProvider
from app.tts.service import TtsService
from app.telephony.backend import TelephonyBackend
from app.telephony.session import TelephonySessions
from app.voice.service import VoiceStreamService

logger = logging.getLogger("app.request")


def _build_one(name: str, settings: Settings) -> LLMProvider | None:
    """One provider from its own credentials, model and endpoint; None when its credentials are not set."""
    common = {
        "temperature": settings.llm_temperature,
        "max_output_tokens": settings.llm_max_output_tokens,
        "timeout_seconds": settings.llm_timeout_seconds,
    }
    if name == "gemini":
        if settings.gemini_api_key is None:
            return None
        return GeminiProvider(api_key=settings.gemini_api_key.get_secret_value(), model=settings.gemini_model, **common)
    compat = {**common, "connect_timeout_seconds": settings.llm_connect_timeout_seconds}
    if name == "groq" and settings.groq_api_key is not None:
        return OpenAICompatProvider(
            name="groq", base_url="https://api.groq.com/openai/v1", api_key=settings.groq_api_key.get_secret_value(),
            model=settings.groq_model, model_env_var="GROQ_MODEL", **compat,
        )
    if name == "openrouter" and settings.openrouter_api_key is not None:
        return OpenAICompatProvider(
            name="openrouter", base_url="https://openrouter.ai/api/v1", api_key=settings.openrouter_api_key.get_secret_value(),
            model=settings.openrouter_model, model_env_var="OPENROUTER_MODEL", **compat,
        )
    if name == "cloudflare" and settings.cloudflare_api_token is not None and settings.cloudflare_account_id:
        return OpenAICompatProvider(
            name="cloudflare",
            base_url=f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/v1",
            api_key=settings.cloudflare_api_token.get_secret_value(), model=settings.cloudflare_model,
            model_env_var="CLOUDFLARE_MODEL", **compat,
        )
    return None


def build_provider(settings: Settings) -> LLMProvider | None:
    """The configured LLM provider, or None when no provider has credentials (the service still starts).

    Providers are tried in LLM_PROVIDER_PRIORITY order (default gemini, groq, openrouter, cloudflare); the ones without
    credentials are skipped and reported by name. With exactly one configured provider it is returned as is (no wrapper).
    """
    built = [(name, provider) for name in settings.llm_priority_list if (provider := _build_one(name, settings)) is not None]
    missing = [name for name in settings.llm_priority_list if name not in {n for n, _ in built}]
    if not built:
        return None
    if len(built) == 1:
        return built[0][1]
    return FallbackProvider(
        built,
        cooldown_seconds={
            "rate_limit": settings.llm_cooldown_rate_limit_seconds,
            "unavailable": settings.llm_cooldown_unavailable_seconds,
            "auth": settings.llm_cooldown_auth_seconds,
        },
        delay_seconds=settings.llm_fallback_delay_seconds,
        not_configured=missing,
    )


def build_stt_provider(settings: Settings) -> STTProvider | None:
    """The configured speech-to-text provider, or None when no API key is set (the service still starts)."""
    if settings.deepgram_api_key is None:
        return None
    return DeepgramProvider(
        api_key=settings.deepgram_api_key.get_secret_value(),
        model=settings.deepgram_model,
        url=settings.deepgram_url,
        language_codes={
            "english": settings.deepgram_language_english,
            "hindi": settings.deepgram_language_hindi,
            "hinglish": settings.deepgram_language_hinglish,
        },
        endpointing_ms=settings.deepgram_endpointing_ms,
        endpointing_ms_by_language={"hinglish": settings.deepgram_endpointing_ms_hinglish},
        connect_timeout_seconds=settings.stt_connect_timeout_seconds,
    )


def build_tts_provider(settings: Settings) -> TTSProvider | None:
    """The text-to-speech provider chosen by TTS_PROVIDER, or None when that provider's API key is not set."""
    if settings.tts_provider == "sarvam":
        if settings.sarvam_api_key is None:
            return None
        return SarvamTtsProvider(
            api_key=settings.sarvam_api_key.get_secret_value(),
            url=settings.sarvam_tts_url,
            model=settings.sarvam_tts_model,
            language_codes=settings.sarvam_language_codes,
            default_speakers=settings.sarvam_default_speakers,
            sample_rate=settings.sarvam_tts_sample_rate,
            bitrate=settings.sarvam_tts_bitrate,
            timeout_seconds=settings.tts_timeout_seconds,
            max_connections=settings.tts_max_concurrent_requests,
        )
    if settings.deepgram_api_key is None:
        return None
    return DeepgramTtsProvider(
        api_key=settings.deepgram_api_key.get_secret_value(),
        default_voice=settings.deepgram_tts_model,
        url=settings.deepgram_tts_url,
        bit_rate=settings.deepgram_tts_bit_rate,
        timeout_seconds=settings.tts_timeout_seconds,
        max_connections=settings.tts_max_concurrent_requests,
    )


def create_app(
    settings: Settings | None = None,
    llm_provider: LLMProvider | None = None,
    session_store: SessionStore | None = None,
    stt_provider: STTProvider | None = None,
    tts_provider: TTSProvider | None = None,
    knowledge_client: KnowledgeClient | None = None,
    telephony_backend: TelephonyBackend | None = None,
    tools_client: ToolsClient | None = None,
    history_client: HistoryClient | None = None,
) -> FastAPI:
    """Build the app. The optional arguments let tests inject their own settings, providers and session store."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    provider = llm_provider if llm_provider is not None else build_provider(settings)
    # `is not None`: an empty store is falsy (it defines __len__), and an injected empty store must still be used
    store = session_store if session_store is not None else SessionStore(
        max_sessions=settings.session_max_sessions,
        ttl_seconds=settings.session_ttl_seconds,
        max_turns=settings.session_max_turns,
        max_history_chars=settings.session_max_history_chars,
    )
    knowledge = knowledge_client or KnowledgeClient(
        settings.backend_base_url,
        timeout_seconds=settings.knowledge_timeout_seconds,
        max_context_chars=settings.knowledge_max_context_chars,
    )
    tools = tools_client or ToolsClient(
        settings.backend_base_url if settings.tools_enabled else None, timeout_seconds=settings.tools_timeout_seconds
    )
    chat_service = ChatService(
        provider, store, settings, knowledge=knowledge, tools=tools,
        provider_factory=lambda spec: runtime_providers.build_llm(spec, settings),  # a session's own LLM keys
    )
    call_events = CallEvents(tools)  # "call started" / "call ended" for the agent's workflows (background, never blocking)
    chat_service.call_events = call_events
    history = HistoryRecorder(
        history_client or HistoryClient(settings.backend_base_url if settings.history_enabled else None, timeout_seconds=settings.history_timeout_seconds),
        enabled=settings.history_enabled, queue_size=settings.history_queue_size, retries=settings.history_retries,
        summarizer=(lambda instruction, text: chat_service.complete(system_instruction=instruction, text=text)) if settings.history_summary_enabled else None,
        summary_max_chars=settings.history_summary_max_chars,
    )
    chat_service.history = history  # saves each conversation, user message and assistant reply (background, never blocking)

    def on_session_end(session_id, session) -> None:
        call_events.session_ended(session_id, session)
        history.session_ended(session_id)
        for built in getattr(session, "runtime_providers", []):  # close the session's own provider connections
            aclose = getattr(built, "aclose", None)
            if aclose is not None:
                try:
                    asyncio.get_running_loop().create_task(aclose())
                except RuntimeError:
                    pass
        session.runtime_providers = []

    store.on_end = on_session_end
    stt_service = SttStreamService(stt_provider if stt_provider is not None else build_stt_provider(settings), settings)
    tts_service = TtsService(tts_provider if tts_provider is not None else build_tts_provider(settings), settings)
    integrations_client = RuntimeIntegrationsClient(
        settings.backend_base_url,
        settings.integrations_internal_secret.get_secret_value() if settings.integrations_internal_secret else None,
    )
    voice_service = VoiceStreamService(settings, stt_service, chat_service, tts_service, integrations=integrations_client)
    telephony_service = TelephonySessions(
        settings, chat_service, stt_service, tts_service,
        telephony_backend or TelephonyBackend(settings.backend_base_url, settings.telephony_internal_secret.get_secret_value() if settings.telephony_internal_secret else None),
        integrations=integrations_client,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if provider is None:
            logger.warning("GEMINI_API_KEY is not set and no fallback provider (GROQ_API_KEY, OPENROUTER_API_KEY, CLOUDFLARE_*) has credentials: /chat will return 503")
        elif isinstance(provider, FallbackProvider):
            logger.info("LLM providers in fallback order: %s", provider.names)
            for name in [item["provider"] for item in provider.status() if not item["configured"]]:
                logger.warning("LLM provider %s is in LLM_PROVIDER_PRIORITY but has no credentials: skipped", name)
        if not stt_service.configured:
            logger.warning("DEEPGRAM_API_KEY is not set: /stt/stream will report stt_not_configured until it is configured")
        if not tts_service.configured:
            key_name = "SARVAM_API_KEY" if settings.tts_provider == "sarvam" else "DEEPGRAM_API_KEY"
            logger.warning("%s is not set: /tts/stream (TTS_PROVIDER=%s) will report tts_not_configured", key_name, settings.tts_provider)
        if not knowledge.configured:
            logger.warning("BACKEND_BASE_URL is not set: agent answers will not be grounded in the knowledge base")
        async def sweep_idle_sessions() -> None:  # idle calls end (and their workflows run) even when nobody is talking
            while True:
                await asyncio.sleep(30)
                store.sweep()

        sweeper = asyncio.create_task(sweep_idle_sessions(), name="session-sweeper")
        yield
        sweeper.cancel()
        await call_events.aclose()
        await history.aclose()
        await chat_service.aclose()
        await tts_service.aclose()
        await telephony_service.aclose()

    # Interactive docs describe every endpoint: only expose them outside production.
    docs_enabled = not settings.is_production
    app = FastAPI(
        title=settings.service_name,
        version=settings.service_version,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.chat_service = chat_service
    app.state.stt_service = stt_service
    app.state.tts_service = tts_service
    app.state.voice_service = voice_service
    app.state.telephony = telephony_service

    # The browser creates voice sessions with a POST that carries the user's token, so the pages allowed to open the
    # voice WebSocket (STT_ALLOWED_ORIGINS) may also call this API. No cookies are involved.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.stt_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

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
        apply_security_headers(response, request, serves_docs=docs_enabled)
        return response

    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(llm.router)
    app.include_router(agent_test.router)
    app.include_router(stt.router)
    app.include_router(tts.router)
    app.include_router(voice.router)
    app.include_router(telephony.router)
    return app


app = create_app()
