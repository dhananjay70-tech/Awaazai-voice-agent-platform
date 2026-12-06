"""Per-session provider overrides: the user's own LLM/STT/TTS keys fetched from the Backend's
/integrations/runtime must actually build the pipeline providers — and only ever from allow-listed specs."""

from app import runtime_providers, session_providers
from app.chat_service import ChatService
from app.config import Settings
from app.llm.gemini import GeminiProvider
from app.llm.openai_compat import OpenAICompatProvider
from app.sessions import Session, SessionStore
from app.stt.deepgram import DeepgramProvider
from app.tts.deepgram import DeepgramTtsProvider
from app.tts.sarvam import SarvamTtsProvider
from tests.conftest import make_settings


def session_with(overrides):
    session = Session(0.0, 10, 10_000)
    session.provider_overrides = overrides
    return session


def store():
    return SessionStore(max_sessions=10, ttl_seconds=60, max_turns=10, max_history_chars=10_000)


# ------------------------------------------------------------------ runtime_providers builders

def test_build_llm_supports_every_backend_provider(settings: Settings):
    spec = lambda provider, **kw: {"provider": provider, "api_key": "k-123", **kw}
    assert isinstance(runtime_providers.build_llm(spec("gemini", model="gemini-x"), settings), GeminiProvider)
    openai = runtime_providers.build_llm(spec("openai", model="gpt-4o"), settings)
    assert isinstance(openai, OpenAICompatProvider) and openai._url == "https://api.openai.com/v1/chat/completions"
    groq = runtime_providers.build_llm(spec("groq"), settings)
    assert groq._url == "https://api.groq.com/openai/v1/chat/completions"
    router = runtime_providers.build_llm(spec("openrouter"), settings)
    assert router._url == "https://openrouter.ai/api/v1/chat/completions"
    cf = runtime_providers.build_llm(spec("cloudflare", account_id="a" * 32, model="@cf/x"), settings)
    assert cf._url == f"https://api.cloudflare.com/client/v4/accounts/{'a' * 32}/ai/v1/chat/completions"


def test_build_llm_rejects_unknown_or_incomplete_specs(settings: Settings):
    assert runtime_providers.build_llm(None, settings) is None
    assert runtime_providers.build_llm({"provider": "evil", "api_key": "k"}, settings) is None
    assert runtime_providers.build_llm({"provider": "openai"}, settings) is None  # no key
    assert runtime_providers.build_llm({"provider": "cloudflare", "api_key": "k"}, settings) is None  # no account id
    # an override can never redirect the endpoint to an arbitrary host
    evil = runtime_providers.build_llm({"provider": "openai", "api_key": "k", "base_url": "https://evil.example"}, settings)
    assert evil._url == "https://api.openai.com/v1/chat/completions"


def test_build_stt_and_tts(settings: Settings):
    stt = runtime_providers.build_stt({"provider": "deepgram", "api_key": "k", "model": "nova-3"}, settings)
    assert isinstance(stt, DeepgramProvider) and stt.model == "nova-3"
    assert runtime_providers.build_stt({"provider": "whisper", "api_key": "k"}, settings) is None
    assert runtime_providers.build_tts({"provider": "deepgram", "api_key": "k"}, settings) is not None
    sarvam = runtime_providers.build_tts({"provider": "sarvam", "api_key": "k"}, settings)
    assert isinstance(sarvam, SarvamTtsProvider)
    assert runtime_providers.build_tts({"provider": "sarvam"}, settings) is None


# ------------------------------------------------------------------ session_providers caching

def test_stt_tts_overrides_are_built_once_and_fall_back_cleanly(settings: Settings):
    fallback_stt, fallback_tts = object(), object()
    session = session_with({"stt": {"provider": "deepgram", "api_key": "k"}, "tts": None})
    assert session_providers.stt_for(session, fallback_stt, settings) is not fallback_stt
    first = session.runtime_stt
    assert session_providers.stt_for(session, fallback_stt, settings) is first  # cached, not rebuilt
    assert session_providers.tts_for(session, fallback_tts, settings) is fallback_tts  # no tts override
    assert session.runtime_providers == [first]

    broken = session_with({"stt": {"provider": "unknown", "api_key": "k"}})
    assert session_providers.stt_for(broken, fallback_stt, settings) is None  # unusable spec -> honest "not configured"
    assert session_providers.stt_for(broken, fallback_stt, settings) is None  # remembered, not retried

    plain = session_with(None)
    assert session_providers.stt_for(plain, fallback_stt, settings) is fallback_stt
    assert session_providers.tts_for(plain, fallback_tts, settings) is fallback_tts


# ------------------------------------------------------------------ ChatService.provider_for

def test_chat_service_uses_the_sessions_own_llm(settings: Settings):
    deployment = object()
    service = ChatService(deployment, store(), settings,
                          provider_factory=lambda spec: runtime_providers.build_llm(spec, settings))
    session = session_with({"llm": {"provider": "openai", "api_key": "k", "model": "gpt-4o-mini"}})
    provider = service.provider_for(session)
    assert isinstance(provider, OpenAICompatProvider) and provider._url == "https://api.openai.com/v1/chat/completions"
    assert service.provider_for(session) is provider  # built once per session
    assert session.runtime_providers == [provider]

    # no override -> the deployment provider, untouched
    plain = session_with(None)
    assert service.provider_for(plain) is deployment

    # a spec that cannot be built reports None rather than silently using another provider's key
    broken = session_with({"llm": {"provider": "not-a-provider", "api_key": "k"}})
    assert service.provider_for(broken) is None
