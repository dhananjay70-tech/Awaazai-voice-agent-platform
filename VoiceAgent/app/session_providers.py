"""Per-session provider resolution shared by the browser voice pipeline and telephony calls.

A session's `provider_overrides` (fetched from the Backend's /integrations/runtime) may name the user's own
LLM/STT/TTS keys. Providers are built lazily once per session, cached on the session, and listed in
`session.runtime_providers` so they are closed when the session ends. A spec that cannot be built is remembered
as a failure (False) so it is not retried every turn; the caller then reports "not configured" honestly.
"""

from typing import Any

from app import runtime_providers
from app.config import Settings


def stt_for(session: Any, fallback: Any, settings: Settings) -> Any | None:
    spec = ((session.provider_overrides or {}).get("stt") if session is not None else None)
    if not spec:
        return fallback
    if session.runtime_stt is None:
        built = runtime_providers.build_stt(spec, settings)
        session.runtime_stt = built if built is not None else False
        if built is not None:
            session.runtime_providers.append(built)
    return session.runtime_stt or None


def tts_for(session: Any, fallback: Any, settings: Settings) -> Any | None:
    spec = ((session.provider_overrides or {}).get("tts") if session is not None else None)
    if not spec:
        return fallback
    if session.runtime_tts is None:
        built = runtime_providers.build_tts(spec, settings)
        session.runtime_tts = built if built is not None else False
        if built is not None:
            session.runtime_providers.append(built)
    return session.runtime_tts or None
