"""Model output follows the project's asset language, and new LLM calls cannot skip the question.

``asset_language_instruction`` only asks for prose in the project language; short
labels written against Chinese schema descriptions came back in Chinese for an
English project. These tests pin the shared guard and make every LLM call site
either use it or say why it does not need to.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from novelvideo.utils.language_guard import (
    attach_language_guard,
    foreign_han_runs,
    label_language_rule,
    leaked_han_runs,
    retry_on_foreign_han,
)

SRC = Path(__file__).resolve().parents[1] / "src" / "novelvideo"


# ── the shared helpers ──────────────────────────────────────────────────────


def test_label_rule_names_the_fields_and_forbids_chinese_for_english():
    rule = label_language_rule("en", ("role", "face_prompt"), "role: queen")

    assert "role, face_prompt" in rule
    assert "never output Chinese characters" in rule
    assert "role: queen" in rule


def test_label_rule_asks_chinese_projects_for_chinese():
    rule = label_language_rule("zh", ("role", "face_prompt"), "role: queen")

    assert "同样必须使用中文" in rule
    assert "queen" not in rule


def test_foreign_han_runs_ignores_markers_and_supplied_names():
    assert foreign_han_runs("正面：steel counter", "") == []
    assert foreign_han_runs("Maya 林默 waits", "Characters: 林默") == []
    assert foreign_han_runs("A 不锈钢 counter", "") == ["不锈钢"]
    assert leaked_han_runs(["fine", "一个词", None, "又一个"]) == ["一个词", "又一个"]


async def test_the_guard_asks_an_english_agent_to_rewrite_chinese_output():
    from pydantic import BaseModel
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    class Out(BaseModel):
        label: str

    answers = iter(["主角", "protagonist"])
    seen: list[int] = []

    def respond(messages, info):
        seen.append(len(messages))
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, {"label": next(answers)})]
        )

    agent = attach_language_guard(
        Agent(FunctionModel(respond), output_type=Out, retries={"output": 2}),
        "en",
        lambda output: [output.label],
        fields_hint="label",
    )
    result = await agent.run("name the role")

    assert result.output.label == "protagonist"
    assert len(seen) == 2


async def test_the_guard_keeps_the_answer_once_retries_are_spent():
    from pydantic import BaseModel
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    class Out(BaseModel):
        label: str

    def respond(messages, info):
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"label": "主角"})])

    agent = attach_language_guard(
        Agent(FunctionModel(respond), output_type=Out, retries={"output": 1}),
        "en",
        lambda output: [output.label],
    )

    # A guard that fails the run would make a language slip a hard error.
    assert (await agent.run("x")).output.label == "主角"


async def test_the_guard_leaves_chinese_projects_alone():
    class Agent_:
        def output_validator(self, func):  # pragma: no cover - must not be called
            raise AssertionError("zh projects need no validator")

    agent = Agent_()
    assert attach_language_guard(agent, "zh", lambda output: []) is agent


async def test_retry_on_foreign_han_re_asks_with_the_leaked_text():
    prompts: list[str] = []
    answers = iter([{"title": "第一集"}, {"title": "Episode one"}])

    async def call(extra: str):
        prompts.append(extra)
        return next(answers)

    result = await retry_on_foreign_han(
        call, lambda data: [data["title"]], "en", fields_hint="title"
    )

    assert result == {"title": "Episode one"}
    assert prompts[0] == "" and "第一集" in prompts[1]


async def test_retry_on_foreign_han_does_not_re_ask_chinese_projects():
    calls = 0

    async def call(extra: str):
        nonlocal calls
        calls += 1
        return {"title": "第一集"}

    await retry_on_foreign_han(call, lambda data: [data["title"]], "zh")

    assert calls == 1


# ── every module that calls a model scopes its language ────────────────────

_SCOPE_MARKERS = ("language_scope", "attach_language_guard", "retry_on_foreign_han")
_CALL_NAMES = {"Agent", "acompletion", "call_freezone_vision_model"}

# Modules that call a model without declaring the project language. A new module cannot
# be added without a reason, and an entry whose module now scopes its language (or no
# longer calls a model) fails the second test, so the list only shrinks.
UNSCOPED_MODULES = {
    # Dead code with tests that still pin it, or only partly dead.
    "agents/video_prompt_builder.py": "dead code",
    "agents/episode_planner.py": "legacy planning_mode=ai only",
    "agents/global_video_optimizer.py": "reviewer is dead code; the detector sends identity ids only",
    # Legacy cognee-graph paths: older projects default to English, so they are not judged.
    "cognee/event_extractor.py": "legacy ai_events only",
    "cognee/store.py": "event ids only, legacy",
    # English prompts with the language in the task, or output that is not language.
    "agents/keyframe_prompt_builder.py": "English prompt; language passed in the task",
    "seedance2_i2v/h3_prompt.py": "English prompt; dialogue tag follows the language",
    "seedance2_i2v/prompt.py": "English prompt; language passed in the task",
    "director_world/scene_analysis_gateway.py": "internal analysis JSON, English prompts",
    "director_world/staging_prop_ai.py": "English prompt; the name follows the user's hint",
    "generators/scene_voxel/codegen_agent.py": "writes code",
    "generators/style_analyzer.py": "English name plus a Chinese display label by design",
    "piko/translation.py": "translates both ways by design",
    "freezone/vision_gateway.py": "transport; callers build the prompt",
    # Waiting for their step: Freezone, verification, blockout.
}


def _module_status() -> dict[str, bool]:
    """module -> does it scope its language, for every module that calls a model."""
    status: dict[str, bool] = {}
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if not any(name in text for name in ("Agent(", "acompletion(", "call_freezone_vision_model(")):
            continue
        calls = 0
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                calls += name in _CALL_NAMES
        if calls:
            status[path.relative_to(SRC).as_posix()] = any(m in text for m in _SCOPE_MARKERS)
    return status


def test_every_module_that_calls_a_model_scopes_its_language_or_says_why():
    status = _module_status()

    unexplained = sorted(m for m, scoped in status.items() if not scoped and m not in UNSCOPED_MODULES)
    assert not unexplained, (
        "These modules call a model without language_scope / attach_language_guard / "
        "retry_on_foreign_han and are not in UNSCOPED_MODULES with a reason. An English "
        f"project must send English requests: {unexplained}"
    )


def test_unscoped_list_has_no_stale_entries():
    status = _module_status()

    gone = sorted(m for m in UNSCOPED_MODULES if m not in status)
    scoped_now = sorted(m for m in UNSCOPED_MODULES if status.get(m))
    assert not gone, f"UNSCOPED_MODULES lists modules that no longer call a model: {gone}"
    assert not scoped_now, f"These scope their language now; remove them: {scoped_now}"

# ── the mainline fixes ──────────────────────────────────────────────────────


def test_a_structured_scene_build_never_builds_the_chinese_agent_directly():
    """It once always did, so English projects lost the English prompt and its check."""
    source = (SRC / "cognee" / "pipeline.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name in {
            "extract_scenes_from_script",
            "extract_scenes_from_graph",
        }:
            called = {
                call.func.id
                for call in ast.walk(node)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            }
            assert "_create_scene_build_agent" not in called, node.name
            assert "_create_scene_enrichment_agent" in called, node.name


def test_the_english_scene_agent_carries_the_language_guard(monkeypatch):
    from pydantic_ai.models.test import TestModel

    from novelvideo.cognee import pipeline

    # No gateway credentials are saved on a clean install; the agent only needs a model.
    monkeypatch.setattr(
        "novelvideo.config.get_newapi_text_pydantic_model", lambda *a, **k: TestModel()
    )
    agent = pipeline._create_scene_enrichment_agent("en")

    assert agent._output_validators  # the Chinese-leak check is attached
    assert not pipeline._create_scene_enrichment_agent("zh")._output_validators


def test_episode_metadata_is_requested_in_the_project_language():
    from novelvideo.sqlite_store import _episode_metadata_prompt, default_episode_title

    english = _episode_metadata_prompt("Maya runs for the train.", "en")
    chinese = _episode_metadata_prompt("林默跑向列车。", "zh")

    assert "Write every user-visible prose field in English" in english
    assert not foreign_han_runs(english)
    assert "只返回 JSON" in chinese
    assert default_episode_title(3, "en") == "Episode 3"
    assert default_episode_title(3, "zh") == "第3集"


@pytest.mark.parametrize(
    ("answer", "stored"),
    [("INT.", "内"), ("ext", "外"), ("Interior", "内"), ("内", "内"), ("外", "外"), ("night", "无")],
)
def test_english_interior_exterior_answers_become_the_chinese_protocol_token(answer, stored):
    from novelvideo.cognee.screenplay_normalizer import NormalizedSceneHeader

    assert NormalizedSceneHeader.normalize_interior_exterior(answer) == stored


def test_english_time_and_camera_words_are_not_derived_scene_labels():
    from novelvideo.agents.asset_compiler import AssetCompiler, DerivedSceneRequirement

    labels = ["Night", "Close-up", "POV", "Interior", "first-person view", "Snowy", "Post-battle"]
    kept = AssetCompiler._normalize_derived_scenes(
        [DerivedSceneRequirement(label=label) for label in labels]
    )

    assert [item.label for item in kept] == ["Snowy", "Post-battle"]


def test_identity_appearance_labels_get_an_explicit_english_rule():
    from novelvideo.agents.identity_planner import _appearance_label_rule

    rule = _appearance_label_rule("en")

    assert "appearance_details, face_description, body_type" in rule
    assert "never output Chinese characters" in rule
    assert "同样必须使用中文" in _appearance_label_rule("zh")


# ── Freezone directives ─────────────────────────────────────────────────────


def test_the_directive_is_empty_for_chinese_and_overrides_for_english():
    from novelvideo.utils.language_guard import output_language_directive

    assert output_language_directive("zh") == ""
    directive = output_language_directive("en", keep="the shot sizes")
    assert "overrides every earlier instruction" in directive
    assert "English" in directive and "the shot sizes" in directive


def test_story_script_tasks_are_fully_english_for_english_projects():
    from novelvideo.freezone import text_node

    for build, args in (
        (text_node.build_freezone_story_script_task, {"source_text": "A scene.", "prompt": ""}),
        (text_node.build_freezone_video_story_script_task, {"frame_count": 3, "prompt": ""}),
        (text_node.build_freezone_character_story_script_task, {"image_count": 1, "prompt": ""}),
    ):
        english = build(**args, language="en")
        assert not foreign_han_runs(english), build.__name__
        assert foreign_han_runs(build(**args)), build.__name__  # Chinese stays Chinese


def test_story_script_prompts_and_schema_are_english_for_english_projects():
    import json

    from novelvideo.api.schemas import FreezoneStoryScriptGenerateDataEN
    from novelvideo.freezone import text_node

    assert not foreign_han_runs(text_node.FREEZONE_STORY_SCRIPT_SYSTEM_PROMPT_EN)
    assert not foreign_han_runs(text_node.FREEZONE_VIDEO_STORY_SCRIPT_SYSTEM_PROMPT_EN)
    assert not foreign_han_runs(
        json.dumps(FreezoneStoryScriptGenerateDataEN.model_json_schema(), ensure_ascii=False)
    )
    ref = [{"name": "Maya", "description": "a tired woman", "role": "lead"}]
    assert not foreign_han_runs(text_node._character_ref_block_en(ref))


def test_mark_and_reverse_prompt_tasks_follow_the_project_language():
    from novelvideo.freezone.image_node import (
        build_image_reverse_prompt_task,
        default_image_reverse_prompt_instruction,
    )
    from novelvideo.freezone.mark_node import build_mark_detection_task

    assert not foreign_han_runs(build_mark_detection_task(point_x=0.5, point_y=0.5, language="en"))
    assert foreign_han_runs(build_mark_detection_task())
    assert not foreign_han_runs(build_image_reverse_prompt_task("Make it moody.", "en"))
    assert foreign_han_runs(build_image_reverse_prompt_task(""))
    assert not foreign_han_runs(default_image_reverse_prompt_instruction("en"))
    assert foreign_han_runs(default_image_reverse_prompt_instruction("zh"))


def test_video_analysis_labels_and_prompts_follow_the_project_language():
    from novelvideo.freezone import jobs

    assert jobs._BREAKDOWN_LABELS["zh"]["storyboard"] == "分镜组"
    assert not foreign_han_runs(" ".join(jobs._BREAKDOWN_LABELS["en"].values()))
    for builder, kwargs in (
        (jobs.build_video_story_analysis_prompt, {"frame_count": 4, "duration_sec": 6.0}),
        (jobs.build_video_breakdown_prompt, {"frame_count": 4, "duration_sec": 6.0}),
    ):
        assert not foreign_han_runs(builder(**kwargs, language="en")), builder.__name__
        assert foreign_han_runs(builder(**kwargs)), builder.__name__  # Chinese stays Chinese
    assert not foreign_han_runs(jobs.SHOT_ANALYSIS_PROMPT_EN)
    assert foreign_han_runs(jobs.SHOT_ANALYSIS_PROMPT)


def test_breakdown_fallbacks_and_group_names_follow_the_project_language():
    from novelvideo.freezone import jobs

    shots = jobs._normalize_breakdown_shots(
        [{}, {}], duration_sec=4.0, frame_count=2, group_size=4, language="en"
    )
    groups = jobs._group_breakdown_shots(shots, segments=[], group_size=4, language="en")

    flat = " ".join(
        str(value) for shot in shots for value in shot.values() if isinstance(value, str)
    ) + " ".join(str(group["label"]) for group in groups)
    assert not foreign_han_runs(flat)
    assert groups[0]["label"] == "Storyboard group 01"
    zh_shots = jobs._normalize_breakdown_shots([{}], duration_sec=2.0, frame_count=1, group_size=4)
    assert zh_shots[0]["shot_size"] == "中景"


def test_the_audit_script_rechecks_logged_requests(tmp_path, monkeypatch):
    import importlib.util

    from novelvideo import config, llm_call_log

    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_CALL_LOG_ENABLED", "true")
    spec = importlib.util.spec_from_file_location(
        "audit_llm_language", Path(__file__).resolve().parents[1] / "scripts" / "audit_llm_language.py"
    )
    audit_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit_module)

    def record(system, task_type):
        llm_call_log.record_call(
            source="pydantic_ai",
            model="m",
            request={"messages": [{"parts": [{"part_kind": "system-prompt", "content": system}]}]},
            tags={"task_type": task_type, "task_id": "t", "project_id": "p1"},
        )

    record("You are an extractor.", "build_characters")
    record("你是角色抽取器。", "build_characters")
    record("你是别的项目。", "x")  # another project's call is not audited
    llm_call_log.record_call(
        source="pydantic_ai", model="m", request={"messages": []},
        tags={"task_type": "x", "task_id": "t", "project_id": "p2"},
    )

    result = audit_module.audit("p1")

    assert result["calls"] == 3
    assert [item["id"] for item in result["flagged"]] == [2, 3]
    assert result["by_task"]["build_characters"] == [2, 1]


def test_direct_transports_get_the_same_request_check(monkeypatch):
    from novelvideo.utils.language_guard import (
        RequestLanguageError,
        enforce_text_request,
        language_scope,
    )

    monkeypatch.setenv("LLM_LANGUAGE_GUARD", "block")
    with language_scope("en", supplied=["雪"]):
        enforce_text_request(site="t", system="Describe the frame.", user=["Look at 雪."])
        with pytest.raises(RequestLanguageError):
            enforce_text_request(site="t", system="描述画面。", user=["Look"])
        with pytest.raises(RequestLanguageError):
            enforce_text_request(site="t", user=["Look at 火."])
    with language_scope("zh"):
        enforce_text_request(site="t", system="描述画面。", user=["看 火"])
    monkeypatch.setenv("LLM_LANGUAGE_GUARD", "warn")
    with language_scope("en"):
        enforce_text_request(site="t", system="描述画面。")


def test_strict_guard_raises_when_retries_run_out_instead_of_storing_chinese():
    """Identity labels become ids and file names; a failed run beats a Chinese id."""
    from types import SimpleNamespace

    from pydantic_ai import ModelRetry

    from novelvideo.utils.language_guard import attach_language_guard

    registered = []

    class _Agent:
        def output_validator(self, fn):
            registered.append(fn)

    attach_language_guard(
        _Agent(), "en", lambda output: [output], fields_hint="visual_state", strict=True
    )
    check = registered[0]

    try:
        check(SimpleNamespace(retry=0, max_retries=2, prompt=""), "青年时期")
    except ModelRetry:
        pass
    else:
        raise AssertionError("first attempt should ask the model to retry")

    try:
        check(SimpleNamespace(retry=2, max_retries=2, prompt=""), "青年时期")
    except ValueError as exc:
        assert "still contains Chinese" in str(exc)
    else:
        raise AssertionError("strict guard should raise when retries are exhausted")

    # Carried text is allowed, strict or not.
    assert check(SimpleNamespace(retry=2, max_retries=2, prompt="青年时期"), "青年时期") == "青年时期"
