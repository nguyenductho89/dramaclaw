import pytest
from pydantic import ValidationError
from pydantic_ai.exceptions import (
    ContentFilterError,
    ModelHTTPError,
    UnexpectedModelBehavior,
)
from types import SimpleNamespace

from novelvideo.models import build_scene_ref, sync_beat_asset_refs
from novelvideo.workflows.literal_script_writing import (
    LiteralBeatMetaOutput,
    LiteralScriptWritingWorkflow,
    _content_filter_hint_matches,
)
from novelvideo.workflows.script_writing import create_script_writing_workflow


@pytest.fixture
def _chinese_project(monkeypatch):
    """Declare the project Chinese for a test whose fake store has no config file."""
    monkeypatch.setattr(
        "novelvideo.utils.source_language.project_asset_language", lambda _state_dir: "zh"
    )


def _payload(audio_type: str | None = None) -> dict:
    payload = {
        "speaker": "",
        "speaker_kind": "character",
        "visual_description": "昏暗的街区里只有面馆亮着灯。",
        "scene_id": "",
    }
    if audio_type is not None:
        payload["audio_type"] = audio_type
    return payload


def test_literal_beat_meta_defaults_to_silence_audio_type():
    beat = LiteralBeatMetaOutput.model_validate(_payload())

    assert beat.audio_type == "silence"
    assert not hasattr(beat, "scene_variant_id")


def test_scene_ref_exposes_lightweight_variant_id():
    ref = build_scene_ref("故宫", "下雪")

    assert ref is not None
    assert ref.scene_id == "故宫"
    assert ref.variant_id == "下雪"


def test_sync_beat_asset_refs_preserves_canonical_scene_variant():
    beat = {
        "scene_ref": {
            "scene_id": "故宫",
            "variant_id": "下雪",
            "render_anchor_id": "selected_background",
        }
    }

    sync_beat_asset_refs(beat)

    assert beat["scene_ref"] == {
        "scene_id": "故宫",
        "variant_id": "下雪",
        "render_anchor_id": "selected_background",
        "render_anchor_source_id": "",
    }


def test_literal_beat_meta_accepts_silence_audio_type_for_visual_only_beats():
    beat = LiteralBeatMetaOutput.model_validate(_payload("silence"))

    assert beat.audio_type == "silence"


def test_literal_beat_meta_accepts_narration_audio_type_for_non_dialogue():
    beat = LiteralBeatMetaOutput.model_validate(_payload("narration"))

    assert beat.audio_type == "narration"


def test_literal_beat_meta_rejects_action_audio_type():
    with pytest.raises(ValidationError, match="silence/narration/dialogue"):
        LiteralBeatMetaOutput.model_validate(_payload("action"))


def test_literal_workflow_leaves_silence_narration_segment_empty():
    assert (
        LiteralScriptWritingWorkflow._derive_narration_segment(
            "△昏暗的街区中只有面馆的照明灯亮着。",
            "silence",
        )
        == ""
    )


def test_literal_workflow_keeps_narration_and_extracts_dialogue_text():
    assert (
        LiteralScriptWritingWorkflow._derive_narration_segment(
            "旁白：他终于找到线索。",
            "narration",
        )
        == "旁白：他终于找到线索。"
    )
    assert (
        LiteralScriptWritingWorkflow._derive_narration_segment(
            "谢铮：走。",
            "dialogue",
        )
        == "走。"
    )


def test_narrated_workflow_converts_silence_to_narration():
    workflow = LiteralScriptWritingWorkflow(
        cognee_store=None,
        audio_type_mode="narrated",
    )

    audio_type = workflow._normalize_audio_type_for_mode("silence")

    assert audio_type == "narration"
    assert (
        LiteralScriptWritingWorkflow._derive_narration_segment(
            "昏暗的街区中只有面馆的照明灯亮着。",
            audio_type,
        )
        == "昏暗的街区中只有面馆的照明灯亮着。"
    )


def test_literal_workflow_converts_non_character_dialogue_to_narration():
    audio_type, speaker = LiteralScriptWritingWorkflow._normalize_audio_metadata(
        audio_type="dialogue",
        speaker_kind="non_character",
        speaker="中年男声",
    )

    assert audio_type == "narration"
    assert speaker == ""


def test_literal_content_filter_log_mentions_line_context_and_terms():
    messages = LiteralScriptWritingWorkflow._content_filter_log_messages(
        content_index=8,
        total=37,
        line_ctx=SimpleNamespace(
            raw_line="沈晚握紧匕首，指尖渗出血。",
            scene_block=SimpleNamespace(header_line="苏鸾寝殿 夜 内", location="苏鸾寝殿"),
            prev_window=["苏糖后退一步。"],
            next_line="屋内灯光闪烁。",
            source_line_number=11,
        ),
        error=RuntimeError("Content filter triggered"),
    )
    joined = "\n".join(messages)

    assert "第 8/37 行生成失败" in joined
    assert "需修改行（源文本第 11 行，内容行 8/37）: 沈晚握紧匕首" in joined
    assert "所属场次: 苏鸾寝殿 夜 内" in joined
    assert "上一行=苏糖后退一步。" in joined
    assert "下一行=屋内灯光闪烁。" in joined
    assert "疑似高风险表达" in joined
    assert "匕首" in joined
    assert "血" in joined


def test_literal_content_filter_hint_matches_english_terms():
    matches = _content_filter_hint_matches(
        "The dagger points at her chest. Blood drips down. I can't die."
    )
    joined = "\n".join(matches)

    assert "暴力/武器" in joined
    assert "dagger" in joined
    assert "blood" in joined
    assert "自伤/生命威胁" in joined
    assert "i can't die" in joined


def test_literal_line_context_preserves_source_line_number():
    lines = [
        "第1场 苏鸾寝殿 夜 内",
        "△烛火摇晃。",
        "△匕首映出少女脸。",
    ]
    blocks = LiteralScriptWritingWorkflow._build_scene_blocks(lines)
    contexts = LiteralScriptWritingWorkflow._build_scene_line_contexts(
        blocks,
        source_lines=lines,
    )

    assert contexts[0].source_line_number == 2
    assert contexts[1].source_line_number == 3


def test_literal_scene_menu_prompt_lists_scene_ids_without_variant_menu():
    workflow = LiteralScriptWritingWorkflow(cognee_store=None)
    episode = SimpleNamespace(
        scene_menu=[
            SimpleNamespace(scene_id="故宫"),
            SimpleNamespace(scene_id="故宫_下雪", base_scene_id="故宫", variant_id="下雪"),
        ]
    )

    section = workflow._build_scene_menu_for_episode(episode)

    assert "`故宫`" in section
    assert "`故宫_下雪`" in section
    assert "变体" not in section


def test_literal_scene_id_validator_clears_invalid_scene_id():
    beat = LiteralBeatMetaOutput.model_validate(
        {
            **_payload(),
            "scene_id": "不存在",
        },
        context={"valid_scene_ids": {"故宫", "故宫_下雪"}},
    )

    assert beat.scene_id == ""


def test_literal_locked_base_allows_derived_scene_candidates():
    workflow = LiteralScriptWritingWorkflow(cognee_store=None)
    episode = SimpleNamespace(
        scene_menu=[
            SimpleNamespace(scene_id="故宫_下雪", base_scene_id="故宫", variant_id="下雪"),
            SimpleNamespace(scene_id="故宫"),
            SimpleNamespace(scene_id="御花园"),
        ]
    )

    workflow._build_scene_menu_for_episode(episode)

    assert workflow._resolve_scene_id("故宫", episode) == "故宫"
    assert workflow._allowed_scene_ids_for_block("故宫") == {"故宫", "故宫_下雪"}


def test_literal_canonical_scene_ref_uses_menu_split_not_prefix_guess():
    workflow = LiteralScriptWritingWorkflow(cognee_store=None)
    episode = SimpleNamespace(
        scene_menu=[
            SimpleNamespace(scene_id="卫生间"),
            SimpleNamespace(
                scene_id="卫生间_漏水",
                base_scene_id="卫生间",
                variant_id="漏水",
            ),
            SimpleNamespace(scene_id="卫生间_主控室"),
        ]
    )
    workflow._build_scene_menu_for_episode(episode)

    derived_ref = workflow._canonical_scene_ref_for_menu_choice("卫生间_漏水")
    independent_ref = workflow._canonical_scene_ref_for_menu_choice("卫生间_主控室")

    assert derived_ref is not None
    assert derived_ref.scene_id == "卫生间"
    assert derived_ref.variant_id == "漏水"
    assert independent_ref is not None
    assert independent_ref.scene_id == "卫生间_主控室"
    assert independent_ref.variant_id == ""


def test_literal_locked_base_rejects_other_scene_candidate():
    workflow = LiteralScriptWritingWorkflow(cognee_store=None)
    episode = SimpleNamespace(
        scene_menu=[
            SimpleNamespace(scene_id="故宫"),
            SimpleNamespace(scene_id="故宫_下雪"),
            SimpleNamespace(scene_id="御花园"),
        ]
    )

    workflow._build_scene_menu_for_episode(episode)

    allowed = workflow._allowed_scene_ids_for_block(workflow._resolve_scene_id("故宫", episode))
    assert "御花园" not in allowed


def test_create_script_workflow_uses_narrated_audio_type_mode():
    class _Store:
        output_dir = ""

    workflow = create_script_writing_workflow(
        _Store(),
        spine_template="narrated",
    )

    assert workflow.audio_type_mode == "narrated"


@pytest.mark.asyncio
async def test_literal_workflow_uses_shared_episode_planning_content(monkeypatch):
    from novelvideo.workflows import literal_script_writing

    episode = SimpleNamespace(number=1, title="第一集")

    class _CogneeStore:
        async def load_graph_state(self):
            return None

    class _SQLiteStore:
        async def get_episode_from_graph(self, episode_num):
            assert episode_num == 1
            return episode

    calls = []

    async def fake_load_episode_planning_content(store, selected_episode):
        calls.append((store, selected_episode))
        return ""

    monkeypatch.setattr(
        literal_script_writing,
        "load_episode_planning_content",
        fake_load_episode_planning_content,
    )
    cognee_store = _CogneeStore()
    workflow = LiteralScriptWritingWorkflow(
        cognee_store=cognee_store,
        sqlite_store=_SQLiteStore(),
    )

    with pytest.raises(ValueError, match="当前集原文为空"):
        await workflow.run(episode_num=1)

    assert calls == [(cognee_store, episode)]


class _LiteralRunStore:
    output_dir = ""
    _props = {}

    def __init__(self) -> None:
        self.episode = SimpleNamespace(
            number=1,
            title="第一集",
            identity_ids=[],
            identity_default_map={},
            scene_menu=[SimpleNamespace(scene_id="Room", base_scene_id="", variant_id="", time_of_day="")],
            prop_menu=[SimpleNamespace(prop_id="灯笼")],
        )
        self.persisted = None

    async def load_graph_state(self):
        return None

    async def get_episode_from_graph(self, episode_num):
        assert episode_num == 1
        return self.episode

    def get_episode(self, episode_num):
        assert episode_num == 1
        return self.episode

    def get_all_characters(self):
        return []

    async def persist_narration_script(self, script):
        self.persisted = script

    async def get_beats_as_dicts(self, episode_num):
        return [
            {
                "beat_number": b.beat_number,
                "narration_segment": b.narration_segment,
                "audio_type": b.audio_type,
                "scene_ref": b.scene_ref.model_dump() if b.scene_ref else None,
                "time_of_day": b.time_of_day,
                "detected_identities": [],
                "detected_props": [],
                "camera_kind": b.camera_kind,
            }
            for b in self.persisted.beats
        ]

    async def replace_h3_takes(self, episode_num, takes):
        self.takes = takes


class _SequencedLiteralAgent:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.prompts = []

    async def run(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return SimpleNamespace(output=outcome)


def _valid_literal_output(visual_description: str) -> LiteralBeatMetaOutput:
    return LiteralBeatMetaOutput(
        audio_type="silence",
        speaker="",
        speaker_kind="character",
        visual_description=visual_description,
        scene_id="",
    )


@pytest.mark.asyncio
async def test_english_literal_workflow_requires_english_visual_descriptions(
    monkeypatch,
):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(
        [
            _valid_literal_output("Maya stands alone on the empty platform."),
        ]
    )
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    await workflow.run(
        episode_num=1,
        source_text=(
            "SCENE 1 - THE EMPTY PLATFORM\n"
            "Location: Seoul Subway Station\n"
            "Maya stands alone on the empty platform."
        ),
    )

    assert "Write every user-visible prose field in English" in agent.prompts[0]


@pytest.mark.asyncio
async def test_english_literal_workflow_uses_english_retry_fallback(monkeypatch):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(
        [
            UnexpectedModelBehavior("Exceeded maximum output retries (2)"),
            UnexpectedModelBehavior("Exceeded maximum output retries (2)"),
        ]
    )
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    script = await workflow.run(
        episode_num=1,
        source_text="SCENE 1 - ROOM\nLocation: Room\nMAYA: Go now.",
    )

    assert script.beats[0].visual_description == "MAYA speaks."


@pytest.mark.asyncio
async def test_english_literal_workflow_uses_english_content_filter_placeholder(
    monkeypatch,
):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent([ContentFilterError("Content filter triggered")])
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    script = await workflow.run(
        episode_num=1,
        source_text="SCENE 1 - ROOM\nLocation: Room\nMaya grips a knife.",
    )

    assert script.beats[0].visual_description == (
        "This line could not be generated; please complete it manually."
    )


@pytest.mark.asyncio
async def test_literal_workflow_retries_one_line_with_a_fresh_model_call(monkeypatch):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(
        [
            UnexpectedModelBehavior("Exceeded maximum output retries (2)"),
            _valid_literal_output("谢铮站在门口开口说话。"),
            _valid_literal_output("屋内烛火轻轻摇晃。"),
        ]
    )
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)
    logs = []

    script = await workflow.run(
        episode_num=1,
        source_text="第1场 苏鸾寝殿 夜 内\n谢铮：走。\n△烛火摇晃。",
        on_log=logs.append,
    )

    assert agent.calls == 3
    assert len(script.beats) == 2
    assert workflow.last_degraded_lines == []
    assert workflow.last_review_passed is True
    assert any("正在重新调用模型" in message for message in logs)


@pytest.mark.usefixtures("_chinese_project")
@pytest.mark.asyncio
async def test_literal_workflow_falls_back_per_line_and_continues(monkeypatch):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(
        [
            UnexpectedModelBehavior("Exceeded maximum output retries (2)"),
            UnexpectedModelBehavior("Exceeded maximum output retries (2)"),
            _valid_literal_output("屋内烛火轻轻摇晃。"),
        ]
    )
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)
    logs = []

    script = await workflow.run(
        episode_num=1,
        source_text="第1场 苏鸾寝殿 夜 内\n谢铮：走。\n△烛火摇晃。",
        on_log=logs.append,
    )

    assert agent.calls == 3
    assert len(script.beats) == 2
    assert script.beats[0].audio_type == "dialogue"
    assert script.beats[0].narration_segment == "走。"
    assert script.beats[0].visual_description == "谢铮开口说话。"
    assert script.beats[1].visual_description == "屋内烛火轻轻摇晃。"
    assert store.persisted is script
    assert workflow.last_degraded_lines == [1]
    assert workflow.last_review_passed is False
    assert "1 行未能由模型正常生成" in workflow.last_review_summary
    assert any("后续行继续处理" in message for message in logs)


@pytest.mark.usefixtures("_chinese_project")
@pytest.mark.asyncio
async def test_literal_workflow_does_not_retry_content_filter_and_uses_placeholder(
    monkeypatch,
):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(
        [
            ContentFilterError("Content filter triggered"),
            _valid_literal_output("屋内烛火轻轻摇晃。"),
        ]
    )
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(
        cognee_store=store,
        sqlite_store=store,
        audio_type_mode="narrated",
    )
    logs = []

    script = await workflow.run(
        episode_num=1,
        source_text="第1场 苏鸾寝殿 夜 内\n沈晚握紧匕首。\n△烛火摇晃。",
        on_log=logs.append,
    )

    assert agent.calls == 2
    assert len(script.beats) == 2
    assert script.beats[0].audio_type == "silence"
    assert script.beats[0].narration_segment == ""
    assert script.beats[0].visual_description == "该行未能生成，请手动补充。"
    assert "匕首" not in script.beats[0].model_dump_json()
    assert script.beats[1].visual_description == "屋内烛火轻轻摇晃。"
    assert "沈晚握紧匕首。" not in agent.prompts[1]
    assert "[上一行因内容审核未提供]" in agent.prompts[1]
    assert workflow.last_degraded_lines == [1]
    assert workflow.last_review_passed is False
    assert any("未重试" in message for message in logs)


@pytest.mark.usefixtures("_chinese_project")
@pytest.mark.asyncio
async def test_literal_workflow_does_not_send_unprocessed_next_line(monkeypatch):
    store = _LiteralRunStore()

    class _FilteringLiteralAgent:
        def __init__(self):
            self.calls = 0
            self.prompts = []

        async def run(self, prompt):
            self.calls += 1
            self.prompts.append(prompt)
            if "沈晚握紧匕首。" in prompt:
                raise ContentFilterError("Content filter triggered")
            return SimpleNamespace(output=_valid_literal_output("屋内烛火轻轻摇晃。"))

    agent = _FilteringLiteralAgent()
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    script = await workflow.run(
        episode_num=1,
        source_text="第1场 苏鸾寝殿 夜 内\n△烛火摇晃。\n沈晚握紧匕首。",
    )

    assert agent.calls == 2
    assert "沈晚握紧匕首。" not in agent.prompts[0]
    assert script.beats[0].visual_description == "屋内烛火轻轻摇晃。"
    assert script.beats[1].visual_description == "该行未能生成，请手动补充。"
    assert workflow.last_degraded_lines == [2]


@pytest.mark.asyncio
async def test_literal_workflow_does_not_degrade_gateway_403(monkeypatch):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(
        [ModelHTTPError(403, "brainclaw", {"error": "insufficient balance"})]
    )
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    with pytest.raises(ModelHTTPError) as exc_info:
        await workflow.run(
            episode_num=1,
            source_text="第1场 苏鸾寝殿 夜 内\n谢铮：走。",
        )

    assert exc_info.value.status_code == 403
    assert agent.calls == 1
    assert store.persisted is None


@pytest.mark.asyncio
async def test_literal_workflow_does_not_degrade_malformed_gateway_response(
    monkeypatch,
):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(
        [UnexpectedModelBehavior("Invalid OpenAI-compatible gateway response")]
    )
    monkeypatch.setattr(
        LiteralScriptWritingWorkflow,
        "agent",
        property(lambda _workflow: agent),
    )
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    with pytest.raises(UnexpectedModelBehavior, match="Invalid OpenAI-compatible"):
        await workflow.run(
            episode_num=1,
            source_text="第1场 苏鸾寝殿 夜 内\n谢铮：走。",
        )

    assert agent.calls == 1
    assert store.persisted is None


def test_both_annotator_prompts_keep_the_picture_in_the_current_location():
    from novelvideo.workflows.literal_script_writing import (
        LITERAL_SCRIPT_PROMPT,
        LITERAL_SCRIPT_PROMPT_EN,
    )

    assert "current scene's location only" in LITERAL_SCRIPT_PROMPT_EN
    assert "non-event" in LITERAL_SCRIPT_PROMPT_EN
    assert "画面只发生在当前场次的地点" in LITERAL_SCRIPT_PROMPT
    assert "无人回应" in LITERAL_SCRIPT_PROMPT


def _literal_output(text: str, *, adds_picture: bool = True, dialogue_speaker: str = "") -> LiteralBeatMetaOutput:
    return LiteralBeatMetaOutput(
        audio_type="dialogue" if dialogue_speaker else "silence",
        speaker=dialogue_speaker,
        speaker_kind="character",
        visual_description=text,
        scene_id="",
        adds_picture=adds_picture,
    )


async def _run_literal(monkeypatch, outputs, lines):
    store = _LiteralRunStore()
    agent = _SequencedLiteralAgent(outputs)
    monkeypatch.setattr(LiteralScriptWritingWorkflow, "agent", property(lambda _workflow: agent))
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)
    script = await workflow.run(
        episode_num=1,
        source_text="SCENE 1 - ROOM\nLocation: Room\n" + "\n".join(lines),
    )
    return script, agent


@pytest.mark.asyncio
async def test_a_line_with_no_new_picture_is_attached_to_the_previous_beat(monkeypatch):
    script, agent = await _run_literal(
        monkeypatch,
        [
            _literal_output("Maya runs down the stairs."),
            _literal_output("Her footsteps echo through the stairwell.", adds_picture=False),
            _literal_output("Maya calls out into the stairwell.", dialogue_speaker="Maya"),
            _literal_output("No one answers.", adds_picture=False),
        ],
        [
            "Maya runs down the stairs.",
            "Her footsteps echo through the stairwell.",
            "MAYA: Hello? Is anyone here?",
            "No one answers.",
        ],
    )

    assert [beat.beat_number for beat in script.beats] == [1, 2]
    assert script.beats[0].visual_description == (
        "Maya runs down the stairs. Her footsteps echo through the stairwell."
    )
    assert script.beats[1].audio_type == "dialogue"
    assert script.beats[1].visual_description.endswith("No one answers.")
    # the model is shown what the previous beat already pictures
    assert "The previous beat of this scene shows: Maya runs down the stairs." in agent.prompts[1]


@pytest.mark.asyncio
async def test_the_first_line_of_a_scene_and_a_third_quiet_line_still_get_a_beat(monkeypatch):
    script, _ = await _run_literal(
        monkeypatch,
        [
            _literal_output("A cold draft moves through the room.", adds_picture=False),
            _literal_output("Maya waits.", adds_picture=True),
            _literal_output("A pipe knocks.", adds_picture=False),
            _literal_output("The lights hum.", adds_picture=False),
            _literal_output("Silence settles.", adds_picture=False),
        ],
        ["A cold draft.", "Maya waits.", "A pipe knocks.", "The lights hum.", "Silence settles."],
    )

    assert [beat.visual_description for beat in script.beats] == [
        "A cold draft moves through the room.",
        "Maya waits. A pipe knocks. The lights hum.",
        "Silence settles.",
    ]


def test_adds_picture_is_described_in_both_schemas_and_rules():
    from novelvideo.workflows.literal_script_writing import (
        LITERAL_SCRIPT_PROMPT,
        LITERAL_SCRIPT_PROMPT_EN,
        LiteralBeatMetaOutputEN,
    )

    assert LiteralBeatMetaOutput.model_fields["adds_picture"].default is True
    assert "attaches it to the previous beat" in LiteralBeatMetaOutputEN.model_fields["adds_picture"].description
    assert "adds_picture" in LITERAL_SCRIPT_PROMPT and "adds_picture" in LITERAL_SCRIPT_PROMPT_EN
    assert '"No one answers."' in LITERAL_SCRIPT_PROMPT_EN and "也一样" in LITERAL_SCRIPT_PROMPT


def test_new_sentences_drops_what_the_previous_beat_already_says():
    from novelvideo.workflows.literal_script_writing import new_sentences, picture_overlap

    previous = "The empty platform lies deserted at night, no one in sight."
    assert new_sentences(previous, "The deserted empty platform at night, no one in sight. A cold draft stirs dust.") == (
        "A cold draft stirs dust."
    )
    assert picture_overlap("Edith looks at Maya and speaks.", "Maya looks at Edith, puzzled, as she speaks.") >= 0.5
    assert picture_overlap("{{Maya}} checks her [[phone]].", "Rain falls on the empty street.") == 0.0


@pytest.mark.asyncio
async def test_a_beat_that_repeats_the_previous_picture_is_asked_for_once_more(monkeypatch):
    script, agent = await _run_literal(
        monkeypatch,
        [
            _literal_output("Edith looks at Maya and speaks.", dialogue_speaker="Edith"),
            _literal_output("Edith looks at Maya and speaks calmly.", dialogue_speaker="Edith"),
            _literal_output("Tight on Edith's folded hands, her thumb tracing the paper edge.", dialogue_speaker="Edith"),
            _literal_output("Maya turns her face to the window.", dialogue_speaker="Maya"),
        ],
        ["EDITH: Sit down.", "EDITH: Please.", "MAYA: No."],
    )

    assert agent.calls == 4 and agent.outcomes == []
    assert len(script.beats) == 3
    assert "Correction" in agent.prompts[2] and "Correction" not in agent.prompts[3]
    assert script.beats[1].visual_description.startswith("Tight on Edith's folded hands")


@pytest.mark.asyncio
async def test_a_line_that_puts_the_picture_in_another_scene_moves_the_beat(monkeypatch):
    store = _LiteralRunStore()
    store.episode.scene_menu = [
        SimpleNamespace(scene_id="Room", base_scene_id="", variant_id="", time_of_day=""),
        SimpleNamespace(scene_id="Train", base_scene_id="", variant_id="", time_of_day=""),
    ]
    inside = _literal_output("A woman stands inside the train carriage.")
    inside.scene_id = "Train"
    agent = _SequencedLiteralAgent([_literal_output("Maya waits on the empty street."), inside])
    monkeypatch.setattr(LiteralScriptWritingWorkflow, "agent", property(lambda _workflow: agent))
    workflow = LiteralScriptWritingWorkflow(cognee_store=store, sqlite_store=store)

    script = await workflow.run(
        episode_num=1,
        source_text="SCENE 1 - ROOM\nLocation: Room\nMaya waits.\nA woman stands inside the train.",
    )

    assert [beat.scene_ref.scene_id for beat in script.beats] == ["Room", "Train"]
    assert "Other scenes of this episode" in agent.prompts[0] and "`Train`" in agent.prompts[0]


def test_the_rules_ask_for_a_different_framing_and_for_other_scenes():
    from novelvideo.workflows.literal_script_writing import LITERAL_SCRIPT_PROMPT, LITERAL_SCRIPT_PROMPT_EN

    assert "must look different from the previous beat" in LITERAL_SCRIPT_PROMPT_EN
    assert "inside another location" in LITERAL_SCRIPT_PROMPT_EN
    assert "与本场次上一拍看起来不同" in LITERAL_SCRIPT_PROMPT and "另一个地点" in LITERAL_SCRIPT_PROMPT


@pytest.mark.asyncio
async def test_camera_kind_is_stored_and_takes_are_planned_after_the_script(monkeypatch):
    long_move = _literal_output("Maya runs down the stairs, the camera following her.")
    long_move.camera_kind = "long_move"
    store_holder = {}

    original = _LiteralRunStore.__init__

    def keep(self):
        original(self)
        store_holder["store"] = self

    monkeypatch.setattr(_LiteralRunStore, "__init__", keep)
    script, _ = await _run_literal(
        monkeypatch,
        [_literal_output("Maya stands at the top."), long_move],
        ["Maya stands at the top.", "Maya runs down the stairs, the camera following her."],
    )

    assert [beat.camera_kind for beat in script.beats] == ["", "long_move"]
    takes = store_holder["store"].takes
    assert [t["kind"] for t in takes] == ["continuous", "long_move"]
    assert takes[1]["split_reason"] == "long_move"


def test_camera_kind_is_in_both_schemas_and_prompts():
    from novelvideo.workflows.literal_script_writing import (
        LITERAL_SCRIPT_PROMPT,
        LITERAL_SCRIPT_PROMPT_EN,
        LiteralBeatMetaOutputEN,
    )

    assert LiteralBeatMetaOutput.model_fields["camera_kind"].default == "continuous"
    assert "long_move" in LiteralBeatMetaOutputEN.model_fields["camera_kind"].description
    assert "camera_kind" in LITERAL_SCRIPT_PROMPT and "camera_kind" in LITERAL_SCRIPT_PROMPT_EN


def test_script_rules_say_which_way_a_held_screen_faces():
    from novelvideo.workflows.literal_script_writing import LITERAL_SCRIPT_PROMPT, LITERAL_SCRIPT_PROMPT_EN

    assert "screen or page faces" in LITERAL_SCRIPT_PROMPT_EN and "屏幕或书页朝向" in LITERAL_SCRIPT_PROMPT


@pytest.mark.parametrize("line,kind", [
    ("[MONTAGE] Quick cuts of the empty station.", "montage"),
    ("[INSERT] A ticket stub on the floor.", "montage"),
    ("A series of shots: the clock, the sign, the tracks.", "montage"),
    ("The camera follows Maya down the stairs.", "long_move"),
    ("A tracking shot along the platform.", "long_move"),
    ("镜头跟随她走下楼梯。", "long_move"),
    ("Maya checks her phone.", ""),
    ("The adapter lies on the bench.", ""),
    ('MAYA: Follow me, the camera follows nobody.', ""),            # a dialogue line moves no camera
    ('She says "the camera pans" and turns away.', ""),            # quoted speech is ignored
])
def test_camera_kind_hint_reads_only_what_the_line_states(line, kind):
    from novelvideo.workflows.literal_script_writing import camera_kind_hint

    assert camera_kind_hint(line) == kind


@pytest.mark.asyncio
async def test_a_camera_kind_the_line_states_wins_over_a_continuous_label(monkeypatch):
    script, _ = await _run_literal(
        monkeypatch,
        [_literal_output("Quick cuts of the empty station."), _literal_output("Maya waits.")],
        ["[MONTAGE] Quick cuts of the empty station.", "Maya waits."],
    )
    assert [b.camera_kind for b in script.beats] == ["montage", ""]


def test_both_prompts_give_examples_for_long_move_and_montage_and_do_not_push_toward_continuous():
    from novelvideo.workflows.literal_script_writing import LITERAL_SCRIPT_PROMPT, LITERAL_SCRIPT_PROMPT_EN

    assert "Maya runs down the station stairs" in LITERAL_SCRIPT_PROMPT_EN and "LAST TRAIN DEPARTED" in LITERAL_SCRIPT_PROMPT_EN
    assert "Most lines are continuous" not in LITERAL_SCRIPT_PROMPT_EN and "绝大多数行是 continuous" not in LITERAL_SCRIPT_PROMPT
    assert "跑下车站楼梯" in LITERAL_SCRIPT_PROMPT and "末班车已发出" in LITERAL_SCRIPT_PROMPT
