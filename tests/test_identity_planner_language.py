from types import SimpleNamespace

import json

import pytest

from novelvideo.utils.language_guard import foreign_han_runs

import novelvideo.agents.identity_planner as identity_planner_module
from novelvideo.agents.identity_planner import (
    AppearanceDescription,
    DefaultIdentityRequirement,
    EpisodeDefaultIdentities,
    EpisodeIdentityRequirements,
    IdentityPlanner,
    IdentityRequirement,
)


@pytest.fixture
def _chinese_project(monkeypatch):
    """Declare the project Chinese for a test whose fake store has no config file."""
    monkeypatch.setattr(
        "novelvideo.utils.source_language.project_asset_language", lambda _state_dir: "zh"
    )


class _Store:
    state_dir = None

    def __init__(self):
        self.character = SimpleNamespace(
            name="Han Ji-won",
            gender="female",
            age_group="youth",
            face_prompt="",
            body_type="",
            identities=[],
        )

    def resolve_name(self, name):
        return name

    def get_character(self, name):
        return self.character if name == self.character.name else None

    def get_all_characters(self):
        return [self.character]

    async def add_character_identity(self, _name, identity):
        self.character.identities.append(identity)


@pytest.mark.asyncio
@pytest.mark.parametrize("analysis", ["default", "special"])
async def test_english_identity_analysis_explicitly_requires_english(
    monkeypatch, analysis
):
    captured = []

    class FakeAgent:
        def __init__(self, *args, system_prompt="", output_type=None, **kwargs):
            captured.append((system_prompt, output_type))
            self.output_type = output_type

        async def run(self, task):
            captured.append((task, None))
            if issubclass(self.output_type, EpisodeDefaultIdentities):
                output = EpisodeDefaultIdentities(
                    defaults=[
                        DefaultIdentityRequirement(
                            character_name="Han Ji-won",
                            visual_state="Young adulthood",
                            age_group="youth",
                            reason="The present-day timeline",
                        )
                    ]
                )
            else:
                output = EpisodeIdentityRequirements(
                    requirements=[
                        IdentityRequirement(
                            character_name="Han Ji-won",
                            visual_state="At age six",
                            age_group="child",
                            reason="A childhood flashback",
                        )
                    ]
                )
            return SimpleNamespace(output=output)

    monkeypatch.setattr(identity_planner_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        IdentityPlanner,
        "_identity_model",
        staticmethod(lambda _env, **_kwargs: None),
    )
    planner = IdentityPlanner(_Store())
    episode = SimpleNamespace(number=1, title="The Last Letter")
    source = "INT. STATION - NIGHT\nHan Ji-won waits alone on the platform."

    if analysis == "default":
        await planner._analyze_default_identities(
            episode, cast_names=["Han Ji-won"], content_text=source
        )
    else:
        await planner._analyze_special_identities(
            episode, cast_names=["Han Ji-won"], content_text=source
        )

    prompt_text = "\n".join(value for value, _ in captured if isinstance(value, str))
    assert "Write every user-visible prose field in English" in prompt_text
    # The whole request is English: no Chinese prompt with an English rule on top.
    assert not foreign_han_runs(prompt_text, source)
    assert "Do not include the character's name" in prompt_text or "other identity" in prompt_text
    assert all(
        not output_type.__doc__ for _, output_type in captured if output_type is not None
    )
    output_types = [output_type for _, output_type in captured if output_type is not None]
    assert output_types and all(
        not foreign_han_runs(json.dumps(model.model_json_schema(), ensure_ascii=False))
        for model in output_types
    )


@pytest.mark.usefixtures("_chinese_project")
@pytest.mark.asyncio
async def test_chinese_identity_analysis_omits_english_label_rule(monkeypatch):
    captured = []

    class FakeAgent:
        def __init__(self, *args, system_prompt="", **kwargs):
            captured.append(system_prompt)

        async def run(self, task):
            return SimpleNamespace(output=EpisodeDefaultIdentities(defaults=[]))

    monkeypatch.setattr(identity_planner_module, "Agent", FakeAgent)
    monkeypatch.setattr(
        IdentityPlanner,
        "_identity_model",
        staticmethod(lambda _env, **_kwargs: None),
    )
    planner = IdentityPlanner(_Store())

    await planner._analyze_default_identities(
        SimpleNamespace(number=1, title="末班车"),
        cast_names=["韩智媛"],
        content_text="内景 车站 夜\n韩智媛独自站在月台上。",
    )

    assert "identity label and must also be written in English" not in "\n".join(captured)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Child", "child"),
        ("Middle-aged", "middle"),
        ("Elderly", "elder"),
        ("Ghost Form", ""),
        ("中年时期", "middle"),
    ],
)
def test_age_group_is_inferred_from_english_and_chinese_labels(label, expected):
    assert IdentityPlanner._infer_age_group_from_visual_state(label) == expected


@pytest.mark.asyncio
async def test_english_identity_appearance_explicitly_requires_english(monkeypatch):
    captured = []

    class FakeAgent:
        def __init__(self, *args, system_prompt="", **kwargs):
            captured.append(system_prompt)

        async def run(self, task):
            captured.append(task)
            return SimpleNamespace(
                output=AppearanceDescription(
                    appearance_details=(
                        "A charcoal wool coat over a pale cotton blouse, with a narrow "
                        "leather belt and neatly tied dark hair."
                    )
                )
            )

    monkeypatch.setattr(identity_planner_module, "Agent", FakeAgent)
    monkeypatch.setattr(IdentityPlanner, "_identity_model", staticmethod(lambda _env: None))
    planner = IdentityPlanner(_Store())

    await planner._generate_appearance(
        "Han Ji-won", "青年时期", "", "当前时间线", output_language="en"
    )

    prompt_text = "\n".join(captured)
    assert "Write every user-visible prose field in English" in prompt_text
    assert "使用中文" not in prompt_text


@pytest.mark.asyncio
async def test_resolve_threads_screenplay_language_into_appearance_recovery(monkeypatch):
    planner = IdentityPlanner(_Store())
    seen = {}

    async def fake_recover(**kwargs):
        seen.update(kwargs)
        return True

    monkeypatch.setattr(planner, "_recover_identity_appearance", fake_recover)

    await planner._resolve_requirements(
        1,
        EpisodeIdentityRequirements(
            requirements=[
                IdentityRequirement(
                    character_name="Han Ji-won",
                    visual_state="青年时期",
                    reason="修复前生成的中文身份标签",
                )
            ]
        ),
        output_language="en",
    )

    assert seen["output_language"] == "en"


def test_pass_a_contract_breaks_become_model_retries_in_the_project_language():
    """One bad default must be corrected by the model, not abort the episode."""
    from pydantic_ai import ModelRetry

    planner = IdentityPlanner(cognee_store=_Store())
    registered = []

    class _Agent:
        def output_validator(self, fn):
            registered.append(fn)

    planner._attach_default_requirements_check(_Agent(), ["Han Ji-won"], english=True)
    check = registered[0]
    ctx = SimpleNamespace(retry=0, max_retries=2)

    two_defaults = SimpleNamespace(
        defaults=[
            DefaultIdentityRequirement(
                character_name="Han Ji-won", visual_state="Youth", reason="a"
            ),
            DefaultIdentityRequirement(
                character_name="Han Ji-won", visual_state="Elderly", reason="b"
            ),
        ]
    )
    with pytest.raises(ModelRetry) as caught:
        check(ctx, two_defaults)
    assert not foreign_han_runs(str(caught.value))
    assert "Han Ji-won" in str(caught.value)

    # Out of retries: hand the answer back; the caller raises with its own message.
    assert check(SimpleNamespace(retry=2, max_retries=2), two_defaults) is two_defaults


@pytest.mark.parametrize(
    "label, expected",
    [
        ("Middle age", "middle"),
        ("Boyhood", "child"),
        ("Toddler", "child"),
        ("Senior Detective", ""),
        ("Senior citizen", "elder"),
        ("Baby Driver", ""),
        ("Teenage", "youth"),
        ("Fifteen-year-old", ""),
        ("Nineteenth-century", ""),
        ("Wedding day", ""),
    ],
)
def test_english_age_labels_match_whole_words_only(label, expected):
    assert IdentityPlanner._infer_age_group_from_visual_state(label) == expected
