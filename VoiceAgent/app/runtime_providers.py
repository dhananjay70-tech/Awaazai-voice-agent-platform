"""Builds per-session LLM/STT/TTS providers from the overrides the Backend returns for a user who connected
their own provider keys in the dashboard (see app/integrations.py and Backend app/services/account_integrations).

Only provider names the Backend registry can emit are accepted; anything else returns None and the session falls
back to the deployment-configured provider. Endpoint URLs always come from Settings — a stored override can never
point the pipeline at an arbitrary host.
"""

import logging
from typing import Any

from app.config import Settings
from app.llm.base import LLMProvider
from app.llm.gemini import GeminiProvider
from app.llm.openai_compat import OpenAICompatProvider
from app.stt.base import STTProvider
from app.stt.deepgram import DeepgramProvider
from app.tts.base import TTSProvider
from app.tts.deepgram import DeepgramTtsProvider
from app.tts.sarvam import SarvamTtsProvider

logger = logging.getLogger(__name__)

_LLM_OPENAI_BASE = "https://api.openai.com/v1"
_LLM_GROQ_BASE = "https://api.groq.com/openai/v1"
_LLM_OPENROUTER_BASE = "https://openrouter.ai/api/v1"


def _common_llm(settings: Settings) -> dict[str, Any]:
    return {
        "temperature": settings.llm_temperature,
        "max_output_tokens": settings.llm_max_output_tokens,
        "timeout_seconds": settings.llm_timeout_seconds,
        "connect_timeout_seconds": settings.llm_connect_timeout_seconds,
    }


def build_llm(spec: dict[str, str] | None, settings: Settings) -> LLMProvider | None:
    """One user-keyed LLM provider, or None when the spec is unusable (caller falls back / reports not configured)."""
    if not spec:
        return None
    api_key = spec.get("api_key", "").strip()
    model = spec.get("model", "").strip()
    if not api_key:
        return None
    name = spec.get("provider", "")
    try:
        if name == "gemini":
            return GeminiProvider(api_key=api_key, model=model or settings.gemini_model,
                                  timeout_seconds=settings.llm_timeout_seconds,
                                  temperature=settings.llm_temperature,
                                  max_output_tokens=settings.llm_max_output_tokens)
        if name == "openai":
            return OpenAICompatProvider(name="openai", base_url=_LLM_OPENAI_BASE, api_key=api_key,
                                        model=model or "gpt-4o-mini", model_env_var="OPENAI_MODEL", **_common_llm(settings))
        if name == "groq":
            return OpenAICompatProvider(name="groq", base_url=_LLM_GROQ_BASE, api_key=api_key,
                                        model=model or settings.groq_model, model_env_var="GROQ_MODEL", **_common_llm(settings))
        if name == "openrouter":
            return OpenAICompatProvider(name="openrouter", base_url=_LLM_OPENROUTER_BASE, api_key=api_key,
                                        model=model or settings.openrouter_model, model_env_var="OPENROUTER_MODEL",
                                        **_common_llm(settings))
        if name == "cloudflare":
            account_id = spec.get("account_id", "").strip()
            if not account_id:
                return None
            return OpenAICompatProvider(
                name="cloudflare",
                base_url=f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
                api_key=api_key, model=model or settings.cloudflare_model, model_env_var="CLOUDFLARE_MODEL",
                **_common_llm(settings),
            )
    except Exception:
        logger.warning("could not build the session LLM provider %s", name, exc_info=False)
        return None
    return None


def build_stt(spec: dict[str, str] | None, settings: Settings) -> STTProvider | None:
    """User-keyed speech-to-text provider (Deepgram is the only STT VoiceAgent speaks)."""
    if not spec or spec.get("provider") != "deepgram":
        return None
    api_key = spec.get("api_key", "").strip()
    if not api_key:
        return None
    try:
        return DeepgramProvider(
            api_key=api_key,
            model=spec.get("model", "").strip() or settings.deepgram_model,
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
    except Exception:
        logger.warning("could not build the session STT provider", exc_info=False)
        return None


def build_tts(spec: dict[str, str] | None, settings: Settings) -> TTSProvider | None:
    """User-keyed text-to-speech provider (Deepgram Aura or Sarvam Bulbul)."""
    if not spec:
        return None
    api_key = spec.get("api_key", "").strip()
    if not api_key:
        return None
    name = spec.get("provider", "")
    try:
        if name == "deepgram":
            return DeepgramTtsProvider(
                api_key=api_key,
                default_voice=settings.deepgram_tts_model,
                url=settings.deepgram_tts_url,
                bit_rate=settings.deepgram_tts_bit_rate,
                timeout_seconds=settings.tts_timeout_seconds,
                max_connections=settings.tts_max_concurrent_requests,
            )
        if name == "sarvam":
            return SarvamTtsProvider(
                api_key=api_key,
                url=settings.sarvam_tts_url,
                model=settings.sarvam_tts_model,
                language_codes=settings.sarvam_language_codes,
                default_speakers=settings.sarvam_default_speakers,
                sample_rate=settings.sarvam_tts_sample_rate,
                bitrate=settings.sarvam_tts_bitrate,
                timeout_seconds=settings.tts_timeout_seconds,
                max_connections=settings.tts_max_concurrent_requests,
            )
    except Exception:
        logger.warning("could not build the session TTS provider %s", name, exc_info=False)
        return None
    return None
