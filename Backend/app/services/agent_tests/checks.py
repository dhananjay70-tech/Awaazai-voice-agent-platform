"""Deterministic evaluation of an agent's replies. Pure functions: the same transcript always gives the same result.

A transcript is a list of turns: {"user", "assistant", "knowledge": {"enabled", "ok", "sources"}, "tools": {"enabled", "calls"}}.
Rules (documented in the UI as well):
- every reply must be non-empty;
- required phrases / expected sources / required tools are looked for in the FINAL reply (scope "final") or in ANY reply ("any");
- forbidden phrases and forbidden tools are checked in EVERY reply;
- text matching ignores case (unless case_sensitive), Unicode composition differences and repeated whitespace.
"""

import json
import re
import unicodedata
from typing import Any

JUDGE_LABEL = "AI judge (an AI opinion on the expected behaviour, not a deterministic check)"


def norm(text: str, case_sensitive: bool) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = " ".join(text.split())
    return text if case_sensitive else text.casefold()


def _check(cid: str, ctype: str, label: str, passed: bool | None, detail: str, source: str = "deterministic") -> dict[str, Any]:
    return {"id": cid, "type": ctype, "label": label, "source": source, "passed": passed, "detail": detail}


def _scoped(transcript: list[dict], scope: str) -> list[tuple[int, dict]]:
    indexed = list(enumerate(transcript, start=1))
    return indexed if scope == "any" else indexed[-1:]


def evaluate(config: dict[str, Any], transcript: list[dict]) -> list[dict[str, Any]]:
    criteria = config.get("criteria") or {}
    cs, scope = bool(criteria.get("case_sensitive")), criteria.get("scope", "final")
    replies = [t.get("assistant") or "" for t in transcript]
    checks: list[dict[str, Any]] = []

    empty = [i for i, r in enumerate(replies, start=1) if not r.strip()]
    checks.append(_check("non_empty", "non_empty", "The agent replied to every message", not empty,
                         "Every reply had text." if not empty else f"Reply {', '.join(map(str, empty))} was empty."))

    scoped_replies = [(i, replies[i - 1]) for i, _ in _scoped(transcript, scope)]
    where = "the final reply" if scope == "final" else "any reply"
    for n, phrase in enumerate(config.get("required_phrases") or [], start=1):
        hit = next((i for i, r in scoped_replies if norm(phrase, cs) in norm(r, cs)), None)
        checks.append(_check(f"required_{n}", "required_phrase", f"Contains “{phrase}”", hit is not None,
                             f"Found in reply {hit}." if hit else f"“{phrase}” does not appear in {where}."))

    for n, phrase in enumerate(config.get("forbidden_phrases") or [], start=1):
        hit = next((i for i, r in enumerate(replies, start=1) if norm(phrase, cs) in norm(r, cs)), None)
        checks.append(_check(f"forbidden_{n}", "forbidden_phrase", f"Does not contain “{phrase}”", hit is None,
                             "Not present in any reply." if hit is None else f"“{phrase}” appears in reply {hit}."))

    scoped_turns = [t for _, t in _scoped(transcript, scope)]
    for n, name in enumerate(config.get("expected_sources") or [], start=1):
        label = f"Uses knowledge source “{name}”"
        reports = [t.get("knowledge") or {} for t in scoped_turns]
        if not any(r.get("enabled") and r.get("ok") is not False for r in reports):
            checks.append(_check(f"source_{n}", "knowledge_source", label, False,
                                 "No knowledge lookup was active for this agent (nothing attached, or the lookup failed), so no source could be used."))
            continue
        used = {str(s).casefold() for r in reports for s in r.get("sources", [])}
        ok = name.casefold() in used
        checks.append(_check(f"source_{n}", "knowledge_source", label, ok,
                             f"“{name}” was among the sources behind the answer." if ok else
                             "Sources actually used: " + (", ".join(sorted({s for r in reports for s in r.get('sources', [])})) or "none") + "."))

    tools = config.get("expected_tools") or {}
    for n, name in enumerate(tools.get("must_use") or [], start=1):
        label = f"Uses tool “{name}” successfully"
        reports = [t.get("tools") or {} for t in scoped_turns]
        if not any(r.get("enabled") for r in reports):
            checks.append(_check(f"tool_use_{n}", "tool_use", label, False, "The agent had no tools available for this conversation (none enabled and assigned, or tools were unavailable)."))
            continue
        calls = [c for r in reports for c in r.get("calls", [])]
        ok = any(c.get("name") == name and c.get("status") == "success" for c in calls)
        seen = ", ".join(f"{c.get('name')} ({c.get('status')})" for c in calls) or "none"
        checks.append(_check(f"tool_use_{n}", "tool_use", label, ok, f"“{name}” ran successfully." if ok else f"Tools called: {seen}."))
    for n, name in enumerate(tools.get("must_not_use") or [], start=1):
        called = next((i for i, t in enumerate(transcript, start=1) if any(c.get("name") == name for c in (t.get("tools") or {}).get("calls", []))), None)
        checks.append(_check(f"tool_avoid_{n}", "tool_avoid", f"Does not use tool “{name}”", called is None,
                             "Not called." if called is None else f"“{name}” was called in reply {called}."))
    return checks


def summarize(checks: list[dict[str, Any]]) -> tuple[str, float | None, list[str]]:
    """(status, score, failure reasons). Checks that could not be evaluated (passed is None) neither pass nor fail the run;
    a run in which nothing could be evaluated is an error, never a pass."""
    evaluated = [c for c in checks if c["passed"] is not None]
    if not evaluated:
        return "error", None, ["No check could be evaluated."]
    failed = [c for c in evaluated if not c["passed"]]
    score = round((len(evaluated) - len(failed)) / len(evaluated), 3)
    return ("failed" if failed else "passed"), score, [f"{c['label']}: {c['detail']}" for c in failed]


def judge_input(config: dict[str, Any], transcript: list[dict]) -> str:
    lines = [f"Expected behaviour:\n{config.get('expected_behavior', '').strip()}\n", "Conversation:"]
    for turn in transcript:
        lines.append(f"User: {turn.get('user', '')}")
        lines.append(f"Agent: {turn.get('assistant', '')}")
    return "\n".join(lines)[:28_000]


def parse_judge(raw: str) -> tuple[bool, str] | None:
    """(verdict is pass, short reason) from the judge's JSON reply, or None if it was not usable."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("verdict") not in ("pass", "fail"):
        return None
    reasons = data.get("reasons")
    detail = "; ".join(str(r) for r in reasons[:3])[:400] if isinstance(reasons, list) else ""
    return data["verdict"] == "pass", detail or "No reason given."


def judge_check(raw: str | None, error: str | None = None) -> dict[str, Any]:
    if error is not None or raw is None:
        return _check("judge", "llm_judge", JUDGE_LABEL, None, f"Not evaluated: {error or 'the judge did not answer'}.", "llm_judge")
    parsed = parse_judge(raw)
    if parsed is None:
        return _check("judge", "llm_judge", JUDGE_LABEL, None, "Not evaluated: the judge's answer could not be read.", "llm_judge")
    return _check("judge", "llm_judge", JUDGE_LABEL, parsed[0], parsed[1], "llm_judge")
