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


# ── every LLM call site decides how it handles the language ─────────────────

_GUARD_MARKERS = ("attach_language_guard", "retry_on_foreign_han")

# Sites that need no guard, or are waiting for their own change. Each entry says
# why; a stale entry fails the test so the list cannot rot.
UNGUARDED = {
    # Names, ids or code only — nothing user-visible is written in a language.
    "agents/identity_planner.py::_filter_cast": "cast names only",
    "structured_extraction.py::_create_adjudication_agent": "character names only",
    "structured_extraction.py::_create_scene_adjudication_agent": "scene names only",
    "cognee/screenplay_normalizer.py::_create_batch_normalizer_agent": "location names and Chinese protocol tokens",
    "cognee/screenplay_normalizer.py::_create_screenplay_normalizer_agent": "location names and Chinese protocol tokens",
    "generators/scene_voxel/codegen_agent.py::generate_build_script": "writes code",
    "director_world/scene_analysis_gateway.py::analyze_scene_references": "internal analysis JSON, English prompts",
    "freezone/vision_gateway.py::call_freezone_vision_model": "transport; callers build the prompt",
    "piko/translation.py::translate_message": "translates both ways by design",
    "freezone/text_node.py::create_freezone_translation_agent": "translates both ways by design",
    # One prose prompt whose language arrives with the task.
    "agents/keyframe_prompt_builder.py::create_keyframe_prompt_builder_agent": "single prose prompt, language in the task",
    "agents/qwen_image_prompt_builder.py::create_qwen_render_prompt_agent": "single prose prompt, language in the task",
    "agents/video_prompt_builder.py::create_video_prompt_builder_agent": "single prose prompt, language in the task",
    "seedance2_i2v/prompt.py::create_seedance2_prompt_composer_agent": "single prose prompt, language in the task",
    "workflows/literal_script_writing.py::agent": "only visual_description is prose; fallbacks follow the language",
    "cognee/pipeline.py::_create_scene_build_agent": "factory; _create_scene_enrichment_agent attaches the guard",
    # QA reports and reviewers, not asset text.
    "verification/consistency_verifier.py::_get_agent": "QA report",
    "verification/continuity_verifier.py::_get_agent": "QA report",
    "verification/episode_reviewer.py::_get_agent": "QA report",
    "verification/frame_verifier.py::_get_agent": "QA report",
    "verification/image_verifier.py::_get_agent": "QA report",
    "verification/sketch_comparer.py::_get_agent": "QA report",
    "verification/sketch_scorer.py::_get_agent": "QA report",
    # Legacy cognee-graph and reviewer agents with no live caller for English projects.
    "agents/character_fixer.py::create_character_fixer_agent": "unused",
    "agents/character_reviewer.py::create_character_reviewer_agent": "unused",
    "agents/episode_fixer.py::create_episode_fixer_agent": "unused",
    "agents/episode_fixer.py::create_patch_fixer_agent": "unused",
    "agents/episode_reviewer.py::create_episode_reviewer_agent": "unused",
    "agents/global_video_optimizer.py::create_global_video_reviewer_agent": "unused",
    "agents/global_video_optimizer.py::create_global_video_optimizer_agent": "unused",
    "agents/global_video_optimizer.py::_create_identity_detector_agent": "identity ids only",
    "agents/episode_planner.py::create_episode_planner_agent": "legacy planning_mode=ai",
    "cognee/event_extractor.py::extract_events": "legacy ai_events",
    "cognee/store.py::_assign_events_to_episodes": "event ids only",
    # Freezone: the agents are shared singletons, so the language reaches the model as
    # a closing directive on the task (build_*_task(language=...), tested below).
    "freezone/text_node.py::create_freezone_story_script_agent": "language directive on the task",
    "freezone/text_node.py::create_freezone_video_story_script_agent": "language directive on the task",
    "freezone/text_node.py::create_freezone_text_writer_agent": "free text in the language the user asks for",
    # Recipes belong to the account (cache under _account/), not to a project.
    "freezone/recipe_runtime.py::_run_recipe_compiler": "account-level recipe; follows the user's own prompt",
    "freezone/recipe_runtime.py::generate_recipe_text": "account-level recipe; follows the user's own prompt",
    "generators/style_analyzer.py::__init__": "English name plus a Chinese display label by design",
    "director_world/staging_prop_ai.py::create_staging_prop_agent": "English prompt; the name follows the user's hint",
    "seedance2_i2v/h3_prompt.py::create_h3_prompt_composer_agent": "English prompt; dialogue tag follows the language",
}


def _llm_call_sites() -> dict[str, bool]:
    """``file::outermost function`` of every Agent(...) / acompletion(...) call -> guarded?"""
    sites: dict[str, bool] = {}
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "Agent(" not in text and "acompletion(" not in text:
            continue
        tree = ast.parse(text)
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name not in {"Agent", "acompletion"}:
                continue
            outer = None
            cursor = node
            while cursor in parents:
                cursor = parents[cursor]
                if isinstance(cursor, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    outer = cursor
            if outer is None:
                continue
            guarded = any(
                marker in (ast.get_source_segment(text, outer) or "")
                for marker in _GUARD_MARKERS
            )
            key = f"{path.relative_to(SRC).as_posix()}::{outer.name}"
            sites[key] = sites.get(key, False) or guarded
    return sites


def test_every_llm_call_site_is_guarded_or_explained():
    sites = _llm_call_sites()

    unexplained = sorted(key for key, guarded in sites.items() if not guarded and key not in UNGUARDED)
    assert not unexplained, (
        "These LLM calls neither use attach_language_guard / retry_on_foreign_han nor "
        "appear in UNGUARDED with a reason. Decide how they follow the project's "
        f"asset language: {unexplained}"
    )


def test_unguarded_list_has_no_stale_entries():
    sites = _llm_call_sites()

    gone = sorted(key for key in UNGUARDED if key not in sites)
    now_guarded = sorted(key for key in UNGUARDED if sites.get(key))
    assert not gone, f"UNGUARDED lists call sites that no longer exist: {gone}"
    assert not now_guarded, f"These are guarded now; remove them from UNGUARDED: {now_guarded}"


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


def test_the_english_scene_agent_carries_the_language_guard():
    from novelvideo.cognee import pipeline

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


def test_story_script_tasks_end_with_the_language_directive_for_english():
    from novelvideo.freezone import text_node

    for build, args in (
        (text_node.build_freezone_story_script_task, {"source_text": "A scene.", "prompt": ""}),
        (text_node.build_freezone_video_story_script_task, {"frame_count": 3, "prompt": ""}),
        (text_node.build_freezone_character_story_script_task, {"image_count": 1, "prompt": ""}),
    ):
        chinese = build(**args)
        english = build(**args, language="en")
        assert english.startswith(chinese)
        assert "Output language" in english and "Output language" not in chinese


def test_mark_and_reverse_prompt_tasks_follow_the_project_language():
    from novelvideo.freezone.image_node import build_image_reverse_prompt_task
    from novelvideo.freezone.mark_node import build_mark_detection_task

    assert "Output language" in build_mark_detection_task(language="en")
    assert "Output language" not in build_mark_detection_task()
    assert "Output language" in build_image_reverse_prompt_task("", "en")
    assert "Output language" not in build_image_reverse_prompt_task("")


def test_video_analysis_labels_and_prompts_follow_the_project_language():
    from novelvideo.freezone import jobs

    assert jobs._BREAKDOWN_LABELS["zh"]["storyboard"] == "分镜组"
    assert not foreign_han_runs(" ".join(jobs._BREAKDOWN_LABELS["en"].values()))
    assert jobs._analysis_language_directive("zh") == ""
    assert "enumerated values" in jobs._analysis_language_directive("en")


# ── the character build is English end to end for English projects ──────────


def test_english_character_prompts_contain_no_chinese():
    from novelvideo import structured_extraction as se

    for prompt in (
        se.CHARACTER_EXTRACTION_SYSTEM_PROMPT_EN,
        se.ADJUDICATION_SYSTEM_PROMPT_EN,
        se.CHARACTER_APPEARANCE_SYSTEM_PROMPT_EN,
    ):
        assert not foreign_han_runs(prompt)
    # The Chinese prompts are the ones Chinese projects keep using.
    assert foreign_han_runs(se.CHARACTER_EXTRACTION_SYSTEM_PROMPT)


def test_english_output_schemas_carry_no_chinese_descriptions():
    import json

    from novelvideo import structured_extraction as se

    for model in (
        se.ChunkCharacterOutputEN,
        se.CharacterAdjudicationEN,
        se.CharacterAppearanceListEN,
    ):
        assert not foreign_han_runs(json.dumps(model.model_json_schema(), ensure_ascii=False)), model
    # Same tool name for the model as the Chinese variant, and a compatible shape.
    assert se.CharacterAppearanceListEN.model_json_schema()["title"] == "CharacterAppearanceList"
    assert issubclass(se.ChunkCharacterOutputEN, se.ChunkCharacterOutput)


async def test_the_english_appearance_request_is_english_around_the_source_text():
    from novelvideo.structured_extraction import MergedCharacter, enrich_character_appearances

    prompts: list[str] = []

    class Agent_:
        async def run(self, prompt):
            prompts.append(prompt)
            return type("R", (), {"output": type("O", (), {"characters": []})()})()

    cast = MergedCharacter(
        name="Maya", gender="female", description="A woman at the station.",
        evidence=[{"quote": "Maya runs down the stairs."}],
    )
    await enrich_character_appearances([cast], agent=Agent_(), synopsis="EPISODE 1", output_language="en")
    await enrich_character_appearances([cast], agent=Agent_(), synopsis="EPISODE 1", output_language="zh")

    assert not foreign_han_runs(prompts[0])
    assert "### Character: Maya" in prompts[0] and "Source excerpts:" in prompts[0]
    assert "### 角色：Maya" in prompts[1]


def test_english_adjudication_prompt_is_english():
    from novelvideo.structured_extraction import MergedCharacter, _adjudication_prompt

    item = MergedCharacter(
        name="Maya", gender="female", description="At the station.",
        evidence=[{"evidence_text": "Maya runs.", "source_start": 0, "source_end": 4}],
    )

    assert not foreign_han_runs(_adjudication_prompt([item], "Maya runs.", "en"))
    assert foreign_han_runs(_adjudication_prompt([item], "Maya runs.", "zh"))


def test_each_character_agent_uses_the_prompt_and_schema_of_its_language(monkeypatch):
    from pydantic_ai.models.test import TestModel

    from novelvideo import config
    from novelvideo import structured_extraction as se

    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: TestModel())
    cases = {
        "extraction": (
            se._create_character_extraction_agent,
            {"en": (se.CHARACTER_EXTRACTION_SYSTEM_PROMPT_EN, se.ChunkCharacterOutputEN),
             "zh": (se.CHARACTER_EXTRACTION_SYSTEM_PROMPT, se.ChunkCharacterOutput)},
        ),
        "adjudication": (
            se._create_adjudication_agent,
            {"en": (se.ADJUDICATION_SYSTEM_PROMPT_EN, se.CharacterAdjudicationEN),
             "zh": (se.ADJUDICATION_SYSTEM_PROMPT, se.CharacterAdjudication)},
        ),
        "appearance": (
            se._create_character_appearance_agent,
            {"en": (se.CHARACTER_APPEARANCE_SYSTEM_PROMPT_EN, se.CharacterAppearanceListEN),
             "zh": (se.CHARACTER_APPEARANCE_SYSTEM_PROMPT, se.CharacterAppearanceList)},
        ),
    }
    for name, (create, expected) in cases.items():
        for language, (prompt, output_type) in expected.items():
            agent = create(None, language)
            assert agent._system_prompts == (prompt,), (name, language)
            assert agent.output_type is output_type, (name, language)


@pytest.mark.parametrize(
    ("label", "english"),
    [
        ("片头", "Opening"),
        ("卷首", "Prologue"),
        ("第3章", "Chapter 3"),
        ("片段 2", "Part 2"),
        ("片头 等 3 段", "Opening and 2 more"),
        ("INT. CHICAGO L TRAIN CAR - NIGHT 等 2 段", "INT. CHICAGO L TRAIN CAR - NIGHT and 1 more"),
        ("第3章(2)", "Chapter 3(2)"),
        ("INT. KITCHEN - DAY", "INT. KITCHEN - DAY"),  # a heading from the source stays
    ],
)
def test_chunk_labels_are_translated_for_the_model_only(label, english):
    from novelvideo.story_analysis import localize_section_label

    assert localize_section_label(label, "en") == english
    assert localize_section_label(label, "zh") == label


# ── request-side enforcement ────────────────────────────────────────────────


def _en(supplied=(), exempt=""):
    from novelvideo.utils.language_guard import language_scope

    return language_scope("en", supplied=supplied, exempt=exempt)


def test_a_chinese_template_in_an_english_request_is_a_violation():
    from novelvideo.utils.language_guard import check_request_parts

    violations = check_request_parts(
        template=[("system-prompt", "你是角色抽取器"), ("tool-schema", '{"description": "角色名"}')],
        carried=[("user-prompt", "### 角色：Maya")],
        supplied=["Maya runs."],
    )

    assert {v["where"] for v in violations} == {"system-prompt", "tool-schema", "user-prompt"}


def test_supplied_text_and_protocol_tokens_are_not_violations():
    from novelvideo.utils.language_guard import check_request_parts

    assert not check_request_parts(
        template=[("system-prompt", "Keep 图片1 and 未发送 as they are."), ("system-prompt", "正面：front wall")],
        carried=[("user-prompt", "Maya meets 林默 at the station.")],
        supplied=["Characters: 林默"],
    )


def _request(system, user, *, schema=None, retry_content=None, answer=None):
    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        RetryPromptPart,
        SystemPromptPart,
        TextPart,
        UserPromptPart,
    )
    from pydantic_ai.models import ModelRequestParameters

    messages = [ModelRequest(parts=[SystemPromptPart(system), UserPromptPart(user)])]
    if answer:
        messages.append(ModelResponse(parts=[TextPart(answer)]))
        messages.append(ModelRequest(parts=[RetryPromptPart(retry_content or answer)]))
    return messages, ModelRequestParameters()


def test_model_generated_parts_are_never_checked():
    """A retry that quotes a Chinese answer so it can be fixed must not be blocked."""
    from novelvideo.utils.language_guard import inspect_request, pydantic_ai_request_texts

    messages, parameters = _request("Be brief.", "Name the role.", answer="主角")

    with _en():
        violations, _ = inspect_request(*pydantic_ai_request_texts(messages, parameters))

    assert violations == []


def test_the_request_is_checked_only_for_english_projects(monkeypatch):
    from novelvideo.utils.language_guard import (
        inspect_request,
        language_scope,
        pydantic_ai_request_texts,
    )

    messages, parameters = _request("你是助手。", "hello")
    texts = pydantic_ai_request_texts(messages, parameters)

    with language_scope("zh"):
        assert inspect_request(*texts)[0] == []
    with _en():
        assert inspect_request(*texts)[0][0]["where"] == "system-prompt"
    monkeypatch.setenv("LLM_LANGUAGE_GUARD", "off")
    with _en():
        assert inspect_request(*texts)[0] == []


def test_block_mode_refuses_and_warn_mode_does_not(monkeypatch):
    from novelvideo.utils.language_guard import RequestLanguageError, enforce_request_language

    violations = [{"where": "system-prompt", "runs": ["助手"]}]

    monkeypatch.setenv("LLM_LANGUAGE_GUARD", "warn")
    enforce_request_language(violations, site="x")
    monkeypatch.setenv("LLM_LANGUAGE_GUARD", "block")
    with pytest.raises(RequestLanguageError, match="助手"):
        enforce_request_language(violations, site="x")
    enforce_request_language(violations, site="x", exempt="legacy-only")  # exempt never blocks


def test_scopes_nest_and_collect_supplied_text():
    from novelvideo.utils.language_guard import add_supplied, current_language_scope, language_scope

    assert current_language_scope() is None
    with language_scope("en", supplied=["a"]):
        with language_scope("en", supplied=["b"]):
            add_supplied("c")
            assert current_language_scope()["supplied"] == ["a", "b", "c"]
        assert current_language_scope()["supplied"] == ["a"]
    assert current_language_scope() is None


async def test_the_model_hook_logs_and_blocks_a_chinese_request(tmp_path, monkeypatch):
    """The hook every pydantic-ai request passes records violations and, in block mode, refuses."""
    from pydantic_ai.models.openai import OpenAIChatModel

    from novelvideo import config, llm_call_log
    from novelvideo.utils.language_guard import RequestLanguageError

    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_CALL_LOG_ENABLED", "true")
    sent = []

    async def fake_request(self, messages, settings, parameters):
        from pydantic_ai.messages import ModelResponse, TextPart

        sent.append(messages)
        return ModelResponse(parts=[TextPart("ok")], model_name=self.model_name)

    monkeypatch.setattr(OpenAIChatModel, "request", fake_request)
    model = config._newapi_text_openai_model(
        "m", api_key="sk-testkeyvalue1234", base_url="http://127.0.0.1:9/v1", timeout_seconds=5, profile=None
    )
    messages, parameters = _request("你是助手。", "hello")

    monkeypatch.setenv("LLM_LANGUAGE_GUARD", "warn")
    with _en():
        await model.request(messages, None, parameters)
    assert len(sent) == 1
    warned = llm_call_log.list_calls()["items"][0]
    assert warned["status"] == "ok" and warned["violation_count"] == 1
    assert llm_call_log.get_call(warned["id"])["violations"][0]["where"] == "system-prompt"

    monkeypatch.setenv("LLM_LANGUAGE_GUARD", "block")
    with _en(), pytest.raises(RequestLanguageError):
        await model.request(messages, None, parameters)
    assert len(sent) == 1  # nothing went to the provider
    blocked = llm_call_log.list_calls()["items"][0]
    assert blocked["status"] == "blocked"
    assert [i["id"] for i in llm_call_log.list_calls(violations_only=True)["items"]] == [
        blocked["id"],
        warned["id"],
    ]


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
