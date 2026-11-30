"""Capture the full request an agent sends and check it for an English project.

A ``FunctionModel`` stands in for the provider, so the real pydantic-ai ``Agent``
builds the real request: system prompt, instructions, task and the output tool's JSON
schema. ``assert_english`` then applies the same check the runtime guard applies.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from novelvideo.utils.language_guard import (
    check_request_parts,
    current_language_scope,
    pydantic_ai_request_texts,
)


class RequestRecorder:
    def __init__(self) -> None:
        self.requests: list[tuple[list[tuple[str, str]], list[tuple[str, str]]]] = []
        # What the code under test registered with ``language_scope`` for each request.
        self.scope_supplied: list[list[str]] = []

    def model(self, payload: Any = None) -> FunctionModel:
        """A model that records every request and answers with ``payload`` (or each in turn)."""
        answers = list(payload) if isinstance(payload, list) else None

        def respond(messages: list[Any], info: AgentInfo) -> ModelResponse:
            self.requests.append(
                pydantic_ai_request_texts(messages, info.model_request_parameters)
            )
            scope = current_language_scope()
            self.scope_supplied.append(list(scope["supplied"]) if scope else [])
            answer = answers.pop(0) if answers else payload
            if info.output_tools:
                return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, answer or {})])
            return ModelResponse(parts=[TextPart(answer if isinstance(answer, str) else "ok")])

        return FunctionModel(respond)

    def violations(self, supplied: list[str]) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for template, carried in self.requests:
            found.extend(check_request_parts(template=template, carried=carried, supplied=supplied))
        return found

    def assert_english(self, supplied: list[str]) -> None:
        assert self.requests, "the call made no model request"
        problems = self.violations(supplied)
        assert not problems, f"Chinese in an English request: {problems}"

    def assert_english_in_scope(self) -> None:
        """Like ``assert_english`` but trusts only what the code itself registered."""
        assert self.requests, "the call made no model request"
        problems: list[dict[str, Any]] = []
        for (template, carried), supplied in zip(self.requests, self.scope_supplied, strict=True):
            problems.extend(check_request_parts(template=template, carried=carried, supplied=supplied))
        assert not problems, f"Chinese in an English request (outside its scope): {problems}"
