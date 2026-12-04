"""Repair known, harmless defects in model JSON so PydanticAI does not pay for a retry.

Tool-call arguments: some providers finish a valid JSON object and then emit an
extra ``}``. Prompted JSON answers (the Claude wrapper has no tool calling, so
the answer is plain text): the model sometimes writes a raw line break or tab
inside a string, which strict parsing rejects. Strict parsing failing and a
lenient parse succeeding is the whole test; anything else, such as an unclosed
or truncated object or an unescaped quote, is returned unchanged so the normal
retry still runs.
"""

from __future__ import annotations

import json
import re

_CLOSERS = frozenset("}] \t\r\n")


def strip_trailing_closers(arguments: str) -> str:
    """Return ``arguments`` without stray ``}`` / ``]`` after a complete JSON value."""
    try:
        json.loads(arguments)
        return arguments
    except ValueError:
        pass
    try:
        _, end = json.JSONDecoder().raw_decode(arguments.lstrip())
    except ValueError:
        return arguments
    rest = arguments.lstrip()[end:]
    if rest and set(rest) <= _CLOSERS:
        return arguments.lstrip()[:end]
    return arguments


def repair_tool_call_arguments(response: object) -> None:
    """Fix string ``args`` of every tool call in a PydanticAI ``ModelResponse`` in place."""
    from pydantic_ai.messages import ToolCallPart

    for part in getattr(response, "parts", ()):
        if isinstance(part, ToolCallPart) and isinstance(part.args, str):
            part.args = strip_trailing_closers(part.args)


_FENCE_RE = re.compile(r"^\s*```[A-Za-z0-9_-]*[ \t]*\n(?P<body>.*?)\n?```\s*$", re.DOTALL)


def repair_prompted_json_text(text: str) -> str:
    """Return ``text`` as strict JSON when the only defect is raw control characters.

    A fenced answer is repaired too, and comes back without the fence. Valid JSON,
    prose and anything that stays invalid under lenient parsing are returned as given.
    """
    fenced = _FENCE_RE.match(text or "")
    candidate = (fenced.group("body") if fenced else text or "").strip()
    if not candidate or candidate[0] not in "{[":
        return text
    try:
        json.loads(candidate)
        return text
    except ValueError:
        pass
    candidate = strip_trailing_closers(candidate)
    try:
        value = json.loads(candidate, strict=False)
    except ValueError:
        return text
    if not isinstance(value, (dict, list)):
        return text
    return json.dumps(value, ensure_ascii=False)


def repair_prompted_json_answer(response: object) -> None:
    """Fix the text parts of a PydanticAI ``ModelResponse`` in place (prompted JSON route)."""
    from pydantic_ai.messages import TextPart

    for part in getattr(response, "parts", ()):
        if isinstance(part, TextPart) and isinstance(part.content, str):
            part.content = repair_prompted_json_text(part.content)
