"""Chat use cases (blocking and streaming): session history + system instruction + provider call.

No HTTP or SDK details here. Lock order is always: session lock first, then a generation slot, so a request that
is merely waiting for a busy session never occupies one of the limited Gemini slots.
"""

import asyncio
import logging
import time
import traceback
from collections.abc import AsyncIterator, Callable

from app.config import Settings
from app.errors import AppError, LLMBadResponseError, LLMNotConfiguredError, LLMTimeoutError
from app.knowledge import KnowledgeClient, KnowledgeResult
from app.limits import GenerationLimiter
from app.llm.base import ChatMessage, LLMProvider, ToolCall, ToolTurn
from app.prompts import build_system_instruction
from app.sessions import Session, SessionStore
from app.streaming import DoneEvent, StartEvent, StreamEvent, TokenEvent
from app.tools import ToolOutcome, ToolPhase, ToolsClient, is_affirmative

logger = logging.getLogger(__name__)


def _citations(snippets) -> list[dict]:
    """One entry per retrieved source, listing the sections that contributed, in retrieval order."""
    cited: dict[str, dict] = {}
    for snippet in snippets:
        entry = cited.setdefault(snippet.source_id or snippet.source, {"name": snippet.source, "sections": []})
        if snippet.section and snippet.section not in entry["sections"]:
            entry["sections"].append(snippet.section)
    return list(cited.values())


class ChatService:
    def __init__(
        self,
        provider: LLMProvider | None,
        store: SessionStore,
        settings: Settings,
        clock: Callable[[], float] = time.monotonic,  # monotonic: immune to wall-clock changes; injectable for tests
        knowledge: KnowledgeClient | None = None,  # RAG; None = answers are not grounded in a knowledge base
        tools: ToolsClient | None = None,  # None = agents cannot call tools
        provider_factory: Callable[[dict], LLMProvider | None] | None = None,  # builds a session's own LLM from its stored override
    ) -> None:
        self._provider = provider  # None when no API key is configured
        self._provider_factory = provider_factory
        self._knowledge = knowledge
        self._tools = tools
        self.call_events = None  # set by main: reports call started / ended to the Backend's workflows
        self.history = None  # set by main: HistoryRecorder (conversation history), or None
        self._max_tool_calls = settings.tools_max_calls_per_turn
        self._max_tool_chars = settings.tools_max_context_chars
        self._store = store
        self._clock = clock
        self._lock_timeout = settings.session_lock_timeout_seconds
        self._idle_timeout = settings.llm_timeout_seconds  # longest wait for the next stream chunk
        self._stream_timeout = settings.llm_stream_timeout_seconds  # longest whole streamed generation
        self.limiter = GenerationLimiter(settings.llm_max_concurrent_generations, settings.generation_queue_timeout_seconds)

    def provider_status(self) -> list[dict]:
        """Names, models and health of the configured LLM providers (no secrets); [] when none is configured."""
        if self._provider is None:
            return []
        status = getattr(self._provider, "status", None)
        if status is not None:
            return status()
        return [{"provider": getattr(self._provider, "name", "llm"), "model": self._provider.model, "priority": 1, "configured": True,
                 "state": "available", "cooldown_remaining_seconds": 0, "last_failure": None, "successes": 0, "failures": 0}]

    @property
    def knowledge_available(self) -> bool:
        return self._knowledge is not None and self._knowledge.configured

    @property
    def model(self) -> str | None:
        return self._provider.model if self._provider else None

    def provider_for(self, session: Session) -> LLMProvider | None:
        """The LLM this session answers with: the user's own configured provider when the Backend supplied an
        override for it, otherwise the deployment-configured provider (which may itself be None)."""
        spec = (session.provider_overrides or {}).get("llm")
        if not spec:
            return self._provider
        if session.runtime_llm is None:
            built = self._provider_factory(spec) if self._provider_factory else None
            session.runtime_llm = built if built is not None else False  # False = tried and failed: do not retry every turn
            if built is not None:
                session.runtime_providers.append(built)
        return session.runtime_llm or None

    @property
    def stream_send_timeout(self) -> float:
        """How long a client may take to accept one event before the stream is dropped."""
        return self._idle_timeout

    async def _retrieve_knowledge(self, session: Session, message: str) -> KnowledgeResult | None:
        """The agent's relevant knowledge for this message, or None (no agent bound, no token, or lookup failed)."""
        if self._knowledge is None or not self._knowledge.configured or not session.agent_id or not session.knowledge_token:
            reason = (
                "backend_not_configured" if self._knowledge is None or not self._knowledge.configured
                else "no_agent" if not session.agent_id else "no_token"
            )
            session.last_knowledge = {"enabled": False, "reason": reason, "searched_sources": 0, "passages": 0}
            logger.warning("knowledge lookup skipped: reason=%s", reason)  # why this answer is not grounded
            return None
        history = session.messages()
        previous = next((m.text for m in reversed(history) if m.role == "user"), "")
        # A follow-up such as "and how much is it?" means little alone: search with the previous question as well.
        query = f"{previous}\n{message}" if previous else message
        started = self._clock()
        result = await self._knowledge.search(token=session.knowledge_token, agent_id=session.agent_id, query=query)
        snippets = result.snippets if result else []
        session.last_knowledge = {
            "enabled": True, "ok": result is not None,
            "searched_sources": result.searched_sources if result else 0, "passages": len(snippets),
            "focus": len(result.focus) if result else 0,
            "evidence": [s.evidence for s in snippets],
            "context_chars": sum(len(s.text) for s in snippets),
            "attached_sources": result.attached_sources if result else 0,
            "strict": result.strict if result else True,
            # Citations: exactly the passages that went into the prompt (name + section), never anything else.
            "sources": _citations(snippets),
        }
        # Metadata only: ids, counts and scores. Never the query, the excerpts or the token.
        logger.info(
            "knowledge lookup: ok=%s searched_sources=%s passages=%d focus=%d evidence=%s context_chars=%d source_ids=%s "
            "scores=%s latency_ms=%.0f",
            result is not None, getattr(result, "searched_sources", "-"), len(snippets), session.last_knowledge["focus"],
            session.last_knowledge["evidence"], session.last_knowledge["context_chars"],
            sorted({s.source_id for s in snippets if s.source_id}), [round(s.score, 3) for s in snippets],
            (self._clock() - started) * 1000,
        )
        return result

    # ------------------------------------------------------------------ stateless tasks for workflows

    async def complete(self, *, system_instruction: str, text: str) -> str:
        """One-shot model call with no session and no history (workflow summarize / extract). The instruction is
        server-written; `text` is data. Uses the same provider chain (and fallback) as conversations."""
        if self._provider is None:
            raise LLMNotConfiguredError()
        async with self.limiter.slot():
            return await self._provider.generate(system_instruction=system_instruction, messages=[ChatMessage("user", text)])

    # ------------------------------------------------------------------ conversation history (never raises, never waits)

    def _history_user(self, session_id: str, message: str) -> int | None:
        """Save the user's message (it was transcribed or typed successfully). Returns this turn's number, or None if not recorded."""
        if self.history is None:
            return None
        try:
            turn = self.history.next_turn(session_id)
            self.history.message(session_id, "user", message, turn)
            return turn
        except Exception as exc:
            logger.warning("history user message not queued: type=%s", type(exc).__name__)
            return None

    def _history_assistant(self, session_id: str, turn: int | None, reply: str, session: Session) -> None:
        """Save the finalized reply once, with what tools and knowledge did this turn (names, statuses, counts only)."""
        if self.history is None or turn is None:
            return
        try:
            meta: dict = {"model": self.model}
            tools = session.last_tools or {}
            if tools.get("enabled"):
                meta["tools"] = {k: tools[k] for k in ("ok", "available", "calls") if k in tools}
            knowledge = session.last_knowledge or {}
            if knowledge.get("enabled"):
                meta["knowledge"] = {"passages": knowledge.get("passages", 0), "searched_sources": knowledge.get("searched_sources", 0)}
            self.history.message(session_id, "assistant", reply, turn, meta)
        except Exception as exc:
            logger.warning("history assistant message not queued: type=%s", type(exc).__name__)

    def _history_failed(self, session_id: str, code: str) -> None:
        if self.history is not None:
            try:
                self.history.turn_failed(session_id, code)
            except Exception:
                pass

    # ------------------------------------------------------------------ tools

    async def _tool_phase(self, session: Session, message: str, system_instruction: str, messages: list[ChatMessage]) -> ToolPhase | None:
        """The tool phase can never break a conversation: anything unexpected becomes "no tools this turn"."""
        try:
            return await self._tool_phase_inner(session, message, system_instruction, messages)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("tool phase crashed; continuing the turn without tools")
            session.last_tools = {"enabled": True, "ok": False, "available": 0, "calls": []}
            session.pending_tool = None
            return None

    async def _tool_phase_inner(self, session: Session, message: str, system_instruction: str, messages: list[ChatMessage]) -> ToolPhase | None:
        """Let the model pick this agent's tools, run them through the Backend, and return the results for the final answer.

        None = this agent has no tools (or they cannot be loaded): the turn is an ordinary one. Every failure here is
        contained: the turn always continues, and the model is told when tools were unavailable so it cannot claim to
        have used one. The model only ever NAMES a call; validation, permissions and execution are the Backend's.
        """
        session.last_tools = {"enabled": False}
        pending, session.pending_tool = session.pending_tool, None  # a pending confirmation lives for exactly one user message
        provider = self.provider_for(session)
        if (self._tools is None or not self._tools.configured or not session.agent_id or not session.knowledge_token
                or not getattr(provider, "supports_tools", False)):
            return None
        token, agent_id = session.knowledge_token, session.agent_id
        defs = await self._tools.definitions(token=token, agent_id=agent_id)
        if defs is None:
            session.last_tools = {"enabled": True, "ok": False, "available": 0, "calls": []}
            return None
        if not defs:
            session.last_tools = {"enabled": True, "ok": True, "available": 0, "calls": []}
            return None
        by_name = {d.name: d for d in defs}
        executed: list[tuple[str, ToolOutcome]] = []
        problem: str | None = None

        async def execute(name: str, args: dict, confirmed: bool) -> ToolOutcome:
            if name not in by_name:  # the model named something it was not offered: never forwarded
                logger.warning("model requested a tool it was not offered")
                return ToolOutcome("error", message="That tool does not exist.", error_code="unknown_tool")
            outcome = await self._tools.call(token=token, agent_id=agent_id, name=name, arguments=args, confirmed=confirmed)
            if outcome.status == "confirmation_required":
                session.pending_tool = {"name": name, "args": args}  # remembered exactly as proposed
            return outcome

        if pending is not None and is_affirmative(message):
            # The user said yes to the action they were just asked about: run EXACTLY that call, with confirmed=true. The
            # model is not consulted, so it cannot change what was agreed.
            executed.append((pending["name"], await execute(pending["name"], pending["args"], True)))
        else:
            instruction = system_instruction + "\n" + self._decision_rules(defs)
            turns: list[ToolTurn] = []
            calls_made = 0
            while calls_made < self._max_tool_calls:
                try:
                    async with self.limiter.slot():
                        decision = await asyncio.wait_for(
                            provider.select_tools(system_instruction=instruction, messages=messages, tools=defs, tool_turns=turns),
                            self._stream_timeout,
                        )
                except (AppError, TimeoutError) as exc:
                    logger.warning("tool selection failed: %s", getattr(exc, "code", type(exc).__name__))
                    # If a tool already ran, its result is real and is still handed to the answer: only a turn in which
                    # NOTHING could be run is reported as "tools unavailable".
                    problem = None if executed else "unavailable"
                    break
                if not decision.calls:
                    break
                results: list[dict] = []
                for call in decision.calls:
                    if calls_made >= self._max_tool_calls:
                        problem = "limit"
                        results.append({"status": "error", "message": "Not run: the limit of tool calls per message was reached."})
                        continue
                    calls_made += 1
                    outcome = await execute(call.name, call.args if isinstance(call.args, dict) else {}, False)
                    executed.append((call.name, outcome))
                    results.append(outcome.for_model())
                turns.append(ToolTurn(decision.calls, results, decision.raw))
                if any(o.status == "confirmation_required" for _, o in executed):
                    break  # nothing more until the user answers
            else:
                problem = "limit"  # the loop bound itself: the model kept asking for tools
        executed = self._fit_results(executed)
        session.last_tools = {
            "enabled": True, "ok": problem != "unavailable", "available": len(defs),
            "calls": [{"name": name, "status": outcome.status} for name, outcome in executed],
        }
        logger.info("tools: available=%d executed=%s problem=%s", len(defs), [(n, o.status, o.error_code) for n, o in executed], problem)
        return ToolPhase(defs, executed, problem)

    def _fit_results(self, executed: list[tuple[str, ToolOutcome]]) -> list[tuple[str, ToolOutcome]]:
        """All results together stay within the context budget (a hard cap, like the knowledge excerpts)."""
        remaining, fitted = self._max_tool_chars, []
        for name, outcome in executed:
            content = outcome.content[: max(remaining, 0)]
            remaining -= len(content)
            fitted.append((name, ToolOutcome(outcome.status, content, outcome.message, outcome.error_code)))
        return fitted

    @staticmethod
    def _decision_rules(defs) -> str:
        return (
            "Decide whether the user's latest message needs one of the available tools. If the user asks you to use a tool, "
            "or the request is exactly what a tool does (for example exact arithmetic for a calculator), call it instead of "
            "doing the work yourself. For greetings, opinions or anything the conversation and documents already answer, "
            "call nothing. Use only values the user actually gave. If a required value is missing, call nothing."
        )

    # ------------------------------------------------------------------ blocking chat (Phase 2)

    async def chat(
        self, *, message: str, session_id: str, language: str, agent_prompt: str | None = None
    ) -> str:
        async with self._store.locked(session_id, self._lock_timeout) as session:
            provider = self.provider_for(session)
            if provider is None:
                raise LLMNotConfiguredError()  # no deployment provider and no usable override for this session
            prompt_to_use = agent_prompt or session.system_prompt
            knowledge = await self._retrieve_knowledge(session, message)  # before taking a Gemini slot
            messages = [*session.messages(), ChatMessage("user", message)]
            turn_no = self._history_user(session_id, message)
            base = build_system_instruction(language, agent_prompt=prompt_to_use, knowledge=knowledge)
            phase = await self._tool_phase(session, message, base, messages)  # tools run BEFORE the answer is generated
            system_instruction = build_system_instruction(language, agent_prompt=prompt_to_use, knowledge=knowledge, tools=phase)
            try:
                async with self.limiter.slot():
                    started = self._clock()
                    reply = await provider.generate(system_instruction=system_instruction, messages=messages)
                    latency_ms = (self._clock() - started) * 1000
            except Exception as exc:
                self._history_failed(session_id, getattr(exc, "code", "internal_error"))
                raise
            # Only a successful exchange is remembered: a failed call leaves the history untouched.
            session.append_turn(message, reply)
            self._history_assistant(session_id, turn_no, reply, session)

        # Metadata only. Never log the message, the reply or the session id.
        logger.info("chat ok: model=%s latency_ms=%.0f history_messages=%d", self.model, latency_ms, len(messages) + 1)
        return reply

    # ------------------------------------------------------------------ streaming chat (Phase 3A)

    async def stream(
        self,
        *,
        message: str,
        session_id: str,
        language: str,
        request_id: str | None = None,
        agent_prompt: str | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Yield StartEvent, TokenEvent... DoneEvent, or raise before the first yield / after some tokens.

        Resources (session lock, generation slot, upstream stream) are acquired when iteration starts and are
        released by the `finally`/`async with` blocks below whenever the generator ends or is closed/cancelled.
        The assistant reply is added to the session history only after the provider stream finished successfully:
        a failed, timed-out or cancelled generation leaves the history exactly as it was.
        """
        loop = asyncio.get_running_loop()
        started = self._clock()  # request start (monotonic)
        outcome, error_code = "cancelled", None  # stays "cancelled" if we are closed/cancelled before finishing
        ttft_ms: float | None = None
        queue_ms = 0.0
        chunks = 0
        try:
            async with self._store.locked(session_id, self._lock_timeout) as session:
                provider = self.provider_for(session)
                if provider is None:
                    raise LLMNotConfiguredError()
                knowledge = await self._retrieve_knowledge(session, message)  # before taking a Gemini slot
                prompt_to_use = agent_prompt or session.system_prompt
                messages = [*session.messages(), ChatMessage("user", message)]
                turn_no = self._history_user(session_id, message)
                base = build_system_instruction(language, agent_prompt=prompt_to_use, knowledge=knowledge)
                phase = await self._tool_phase(session, message, base, messages)  # tools run BEFORE the streamed answer starts
                async with self.limiter.slot():
                    queue_ms = (self._clock() - started) * 1000
                    deadline = loop.time() + self._stream_timeout
                    source = provider.stream(
                        system_instruction=build_system_instruction(language, agent_prompt=prompt_to_use, knowledge=knowledge, tools=phase),
                        messages=messages,
                    )
                    parts: list[str] = []
                    try:
                        while True:
                            remaining = deadline - loop.time()
                            if remaining <= 0:
                                raise LLMTimeoutError()
                            try:
                                async with asyncio.timeout(min(self._idle_timeout, remaining)):
                                    text = await anext(source)
                            except StopAsyncIteration:
                                break
                            except TimeoutError:
                                raise LLMTimeoutError() from None

                            if not parts:
                                if not text.strip():
                                    continue  # leading blank chunks carry nothing worth starting a response for
                                text = text.lstrip()
                                ttft_ms = (self._clock() - started) * 1000
                                yield StartEvent(session_id, provider.model, request_id)
                            parts.append(text)
                            chunks += 1
                            yield TokenEvent(text)

                        if not parts:
                            raise LLMBadResponseError()  # the provider produced no text at all
                        reply_text = "".join(parts).strip()
                        session.append_turn(message, reply_text)  # commit ONLY after full success
                        self._history_assistant(session_id, turn_no, reply_text, session)  # once per turn: tokens and `done` never re-save it
                        total_ms = (self._clock() - started) * 1000
                        outcome = "completed"
                        yield DoneEvent(session_id, provider.model, round(ttft_ms, 1), round(total_ms, 1), chunks)
                    finally:
                        await self._close_source(source)
        except LLMTimeoutError as exc:
            outcome, error_code = "timeout", exc.code
            self._history_failed(session_id, exc.code)
            raise
        except AppError as exc:
            outcome, error_code = "failed", exc.code
            self._history_failed(session_id, exc.code)
            raise
        except Exception as exc:
            outcome, error_code = "failed", "internal_error"
            self._history_failed(session_id, "internal_error")
            # Exception type + traceback FRAMES (where it happened), but never the exception message, which could
            # contain prompt or response text.
            logger.error(
                "Unexpected error while streaming [request %s]: %s\n%s",
                request_id, type(exc).__name__, "".join(traceback.format_tb(exc.__traceback__)),
            )
            raise
        finally:
            # One privacy-safe line per stream: timings and outcome only. No prompt, reply, session id or key.
            total_ms = (self._clock() - started) * 1000
            logger.log(
                logging.INFO if outcome in ("completed", "cancelled") else logging.WARNING,
                "stream finished: outcome=%s error=%s model=%s queue_ms=%.0f ttft_ms=%s total_ms=%.0f chunks=%d",
                outcome, error_code or "-", self.model, queue_ms,
                "-" if ttft_ms is None else f"{ttft_ms:.0f}", total_ms, chunks,
            )

    @staticmethod
    async def _close_source(source: AsyncIterator[str]) -> None:
        """Stop the provider stream (and with it the upstream request). Runs on success, error and cancellation."""
        aclose = getattr(source, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:
                logger.debug("closing the provider stream failed", exc_info=False)

    async def aclose(self) -> None:
        if self._knowledge is not None:
            await self._knowledge.aclose()
        if self._tools is not None:
            await self._tools.aclose()
        if self._provider is not None:
            await self._provider.aclose()
