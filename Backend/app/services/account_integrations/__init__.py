"""Account-level provider integrations: the LLM, speech-to-text and text-to-speech providers a user's voice
environment is built from, plus their connection status.

Same contract as the agent-tool integrations (services/tools/integrations.py): a provider declares the
credentials it needs and a `validate` that asks the REAL service whether they work. A connection is only ever
stored as "connected" after that check succeeds; credentials are Fernet-encrypted and never returned.

These providers are different from tool integrations: they are not agent tools. Instead the VoiceAgent asks the
Backend (GET /integrations/runtime, shared-secret + the user's own token) which providers THIS user's sessions
should use, so a configured key actually changes what the voice pipeline calls — without the key ever reaching
the browser.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.services.tools.http_exec import HttpResult, HttpToolError, send_request
from app.services.tools.integrations import IntegrationError

MODEL_RE = re.compile(r"^[A-Za-z0-9._~:/@+\-]{1,120}$")
ACCOUNT_ID_RE = re.compile(r"^[a-f0-9]{20,64}$")


def _call(ctx, method: str, url: str, headers: dict[str, str], *, params: dict[str, str] | None = None) -> HttpResult:
    try:
        return send_request(method=method, url=url, headers=headers, params=params, timeout=8, max_bytes=64 * 1024,
                            resolver=ctx["resolver"], transport=ctx["transport"])
    except HttpToolError as exc:
        raise IntegrationError(f"Could not reach the provider: {exc.message}") from None


def _status(response: HttpResult, ok: tuple[int, ...] = (200,)) -> None:
    if response.status_code in (401, 403):
        raise IntegrationError("The provider rejected these credentials.", rejected=True)
    if response.status_code not in ok:
        raise IntegrationError(f"The provider could not validate the credentials (HTTP {response.status_code}).")


def _clean_settings(raw: dict[str, str], spec: list[dict[str, Any]]) -> dict[str, str]:
    """Keep only declared settings, apply defaults, enforce the model/account patterns."""
    out: dict[str, str] = {}
    for item in spec:
        name = item["name"]
        value = (raw.get(name) or "").strip() or str(item.get("default") or "")
        if item.get("required") and not value:
            raise IntegrationError(f"{item['label']} is required.")
        if not value:
            continue
        pattern = item.get("pattern")
        if pattern == "model" and not MODEL_RE.match(value):
            raise IntegrationError(f"{item['label']} is not a valid model id.")
        if pattern == "account_id" and not ACCOUNT_ID_RE.match(value):
            raise IntegrationError("The Cloudflare account id must be the 32-character hex id from the dashboard URL.")
        out[name] = value[:120]
    return out


def _merged(credentials: dict[str, str], settings: dict[str, str]) -> dict[str, str]:
    return {**credentials, **settings}


@dataclass(frozen=True)
class AccountProvider:
    key: str
    title: str
    description: str
    kind: str  # llm | stt | tts — decides which slot of the voice pipeline it fills
    credentials: list[dict[str, str]]
    settings: list[dict[str, Any]] = field(default_factory=list)
    setup_help: str = ""

    def describe(self) -> dict[str, Any]:
        return {
            "key": self.key, "title": self.title, "description": self.description, "kind": self.kind,
            "credentials": self.credentials, "settings": self.settings, "setup_help": self.setup_help,
        }


# ------------------------------------------------------------------ LLM providers (validated against their model-list APIs)

def _validate_openai(credentials: dict[str, str], settings: dict[str, str], ctx) -> str:
    response = _call(ctx, "GET", "https://api.openai.com/v1/models", {"Authorization": f"Bearer {credentials['api_key']}"})
    _status(response)
    return settings.get("model") or "OpenAI"


def _validate_gemini(credentials: dict[str, str], settings: dict[str, str], ctx) -> str:
    response = _call(ctx, "GET", "https://generativelanguage.googleapis.com/v1beta/models", {"x-goog-api-key": credentials["api_key"]})
    _status(response)
    return settings.get("model") or "Gemini"


def _validate_groq(credentials: dict[str, str], settings: dict[str, str], ctx) -> str:
    response = _call(ctx, "GET", "https://api.groq.com/openai/v1/models", {"Authorization": f"Bearer {credentials['api_key']}"})
    _status(response)
    return settings.get("model") or "Groq"


def _validate_openrouter(credentials: dict[str, str], settings: dict[str, str], ctx) -> str:
    response = _call(ctx, "GET", "https://openrouter.ai/api/v1/auth/key", {"Authorization": f"Bearer {credentials['api_key']}"})
    _status(response)
    try:
        label = str(json.loads(response.text)["data"].get("label") or "")[:100]
    except (ValueError, KeyError, TypeError, AttributeError):
        label = ""
    return label or settings.get("model") or "OpenRouter"


def _validate_cloudflare(credentials: dict[str, str], settings: dict[str, str], ctx) -> str:
    account = settings["account_id"]
    response = _call(ctx, "GET", f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/models/search",
                     {"Authorization": f"Bearer {credentials['api_key']}"})
    _status(response)
    return settings.get("model") or "Cloudflare Workers AI"


_API_KEY = [{"name": "api_key", "label": "API key", "help": "Created in the provider's dashboard. Stored encrypted; never shown again."}]
_MODEL_SETTING = {"name": "model", "label": "Model", "help": "Model id the agent should use (e.g. gpt-4o-mini).", "required": False, "default": "", "pattern": "model"}

LLM_PROVIDERS = {
    "llm_openai": AccountProvider(
        key="llm_openai", title="OpenAI", kind="llm",
        description="GPT models write the agent's replies. Your key is used only for your own sessions.",
        credentials=_API_KEY, settings=[{**_MODEL_SETTING, "default": "gpt-4o-mini"}],
        setup_help="platform.openai.com → API keys → create a secret key.",
    ),
    "llm_gemini": AccountProvider(
        key="llm_gemini", title="Google Gemini", kind="llm",
        description="Gemini models write the agent's replies. Your key is used only for your own sessions.",
        credentials=_API_KEY, settings=[{**_MODEL_SETTING, "default": "gemini-2.5-flash"}],
        setup_help="aistudio.google.com → Get API key.",
    ),
    "llm_groq": AccountProvider(
        key="llm_groq", title="Groq", kind="llm",
        description="Fast open models (Llama and others) write the agent's replies.",
        credentials=_API_KEY, settings=[{**_MODEL_SETTING, "default": "llama-3.3-70b-versatile"}],
        setup_help="console.groq.com → API Keys.",
    ),
    "llm_openrouter": AccountProvider(
        key="llm_openrouter", title="OpenRouter", kind="llm",
        description="One key for hundreds of models through OpenRouter.",
        credentials=_API_KEY, settings=[_MODEL_SETTING],
        setup_help="openrouter.ai → Keys. Pick a model id such as openai/gpt-4o-mini.",
    ),
    "llm_cloudflare": AccountProvider(
        key="llm_cloudflare", title="Cloudflare Workers AI", kind="llm",
        description="Run open models on Cloudflare's edge with your account's API token.",
        credentials=_API_KEY,
        settings=[
            {"name": "account_id", "label": "Account ID", "help": "The 32-character id in your Cloudflare dashboard URL.", "required": True, "pattern": "account_id"},
            {**_MODEL_SETTING, "default": "@cf/meta/llama-3.3-70b-instruct-fp8-fast"},
        ],
        setup_help="dash.cloudflare.com → Workers AI → use template / API token with Workers AI permissions.",
    ),
}

# ------------------------------------------------------------------ speech providers

def _validate_deepgram(credentials: dict[str, str], settings: dict[str, str], ctx) -> str:
    response = _call(ctx, "GET", "https://api.deepgram.com/v1/projects", {"Authorization": f"Token {credentials['api_key']}"})
    _status(response)
    return "Deepgram"


def _validate_sarvam(credentials: dict[str, str], settings: dict[str, str], ctx) -> str:
    response = _call(ctx, "GET", "https://api.sarvam.ai/voices", {"api-subscription-key": credentials["api_key"]})
    _status(response)
    return "Sarvam AI"


SPEECH_PROVIDERS = {
    "stt_deepgram": AccountProvider(
        key="stt_deepgram", title="Deepgram (speech-to-text)", kind="stt",
        description="Streaming speech recognition for the voice pipeline. Your key replaces the deployment's for your sessions.",
        credentials=_API_KEY, settings=[{**_MODEL_SETTING, "default": "nova-3"}],
        setup_help="console.deepgram.com → API Keys.",
    ),
    "tts_deepgram": AccountProvider(
        key="tts_deepgram", title="Deepgram (text-to-speech)", kind="tts",
        description="Aura voices for speech output. Your key replaces the deployment's for your sessions.",
        credentials=_API_KEY, settings=[],
        setup_help="console.deepgram.com → API Keys (same account as speech-to-text works).",
    ),
    "tts_sarvam": AccountProvider(
        key="tts_sarvam", title="Sarvam AI (text-to-speech)", kind="tts",
        description="Bulbul voices with Hindi and Hinglish support for speech output.",
        credentials=_API_KEY, settings=[],
        setup_help="dashboard.sarvam.ai → API Keys.",
    ),
}

PROVIDERS: dict[str, AccountProvider] = {**LLM_PROVIDERS, **SPEECH_PROVIDERS}

_VALIDATORS = {
    "llm_openai": _validate_openai, "llm_gemini": _validate_gemini, "llm_groq": _validate_groq,
    "llm_openrouter": _validate_openrouter, "llm_cloudflare": _validate_cloudflare,
    "stt_deepgram": _validate_deepgram, "tts_deepgram": _validate_deepgram, "tts_sarvam": _validate_sarvam,
}

# Maps a stored integration key to the provider name VoiceAgent's per-session factories understand.
_RUNTIME_PROVIDER = {
    "llm_openai": "openai", "llm_gemini": "gemini", "llm_groq": "groq", "llm_openrouter": "openrouter", "llm_cloudflare": "cloudflare",
    "stt_deepgram": "deepgram", "tts_deepgram": "deepgram", "tts_sarvam": "sarvam",
}


def get(key: str) -> AccountProvider | None:
    return PROVIDERS.get(key)


def validate(key: str, credentials: dict[str, str], raw_settings: dict[str, str], ctx) -> tuple[str, dict[str, str]]:
    """-> (account_label, merged_values_to_store). Raises IntegrationError."""
    provider = PROVIDERS[key]
    wanted = {c["name"] for c in provider.credentials}
    if set(credentials) != wanted or not all(v.strip() for v in credentials.values()):
        raise IntegrationError("Enter " + ", ".join(c["label"] for c in provider.credentials) + ".")
    clean_creds = {k: v.strip() for k, v in credentials.items()}
    settings = _clean_settings(raw_settings or {}, provider.settings)
    label = _VALIDATORS[key](clean_creds, settings, ctx)
    return label, _merged(clean_creds, settings)


def runtime_spec(key: str, stored: dict[str, str]) -> dict[str, str]:
    """The per-session override the VoiceAgent builds a provider from. Contains the API key: Backend -> VoiceAgent only."""
    spec = {"provider": _RUNTIME_PROVIDER[key], **{k: v for k, v in stored.items() if k != "api_key"}, "api_key": stored["api_key"]}
    return spec


def describe() -> list[dict[str, Any]]:
    return [p.describe() for p in PROVIDERS.values()]
