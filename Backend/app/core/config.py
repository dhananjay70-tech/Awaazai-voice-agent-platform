"""Application settings, loaded from environment variables (and an optional .env file)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

BACKEND_DIR = Path(__file__).resolve().parents[2]

MIN_JWT_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Application ---
    app_name: str = "AwaazAI Backend"
    app_version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    api_v1_prefix: str = "/api/v1"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Comma-separated list of allowed browser origins (the Vite dev server by default).
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- Database ---
    # Either set DATABASE_URL, or the individual POSTGRES_* values below.
    database_url: SecretStr | None = None
    postgres_host: str | None = None
    postgres_port: int = 5432
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None
    postgres_db: str | None = None
    db_connect_timeout_seconds: int = 5
    # Connections per worker process = pool_size + max_overflow. Hosted poolers cap total clients
    # (e.g. Supabase session mode: 15 for the whole project), so keep this small and multiply by workers.
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)

    # --- Authentication ---
    # No default on purpose: a hardcoded secret would be a vulnerability.
    jwt_secret: SecretStr | None = None
    access_token_expire_minutes: int = 30

    # --- Rate limiting (stored in PostgreSQL, so it is shared by all workers/instances) ---
    rate_limit_enabled: bool = True
    # Number of trusted reverse proxies in front of the app. 0 = ignore X-Forwarded-For completely.
    # Set to N only when the app is reachable exclusively through exactly N proxies you control.
    trusted_proxy_count: int = Field(default=0, ge=0, le=10)
    rate_limit_register_max: int = Field(default=10, ge=1)
    rate_limit_register_window_seconds: int = Field(default=3600, ge=1, le=86_400)
    rate_limit_login_ip_max: int = Field(default=20, ge=1)
    rate_limit_login_ip_window_seconds: int = Field(default=300, ge=1, le=86_400)
    rate_limit_login_email_max: int = Field(default=10, ge=1)
    rate_limit_login_email_window_seconds: int = Field(default=900, ge=1, le=86_400)

    # Per user. Writes (upload / add website / reprocess) each cost embedding calls; searches cost one.
    rate_limit_knowledge_write_max: int = Field(default=60, ge=1)
    rate_limit_knowledge_write_window_seconds: int = Field(default=3600, ge=1, le=86_400)
    rate_limit_knowledge_search_max: int = Field(default=120, ge=1)
    rate_limit_knowledge_search_window_seconds: int = Field(default=60, ge=1, le=86_400)

    # --- Tools ---
    # Fernet key that encrypts stored tool secrets and integration credentials. Without it nothing secret can be saved.
    # Generate: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    tools_encryption_key: SecretStr | None = None
    tools_max_per_user: int = Field(default=50, ge=1)
    tools_max_response_chars: int = Field(default=8000, ge=200, le=50_000)  # hard cap on what reaches the LLM
    rate_limit_tool_call_max: int = Field(default=60, ge=1)  # per user
    rate_limit_tool_call_window_seconds: int = Field(default=60, ge=1, le=86_400)

    # --- Workflows ---
    workflows_max_per_user: int = Field(default=50, ge=1)
    workflows_max_steps: int = Field(default=20, ge=1, le=50)
    workflows_max_seconds: float = Field(default=60.0, gt=0, le=600)  # whole execution, checked between steps and inside actions
    workflows_agent_action_seconds: float = Field(default=18.0, gt=0, le=60)  # an agent waits for this one, so it is shorter
    workflows_max_running_per_user: int = Field(default=5, ge=1)
    workflows_max_step_output_chars: int = Field(default=4000, ge=200, le=50_000)
    rate_limit_workflow_run_max: int = Field(default=30, ge=1)  # per user
    rate_limit_workflow_run_window_seconds: int = Field(default=60, ge=1, le=86_400)

    # --- Conversation history ---
    # Transcripts older than this many days are deleted (whole conversations, messages included). 0 = keep until a user deletes them.
    conversations_retention_days: int = Field(default=0, ge=0, le=3650)
    conversations_max_messages: int = Field(default=2000, ge=10, le=20_000)  # saved per conversation
    # A conversation still "in progress" this long after its last write was interrupted (the voice service stopped or restarted).
    conversations_stale_after_seconds: int = Field(default=6 * 3600, ge=60, le=7 * 86_400)

    # --- Telephony (Plivo, Twilio, and modular providers) ---
    # Where providers reach THIS backend (webhooks) and the VoiceAgent audio WebSocket. Both must be public and secure (https / wss);
    # on Render these are the services' onrender.com (or custom-domain) URLs. Unset = inbound calling cannot be enabled.
    telephony_public_base_url: str | None = None  # e.g. https://awaazai-backend.onrender.com
    telephony_voice_ws_url: str | None = None  # e.g. wss://awaazai-voiceagent.onrender.com/telephony/plivo/stream
    telephony_twilio_voice_ws_url: str | None = None  # optional override; otherwise derived from TELEPHONY_VOICE_WS_URL
    # Shared by Backend and VoiceAgent only: VoiceAgent presents it to claim a call and to report its end. Never sent to a browser.
    telephony_internal_secret: SecretStr | None = None
    telephony_plivo_api_base: str = "https://api.plivo.com/v1"
    telephony_twilio_api_base: str = "https://api.twilio.com/2010-04-01"
    telephony_api_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    telephony_call_token_ttl_seconds: int = Field(default=120, ge=30, le=900)  # how long the single-use stream token can be claimed
    telephony_max_call_minutes: int = Field(default=25, ge=1, le=28)  # below the 30-minute access-token lifetime the call's tools/knowledge use
    telephony_max_concurrent_calls_per_user: int = Field(default=5, ge=1, le=100)
    rate_limit_telephony_connect_max: int = Field(default=10, ge=1)  # credential checks per user per window
    rate_limit_telephony_connect_window_seconds: int = Field(default=3600, ge=1, le=86_400)
    rate_limit_telephony_provision_max: int = Field(default=5, ge=1)  # number purchases per user per window
    rate_limit_telephony_provision_window_seconds: int = Field(default=86_400, ge=1, le=86_400)

    # --- Account integrations (per-user LLM / STT / TTS provider keys) ---
    # Shared by Backend and VoiceAgent only: VoiceAgent presents it (with the user's own token) to fetch the provider
    # overrides a session should use. Never sent to a browser. Unset = /integrations/runtime answers 503.
    integrations_internal_secret: SecretStr | None = None

    # --- Automated agent tests ---
    agent_tests_turn_timeout_seconds: float = Field(default=60.0, gt=0, le=300)  # per agent reply (and for the optional AI judge)
    agent_tests_max_batch: int = Field(default=10, ge=1, le=50)  # tests per batch run
    agent_tests_max_concurrent: int = Field(default=3, ge=1, le=20)  # tests running at once across all users (provider calls stay bounded)
    agent_tests_max_per_user: int = Field(default=200, ge=1)
    rate_limit_agent_test_run_max: int = Field(default=60, ge=1)  # runs per user per window; each one calls the AI model
    rate_limit_agent_test_run_window_seconds: int = Field(default=3600, ge=1, le=86_400)
    rate_limit_voice_session_max: int = Field(default=60, ge=1)  # browser voice sessions per user per window
    rate_limit_voice_session_window_seconds: int = Field(default=3600, ge=1, le=86_400)
    analytics_max_range_days: int = Field(default=366, ge=1, le=3650)

    # --- Workspaces, invitations and email ---
    # Where the web app lives: invitation links point here (the token travels in the URL fragment, so servers never see it).
    app_base_url: str = "http://localhost:5173"
    invitation_expire_hours: int = Field(default=168, ge=1, le=24 * 30)
    # Development only: when email is not configured, return the invitation link to the inviter instead of refusing. None = on
    # outside production, off in production. Setting it to true in production is rejected at startup.
    invitation_dev_links: bool | None = None
    workspaces_max_per_user: int = Field(default=10, ge=1, le=100)
    rate_limit_invite_max: int = Field(default=20, ge=1)  # per user: create + resend
    rate_limit_invite_window_seconds: int = Field(default=3600, ge=1, le=86_400)
    rate_limit_invite_accept_max: int = Field(default=20, ge=1)  # per user: lookup + accept
    rate_limit_invite_accept_window_seconds: int = Field(default=900, ge=1, le=86_400)
    smtp_host: str | None = None  # without it no email is ever sent
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_timeout_seconds: float = Field(default=10.0, gt=0, le=60)

    # --- VoiceAgent service ---
    voice_agent_base_url: str | None = None
    voice_agent_timeout_seconds: float = 5.0

    # --- Knowledge base (RAG) ---
    # Embeddings use Gemini through the official google-genai SDK. No default key: without one, ingestion and
    # search answer 503 embedding_not_configured instead of pretending to work.
    gemini_api_key: SecretStr | None = None
    embedding_model: str = "gemini-embedding-001"
    embedding_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    knowledge_max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    knowledge_max_pdf_pages: int = Field(default=300, ge=1, le=5000)
    knowledge_max_text_chars: int = Field(default=1_000_000, ge=1000)  # extracted text kept per source
    knowledge_max_sources_per_user: int = Field(default=100, ge=1)
    knowledge_max_chunks_per_source: int = Field(default=1500, ge=1, le=10_000)
    knowledge_chunk_size: int = Field(default=1000, ge=200, le=4000)  # characters
    knowledge_chunk_overlap: int = Field(default=150, ge=0, le=1000)
    knowledge_website_max_bytes: int = Field(default=5 * 1024 * 1024, ge=1024)
    knowledge_website_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    knowledge_website_max_redirects: int = Field(default=3, ge=0, le=10)
    knowledge_search_top_k: int = Field(default=6, ge=1, le=20)
    # Cosine similarity (1 = identical). Chunks scoring below this are not returned.
    # Calibrated on live gemini-embedding-001 vectors: relevant matches scored 0.61-0.69, an unrelated question 0.48.
    knowledge_min_score: float = Field(default=0.55, ge=0.0, le=1.0)

    @field_validator("telephony_public_base_url", "telephony_voice_ws_url", "telephony_twilio_voice_ws_url", "telephony_internal_secret", mode="before")
    @classmethod
    def blank_telephony_means_unset(cls, value):
        return None if isinstance(value, str) and not value.strip() else (value.strip() if isinstance(value, str) else value)

    @field_validator("smtp_host", "smtp_username", "smtp_from", "smtp_password", "invitation_dev_links", "integrations_internal_secret", mode="before")
    @classmethod
    def blank_means_unset(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def dev_invitation_links(self) -> bool:
        return (not self.is_production) if self.invitation_dev_links is None else self.invitation_dev_links

    @field_validator("tools_encryption_key", mode="before")
    @classmethod
    def blank_tools_key_means_missing(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def blank_key_means_missing(cls, value):
        # `GEMINI_API_KEY=` (empty) in .env must behave like "not configured", not like a real key.
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _validate_security(self) -> "Settings":
        if self.knowledge_chunk_overlap >= self.knowledge_chunk_size:
            raise ValueError("KNOWLEDGE_CHUNK_OVERLAP must be smaller than KNOWLEDGE_CHUNK_SIZE")
        if self.jwt_secret is not None:
            if len(self.jwt_secret.get_secret_value()) < MIN_JWT_SECRET_LENGTH:
                raise ValueError(f"JWT_SECRET must be at least {MIN_JWT_SECRET_LENGTH} characters long")
        if self.telephony_public_base_url and not self.telephony_public_base_url.startswith("https://"):
            raise ValueError("TELEPHONY_PUBLIC_BASE_URL must start with https:// (providers call webhooks over HTTPS)")
        if self.telephony_voice_ws_url and not self.telephony_voice_ws_url.startswith("wss://"):
            raise ValueError("TELEPHONY_VOICE_WS_URL must start with wss:// (call audio is never sent unencrypted)")
        if self.telephony_twilio_voice_ws_url and not self.telephony_twilio_voice_ws_url.startswith("wss://"):
            raise ValueError("TELEPHONY_TWILIO_VOICE_WS_URL must start with wss:// (call audio is never sent unencrypted)")
        if self.telephony_internal_secret is not None and len(self.telephony_internal_secret.get_secret_value()) < 32:
            raise ValueError("TELEPHONY_INTERNAL_SECRET must be at least 32 characters")
        if self.integrations_internal_secret is not None and len(self.integrations_internal_secret.get_secret_value()) < 32:
            raise ValueError("INTEGRATIONS_INTERNAL_SECRET must be at least 32 characters")
        if self.environment == "production":
            if self.invitation_dev_links:
                raise ValueError("INVITATION_DEV_LINKS must not be enabled when ENVIRONMENT=production")
            if self.jwt_secret is None:
                raise ValueError("JWT_SECRET is required when ENVIRONMENT=production")
            if "*" in self.cors_origin_list:
                raise ValueError("CORS_ORIGINS must not contain '*' when ENVIRONMENT=production")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def voice_ws_url_for(self, provider: str) -> str | None:
        if provider == "twilio":
            if self.telephony_twilio_voice_ws_url:
                return self.telephony_twilio_voice_ws_url
            if self.telephony_voice_ws_url:
                if self.telephony_voice_ws_url.endswith("/telephony/plivo/stream"):
                    return self.telephony_voice_ws_url[: -len("/telephony/plivo/stream")] + "/telephony/twilio/stream"
                parsed = urlparse(self.telephony_voice_ws_url)
                return f"wss://{parsed.netloc}/telephony/twilio/stream"
            return None
        return self.telephony_voice_ws_url

    @property
    def sqlalchemy_database_url(self) -> URL | None:
        """The SQLAlchemy URL (psycopg 3 driver), or None when no database is configured."""
        if self.database_url is not None:
            raw = self.database_url.get_secret_value().strip()
            for prefix in ("postgresql://", "postgres://"):
                if raw.startswith(prefix):
                    raw = "postgresql+psycopg://" + raw[len(prefix):]
            return make_url(raw)
        if self.postgres_host and self.postgres_user and self.postgres_db:
            return URL.create(
                drivername="postgresql+psycopg",
                username=self.postgres_user,
                password=self.postgres_password.get_secret_value() if self.postgres_password else None,
                host=self.postgres_host,
                port=self.postgres_port,
                database=self.postgres_db,
            )
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
