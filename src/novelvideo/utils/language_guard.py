"""Keep model output in the project's asset language.

``asset_language_instruction`` asks for prose in the project language, but a
model reads a role, a face prompt or a scene label as a *label*, and the Chinese
field descriptions and examples in our schemas beat a generic instruction. Two
layers close that gap:

* ``label_language_rule`` names the short fields and gives examples, so the
  prompt states the rule where the model looks.
* ``attach_language_guard`` / ``retry_on_foreign_han`` check the answer and ask
  once more when an English project still got Chinese text. The check never
  fails a run: once the retry budget is spent the answer is kept and logged.

Supplied names must come back verbatim, so a Han run that already appears in
the input is never counted as a leak.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Iterator, Sequence, TypeVar

from novelvideo.scene_headings import SCENE_HEADING_MARKER_RE
from novelvideo.utils.source_language import AssetLanguage

logger = logging.getLogger(__name__)

T = TypeVar("T")

_HAN_RUN_RE = re.compile(r"[㐀-䶿一-鿿]+")
_MAX_REPORTED_RUNS = 20


def foreign_han_runs(text: Any, supplied_text: str = "") -> list[str]:
    """Chinese in an English answer that is neither a contract marker nor copied input."""
    body = SCENE_HEADING_MARKER_RE.sub(" ", str(text or ""))
    return [run for run in _HAN_RUN_RE.findall(body) if run not in supplied_text]


def leaked_han_runs(values: Iterable[Any], supplied_text: str = "") -> list[str]:
    """Sorted, de-duplicated foreign Han runs across several output strings."""
    leaked: set[str] = set()
    for value in values:
        leaked.update(foreign_han_runs(value, supplied_text))
    return sorted(leaked)


def contains_han(text: Any) -> bool:
    return bool(_HAN_RUN_RE.search(str(text or "")))


def label_language_rule(
    language: AssetLanguage, fields: Sequence[str], examples: str = ""
) -> str:
    """State the language of short labels the generic instruction leaves out.

    ``examples`` is only used for English, where it shows the expected form
    (the schema's own examples are Chinese).
    """
    names = ", ".join(fields)
    if language == "en":
        rule = (
            f"{names} are short labels, not prose, and must be written in English "
            "too — never output Chinese characters in them, whatever language the "
            "field descriptions, examples or the source use."
        )
        return f"{rule} Examples — {examples}" if examples else rule
    return f"{names} 是短标签而不是长文本，同样必须使用中文。"


def output_language_directive(language: AssetLanguage, keep: str = "") -> str:
    """Closing instruction for prompts that are written in Chinese and ask for Chinese output.

    The prompts of the Freezone tools hard-require Chinese; an English project
    needs the last word. ``keep`` lists protocol values (enums, column names)
    that stay as the schema defines them. Chinese projects get nothing.
    """
    if language != "en":
        return ""
    keep_rule = f" Keep {keep} exactly as defined; do not translate them." if keep else ""
    return (
        "\n\n## Output language (overrides every earlier instruction about language)\n"
        "Write every free-text value — titles, summaries, descriptions, labels, notes, "
        "prompts — in English, even where the instructions above ask for Chinese. "
        "Keep supplied names verbatim." + keep_rule
    )


def retry_message(fields_hint: str, leaked: Sequence[str]) -> str:
    return (
        f"{fields_hint} must be written in English. Rewrite this text in English "
        "(keep supplied names verbatim): " + ", ".join(list(leaked)[:_MAX_REPORTED_RUNS])
    )


def attach_language_guard(
    agent: Any,
    language: AssetLanguage,
    fields: Callable[[Any], Iterable[Any]],
    *,
    fields_hint: str = "The labels and descriptions",
    strict: bool = False,
) -> Any:
    """Make an English project's agent rewrite Chinese output instead of storing it.

    ``fields`` returns every output string that must be English. Build the agent
    with output retries (``model_gateway_output_retries``) or the guard has
    nothing to retry with. Chinese projects are left alone.

    Out of retries, the output is returned with a warning. ``strict`` raises
    instead, for fields that become identifiers or file names: a Chinese label
    stored there is worse than a failed run, which can simply be repeated.
    """
    if language != "en":
        return agent

    from pydantic_ai import ModelRetry

    def require_language(ctx: Any, output: Any) -> Any:
        leaked = leaked_han_runs(fields(output), str(getattr(ctx, "prompt", "") or ""))
        if not leaked:
            return output
        if getattr(ctx, "retry", 0) >= getattr(ctx, "max_retries", 0):
            if strict:
                raise ValueError(
                    "English output still contains Chinese after retries: "
                    + ", ".join(leaked[:5])
                )
            logger.warning(
                "English output still contains Chinese after retries: %s",
                ", ".join(leaked[:5]),
            )
            return output
        raise ModelRetry(retry_message(fields_hint, leaked))

    register = getattr(agent, "output_validator", None)
    if register is not None:  # test doubles have no validator hook
        register(require_language)
    return agent


async def retry_on_foreign_han(
    call: Callable[[str], Awaitable[T]],
    extract: Callable[[T], Iterable[Any]],
    language: AssetLanguage,
    *,
    supplied_text: str = "",
    fields_hint: str = "The labels and descriptions",
    attempts: int = 1,
) -> T:
    """For raw calls (litellm, JSON prompts): re-ask when English output leaks Chinese.

    ``call`` receives an extra instruction to append to the prompt ("" on the
    first try). After ``attempts`` retries the last answer is returned as is.
    """
    result = await call("")
    if language != "en":
        return result
    for _ in range(max(0, attempts)):
        leaked = leaked_han_runs(extract(result), supplied_text)
        if not leaked:
            return result
        result = await call(retry_message(fields_hint, leaked))
    leaked = leaked_han_runs(extract(result), supplied_text)
    if leaked:
        logger.warning(
            "English output still contains Chinese after retries: %s", ", ".join(leaked[:5])
        )
    return result


# ── request-side enforcement ────────────────────────────────────────────────
#
# For an English project everything the code writes into a request is English:
# system prompts, instructions, tool/JSON-schema descriptions, task scaffolding.
# Chinese may only appear inside text the request *carries* (source text, names,
# user-typed prompts), which callers register in a ``language_scope``. The check
# sits where every model request passes, so a new prompt cannot skip it.

GUARD_ENV = "LLM_LANGUAGE_GUARD"
_MODES = {"off", "warn", "block"}
_DEFAULT_MODE = "block"

# Words that are protocol tokens a downstream parser needs; they are not templates.
_PROTOCOL_TOKEN_RE = re.compile(r"图片\s*\d+|音频\s*\d+|未发送|_默认")

_SCOPE: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "novelvideo_language_scope", default=None
)


class RequestLanguageError(RuntimeError):
    """An English project's request still carries Chinese template text."""

    error_code = "REQUEST_LANGUAGE_MISMATCH"

    def __init__(self, site: str, violations: list[dict[str, Any]]):
        self.site = site
        self.violations = violations
        shown = "; ".join(
            f"{v['where']}: {', '.join(v['runs'][:3])}" for v in violations[:3]
        )
        super().__init__(f"Request to the model still contains Chinese ({site}): {shown}")


def guard_mode() -> str:
    raw = (os.environ.get(GUARD_ENV) or "").strip().lower()
    return raw if raw in _MODES else _DEFAULT_MODE


@contextlib.contextmanager
def language_scope(
    language: AssetLanguage, *, supplied: Iterable[Any] = (), exempt: str = ""
) -> Iterator[None]:
    """Declare the project language and the data strings the next requests carry.

    ``exempt`` marks a legacy path: violations are recorded but never block.
    """
    previous = _SCOPE.get()
    carried = [str(item) for item in supplied if item]
    if previous is not None and previous.get("language") == language:
        carried = [*previous["supplied"], *carried]
        exempt = exempt or previous.get("exempt", "")
    token = _SCOPE.set({"language": language, "supplied": carried, "exempt": exempt})
    try:
        yield
    finally:
        _SCOPE.reset(token)


def add_supplied(*texts: Any) -> None:
    """Register more carried text in the current scope (no-op outside one)."""
    scope = _SCOPE.get()
    if scope is not None:
        scope["supplied"].extend(str(text) for text in texts if text)


def current_language_scope() -> dict[str, Any] | None:
    return _SCOPE.get()


_PROJECT_LANGUAGE_CACHE: dict[str, tuple[float, str | None]] = {}
_CACHE_SECONDS = 30.0


def _project_language_for_task() -> str | None:
    """The explicit asset language of the project the running task belongs to.

    Read-only: an older project without the field returns ``None`` instead of
    having the default written into it, so a Chinese project that predates the
    setting is never treated as English here.
    """
    try:
        from novelvideo.task_backend.subprocesses import current_task_process_scope

        project_id = str((current_task_process_scope() or {}).get("project_id") or "")
    except Exception:
        return None
    if not project_id:
        return None
    cached = _PROJECT_LANGUAGE_CACHE.get(project_id)
    now = time.monotonic()
    if cached and now - cached[0] < _CACHE_SECONDS:
        return cached[1]
    language: str | None = None
    try:
        import sqlite3

        from novelvideo import config
        from novelvideo.project_config import load_project_config_file_from_state_dir

        db = Path(config.STATE_DIR) / "local" / "projects.db"
        if db.is_file():
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2) as conn:
                row = conn.execute(
                    "SELECT state_dir FROM projects WHERE id = ?", (project_id,)
                ).fetchone()
            if row and row[0]:
                value = str(load_project_config_file_from_state_dir(row[0]).get("asset_language") or "")
                language = value if value in ("zh", "en") else None
    except Exception:
        language = None
    _PROJECT_LANGUAGE_CACHE[project_id] = (now, language)
    return language


def _strip_protocol(text: str) -> str:
    return _PROTOCOL_TOKEN_RE.sub(" ", text)


def check_request_parts(
    *,
    template: Iterable[tuple[str, Any]],
    carried: Iterable[tuple[str, Any]] = (),
    supplied: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Violations in a request: Han in template parts, or in carried parts beyond supplied text.

    ``template`` parts are written by our code and may contain no Han at all.
    ``carried`` parts hold data; a Han run there is fine only when it is part of
    ``supplied``.
    """
    violations: list[dict[str, Any]] = []
    for where, text in template:
        runs = sorted(set(foreign_han_runs(_strip_protocol(str(text or "")), "")))
        if runs:
            violations.append({"where": where, "runs": runs[:_MAX_REPORTED_RUNS]})
    supplied_text = "\n".join(supplied)
    for where, text in carried:
        runs = sorted(set(foreign_han_runs(_strip_protocol(str(text or "")), supplied_text)))
        if runs:
            violations.append({"where": where, "runs": runs[:_MAX_REPORTED_RUNS]})
    return violations


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        return "\n".join(item for item in content if isinstance(item, str))
    return ""


def _tool_schema_text(tool: Any) -> str:
    name = getattr(tool, "name", "")
    description = getattr(tool, "description", "") or ""
    schema = getattr(tool, "parameters_json_schema", None) or {}
    return json.dumps({"name": name, "description": description, "schema": schema}, ensure_ascii=False)


def pydantic_ai_request_texts(
    messages: Any, parameters: Any
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Split a pydantic-ai request into (template parts, carried parts).

    Model-generated parts (earlier answers, tool returns, retry prompts quoting an
    answer) are skipped, so a retry meant to fix a Chinese answer is never blocked.
    """
    template: list[tuple[str, str]] = []
    carried: list[tuple[str, str]] = []
    for message in messages or []:
        if getattr(message, "kind", "") != "request":
            continue
        instructions = getattr(message, "instructions", None)
        if instructions:
            template.append(("instructions", str(instructions)))
        for part in getattr(message, "parts", []):
            kind = getattr(part, "part_kind", "")
            if kind == "system-prompt":
                template.append(("system-prompt", _content_text(part.content)))
            elif kind == "user-prompt":
                carried.append(("user-prompt", _content_text(part.content)))
    if parameters is not None:
        for tool in [*(getattr(parameters, "function_tools", None) or []), *(getattr(parameters, "output_tools", None) or [])]:
            template.append(("tool-schema", _tool_schema_text(tool)))
        output_object = getattr(parameters, "output_object", None)
        if output_object is not None:
            template.append(
                ("output-schema", json.dumps(getattr(output_object, "json_schema", {}), ensure_ascii=False))
            )
        for part in getattr(parameters, "instruction_parts", None) or []:
            template.append(("instructions", str(getattr(part, "content", "") or "")))
    return template, carried


def litellm_request_texts(kwargs: dict[str, Any]) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    template: list[tuple[str, str]] = []
    carried: list[tuple[str, str]] = []
    for message in kwargs.get("messages") or []:
        role = message.get("role") if isinstance(message, dict) else ""
        text = _content_text(message.get("content")) if isinstance(message, dict) else ""
        if not text and isinstance(message, dict) and isinstance(message.get("content"), list):
            text = "\n".join(
                str(item.get("text", "")) for item in message["content"] if isinstance(item, dict)
            )
        (template if role in ("system", "developer") else carried).append(
            ("system-prompt" if role in ("system", "developer") else "user-prompt", text)
        )
    for key in ("tools", "response_format", "functions"):
        if kwargs.get(key):
            template.append(("tool-schema", json.dumps(kwargs[key], ensure_ascii=False, default=str)))
    return template, carried


def inspect_request(
    template: list[tuple[str, str]], carried: list[tuple[str, str]]
) -> tuple[list[dict[str, Any]], str]:
    """Violations for the request in the current scope, and whether it may block.

    Inside a ``language_scope`` both template and carried parts are checked. Outside
    one only the project of the running task is known, so only template parts are.
    """
    if guard_mode() == "off":
        return [], ""
    scope = _SCOPE.get()
    if scope is not None:
        if scope["language"] != "en":
            return [], ""
        violations = check_request_parts(
            template=template, carried=carried, supplied=scope["supplied"]
        )
        return violations, scope.get("exempt", "")
    if _project_language_for_task() != "en":
        return [], ""
    return check_request_parts(template=template), ""


def enforce_request_language(
    violations: list[dict[str, Any]], *, site: str, exempt: str = ""
) -> None:
    """Warn, or in ``block`` mode refuse, a request that carries Chinese templates."""
    if not violations:
        return
    mode = guard_mode()
    if mode == "block" and not exempt:
        raise RequestLanguageError(site, violations)
    logger.warning(
        "Request to the model contains Chinese (%s): %s",
        site,
        "; ".join(f"{v['where']}: {', '.join(v['runs'][:3])}" for v in violations[:3]),
    )


def enforce_text_request(*, site: str, system: str = "", user: Iterable[Any] = ()) -> None:
    """The same check for transports that bypass the pydantic-ai and litellm hooks.

    A direct SDK or HTTP call builds its own request, so it has to ask. ``system`` is
    template text, ``user`` is what the request carries.
    """
    template = [("system-prompt", system)] if system else []
    carried = [("user-prompt", str(text)) for text in user if text]
    violations, exempt = inspect_request(template, carried)
    enforce_request_language(violations, site=site, exempt=exempt)


def audit_logged_request(request: dict[str, Any]) -> list[dict[str, Any]]:
    """Template-part violations of a request as stored in the LLM call log.

    The log keeps the request without knowing which strings the caller supplied, so
    only the parts that must never contain Chinese are checked: system prompts,
    instructions and tool/output schemas.
    """
    template: list[tuple[str, str]] = []
    for message in request.get("messages") or []:
        if not isinstance(message, dict):
            continue
        if message.get("instructions"):
            template.append(("instructions", str(message["instructions"])))
        if message.get("role") in ("system", "developer"):
            template.append(("system-prompt", _content_text(message.get("content"))))
        for part in message.get("parts") or []:
            if isinstance(part, dict) and part.get("part_kind") == "system-prompt":
                template.append(("system-prompt", _content_text(part.get("content"))))
    for key in ("output_object", "output_tools", "function_tools"):
        value = request.get(key)
        if value:
            template.append(("tool-schema", json.dumps(value, ensure_ascii=False, default=str)))
    return check_request_parts(template=template)
