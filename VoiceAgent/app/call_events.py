"""Call lifecycle events for workflows: "call started" and "call ended".

What counts as a call: one conversation SESSION bound to a saved agent (POST /voice/session). It STARTS when that session is
first bound. It ENDS when (a) the client says so (POST /voice/session/end: new conversation, leaving the page), or (b) the
session expires or is evicted after sitting idle (the store's TTL). Closing and reopening the WebSocket is not the end of a
call: the same session simply continues.

Each event is reported to the Backend (`POST /api/v1/agents/{id}/workflows/events`) with the signed-in user's own token, which
is how the Backend decides which enabled workflows of THAT agent run. The report is made in a background task: it never delays
audio, the caller's last answer or the session endpoint, a failure is logged by category only and never raised, and a Backend
that is down just means the workflows for that event do not run (they are not queued or faked).

The transcript for "call ended" is the session's remembered history (bounded by SESSION_MAX_TURNS / SESSION_MAX_HISTORY_CHARS),
sent only to the Backend the user is signed in to and never logged.
"""

import asyncio
import logging

from app.tools import ToolsClient

logger = logging.getLogger(__name__)
MAX_TRANSCRIPT_MESSAGES = 60
MAX_MESSAGE_CHARS = 4000


class CallEvents:
    def __init__(self, tools: ToolsClient | None) -> None:
        self._tools = tools
        self._tasks: set[asyncio.Task] = set()

    @property
    def enabled(self) -> bool:
        return self._tools is not None and self._tools.configured

    def session_started(self, session_id: str, session) -> None:
        if not self.enabled or not session.agent_id or not session.knowledge_token or session.call_started:
            return
        session.call_started = True
        self._spawn(session.knowledge_token, session.agent_id, "call_started", session_id, [])

    def session_ended(self, session_id: str, session) -> None:
        """Safe to call from the store's expiry hook: it only schedules work."""
        if not self.enabled or not session.agent_id or not session.knowledge_token or session.call_ended:
            return
        session.call_ended = True
        transcript = [
            {"role": m.role, "text": m.text[:MAX_MESSAGE_CHARS]} for m in session.messages()[-MAX_TRANSCRIPT_MESSAGES:]
        ]
        self._spawn(session.knowledge_token, session.agent_id, "call_ended", session_id, transcript)

    def _spawn(self, token: str, agent_id: str, event: str, session_id: str, transcript: list[dict]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no event loop (shutdown / a sync caller): the event is dropped, never blocked on
            logger.debug("call event %s not sent: no running event loop", event)
            return
        task = loop.create_task(self._send(token, agent_id, event, session_id, transcript), name=f"call-event-{event}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(self, token: str, agent_id: str, event: str, session_id: str, transcript: list[dict]) -> None:
        try:
            await self._tools.emit_event(token=token, agent_id=agent_id, event=event, session_id=session_id, transcript=transcript)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # belt and braces: emit_event already contains its own failures
            logger.warning("call event %s failed: type=%s", event, type(exc).__name__)

    async def aclose(self, timeout: float = 5.0) -> None:
        """On shutdown give in-flight reports a moment to finish, then drop them."""
        if self._tasks:
            _, pending = await asyncio.wait(list(self._tasks), timeout=timeout)
            for task in pending:
                task.cancel()
