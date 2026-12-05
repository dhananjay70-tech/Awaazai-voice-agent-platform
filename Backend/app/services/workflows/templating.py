"""{{reference}} templates for workflow step inputs.

A reference is a dotted path into the run's data: `input.<name>` (declared inputs), `trigger.<field>` (call data) or
`steps.<id>.output.<path>` / `steps.<id>.status` (an EARLIER step). A string that is exactly one reference becomes the typed
value; otherwise references are interpolated as text. A reference with no value is an ERROR, never an empty string, so a step
can never run with a silently missing value.
"""

import json
import re
from typing import Any

REF_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}")
TRIGGER_FIELDS = ("type", "session_id", "transcript", "message_count", "agent_name")
MISSING = object()


class TemplateError(Exception):
    def __init__(self, ref: str) -> None:
        super().__init__(f"“{ref}” has no value in this run.")
        self.ref = ref


def refs(node: Any) -> set[str]:
    """Every reference used anywhere inside a string / list / dict."""
    if isinstance(node, str):
        return set(REF_RE.findall(node))
    if isinstance(node, dict):
        return set().union(*[refs(v) for v in node.values()]) if node else set()
    if isinstance(node, list):
        return set().union(*[refs(v) for v in node]) if node else set()
    return set()


def lookup(path: str, context: dict[str, Any]) -> Any:
    current: Any = context
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return MISSING
    return current


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return "" if value is None else str(value)


def render(node: Any, context: dict[str, Any], *, drop_missing: bool = False) -> Any:
    """Fill references. `drop_missing` (top-level dict values only) leaves out a key whose reference has no value, so an
    optional input that was not given is simply not sent; anywhere else a missing reference raises TemplateError."""
    if isinstance(node, str):
        found = REF_RE.findall(node)
        if not found:
            return node
        full = REF_RE.fullmatch(node.strip())
        if full:
            value = lookup(full.group(1), context)
            if value is MISSING:
                raise TemplateError(full.group(1))
            return value
        for ref in found:
            if lookup(ref, context) is MISSING:
                raise TemplateError(ref)
        return REF_RE.sub(lambda m: _text(lookup(m.group(1), context)), node)
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            try:
                out[key] = render(value, context)
            except TemplateError:
                if not drop_missing:
                    raise
        return out
    if isinstance(node, list):
        return [render(item, context) for item in node]
    return node
