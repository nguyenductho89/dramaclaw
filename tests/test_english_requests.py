"""An English project sends English requests: every request the pipeline builds is checked.

Each case runs twice, with an English source and with a Chinese source inside an English
project. The second run proves every data string is registered as carried text, which is
what keeps the runtime guard from blocking real users.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from english_request_harness import RequestRecorder

ENGLISH_SOURCE = (
    "INT. CHICAGO L STATION - NIGHT\nMaya runs down the stairs.\nMAYA: Hello? Is anyone here?\n"
    "OLD WOMAN: The last stop.\n"
)
CHINESE_SOURCE = "内景 地铁站 夜\n林默跑下楼梯。\n林默：有人吗？\n老妇人：终点站。\n"
SOURCES = pytest.mark.parametrize("source", [ENGLISH_SOURCE, CHINESE_SOURCE], ids=["english", "chinese"])


@pytest.fixture
def english_project(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "project_config.json").write_text(
        json.dumps({"asset_language": "en", "knowledge_pipeline": "structured_v1"}), encoding="utf-8"
    )
    return state_dir


# ── character build ─────────────────────────────────────────────────────────


@SOURCES
async def test_character_extraction_request_is_english(monkeypatch, source):
    from novelvideo import config
    from novelvideo.story_analysis import SourceChunk
    from novelvideo.structured_extraction import extract_characters_from_chunks

    recorder = RequestRecorder()
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model({"characters": []}))
    chunk = SourceChunk(
        chunk_id="c0", chunk_index=0, section_type="scene", section_label="片头",
        source_start=0, source_end=len(source), text=source,
    )

    await extract_characters_from_chunks([chunk], source_text=source, output_language="en")

    recorder.assert_english([source])


@SOURCES
async def test_character_adjudication_request_is_english(monkeypatch, source):
    from novelvideo import config
    from novelvideo.structured_extraction import MergedCharacter, adjudicate_characters

    recorder = RequestRecorder()
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model({"groups": []}))
    names = ("Maya", "Old Woman") if source is ENGLISH_SOURCE else ("林默", "老妇人")
    merged = [
        MergedCharacter(
            name=name, gender="female", description="A woman at the station.",
            evidence=[{"evidence_text": name, "source_start": 0, "source_end": 1, "chunk_id": "c0"}],
        )
        for name in names
    ]

    await adjudicate_characters(merged, source_text=source, language="en")

    recorder.assert_english([source])


@SOURCES
async def test_character_appearance_request_is_english(monkeypatch, source):
    from novelvideo import config
    from novelvideo.structured_extraction import MergedCharacter, enrich_character_appearances

    recorder = RequestRecorder()
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model({"characters": []}))
    name = "Maya" if source is ENGLISH_SOURCE else "林默"
    cast = MergedCharacter(
        name=name, gender="female", description="A woman.", evidence=[{"quote": source.splitlines()[1]}]
    )

    await enrich_character_appearances([cast], synopsis=source, output_language="en")

    recorder.assert_english([source, name])


# ── scene and prop planning (AssetCompiler) ─────────────────────────────────


class _Store:
    def __init__(self, state_dir, scenes=()):
        self.state_dir = str(state_dir)
        self.scenes = {scene.name: scene for scene in scenes}

    async def get_scene(self, name):
        return self.scenes.get(name)

    async def list_scenes(self):
        return list(self.scenes.values())


def _compiler(monkeypatch, recorder, english_project, payload):
    from novelvideo.agents import asset_compiler

    monkeypatch.setattr(
        asset_compiler, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model(payload)
    )
    return asset_compiler.AssetCompiler(_Store(english_project))


@SOURCES
async def test_scene_reconcile_request_is_english(monkeypatch, english_project, source):
    recorder = RequestRecorder()
    compiler = _compiler(monkeypatch, recorder, english_project, {"scenes": []})

    await compiler._reconcile_base_scenes_from_text(source, SimpleNamespace(number=1), lambda _m: None)

    recorder.assert_english([source])


@SOURCES
async def test_narrated_scene_request_is_english(monkeypatch, english_project, source):
    recorder = RequestRecorder()
    compiler = _compiler(monkeypatch, recorder, english_project, {"scenes": []})

    await compiler._analyze_narrated_scene_requirements(
        source, SimpleNamespace(number=1, title="Episode 1"), lambda _m: None
    )

    recorder.assert_english([source, "Episode 1"])


@SOURCES
async def test_derived_scene_request_is_english(monkeypatch, english_project, source):
    from novelvideo.workflows.literal_script_writing import SceneBlock

    recorder = RequestRecorder()
    compiler = _compiler(monkeypatch, recorder, english_project, {"derived_scenes": []})
    lines = [*source.splitlines(), "△ Snow covers the platform."]
    block = SceneBlock(header_line=source.splitlines()[0], lines=lines)

    await compiler._analyze_derived_scenes("Station", block)

    recorder.assert_english([source, "Station"])


@SOURCES
async def test_prop_request_is_english(monkeypatch, english_project, source):
    from novelvideo.workflows.literal_script_writing import SceneBlock

    recorder = RequestRecorder()
    compiler = _compiler(monkeypatch, recorder, english_project, {"requirements": []})
    block = SceneBlock(header_line=source.splitlines()[0], lines=source.splitlines()[1:])

    await compiler._analyze_block_props(block, [], [])

    recorder.assert_english([source])


async def test_prop_request_lists_what_the_scene_already_contains(monkeypatch, english_project):
    """The planner is told not to list fixtures the scene prompt already has, in English."""
    from novelvideo.agents import asset_compiler
    from novelvideo.models import NovelScene
    from novelvideo.workflows.literal_script_writing import SceneBlock

    recorder = RequestRecorder()
    monkeypatch.setattr(
        asset_compiler, "get_newapi_text_pydantic_model",
        lambda *a, **k: recorder.model({"requirements": []}),
    )
    scene = NovelScene(
        name="Chicago L Platform",
        environment_prompt="FRONT: a platform edge.\nLEFT: a station clock on a steel beam.",
    )
    compiler = asset_compiler.AssetCompiler(_Store(english_project, [scene]))
    block = SceneBlock(
        header_line="INT. CHICAGO L PLATFORM - NIGHT",
        location="Chicago L Platform",
        lines=["△ Maya looks up at the station clock.", "△ She grips her phone."],
    )

    await compiler._analyze_block_props(block, [], [])

    recorder.assert_english([block.header_line, *block.lines])
    texts = [text for parts in recorder.requests for group in parts for _kind, text in group]
    assert any("Already part of the scene" in t and "station clock on a steel beam" in t for t in texts)


async def test_the_harness_catches_a_chinese_request(monkeypatch):
    """Not vacuous: the Chinese prompts, sent as if for an English project, are flagged."""
    from novelvideo import config
    from novelvideo.story_analysis import SourceChunk
    from novelvideo.structured_extraction import extract_characters_from_chunks

    recorder = RequestRecorder()
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model({"characters": []}))
    chunk = SourceChunk(
        chunk_id="c0", chunk_index=0, section_type="scene", section_label="片头",
        source_start=0, source_end=len(ENGLISH_SOURCE), text=ENGLISH_SOURCE,
    )

    await extract_characters_from_chunks([chunk], source_text=ENGLISH_SOURCE, output_language="zh")

    wheres = {v["where"] for v in recorder.violations([ENGLISH_SOURCE])}
    assert {"system-prompt", "tool-schema", "user-prompt"} <= wheres


# ── screenplay scene-header normalizer ──────────────────────────────────────

HEADER_SOURCE = "1-1 CHICAGO L STATION - 11:47 PM\nMaya runs down the stairs.\n"


async def test_the_header_normalizer_request_is_english_and_maps_back_to_stored_keys(monkeypatch):
    from novelvideo import config
    from novelvideo.cognee.screenplay_normalizer import normalize_screenplay_scene_header

    recorder = RequestRecorder()
    answer = {
        "episode_number": 1, "scene_no": "1-1", "location": "Chicago L Station",
        "time_of_day": "night", "interior_exterior": "interior", "aliases": [], "scene_type": "interior",
    }
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model(answer))

    result = await normalize_screenplay_scene_header(
        "1-1 CHICAGO L STATION - 11:47 PM",
        time_of_day_hint="夜晚", interior_exterior_hint="内",
        context_lines=["Maya runs down the stairs."], output_language="en",
    )

    recorder.assert_english([HEADER_SOURCE])
    # The English answer is stored under the Chinese protocol keys everything else looks up.
    assert (result.time_of_day, result.interior_exterior) == ("夜晚", "内")
    # The program's stored hints reach the model as English words, not as Chinese keys.
    assert "time_of_day: night" in "\n".join(t for _, t in recorder.requests[0][1])


async def test_the_batch_normalizer_request_is_english_and_maps_back_to_stored_keys(monkeypatch):
    from novelvideo import config
    from novelvideo.cognee import screenplay_normalizer as sn

    recorder = RequestRecorder()
    answer = {"scenes": [{
        "index": 0, "episode_number": 1, "scene_no": "1-1", "location": "Station platform",
        "time_of_day": "dusk", "interior_exterior": "exterior", "aliases": [], "scene_type": "exterior",
    }]}
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model(answer))
    monkeypatch.setattr(sn, "normalize_scene_header_locally", lambda _block: None)
    source = "SCENE 1 - THE PLATFORM\nMaya waits.\n"

    blocks = await sn.normalize_screenplay_scenes(source, output_language="en")

    recorder.assert_english([source])
    assert blocks and (blocks[0].time_of_day, blocks[0].interior_exterior) == ("黄昏", "外")


async def test_scene_adjudication_request_is_english(monkeypatch):
    from novelvideo import config
    from novelvideo.models import NovelScene
    from novelvideo.structured_extraction import adjudicate_scenes

    recorder = RequestRecorder()
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model({"groups": []}))
    scenes = [NovelScene(name="Chicago L Platform"), NovelScene(name="L Platform", aliases=["The Platform"])]

    await adjudicate_scenes(scenes, occurrences={"Chicago L Platform": 3}, language="en")

    recorder.assert_english(["Chicago L Platform", "L Platform", "The Platform"])


async def test_scene_enrichment_request_is_english(monkeypatch):
    from novelvideo import config
    from novelvideo.cognee import pipeline

    recorder = RequestRecorder()
    answer = {"scenes": [{
        "name": "Kitchen", "aliases": [], "scene_type": "interior",
        "environment_prompt": "FRONT: a steel counter.\nLEFT: tiles.\nRIGHT: a window.\nBACK: a door.\nLIGHTING: warm.\nMATERIALS/STYLE: steel.\nFORBIDDEN: people.",
        "description": "A kitchen.",
    }]}
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model(answer))

    scene = await pipeline.enrich_scene_environment_from_context(
        scene_name="Kitchen", time_of_day="夜晚",
        context_lines=["The chef wipes down the steel counter after closing."], output_language="en",
    )

    recorder.assert_english(["Kitchen", "The chef wipes down the steel counter after closing."])
    assert scene.environment_prompt.startswith("正面：")  # stored as the Chinese key


BATCH_ENV_PROMPT = "\n".join(
    f"{heading}: " + " ".join(["A steel counter runs along the tiled wall."] * 5)
    for heading in ("FRONT", "LEFT", "RIGHT", "BACK", "LIGHTING", "MATERIALS/STYLE")
) + "\nFORBIDDEN: no people."


@pytest.mark.parametrize(
    ("name", "context"),
    [
        ("Kitchen", ["The chef wipes down the steel counter after closing."]),
        ("老王的厨房", ["老王擦着不锈钢灶台。"]),
    ],
)
async def test_scene_enrichment_batch_request_is_english(monkeypatch, name, context):
    """The batch path (several scenes per request) is the one a real build uses."""
    from novelvideo import config
    from novelvideo.cognee import pipeline

    recorder = RequestRecorder()
    answer = {"scenes": [{
        "name": name, "aliases": [], "scene_type": "interior",
        "environment_prompt": BATCH_ENV_PROMPT, "description": "A kitchen.",
    }]}
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model(answer))

    scenes = await pipeline.enrich_scene_environments_batched(
        [{"name": name, "aliases": [], "scene_type": "interior", "interior": True,
          "characters": [], "time_of_day": "", "episodes": [1], "context_lines": context}],
        output_language="en",
    )

    recorder.assert_english([name, *context])
    assert scenes and scenes[0].environment_prompt.startswith("正面：")
    # The consistency rule reaches the request.
    assert any(
        "consistent with its own script excerpts" in text
        for parts in recorder.requests
        for group in parts
        for _kind, text in group
    )


# ── literal script (per-line beat annotator) ────────────────────────────────

LITERAL_SOURCE = (
    "SCENE 1 - THE EMPTY PLATFORM\nLocation: Seoul Subway Station\n"
    "Maya stands alone on the empty platform.\n"
)


async def test_literal_script_per_line_task_is_english(monkeypatch):
    """The whole per-line task the workflow builds, menus and labels included."""
    from novelvideo.utils.language_guard import check_request_parts
    from novelvideo.workflows.literal_script_writing import LiteralScriptWritingWorkflow
    from test_literal_script_writing_audio_type import (
        _LiteralRunStore,
        _SequencedLiteralAgent,
        _valid_literal_output,
    )

    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent([_valid_literal_output("Maya stands alone on the empty platform.")])
    monkeypatch.setattr(LiteralScriptWritingWorkflow, "agent", property(lambda _workflow: agent))
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    await workflow.run(episode_num=1, source_text=LITERAL_SOURCE)

    carried = [("user-prompt", prompt) for prompt in agent.prompts]
    assert carried, "the workflow built no per-line task"
    # The fake store's episode title and prop id are the project's own data.
    assert not check_request_parts(
        template=[], carried=carried, supplied=[LITERAL_SOURCE, "第一集", "灯笼", "Room"]
    )


async def test_literal_script_system_prompt_and_schema_are_english(monkeypatch):
    from novelvideo.workflows import literal_script_writing as lsw

    recorder = RequestRecorder()
    monkeypatch.setattr(
        lsw, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model(
            {"audio_type": "silence", "speaker": "", "speaker_kind": "character",
             "visual_description": "Maya stands alone on the platform.", "scene_id": ""}
        )
    )
    workflow = lsw.LiteralScriptWritingWorkflow(cognee_store=None)
    workflow._output_language = "en"
    workflow._agent = None

    await workflow.agent.run("Current line: Maya stands alone on the platform.")

    recorder.assert_english(["Maya stands alone on the platform."])


async def test_qwen_render_request_is_english(monkeypatch):
    from novelvideo import config
    from novelvideo.agents import qwen_image_prompt_builder as qwen

    recorder = RequestRecorder()
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model("Keep <image2> consistent."))
    references = [qwen.QwenReference(number=2, role="scene", label="Chicago L Platform", path="platform.png", fallback_text="")]

    await qwen.compose_qwen_render_prompt(
        beat={"visual_description": "Maya waits on the platform.", "shot_type": "medium"},
        references=references, style="noir", language="en",
    )

    recorder.assert_english(["Maya waits on the platform.", "Chicago L Platform", "noir"])


def test_dialogue_narration_label_follows_the_project_language():
    from novelvideo.models import format_beat_narration

    assert format_beat_narration("dialogue", "Maya", "Wait.", "en") == "[Dialogue · Maya] Wait."
    assert format_beat_narration("dialogue", "", "Wait.", "en") == "[Dialogue] Wait."
    assert format_beat_narration("dialogue", "林默", "等等。") == "【台词·林默】等等。"
    assert format_beat_narration("silence", "", "x", "en") == ""


async def test_the_keyframe_builder_accepts_allow_fallback_and_does_not_hide_a_failure(tmp_path):
    """The route passes allow_fallback=False; the builder used to reject the argument outright."""
    from PIL import Image

    from novelvideo.agents.keyframe_prompt_builder import KeyframePromptBuilder

    first = tmp_path / "first.png"
    last = tmp_path / "last.png"
    for path in (first, last):
        Image.new("RGB", (8, 8), "white").save(path)

    class _FailingAgent:
        async def run(self, _inputs):
            raise RuntimeError("model unavailable")

    builder = KeyframePromptBuilder()
    builder._get_agent = lambda _language: _FailingAgent()
    kwargs = dict(first_frame_path=str(first), last_frame_path=str(last), narration="", language="en")

    # With the fallback allowed a failed model call still yields a prompt...
    assert await builder.build(**kwargs, allow_fallback=True)
    # ...and with allow_fallback=False the failure is raised instead of hidden.
    with pytest.raises(RuntimeError, match="model unavailable"):
        await builder.build(**kwargs, allow_fallback=False)


# ── Freezone story script ───────────────────────────────────────────────────


async def test_freezone_story_script_request_is_english(monkeypatch):
    from novelvideo.freezone import text_node

    recorder = RequestRecorder()
    answer = {"title": "", "rows": []}
    monkeypatch.setattr(
        "novelvideo.config.get_newapi_text_pydantic_model", lambda *a, **k: recorder.model(answer)
    )
    monkeypatch.setattr(text_node, "_story_script_agent_en", None)
    source = "Maya waits on the platform. The train is late."
    refs = [{"name": "Maya", "description": "a tired woman", "role": "lead"}]

    await text_node.generate_freezone_story_script(
        source_text=source, prompt="Make it tense.", character_refs=refs, language="en"
    )

    recorder.assert_english([source, "Make it tense.", "Maya", "a tired woman", "lead"])
    monkeypatch.setattr(text_node, "_story_script_agent_en", None)


async def test_freezone_video_story_script_request_is_english(monkeypatch, tmp_path):
    from PIL import Image

    from novelvideo.freezone import text_node

    recorder = RequestRecorder()
    monkeypatch.setattr(
        "novelvideo.config.get_newapi_text_pydantic_model",
        lambda *a, **k: recorder.model({"title": "", "rows": []}),
    )
    monkeypatch.setattr(text_node, "_video_story_script_agent_en", None)
    frame = tmp_path / "frame.png"
    Image.new("RGB", (64, 64), "white").save(frame)

    await text_node.generate_freezone_story_script_with_vision(
        frame_paths=[frame], prompt="Describe the clip.", duration_sec=5.0, language="en"
    )

    recorder.assert_english(["Describe the clip."])
    monkeypatch.setattr(text_node, "_video_story_script_agent_en", None)


_VERIFY_OK = {"passed": True, "score": 9.0, "issues": [], "summary": "fine", "suggested_action": "none"}


def _png(path):
    from PIL import Image

    Image.new("RGB", (64, 64), "white").save(path)
    return str(path)


@pytest.mark.parametrize("source", ["english", "chinese"])
async def test_sketch_and_frame_verification_requests_are_english(monkeypatch, tmp_path, source):
    from novelvideo.verification.frame_verifier import FrameVerifier
    from novelvideo.verification.image_verifier import ImageVerifier
    from novelvideo.verification.sketch_comparer import SketchComparer
    from novelvideo.verification.sketch_scorer import SketchScorer

    desc, scene, camera = (
        ("{{Maya}} runs.", "Platform", "wide shot")
        if source == "english"
        else ("{{小明}}奔跑。", "站台", "远景")
    )
    img = _png(tmp_path / "a.png")
    img2 = _png(tmp_path / "b.png")
    colors = {"Maya_Youth": "#FF0000 RED"}
    recorder = RequestRecorder()
    shared = recorder.model(
        [
            _VERIFY_OK,
            _VERIFY_OK,
            {"script_match": 8, "identity_clarity": 8, "total": 8},
            {"selected_index": 1, "ranking": [], "comparison_summary": "x"},
        ]
    )
    monkeypatch.setattr("novelvideo.config.get_pydantic_model", lambda *a, **k: shared)

    await ImageVerifier("en").verify_sketch(
        img, desc, ["Maya"], scene, time_of_day="night", camera_context=camera,
        color_mapping=colors, resolved_scene_name=scene, time_baked=True,
    )
    await FrameVerifier("en").verify_frame(img2, img, desc, "realistic")
    await SketchScorer("en").score_sketch(img, desc, colors)
    await SketchComparer("en").compare_sketches([("p1", img), ("p2", img2)], desc, [img])

    recorder.assert_english_in_scope()
    assert len(recorder.requests) == 4


async def test_chinese_projects_keep_their_chinese_verifier_prompts():
    from novelvideo.utils.language_guard import foreign_han_runs
    from novelvideo.verification.prompts import verification_prompt

    for name in ("SKETCH_VERIFY", "CONSISTENCY_VERIFY", "SKETCH_SCORE", "SKETCH_COMPARE",
                 "SKETCH_CONTINUITY", "EPISODE_OVERVIEW", "FRAME_VERIFY"):
        assert foreign_han_runs(verification_prompt(name))
        assert not foreign_han_runs(verification_prompt(name, "en")), name


@pytest.mark.parametrize("source", ["english", "chinese"])
async def test_episode_level_verification_requests_are_english(monkeypatch, tmp_path, source):
    from novelvideo.verification import consistency_verifier, continuity_verifier, episode_reviewer

    desc, scene, name = (
        ("{{Maya}} runs.", "Platform", "Maya") if source == "english" else ("{{小明}}奔跑。", "站台", "小明")
    )
    beats = [
        {
            "beat_number": n,
            "visual_description": desc,
            "scene_id": scene,
            "character_identities": {name: "Maya_Youth"},
        }
        for n in range(1, 5)
    ]
    img = _png(tmp_path / "s.png")

    async def fake_beats(*_a, **_k):
        return beats

    for module in (consistency_verifier, continuity_verifier, episode_reviewer):
        monkeypatch.setattr(module, "load_all_beats", fake_beats)
        monkeypatch.setattr(module, "find_sketch_for_beat", lambda *_a, **_k: Path(img))
        monkeypatch.setattr(module, "safe_resolve_under", lambda _root, p: Path(p))
    monkeypatch.setattr(consistency_verifier, "find_frame_for_beat", lambda *_a, **_k: Path(img))
    monkeypatch.setattr(episode_reviewer, "_build_numbered_grid", lambda *_a, **_k: Path(img))
    monkeypatch.setattr(episode_reviewer, "compress_image", lambda *_a, **_k: b"x")

    recorder = RequestRecorder()
    shared = recorder.model(
        [
            {"characters": [], "summary": "ok", "overall_passed": True},
            *[{"transitions": [], "weak_transitions": [], "overall_score": 9}] * 3,
            {"visual_rhythm": 8, "composition_diversity": 8, "narrative_arc": 8, "style_unity": 8,
             "total": 8, "issues": [], "overall_passed": True, "summary": "ok"},
        ]
    )
    monkeypatch.setattr("novelvideo.config.get_pydantic_model", lambda *a, **k: shared)

    await consistency_verifier.ConsistencyVerifier("en").verify_consistency(tmp_path, 1)
    await continuity_verifier.ContinuityVerifier("en").verify_continuity(tmp_path, 1)
    await episode_reviewer.EpisodeReviewer("en").review_episode(tmp_path, 1)

    recorder.assert_english_in_scope()
    assert len(recorder.requests) >= 3


def _dummy_model(monkeypatch):
    from pydantic_ai.models.test import TestModel

    for name in ("get_newapi_text_pydantic_model", "get_pydantic_model"):
        monkeypatch.setattr(f"novelvideo.config.{name}", lambda *a, **k: TestModel())


@pytest.mark.parametrize(
    "factory",
    [
        "novelvideo.seedance2_i2v.prompt:create_seedance2_prompt_composer_agent",
        "novelvideo.seedance2_i2v.h3_prompt:create_h3_prompt_composer_agent",
        "novelvideo.agents.keyframe_prompt_builder:create_keyframe_prompt_builder_agent",
        "novelvideo.agents.global_video_optimizer:create_global_video_optimizer_agent",
    ],
)
async def test_prompt_composer_agents_have_english_templates_for_english_projects(
    monkeypatch, factory
):
    """Template parts only (system prompt, instructions, output schema): the task is carried."""
    import importlib

    _dummy_model(monkeypatch)
    module_name, function = factory.split(":")
    agent = getattr(importlib.import_module(module_name), function)("en")
    recorder = RequestRecorder()
    shared = recorder.model({})

    with agent.override(model=shared):
        try:
            await agent.run("Write the prompt.")
        except Exception:  # the empty answer need not satisfy the schema; only the request matters
            pass

    recorder.assert_english(["Write the prompt."])


async def test_style_analyzer_and_identity_detector_templates_are_english(monkeypatch):
    from novelvideo.agents import global_video_optimizer
    from novelvideo.generators.style_analyzer import StyleAnalyzer

    _dummy_model(monkeypatch)
    recorder = RequestRecorder()
    shared = recorder.model({})
    for agent in (
        StyleAnalyzer().agent,
        global_video_optimizer._create_identity_detector_agent(),
    ):
        with agent.override(model=shared):
            try:
                await agent.run("Look.")
            except Exception:
                pass

    recorder.assert_english(["Look."])


def test_english_adjudication_prompt_uses_ascii_punctuation():
    from novelvideo.structured_extraction import MergedCharacter, _adjudication_prompt

    source = "MAYA: Hello.  MOM (PHONE): Come home, Maya."
    common = MergedCharacter(
        name="Maya",
        evidence=[{"evidence_text": "Hello.", "source_start": 6, "source_end": 12, "chunk_id": "c0"}] * 30,
    )
    rare = MergedCharacter(
        name="MOM",
        evidence=[{"evidence_text": "Come home", "source_start": 28, "source_end": 37, "chunk_id": "c0"}],
    )
    prompt = _adjudication_prompt([common, rare], source, "en")
    assert "Source: " in prompt and "Context: ..." in prompt
    assert "：" not in prompt and "…" not in prompt
    assert "上下文：…" in _adjudication_prompt([rare], source, "zh")
