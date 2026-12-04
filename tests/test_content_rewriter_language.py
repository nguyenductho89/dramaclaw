"""The narration rewriter follows the project's asset language.

Run on an English source it used to answer entirely in Chinese: its prompt asked for
Chinese quotes and counted 字, and said nothing about the output language.
"""

from __future__ import annotations

import re

import pytest

from novelvideo.agents import content_rewriter
from novelvideo.utils.language_guard import foreign_han_runs

DIALOGUE_RE = re.compile(r"^(?P<speaker>[^：:]{1,24})[：:](?P<speech>.+)$")


class _FakeAgent:
    def __init__(self, model=None, *, system_prompt="", **kwargs):
        self.system_prompt = system_prompt
        self.task = ""
        _FakeAgent.last = self

    def output_validator(self, func):
        self.validator = func

    async def run(self, task):
        self.task = task
        output = content_rewriter.AdaptedContentOutput(lines=["Maya whispers: \"Wait.\""])
        return type("Result", (), {"output": output})()


@pytest.fixture
def fake_agent(monkeypatch):
    monkeypatch.setattr(content_rewriter, "Agent", _FakeAgent)
    monkeypatch.setattr(content_rewriter, "get_newapi_text_pydantic_model", lambda *a, **k: None)
    return _FakeAgent


async def test_an_english_project_gets_the_english_prompt_and_word_counts(fake_agent):
    await content_rewriter.rewrite_episode_content(
        "Maya runs for the train.",
        episode_title="Episode 1",
        protagonist_name="Maya",
        beat_chars_range=(14, 20),
        language="en",
    )

    agent = fake_agent.last
    assert agent.system_prompt == content_rewriter.REWRITE_PROMPT_EN
    assert not foreign_han_runs(agent.system_prompt)
    assert "Words per line: 8-12" in agent.task
    assert "字" not in agent.task and "Maya runs for the train." in agent.task
    assert hasattr(agent, "validator")  # the Chinese-leak guard is attached


async def test_a_chinese_project_keeps_the_original_prompt_and_task(fake_agent):
    await content_rewriter.rewrite_episode_content(
        "林默推开门。", episode_title="第1集", beat_chars_range=(14, 20), language="zh"
    )

    agent = fake_agent.last
    assert agent.system_prompt == content_rewriter.REWRITE_PROMPT
    assert "每行字数: 14-20 字" in agent.task
    assert not hasattr(agent, "validator")


async def test_callers_that_pass_no_language_behave_as_before(fake_agent):
    await content_rewriter.rewrite_episode_content("林默推开门。")

    assert fake_agent.last.system_prompt == content_rewriter.REWRITE_PROMPT


def test_every_english_dialogue_example_is_recognised_downstream():
    """literal_script_writing splits `speaker: speech` with a 24-character speaker."""
    prompt = content_rewriter.REWRITE_PROMPT_EN
    speakers = re.findall(r'^(?:- )?([^\n:"“`]+): “', prompt, re.M)

    assert len(speakers) >= 7
    for speaker in speakers:
        assert DIALOGUE_RE.match(f'{speaker}: “x”'), speaker
    assert "under 24 characters" in prompt
    # Straight quotes inside a line break the JSON array the lines travel in.
    assert "Never use straight ASCII quotes" in prompt
    assert not re.findall(r'^(?:- )?[^\n:"`]+: "', prompt, re.M)


def test_a_long_lead_in_is_not_recognised_as_dialogue():
    lines = [
        "Maya whispers: “Wait.”",
        "Maya answers the call, her voice breaking: “I don't know.”",
        "She walks away.",
    ]

    assert content_rewriter._unrecognised_dialogue(lines) == [lines[1]]


def _ctx(retry, max_retries=3):
    return type("Ctx", (), {"retry": retry, "max_retries": max_retries})()


def _output(lines):
    return content_rewriter.AdaptedContentOutput(lines=lines)


async def test_the_validator_asks_for_a_shorter_lead_in_then_gives_up():
    from pydantic_ai import ModelRetry

    validate = content_rewriter._require_english_shape("She left.", 18)
    output = _output(["Maya answers the call, her voice breaking: “I don't know.”"])

    with pytest.raises(ModelRetry, match="Fewer than 24 characters"):
        validate(_ctx(0), output)
    assert validate(_ctx(3), output) is output


def test_the_validator_enforces_the_line_budget():
    from pydantic_ai import ModelRetry

    validate = content_rewriter._require_english_shape("She left.", 4)

    assert validate(_ctx(0), _output([f"Line {i}." for i in range(7)]))  # 4 + 3 allowed
    with pytest.raises(ModelRetry, match="budget is 4"):
        validate(_ctx(0), _output([f"Line {i}." for i in range(8)]))


def test_the_validator_wants_dialogue_when_the_source_has_some():
    from pydantic_ai import ModelRetry

    source = 'Maya said, "Wait for me."'
    validate = content_rewriter._require_english_shape(source, 18)

    with pytest.raises(ModelRetry, match="spoken dialogue"):
        validate(_ctx(0), _output(["Maya begged him to wait."]))
    assert validate(_ctx(0), _output(["Maya begs: “Wait for me.”"]))
    # No dialogue in the source: narration alone is fine.
    assert content_rewriter._require_english_shape("She left.", 18)(
        _ctx(0), _output(["She left."])
    )
