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

import logging
import re
from typing import Any, Awaitable, Callable, Iterable, Sequence, TypeVar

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
) -> Any:
    """Make an English project's agent rewrite Chinese output instead of storing it.

    ``fields`` returns every output string that must be English. Build the agent
    with output retries (``model_gateway_output_retries``) or the guard has
    nothing to retry with. Chinese projects are left alone.
    """
    if language != "en":
        return agent

    from pydantic_ai import ModelRetry

    def require_language(ctx: Any, output: Any) -> Any:
        leaked = leaked_han_runs(fields(output), str(getattr(ctx, "prompt", "") or ""))
        if not leaked:
            return output
        if getattr(ctx, "retry", 0) >= getattr(ctx, "max_retries", 0):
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
