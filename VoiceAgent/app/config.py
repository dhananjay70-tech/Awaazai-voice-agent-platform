"""Service settings, loaded from environment variables (and an optional .env file).

Conventions mirror the Backend (pydantic-settings, validated at startup) but share no code with it:
the two services are deployed and versioned independently.
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

VOICEAGENT_DIR = Path(__file__).resolve().parents[1]
VOICE_PATTERN = re.compile(r"aura(-2)?-[a-z]+-[a-z]{2}")  # Deepgram TTS model ids, e.g. aura-2-thalia-en
SPEAKER_PATTERN = re.compile(r"[a-z][a-z0-9_]{1,63}")  # Sarvam speaker ids, e.g. shubh, simran_enhi_customer
LANGUAGE_CODE_PATTERN = re.compile(r"[a-z]{2,3}-[A-Z]{2}")  # BCP-47 as Sarvam writes it, e.g. hi-IN


LLM_PROVIDER_NAMES = ("gemini", "groq", "openrouter", "cloudflare")


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=VOICEAGENT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "awaazai-voiceagent"
    service_version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # --- LLM provider (Phase 2) ---
    # Which provider answers first. Used only when LLM_PROVIDER_PRIORITY is not set (then it is moved to the front of
    # the default order gemini, groq, openrouter, cloudflare).
    llm_provider: Literal["gemini", "groq", "openrouter", "cloudflare"] = "gemini"
    # Full fallback order, comma-separated, e.g. "gemini,groq,openrouter,cloudflare". A provider without credentials
    # is skipped (and reported at startup). Empty = derive from LLM_PROVIDER.
    llm_provider_priority: str = ""
    # No default and never logged. The service starts without it; /chat then answers with a clear 503.
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash"
    # Independent fallback providers: each has its own key, model and request format (never one key rotated around).
    groq_api_key: SecretStr | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "openrouter/free"
    cloudflare_account_id: str | None = None
    cloudflare_api_token: SecretStr | None = None
    cloudflare_model: str = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    llm_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)  # reaching a provider; short, so a dead one is skipped fast
    # How long a provider is skipped after it failed (so concurrent requests do not all re-try a dead provider).
    # Repeated failures lengthen it (up to 5x). Authentication problems are configuration errors: skipped much longer.
    llm_cooldown_rate_limit_seconds: float = Field(default=60.0, ge=0, le=86_400)
    llm_cooldown_unavailable_seconds: float = Field(default=20.0, ge=0, le=86_400)
    llm_cooldown_auth_seconds: float = Field(default=600.0, ge=0, le=86_400)
    llm_fallback_delay_seconds: float = Field(default=0.0, ge=0, le=5)  # optional pause before trying the next provider
    llm_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    llm_temperature: float = Field(default=0.7, ge=0, le=2)
    llm_max_output_tokens: int = Field(default=512, ge=16, le=8192)

    # --- Streaming and concurrency (Phase 3A) ---
    # LLM_TIMEOUT_SECONDS (above) is also the longest wait for the NEXT chunk of a stream, and the longest a
    # stalled client may block a send. These add the whole-generation limit and the concurrency bounds.
    llm_stream_timeout_seconds: float = Field(default=60.0, gt=0, le=600)  # whole streamed generation
    llm_max_concurrent_generations: int = Field(default=8, ge=1, le=200)  # simultaneous Gemini calls (chat + stream)
    generation_queue_timeout_seconds: float = Field(default=5.0, gt=0, le=60)  # wait for a free slot before 503

    # --- Speech-to-text (Phase 3B): Deepgram live streaming ---
    stt_provider: Literal["deepgram"] = "deepgram"
    # No default and never logged. The service starts without it; /stt/stream then reports stt_not_configured.
    deepgram_api_key: SecretStr | None = None
    deepgram_model: str = "nova-3"
    # Must be wss:// (the key is sent in a header). ws:// is accepted only for localhost, so tests can use a local server.
    deepgram_url: str = "wss://api.deepgram.com/v1/listen"
    # Our language names -> Deepgram language codes. Hinglish has NO documented Deepgram mode: "multi" is Nova-3's
    # multilingual code-switching mode (it lists Hindi and English). Change these if it misbehaves on your audio.
    deepgram_language_english: str = "en"
    deepgram_language_hindi: str = "hi"
    deepgram_language_hinglish: str = "multi"
    deepgram_endpointing_ms: int = Field(default=300, ge=10, le=5000)  # silence that marks the end of an utterance
    # Deepgram's code-switching guide recommends endpointing=100 for `multi`, so Hinglish gets its own (editable) value.
    deepgram_endpointing_ms_hinglish: int = Field(default=100, ge=10, le=5000)
    stt_connect_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    stt_idle_timeout_seconds: float = Field(default=8.0, gt=0, le=9)  # Deepgram closes after ~10 s without audio
    stt_finish_timeout_seconds: float = Field(default=10.0, gt=0, le=60)  # wait for final transcripts after "end"
    stt_send_timeout_seconds: float = Field(default=10.0, gt=0, le=60)  # a slow client may not hold a stream forever
    stt_max_stream_seconds: float = Field(default=300.0, gt=0, le=3600)  # wall-clock limit for one stream
    stt_max_audio_seconds: float = Field(default=120.0, gt=0, le=3600)  # total audio accepted per stream
    stt_max_chunk_bytes: int = Field(default=32_768, ge=320, le=262_144)  # one binary frame (1 s of 16 kHz mono PCM16)
    stt_max_concurrent_streams: int = Field(default=4, ge=1, le=100)
    # Browsers send an Origin header on WebSocket handshakes: only these may connect. Clients without an Origin
    # header (scripts, curl, the Backend) are not affected. Comma-separated.
    stt_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- Text-to-speech (Phase 3C): Deepgram Aura or Sarvam Bulbul, both over streaming HTTP, always MP3 ---
    tts_provider: Literal["deepgram", "sarvam"] = "deepgram"
    # Deepgram reuses DEEPGRAM_API_KEY (above); MP3 is fixed at 22050 Hz. Aura has no Hindi voice.
    deepgram_tts_url: str = "https://api.deepgram.com/v1/speak"  # https:// only (http:// for localhost test servers)
    deepgram_tts_model: str = "aura-2-thalia-en"  # default voice; Deepgram documents NO Hindi voice model
    # Extra voices a client may request by name (comma-separated). Anything else is rejected, never passed through.
    deepgram_tts_voices: str = ""
    deepgram_tts_bit_rate: int = 48000  # 32000 or 48000 (checked below: env values are strings, so no int Literal)
    # Sarvam AI Bulbul (docs.sarvam.ai). No default and never logged; empty means "not configured".
    sarvam_api_key: SecretStr | None = None
    sarvam_tts_url: str = "https://api.sarvam.ai/text-to-speech/stream"  # https:// only (http:// for localhost tests)
    sarvam_tts_model: Literal["bulbul:v2", "bulbul:v3", "bulbul:v4-flash"] = "bulbul:v4-flash"  # Sarvam's recommended one
    # Our language names -> Sarvam BCP-47 codes. Sarvam does not say which code its code-mixed (`enhi`) voices expect:
    # hi-IN is the default for Hinglish; change it if listening tests say otherwise.
    sarvam_language_english: str = "en-IN"
    sarvam_language_hindi: str = "hi-IN"
    sarvam_language_hinglish: str = "hi-IN"
    # Default speaker per language. Speakers belong to ONE model: these are bulbul:v4-flash ids (`<name>_<lang>_<style>`;
    # `enhi` = English-Hindi code-mixed). For bulbul:v3 use plain names such as `shubh`; the two do not mix.
    sarvam_speaker_english: str = "dev_en_conversational"
    sarvam_speaker_hindi: str = "kavya_hi_conversational"
    sarvam_speaker_hinglish: str = "simran_enhi_customer"
    sarvam_tts_voices: str = ""  # extra speakers a client may request by name (comma-separated)
    sarvam_tts_sample_rate: int = 24000  # 8000, 16000, 22050 or 24000: streaming accepts nothing higher
    sarvam_tts_bitrate: Literal["32k", "64k", "96k", "128k", "192k"] = "128k"
    tts_timeout_seconds: float = Field(default=15.0, gt=0, le=120)  # connect, and the wait for each next audio chunk
    tts_stream_timeout_seconds: float = Field(default=60.0, gt=0, le=600)  # whole synthesis
    tts_send_timeout_seconds: float = Field(default=10.0, gt=0, le=60)  # a stalled client may not hold a slot forever
    tts_max_text_chars: int = Field(default=2000, ge=1, le=2000)  # 2000 is Deepgram's own per-request limit
    tts_max_concurrent_requests: int = Field(default=4, ge=1, le=100)
    tts_queue_timeout_seconds: float = Field(default=2.0, ge=0, le=60)  # wait for a free slot before 503

    # --- Voice turns (Phase 4, step 1): WS /voice/stream = text or audio in -> Gemini -> sentence-by-sentence speech ---
    # STT, Gemini and TTS keep their own limits above; these bound the whole pipeline. WebSocket sends reuse
    # STT_SEND_TIMEOUT_SECONDS, waiting for a client message reuses STT_IDLE_TIMEOUT_SECONDS, and browser origins
    # reuse STT_ALLOWED_ORIGINS.
    voice_max_concurrent_turns: int = Field(default=4, ge=1, le=100)
    # From the moment the user's text is known (typed, or transcribed) until the last audio is sent. Listening to the
    # user is bounded separately by the STT_* limits.
    voice_turn_timeout_seconds: float = Field(default=90.0, gt=0, le=900)
    voice_sentence_queue_size: int = Field(default=3, ge=1, le=16)  # finished sentences waiting for TTS; full = Gemini waits
    voice_max_sentence_chars: int = Field(default=300, ge=20, le=2000)  # longest piece sent to TTS in one request

    # --- Knowledge base (RAG) ---
    # Where the Backend (which owns the knowledge base) lives. Empty = answers are not grounded in knowledge, and
    # nothing else changes. The user's own token is sent there, so use https:// outside localhost.
    backend_base_url: str | None = None
    knowledge_timeout_seconds: float = Field(default=4.0, gt=0, le=30)  # per lookup; on timeout the turn goes on without it
    knowledge_max_context_chars: int = Field(default=8000, ge=200, le=20_000)  # excerpts handed to Gemini per turn

    # --- Tools (the Backend owns them; VoiceAgent offers an agent's enabled tools to Gemini and forwards its calls) ---
    tools_enabled: bool = True
    tools_timeout_seconds: float = Field(default=20.0, gt=0, le=60)  # per tool call (the Backend caps each tool itself)
    tools_max_calls_per_turn: int = Field(default=3, ge=1, le=10)  # hard stop against tool-call loops
    tools_max_context_chars: int = Field(default=8000, ge=200, le=20_000)  # all tool results handed to Gemini per turn

    # --- Conversation history (saved by the Backend; VoiceAgent reports through the user's own token) ---
    history_enabled: bool = True
    history_queue_size: int = Field(default=200, ge=10, le=5000)  # per conversation; when full the oldest queued write is dropped and counted
    history_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    history_retries: int = Field(default=2, ge=0, le=5)  # network errors / 5xx only; a 4xx is never retried
    # After a conversation ends, ask the model for a short summary of the SAVED transcript. Off by default: it costs one model call per call.
    history_summary_enabled: bool = False
    history_summary_max_chars: int = Field(default=12_000, ge=500, le=50_000)

    # --- Telephony (Plivo phone calls; the Backend owns numbers, agents and call records) ---
    # Must equal the Backend's TELEPHONY_INTERNAL_SECRET (32+ characters). Unset = phone calls are refused. Needs BACKEND_BASE_URL above.
    telephony_internal_secret: SecretStr | None = None
    # Must equal the Backend's INTEGRATIONS_INTERNAL_SECRET (32+ characters). With it, a session whose user connected
    # their own LLM/STT/TTS keys in the dashboard has those providers used for that session instead of the deployment's.
    # Unset = every session uses the deployment-configured providers, exactly as before.
    integrations_internal_secret: SecretStr | None = None
    telephony_max_concurrent_calls: int = Field(default=10, ge=1, le=500)  # whole service; calls beyond it are turned away
    telephony_start_timeout_seconds: float = Field(default=10.0, gt=0, le=60)  # Plivo must send its start event this fast

    # --- In-memory conversation sessions (lost on restart, not shared between workers) ---
    session_max_sessions: int = Field(default=1000, ge=1, le=100_000)  # LRU-evicted beyond this
    session_ttl_seconds: float = Field(default=1800, gt=0)  # idle sessions expire
    session_max_turns: int = Field(default=20, ge=1, le=200)  # one turn = user message + assistant reply
    session_max_history_chars: int = Field(default=12_000, ge=500, le=500_000)
    session_lock_timeout_seconds: float = Field(default=30.0, gt=0, le=300)  # wait for a busy session

    @field_validator("groq_api_key", "openrouter_api_key", "cloudflare_api_token", "cloudflare_account_id", mode="before")
    @classmethod
    def blank_provider_credential_means_missing(cls, value):
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("llm_provider", mode="before")
    @classmethod
    def normalise_provider_name(cls, value):
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def blank_key_means_missing(cls, value):
        # `GEMINI_API_KEY=` (empty) in .env must behave like "not configured", not like a real key.
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("telephony_internal_secret", "integrations_internal_secret", mode="before")
    @classmethod
    def validate_internal_secret(cls, value, info):
        name = info.field_name.upper()
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if len(str(value).strip()) < 32:
            raise ValueError(f"{name} must be at least 32 characters")
        return str(value).strip()

    @field_validator("backend_base_url", mode="before")
    @classmethod
    def validate_backend_url(cls, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        parsed = urlparse(str(value).strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("BACKEND_BASE_URL must be an http(s) URL without credentials, e.g. http://localhost:8000")
        if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("BACKEND_BASE_URL must use https:// (http:// is only allowed for localhost)")
        return str(value).strip().rstrip("/")

    @field_validator("deepgram_api_key", "sarvam_api_key", mode="before")
    @classmethod
    def blank_deepgram_key_means_missing(cls, value):
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _validate_llm_priority(self) -> "Settings":
        unknown = [name for name in _split_csv(self.llm_provider_priority.lower()) if name not in LLM_PROVIDER_NAMES]
        if unknown:
            raise ValueError(f"LLM_PROVIDER_PRIORITY has unknown provider(s) {unknown}; use {list(LLM_PROVIDER_NAMES)}")
        return self

    @property
    def llm_priority_list(self) -> list[str]:
        """Provider names in the order they are tried (before dropping the ones without credentials)."""
        listed = list(dict.fromkeys(_split_csv(self.llm_provider_priority.lower())))
        if listed:
            return listed
        return [self.llm_provider, *[name for name in LLM_PROVIDER_NAMES if name != self.llm_provider]]

    @model_validator(mode="after")
    def _validate_stt(self) -> "Settings":
        parsed = urlparse(self.deepgram_url)
        if parsed.scheme == "ws":
            if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("DEEPGRAM_URL must use wss:// (ws:// is only allowed for localhost)")
        elif parsed.scheme != "wss":
            raise ValueError("DEEPGRAM_URL must be a wss:// URL")
        if self.environment == "production" and "*" in self.stt_origin_list:
            raise ValueError("STT_ALLOWED_ORIGINS must not contain '*' when ENVIRONMENT=production")
        return self

    @model_validator(mode="after")
    def _validate_tts(self) -> "Settings":
        parsed = urlparse(self.deepgram_tts_url)
        if parsed.scheme == "http":
            if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("DEEPGRAM_TTS_URL must use https:// (http:// is only allowed for localhost)")
        elif parsed.scheme != "https":
            raise ValueError("DEEPGRAM_TTS_URL must be an https:// URL")
        for voice in (self.deepgram_tts_model, *_split_csv(self.deepgram_tts_voices)):
            if not VOICE_PATTERN.fullmatch(voice):
                raise ValueError("DEEPGRAM_TTS voices must look like 'aura-2-thalia-en' (lowercase model-voice-language)")
        if self.deepgram_tts_bit_rate not in (32000, 48000):
            raise ValueError("DEEPGRAM_TTS_BIT_RATE must be 32000 or 48000")
        if self.sarvam_tts_sample_rate not in (8000, 16000, 22050, 24000):
            raise ValueError("SARVAM_TTS_SAMPLE_RATE must be 8000, 16000, 22050 or 24000 (streaming limit)")
        parsed = urlparse(self.sarvam_tts_url)
        if parsed.scheme == "http":
            if parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("SARVAM_TTS_URL must use https:// (http:// is only allowed for localhost)")
        elif parsed.scheme != "https":
            raise ValueError("SARVAM_TTS_URL must be an https:// URL")
        for speaker in (*self.sarvam_default_speakers.values(), *_split_csv(self.sarvam_tts_voices)):
            if not SPEAKER_PATTERN.fullmatch(speaker):
                raise ValueError("Sarvam speakers must be lowercase ids such as 'shubh' or 'simran_enhi_customer'")
        for code in self.sarvam_language_codes.values():
            if not LANGUAGE_CODE_PATTERN.fullmatch(code):
                raise ValueError("SARVAM_LANGUAGE_* must be BCP-47 codes such as 'hi-IN'")
        return self

    @property
    def sarvam_language_codes(self) -> dict[str, str]:
        return {"english": self.sarvam_language_english, "hindi": self.sarvam_language_hindi, "hinglish": self.sarvam_language_hinglish}

    @property
    def sarvam_default_speakers(self) -> dict[str, str]:
        return {"english": self.sarvam_speaker_english, "hindi": self.sarvam_speaker_hindi, "hinglish": self.sarvam_speaker_hinglish}

    @property
    def tts_voice_list(self) -> list[str]:
        return _split_csv(self.sarvam_tts_voices if self.tts_provider == "sarvam" else self.deepgram_tts_voices)

    @property
    def tts_allowed_voices(self) -> frozenset[str]:
        """Voices a client may name in a request, for the configured TTS provider. Nothing else is passed through.

        Includes the provider's documented catalogue (app/tts/catalogue.py) so every voice the catalogue offers can
        actually be synthesized; provider-rejected IDs still fail honestly at synthesis time.
        """
        from app.tts.catalogue import DEEPGRAM_AURA2_EN_VOICES, SARVAM_V4_FLASH_VOICES

        if self.tts_provider == "sarvam":
            documented = {v[0] for v in SARVAM_V4_FLASH_VOICES} if self.sarvam_tts_model == "bulbul:v4-flash" else set()
            return frozenset([*self.sarvam_default_speakers.values(), *documented, *self.tts_voice_list])
        return frozenset([self.deepgram_tts_model, *(v[0] for v in DEEPGRAM_AURA2_EN_VOICES), *self.tts_voice_list])

    @property
    def stt_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.stt_allowed_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
