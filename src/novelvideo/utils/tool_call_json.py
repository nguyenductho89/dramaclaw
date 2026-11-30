"""Repair one known defect in model tool-call arguments: stray closing brackets.

Some providers finish a valid JSON object and then emit an extra ``}``. Strict
parsing rejects it and PydanticAI spends another model call asking for the same
answer again. Only that case is repaired; anything else, such as an unclosed or
truncated object, is returned unchanged so the normal retry still runs.
"""

from __future__ import annotations

import json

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
