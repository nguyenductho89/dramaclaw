"""An English project sends English requests: every request the pipeline builds is checked.

Each case runs twice, with an English source and with a Chinese source inside an English
project. The second run proves every data string is registered as carried text, which is
what keeps the runtime guard from blocking real users.
"""

from __future__ import annotations

import json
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
    def __init__(self, state_dir):
        self.state_dir = str(state_dir)

    async def list_scenes(self):
        return []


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
