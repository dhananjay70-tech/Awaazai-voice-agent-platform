"""Short-lived WebSocket session tickets.

The Main Backend creates voice sessions server-to-server and receives a signed
ticket that the browser presents in the WS config message. Tickets are
self-contained HMAC-SHA256 tokens (no server-side store): they bind a session
id to an expiry and cannot be forged without the shared Backend<->VoiceAgent
secret. They are reusable until expiry so a conversation can span reconnects.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(secret: str, payload: str) -> str:
    return _b64url(hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).digest())


def mint(session_id: str, secret: str, ttl_seconds: float, *, now: float | None = None) -> tuple[str, int]:
    """Return (ticket, expires_at_unix) for `session_id`, valid for `ttl_seconds`."""
    issued = int(now if now is not None else time.time())
    expires = issued + max(1, int(ttl_seconds))
    payload = _b64url(json.dumps({"sid": session_id, "exp": expires}, separators=(",", ":")).encode("utf-8"))
    return f"{payload}.{_signature(secret, payload)}", expires


def verify(ticket: str | None, session_id: str, secret: str, *, now: float | None = None) -> bool:
    """True when `ticket` is a valid, unexpired ticket minted for `session_id`."""
    if not ticket or not secret:
        return False
    try:
        payload, _, signature = ticket.partition(".")
        if not payload or not signature or len(ticket) > 512:
            return False
        expected = _signature(secret, payload)
        if not hmac.compare_digest(signature, expected):
            return False
        claims = json.loads(_unb64url(payload))
        if claims.get("sid") != session_id or not isinstance(claims.get("exp"), int):
            return False
        return claims["exp"] > (now if now is not None else time.time())
    except Exception:
        return False
