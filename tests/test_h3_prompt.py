"""MiniMax H3 (Ref2VA) prompt composer."""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from novelvideo.seedance2_i2v import h3_prompt
from novelvideo.seedance2_i2v.assets import Seedance2ResolvedAsset
from novelvideo.seedance2_i2v.models import Seedance2I2VMode

VALID_PROMPT = """subject_definitions:
<Picture 1> is the first frame of [Shot 1], showing a woman at a window.
<Subject 1> is the wooden desk from <Picture 2>.

summary:
[keyframe completion + reference generation] A woman looks up from a desk.

retention_analysis:
<Picture 1> ([Shot 1] first frame): fully_preserved - the opening composition is kept.
<Subject 1> (appears in [Shot 1], [Shot 2]): fully_preserved - the desk is kept.

detailed_description:
The target video is live-action and cinematic.
[Shot 1] A medium shot frames the woman. The camera pushes in with small amplitude at slow speed.
[Shot 2] At 00:03.000, the camera cuts to a close-up of the desk <Subject 1>.

overall_soundscape:
Soft room tone continues throughout.

non_diegetic_music:
N/A"""


def _image(n: int, key: str, field: str = "reference_images") -> Seedance2ResolvedAsset:
    return Seedance2ResolvedAsset(
        key=key,
        label=f"asset {n}",
        media_type="image",
        path=Path(f"/tmp/img{n}.png"),
        exists=True,
        selected=True,
        request_field=field,
        reference_label=f"图片{n}",
        image_number=n,
    )


def _audio(n: int) -> Seedance2ResolvedAsset:
    return Seedance2ResolvedAsset(
        key=f"voice:{n}",
        label=f"voice {n}",
        media_type="audio",
        path=Path(f"/tmp/voice{n}.mp3"),
        exists=True,
        selected=True,
        request_field="reference_audios",
        reference_label=f"音频{n}",
        audio_number=n,
    )


def _validate(prompt: str, **kwargs) -> str:
    params = {"n_pictures": 2, "n_audios": 0, "duration": 5.0}
    params.update(kwargs)
    return h3_prompt.validate_h3_prompt(prompt, **params)


def test_reference_label_maps_seedance_tokens():
    assert h3_prompt.h3_reference_label("图片3") == "<Picture 3>"
    assert h3_prompt.h3_reference_label("音频1") == "<Audio 1>"
    assert h3_prompt.h3_reference_label("未发送") == ""


def test_effective_duration_matches_gateway_frame_grid():
    assert h3_prompt.h3_effective_duration(8) == 8.0
    assert h3_prompt.h3_effective_duration(5) == pytest.approx(124 / 24, abs=1e-3)
    assert h3_prompt.h3_effective_duration(1) == h3_prompt.h3_effective_duration(4)
    assert h3_prompt.h3_effective_duration(99) == h3_prompt.h3_effective_duration(15)


def test_manifest_uses_h3_labels_and_caps_references():
    assets = [_image(n, f"img:{n}") for n in range(1, 12)] + [_audio(n) for n in range(1, 6)]

    manifest = h3_prompt.build_h3_asset_manifest(assets)

    assert [i["h3_label"] for i in manifest if i["media_type"] == "image"] == [
        f"<Picture {n}>" for n in range(1, 10)
    ]
    assert [i["h3_label"] for i in manifest if i["media_type"] == "audio"] == [
        f"<Audio {n}>" for n in range(1, 4)
    ]
    assert all("label" not in item for item in manifest)


def test_composer_task_carries_duration_and_first_frame_label():
    task = h3_prompt.build_h3_prompt_composer_task(
        mode=Seedance2I2VMode.FIRST_FRAME,
        beat={"visual_description": "A woman at a window."},
        assets=[_image(1, "first_frame", "image_url")],
        text_overlay={},
        prompt_guidance="",
        draft_prompt="draft",
        duration=5,
    )

    assert '"first_frame_label": "<Picture 1>"' in task
    assert '"duration_seconds": 5.1667' in task
    assert "图片" not in task.split("{", 1)[1]


@pytest.mark.parametrize(
    "mode", [Seedance2I2VMode.TEXT_TO_VIDEO, Seedance2I2VMode.FIRST_LAST_FRAME]
)
def test_unsupported_modes_are_rejected(mode):
    with pytest.raises(ValueError, match="MiniMax H3"):
        h3_prompt.build_h3_prompt_composer_task(
            mode=mode,
            beat={},
            assets=[],
            text_overlay={},
            prompt_guidance="",
            draft_prompt="",
        )


def test_validate_accepts_well_formed_prompt():
    assert _validate(VALID_PROMPT, require_picture_1=True) == VALID_PROMPT


def test_validate_strips_code_fence():
    assert _validate(f"```text\n{VALID_PROMPT}\n```") == VALID_PROMPT


@pytest.mark.parametrize(
    ("prompt", "message"),
    [
        (VALID_PROMPT.replace("summary:", "overview:"), "six sections"),
        (
            VALID_PROMPT.replace("summary:", "TMP:").replace(
                "retention_analysis:", "summary:"
            ).replace("TMP:", "retention_analysis:"),
            "six sections",
        ),
        (VALID_PROMPT + "\n<Picture 3>", "<Picture 3>"),
        (VALID_PROMPT.replace("<Picture 2>", "图片2"), "Seedance reference tokens"),
        (VALID_PROMPT.replace("[Shot 1]", "[Shot 1] At 00:00.500,"), "must not carry a timestamp"),
        (VALID_PROMPT.replace("At 00:03.000, ", ""), "needs an 'At MM:SS.mmm'"),
        (VALID_PROMPT.replace("00:03.000", "00:00.800"), "closer than 1.2 seconds"),
        (VALID_PROMPT.replace("00:03.000", "00:05.000"), "outside"),
        (VALID_PROMPT.replace("[Shot 2]", "[Shot 3]"), "numbered"),
    ],
)
def test_validate_rejects_contract_violations(prompt, message):
    with pytest.raises(ValueError, match=message):
        _validate(prompt)


def test_validate_requires_picture_1_for_first_frame():
    with pytest.raises(ValueError, match="<Picture 1>"):
        _validate(VALID_PROMPT.replace("<Picture 1>", "<Picture 2>"), require_picture_1=True)


def test_draft_is_structurally_valid_for_both_modes():
    first = h3_prompt.build_h3_prompt_draft(
        mode=Seedance2I2VMode.FIRST_FRAME,
        beat={"visual_description": "A woman at a window.", "dialogue": "Hello there."},
        assets=[_image(1, "first_frame", "image_url")],
        text_overlay={},
    )
    multi = h3_prompt.build_h3_prompt_draft(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "Ji-won walks.", "scene_description": "A subway corridor."},
        assets=[_image(1, "first_frame"), _image(2, "scene:subway"), _audio(1)],
        text_overlay={},
    )

    _validate(first, n_pictures=1, require_picture_1=True)
    _validate(multi, n_pictures=2, n_audios=1)
    assert "[keyframe completion + reference generation]" in first
    assert "<d>[English] Hello there.</d>" in first
    assert "[reference generation + audio reference]" in multi


def test_multi_reference_draft_anchors_render_and_cites_pictures_in_subjects():
    draft = h3_prompt.build_h3_prompt_draft(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "Ji-won walks."},
        assets=[_image(1, "first_frame"), _image(2, "identity:Ji-won"), _image(3, "scene:subway")],
        text_overlay={},
    )

    _validate(draft, n_pictures=3)
    assert "<Picture 1> is a storyboard reference for [Shot 1]" in draft
    assert "<Picture 1> (anchors [Shot 1]): partially_preserved" in draft
    assert "<Subject 1> is " in draft and "taken from <Picture 2>" in draft
    assert "<Picture 2> is the reference sheet of <Subject 1>, with 4 panels from left to right" in draft
    assert "<Picture 3> is" not in draft


def test_select_reference_assets_sends_audio_up_to_highest_mentioned():
    assets = [_image(1, "first_frame"), _image(2, "scene:a"), _audio(1), _audio(2), _audio(3)]

    none_used = h3_prompt.select_h3_reference_assets(assets, "no audio here")
    second_used = h3_prompt.select_h3_reference_assets(assets, "voice from <Audio 2>")

    assert [a.reference_label for a in none_used[0]] == ["图片1", "图片2"]
    assert none_used[1] == []
    assert [a.reference_label for a in second_used[1]] == ["音频1", "音频2"]


def test_select_reference_assets_includes_first_frame_image_url():
    images, audios = h3_prompt.select_h3_reference_assets(
        [_image(1, "first_frame", "image_url")], ""
    )

    assert [a.key for a in images] == ["first_frame"]
    assert audios == []


async def test_generate_uses_ai_prompt_when_valid():
    seen = {}

    async def composer(**kwargs):
        seen.update(kwargs)
        return VALID_PROMPT

    result = await h3_prompt.generate_h3_prompt(
        mode=Seedance2I2VMode.FIRST_FRAME,
        beat={"visual_description": "A woman."},
        assets=[_image(1, "first_frame", "image_url"), _image(2, "scene:a", "reference_images")],
        text_overlay={},
        prompt_guidance="",
        duration=5,
        composer=composer,
    )

    assert result.used_ai and result.prompt == VALID_PROMPT and result.error == ""
    assert seen["duration"] == 5


async def test_generate_falls_back_to_draft_on_invalid_or_failed_composer():
    async def invalid(**_kwargs):
        return "just some prose"

    async def boom(**_kwargs):
        raise RuntimeError("model down")

    kwargs = dict(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "A woman."},
        assets=[_image(1, "first_frame")],
        text_overlay={},
        prompt_guidance="",
        duration=5,
    )
    bad = await h3_prompt.generate_h3_prompt(composer=invalid, **kwargs)
    down = await h3_prompt.generate_h3_prompt(composer=boom, **kwargs)

    assert not bad.used_ai and bad.prompt == bad.draft_prompt and "six sections" in bad.error
    assert not down.used_ai and down.error == "model down"


async def test_agent_run_returns_plain_text(monkeypatch):
    class FakeAgent:
        async def run(self, task):
            assert "Output only the final prompt" in task
            return SimpleNamespace(output=VALID_PROMPT)

    monkeypatch.setattr(h3_prompt, "create_h3_prompt_composer_agent", lambda *_a, **_k: FakeAgent())

    out = await h3_prompt.compose_h3_prompt_with_agent(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={},
        assets=[],
        text_overlay={},
        prompt_guidance="",
        draft_prompt="",
    )

    assert out == VALID_PROMPT


def test_composer_agent_uses_h3_model_env(monkeypatch):
    import novelvideo.config as config

    calls = []
    agent_kwargs = {}

    def fake_model(model_env, default_model=None, **kwargs):
        calls.append((model_env, default_model, kwargs["capability"]))
        return "h3-model"

    class FakeAgent:
        def __init__(self, model, **kwargs):
            agent_kwargs["model"] = model
            agent_kwargs.update(kwargs)

    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", fake_model)
    monkeypatch.setattr("pydantic_ai.Agent", FakeAgent)

    h3_prompt.create_h3_prompt_composer_agent()

    assert calls == [("H3_PROMPT_COMPOSER_MODEL", None, "text.generate.workflow")]
    assert agent_kwargs["model"] == "h3-model"
    assert "six sections" in agent_kwargs["system_prompt"] or "Ref2VA" in agent_kwargs["system_prompt"]


def test_composer_leaf_declares_workflow_capability():
    tree = ast.parse(Path("src/novelvideo/seedance2_i2v/h3_prompt.py").read_text(encoding="utf-8"))
    composer = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "create_h3_prompt_composer_agent"
    )
    calls = [
        node
        for node in ast.walk(composer)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "get_newapi_text_pydantic_model"
    ]

    assert len(calls) == 1
    capability = next(k.value for k in calls[0].keywords if k.arg == "capability")
    assert isinstance(capability, ast.Constant) and capability.value == "text.generate.workflow"


@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        ("newapi_MiniMax-H3", True),
        ("newapi_MiniMax-H3-local", True),
        ("MiniMax-H3", True),
        ("newapi_seedance-2.0", False),
        ("comfyui", False),
        (None, False),
    ],
)
def test_is_minimax_h3_backend(backend, expected):
    from novelvideo.seedance2_i2v.pipeline import is_minimax_h3_backend

    assert is_minimax_h3_backend(backend) is expected


def _prepare(monkeypatch, assets, config: dict, **overrides):
    import json

    from novelvideo.seedance2_i2v import panel_service

    build_kwargs: dict = {}

    def fake_build(**kwargs):
        build_kwargs.update(kwargs)
        return list(assets)

    monkeypatch.setattr(panel_service, "build_seedance2_project_assets", fake_build)
    _prepare.build_kwargs = build_kwargs
    monkeypatch.setattr(
        panel_service, "_append_seedance2_user_reference_assets", lambda _assets, _config: None
    )
    params = dict(
        project_dir="/tmp/out",
        state_dir="/tmp/state",
        episode=1,
        beat={"beat_number": 3, "seedance2_config_json": json.dumps(config)},
        next_beat=None,
        prompt="",
        duration=5,
        ratio=None,
    )
    params.update(overrides)
    return panel_service.prepare_h3_beat_request(**params)


def test_prepare_first_frame_sends_only_labelled_images(monkeypatch):
    out = _prepare(
        monkeypatch,
        [_image(1, "first_frame", "image_url")],
        {"mode": "first_frame", "final_prompt": "<Picture 1> prompt", "duration": 8, "ratio": "9:16"},
    )

    assert out["references"] == [{"type": "image", "path": "/tmp/img1.png", "role": "<Picture 1>"}]
    assert out["prompt"] == "<Picture 1> prompt"
    assert (out["duration"], out["ratio"]) == (8, "9:16")


def test_prepare_multi_reference_orders_images_then_used_audio(monkeypatch):
    out = _prepare(
        monkeypatch,
        [_image(2, "scene:a"), _image(1, "first_frame"), _audio(1), _audio(2)],
        {"mode": "multimodal_reference", "final_prompt": "voice from <Audio 1>"},
    )

    assert [(r["type"], r["role"]) for r in out["references"]] == [
        ("image", "<Picture 1>"),
        ("image", "<Picture 2>"),
        ("audio", "<Audio 1>"),
    ]


def test_prepare_clamps_duration_and_falls_back_on_unknown_ratio(monkeypatch):
    out = _prepare(
        monkeypatch,
        [_image(1, "first_frame")],
        {"mode": "multimodal_reference", "final_prompt": "p", "duration": 40, "ratio": "2:3"},
    )

    assert (out["duration"], out["ratio"]) == (15, "16:9")
    assert _prepare(
        monkeypatch,
        [_image(1, "first_frame")],
        {"mode": "multimodal_reference", "final_prompt": "p", "duration": 1},
        ratio="1:1",
    )["ratio"] == "1:1"


def test_prepare_uses_legacy_prompt_when_config_has_none(monkeypatch):
    out = _prepare(
        monkeypatch,
        [_image(1, "first_frame")],
        {"mode": "multimodal_reference"},
        prompt="legacy video prompt",
    )

    assert out["prompt"] == "legacy video prompt"


@pytest.mark.parametrize(
    ("assets", "config", "message"),
    [
        ([_image(1, "first_frame")], {"mode": "text_to_video", "final_prompt": "p"}, "MiniMax H3"),
        ([_image(1, "first_frame")], {"mode": "first_last_frame", "final_prompt": "p"}, "MiniMax H3"),
        ([_image(1, "first_frame")], {"mode": "multimodal_reference"}, "Beat 3"),
        ([], {"mode": "multimodal_reference", "final_prompt": "p"}, "至少一张参考图"),
    ],
)
def test_prepare_rejects_unrunnable_requests(monkeypatch, assets, config, message):
    with pytest.raises(ValueError, match=message):
        _prepare(monkeypatch, assets, config)


def test_prepare_drops_render_when_h3_assets_only(monkeypatch):
    base = {"mode": "multimodal_reference", "final_prompt": "p"}
    _prepare(monkeypatch, [_image(1, "scene:a")], {**base, "h3_assets_only": True})
    assert _prepare.build_kwargs["include_render"] is False

    _prepare(monkeypatch, [_image(1, "scene:a")], base)
    assert _prepare.build_kwargs["include_render"] is True


def test_composer_task_states_when_no_render_is_sent():
    def task(assets):
        return h3_prompt.build_h3_prompt_composer_task(
            mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
            beat={},
            assets=assets,
            text_overlay={},
            prompt_guidance="",
            draft_prompt="draft",
        )

    without = task([_image(1, "scene:a")])
    assert '"has_storyboard_render": false' in without
    assert "There is no storyboard picture" in without

    with_render = task([_image(1, "first_frame"), _image(2, "scene:a")])
    assert '"has_storyboard_render": true' in with_render
    assert "There is no storyboard picture" not in with_render


def test_validate_rejects_storyboard_line_without_render():
    prompt = VALID_PROMPT.replace(
        "<Picture 1> is the first frame of [Shot 1]",
        "<Picture 1> is a storyboard reference for [Shot 1]",
    )

    _validate(prompt)
    with pytest.raises(ValueError, match="no render is sent"):
        _validate(prompt, allow_storyboard_line=False)


@pytest.mark.parametrize(
    "keys, stale_reference_kept",
    [(["scene:a"], False), (["first_frame", "scene:a"], True)],
)
async def test_generate_drops_stale_storyboard_reference(keys, stale_reference_kept):
    stale = "@<Picture 1> is a storyboard reference for [Shot 1]."
    seen: dict = {}

    async def composer(**kwargs):
        seen.update(kwargs)
        return "invalid"

    await h3_prompt.generate_h3_prompt(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={},
        assets=[_image(n, key) for n, key in enumerate(keys, 1)],
        text_overlay={},
        prompt_guidance="",
        manual_prompt_reference=stale,
        composer=composer,
    )

    assert seen["manual_prompt_reference"] == (stale if stale_reference_kept else "")


@pytest.mark.parametrize(
    "prompt, assets, expected",
    [
        ("", [_image(1, "scene:a")], []),
        ("<Subject 1> is in <Picture 1>.", [_image(1, "scene:a")], []),
        ("<Picture 1> is a storyboard reference.", [_image(1, "first_frame")], []),
        (
            "<Picture 1> is a storyboard reference. <Picture 2> and <Audio 1>.",
            [_image(1, "scene:a")],
            [
                {"code": "storyboard_without_render", "refs": []},
                {"code": "unknown_picture", "refs": ["<Picture 2>"]},
                {"code": "unknown_audio", "refs": ["<Audio 1>"]},
            ],
        ),
    ],
)
def test_review_reports_reference_problems(prompt, assets, expected):
    assert h3_prompt.review_h3_prompt(prompt, assets) == expected


def test_prepare_rejects_prompt_citing_unsent_render(monkeypatch):
    config = {
        "mode": "multimodal_reference",
        "final_prompt": "<Picture 1> is a storyboard reference for [Shot 1].",
        "h3_assets_only": True,
    }
    with pytest.raises(ValueError, match="不会发送"):
        _prepare(monkeypatch, [_image(1, "scene:a")], config)


def test_composer_dialogue_tag_follows_the_project_language():
    from novelvideo.seedance2_i2v import h3_prompt

    english = h3_prompt.h3_composer_system_prompt("en")
    chinese = h3_prompt.h3_composer_system_prompt("zh")

    assert "<d>[English] ...</d>" in english and "[Chinese]" not in english
    assert "<d>[Chinese] ...</d>" in chinese


def _identity_image(n: int) -> Seedance2ResolvedAsset:
    return replace(
        _image(n, "identity:Maya_Youth"),
        identity_id="Maya_Youth",
        fallback_text="dark-gray athletic jacket, black running sneakers",
    )


def test_manifest_carries_the_description_of_a_sent_identity():
    manifest = h3_prompt.build_h3_asset_manifest([_identity_image(1), _image(2, "scene:a")])

    assert manifest[0]["description"] == "dark-gray athletic jacket, black running sneakers"
    assert "description" not in manifest[1]


def test_composer_task_resolves_markers_and_states_the_time_of_day():
    task = h3_prompt.build_h3_prompt_composer_task(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "{{Maya_Youth}} runs down the stairs.", "time_of_day": "夜晚"},
        assets=[_identity_image(1)],
        text_overlay={},
        prompt_guidance="",
        draft_prompt="draft",
        duration=5,
    )

    payload = task.split("\n\n", 2)[2]
    assert "Maya from <Picture 1> runs down the stairs." in payload
    assert '"time_of_day": "night"' in payload
    assert "{{" not in payload and "图片" not in payload and "夜晚" not in payload


def test_draft_resolves_identity_markers():
    draft = h3_prompt.build_h3_prompt_draft(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "{{Maya_Youth}} waits."},
        assets=[_identity_image(1)],
        text_overlay={},
    )

    assert "{{" not in draft and "Maya from <Picture 1> waits." in draft


async def test_generate_retries_a_rejected_answer_with_the_reason():
    guidance_seen: list[str] = []

    async def composer(**kwargs):
        guidance_seen.append(kwargs["prompt_guidance"])
        return "just some prose" if len(guidance_seen) == 1 else VALID_PROMPT

    result = await h3_prompt.generate_h3_prompt(
        mode=Seedance2I2VMode.FIRST_FRAME,
        beat={"visual_description": "A woman."},
        assets=[_image(1, "first_frame", "image_url"), _image(2, "scene:a", "reference_images")],
        text_overlay={},
        prompt_guidance="keep it calm",
        duration=5,
        composer=composer,
    )

    assert result.used_ai and result.prompt == VALID_PROMPT
    assert guidance_seen[0] == "keep it calm"
    assert "six sections" in guidance_seen[1] and guidance_seen[1].startswith("keep it calm")


async def test_generate_falls_back_after_the_last_rejected_attempt():
    calls = 0

    async def composer(**_kwargs):
        nonlocal calls
        calls += 1
        return "just some prose"

    result = await h3_prompt.generate_h3_prompt(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "A woman."},
        assets=[_image(1, "first_frame")],
        text_overlay={},
        prompt_guidance="",
        duration=5,
        composer=composer,
    )

    assert calls == h3_prompt.H3_COMPOSE_ATTEMPTS
    assert not result.used_ai and result.prompt == result.draft_prompt


def test_manifest_marks_identity_and_prop_pictures_as_sheets_but_not_scenes():
    prop = replace(_image(2, "prop:phone"), prop_id="phone")
    manifest = h3_prompt.build_h3_asset_manifest(
        [_identity_image(1), prop, _image(3, "scene:a")]
    )

    assert "face close-up" in manifest[0]["sheet_panels"]
    assert manifest[1]["sheet_panels"].startswith("3 panels")
    assert "sheet_panels" not in manifest[2]


class _SceneStore:
    def __init__(self, *scenes):
        self.scenes = {scene.name: scene for scene in scenes}

    async def get_scene(self, name):
        return self.scenes.get(name)


async def test_scene_description_is_the_generating_text_without_the_ban_list():
    from novelvideo.models import NovelScene
    from novelvideo.seedance2_i2v.panel_service import _h3_scene_description

    store = _SceneStore(
        NovelScene(
            name="Stairwell",
            environment_prompt="FRONT: Green painted brick walls.\nFORBIDDEN: No cars, no people.",
        )
    )

    key, text = await _h3_scene_description(store, [_image(1, "scene:Stairwell")], "en")

    assert key == "scene:Stairwell"
    assert text == "FRONT: Green painted brick walls."


async def test_scene_description_of_a_plate_carries_its_base_prompt_and_lighting():
    from novelvideo.models import NovelScene
    from novelvideo.seedance2_i2v.panel_service import _h3_scene_description

    store = _SceneStore(
        NovelScene(name="Stairwell", environment_prompt="FRONT: Green painted brick walls."),
        NovelScene(name="Stairwell_night", base_scene_id="Stairwell", time_of_day="夜晚"),
    )

    _key, text = await _h3_scene_description(store, [_image(1, "scene:Stairwell_night")], "en")

    assert "Green painted brick walls." in text and "Overall lighting: night." in text


async def test_scene_description_is_empty_without_a_scene_asset_or_record():
    from novelvideo.seedance2_i2v.panel_service import _h3_scene_description

    assert await _h3_scene_description(_SceneStore(), [_image(1, "identity:Maya")], "en") == ("", "")
    assert await _h3_scene_description(_SceneStore(), [_image(1, "scene:Missing")], "en") == ("", "")


@pytest.mark.parametrize(
    ("beat", "language", "expected"),
    [
        ({}, "en", 4),
        ({"narration_segment": "Hello? Is anyone here?"}, "en", 4),
        ({"narration_segment": " ".join(["word"] * 20)}, "en", 9),
        ({"narration_segment": "word " * 100}, "en", 15),
        ({"dialogue": "你" * 20}, "zh", 6),
    ],
)
def test_min_duration_covers_the_spoken_line(beat, language, expected):
    assert h3_prompt.h3_min_duration(beat, language) == expected


def test_prepare_extends_the_clip_to_fit_a_long_spoken_line(monkeypatch):
    import json

    long_line = " ".join(["word"] * 20)
    out = _prepare(
        monkeypatch,
        [_image(1, "first_frame")],
        {"mode": "multimodal_reference", "final_prompt": "<Picture 1> prompt", "duration": 4},
        beat={
            "beat_number": 3,
            "narration_segment": long_line,
            "seedance2_config_json": json.dumps(
                {"mode": "multimodal_reference", "final_prompt": "<Picture 1> prompt", "duration": 4}
            ),
        },
    )

    assert out["duration"] == 9


def _described(body: str) -> str:
    head, rest = VALID_PROMPT.split("detailed_description:\n", 1)
    tail = rest.split("\n\noverall_soundscape:", 1)[1]
    return f"{head}detailed_description:\nThe target video is live-action.\n[Shot 1] {body}\n\noverall_soundscape:{tail}"


GOOD_BODY = " ".join(["A woman crosses the room with steady steps."] * 45)


def test_soft_issues_pass_a_guide_conformant_description():
    assert h3_prompt.h3_prompt_soft_issues(_described(GOOD_BODY)) == []


def test_soft_issues_flag_length_and_negations_but_not_dialogue_or_quotes():
    short = h3_prompt.h3_prompt_soft_issues(_described("A woman crosses the room."))
    assert any("words; write 350-500" in issue for issue in short)

    banned = h3_prompt.h3_prompt_soft_issues(_described(GOOD_BODY + " No cars pass outside."))
    assert any("what appears instead of what is absent" in issue for issue in banned)

    spoken = _described(
        'A woman says, <d>[English] No, no, I do not know.</d> The sign reads "NO ENTRY" above her.'
    )
    assert h3_prompt.h3_prompt_soft_issues(spoken) == []


async def test_generate_retries_a_guide_violation_and_keeps_the_clean_answer():
    answers = [_described(GOOD_BODY + " No cars pass."), _described(GOOD_BODY)]
    notes: list[str] = []

    async def composer(**kwargs):
        notes.append(kwargs["prompt_guidance"])
        return answers[min(len(notes) - 1, 1)]

    result = await h3_prompt.generate_h3_prompt(
        mode=Seedance2I2VMode.FIRST_FRAME,
        beat={"visual_description": "A woman."},
        assets=[_image(1, "first_frame", "image_url"), _image(2, "scene:a", "reference_images")],
        text_overlay={},
        prompt_guidance="",
        duration=5,
        composer=composer,
    )

    assert result.used_ai and result.prompt == answers[1] and len(notes) == 2
    assert "what appears instead of what is absent" in notes[1]


async def test_generate_keeps_the_best_ai_answer_instead_of_the_draft_when_retries_run_out():
    answers = [_described("A woman crosses the room. No cars."), "just some prose", "just some prose"]
    calls = 0

    async def composer(**_kwargs):
        nonlocal calls
        calls += 1
        return answers[calls - 1]

    result = await h3_prompt.generate_h3_prompt(
        mode=Seedance2I2VMode.FIRST_FRAME,
        beat={"visual_description": "A woman."},
        assets=[_image(1, "first_frame", "image_url"), _image(2, "scene:a", "reference_images")],
        text_overlay={},
        prompt_guidance="",
        duration=5,
        composer=composer,
    )

    assert calls == h3_prompt.H3_COMPOSE_ATTEMPTS
    assert result.used_ai and result.prompt == answers[0]


def test_an_h3_hash_is_compared_without_its_backend_prefix():
    from novelvideo.seedance2_i2v.panel_service import seedance2_prompt_inputs_stale

    assert not seedance2_prompt_inputs_stale("h3:abc", "abc")
    assert not seedance2_prompt_inputs_stale("abc", "abc")
    assert seedance2_prompt_inputs_stale("h3:abc", "def")
    assert seedance2_prompt_inputs_stale("abc", "def")
    assert not seedance2_prompt_inputs_stale("", "def")


def test_soft_issues_flag_a_bare_speaker_name_but_accept_the_subject_form():
    bare = h3_prompt.h3_prompt_soft_issues(
        _described('Maya (S1) says, <d>[English] Hello?</d> ' + GOOD_BODY)
    )
    assert any('"<Subject N> (Sx) says"' in issue for issue in bare)

    proper = h3_prompt.h3_prompt_soft_issues(
        _described('<Subject 1> (S1) says, <d>[English] Hello?</d> ' + GOOD_BODY)
    )
    assert proper == []


def test_system_prompt_ties_directions_to_the_beat_and_scene():
    assert "never \"up\" or \"down\" by guess" in h3_prompt.H3_COMPOSER_SYSTEM_PROMPT


def test_composer_task_carries_the_scene_view_observation():
    task = h3_prompt.build_h3_prompt_composer_task(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "A woman descends."},
        assets=[_image(1, "scene:stairs")],
        text_overlay={},
        prompt_guidance="",
        draft_prompt="draft",
        duration=5,
        scene_view_observation='{"viewing_direction": "looking up a staircase"}',
    )

    assert '"scene_view_observation": "{\\"viewing_direction\\": \\"looking up a staircase\\"}"' in task
    assert "scene_view_observation is set" in task
    assert "scene_view_observation, when present" in h3_prompt.H3_COMPOSER_SYSTEM_PROMPT


async def test_scene_view_is_observed_once_per_picture_and_only_for_a_scene(monkeypatch, tmp_path):
    from novelvideo.director_world import scene_analysis_gateway

    picture = tmp_path / "master.png"
    picture.write_bytes(b"png")
    calls = []

    async def fake_analyze(**kwargs):
        calls.append(kwargs)
        return '{"viewing_direction": "looking up a staircase"}'

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", fake_analyze)
    scene = replace(_image(2, "scene:stairs"), path=picture)

    first = await h3_prompt.observe_scene_view([_identity_image(1), scene])
    second = await h3_prompt.observe_scene_view([scene])
    none = await h3_prompt.observe_scene_view([_identity_image(1)])

    expected = '<Picture 2> (forward view): {"viewing_direction": "looking up a staircase"}'
    assert first == second == expected
    assert none == ""
    assert len(calls) == 1
    assert calls[0]["image_path"] == picture
    assert not any("一" <= ch <= "鿿" for ch in calls[0]["prompt"])


async def test_scene_view_failure_leaves_the_composer_running(monkeypatch, tmp_path):
    from novelvideo.director_world import scene_analysis_gateway

    picture = tmp_path / "other.png"
    picture.write_bytes(b"png")

    async def boom(**_kwargs):
        raise RuntimeError("vision down")

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", boom)

    assert await h3_prompt.observe_scene_view([replace(_image(1, "scene:s"), path=picture)]) == ""


def _scene_pair(tmp_path):
    forward = tmp_path / "master.png"
    backward = tmp_path / "reverse_master.png"
    forward.write_bytes(b"forward")
    backward.write_bytes(b"backward")
    return [
        replace(_image(2, "scene:stairs"), path=forward),
        replace(_image(3, "scene_reverse:stairs"), path=backward),
    ]


async def test_both_scene_views_are_observed_and_labelled(monkeypatch, tmp_path):
    from novelvideo.director_world import scene_analysis_gateway

    seen = []

    async def fake_analyze(**kwargs):
        seen.append(kwargs["image_path"].name)
        return f"view of {kwargs['image_path'].name}"

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", fake_analyze)

    text = await h3_prompt.observe_scene_view(_scene_pair(tmp_path))

    assert seen == ["master.png", "reverse_master.png"]
    assert text.splitlines() == [
        "<Picture 2> (forward view): view of master.png",
        "<Picture 3> (backward view, the same camera position turned 180 degrees): view of reverse_master.png",
    ]


def test_reverse_picture_joins_the_scene_subject_in_the_manifest_and_the_draft():
    assets = [_identity_image(1), _image(2, "scene:stairs"), _image(3, "scene_reverse:stairs")]

    draft = h3_prompt.build_h3_prompt_draft(
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE,
        beat={"visual_description": "Maya walks."},
        assets=assets,
        text_overlay={},
    )

    _validate(draft, n_pictures=3)
    assert [i["key"] for i in h3_prompt.build_h3_asset_manifest(assets)][-1] == "scene_reverse:stairs"
    assert "<Subject 2> is " in draft and "taken from <Picture 2>" in draft
    assert "<Picture 3> shows <Subject 2> from the same camera position turned 180 degrees." in draft
    assert "<Subject 3>" not in draft


def test_system_prompt_cites_the_reverse_picture_in_the_scene_subject():
    prompt = h3_prompt.H3_COMPOSER_SYSTEM_PROMPT

    assert "scene_reverse:* picture shows the same location from the same camera position turned 180 degrees" in prompt
    assert "in the same <Subject N> as the scene:* picture" in prompt


def test_prepare_asks_for_the_scene_reverse_picture(monkeypatch):
    _prepare(
        monkeypatch,
        [_image(1, "first_frame", "image_url")],
        {"mode": "first_frame", "final_prompt": "<Picture 1> prompt"},
    )

    assert _prepare.build_kwargs["include_scene_reverse"] is True


async def test_prompt_generation_asks_for_the_scene_reverse_picture_only_for_h3(monkeypatch, tmp_path):
    import json

    from novelvideo.seedance2_i2v import panel_service

    seen = []

    def fake_build(**kwargs):
        seen.append(kwargs["include_scene_reverse"])
        return [_image(1, "first_frame")]

    async def fake_generate(**_kwargs):
        from novelvideo.seedance2_i2v.prompt import Seedance2PromptGeneration

        return Seedance2PromptGeneration(prompt="p", used_ai=True, draft_prompt="p", error="")

    class _Store:
        async def get_scene(self, _name):
            return None

        async def update_beat_asset(self, **_kwargs):
            return None

    monkeypatch.setattr(panel_service, "build_seedance2_project_assets", fake_build)
    monkeypatch.setattr(panel_service, "generate_h3_prompt", fake_generate)
    monkeypatch.setattr(panel_service, "generate_seedance2_prompt", fake_generate)
    monkeypatch.setattr(panel_service, "project_asset_language", lambda _state_dir: "en")
    monkeypatch.setattr(panel_service, "_append_seedance2_user_reference_assets", lambda _a, _c: None)

    for backend in ("newapi_MiniMax-H3-local", None):
        await panel_service.generate_seedance2_prompt_for_panel(
            store=_Store(),
            state_dir=tmp_path,
            episode=1,
            beat={"beat_number": 1, "seedance2_config_json": json.dumps({"mode": "multimodal_reference"})},
            project_dir=tmp_path,
            video_backend=backend,
        )

    assert seen == [True, False]


def test_the_h3_shots_status_lists_the_scene_reverse_picture(monkeypatch, tmp_path):
    from novelvideo.seedance2_i2v import panel_service

    seen = []

    def fake_build(**kwargs):
        seen.append(kwargs["include_scene_reverse"])
        return []

    monkeypatch.setattr(panel_service, "build_seedance2_project_assets", fake_build)
    monkeypatch.setattr(panel_service, "project_asset_language", lambda _state_dir: "en")
    monkeypatch.setattr(panel_service, "_append_seedance2_user_reference_assets", lambda _a, _c: None)

    for assets_only in (True, False):
        panel_service.build_seedance2_video_panel_state(
            project_dir=tmp_path, episode=1, beat={"beat_number": 1}, state_dir=tmp_path, assets_only=assets_only
        )

    assert seen == [True, False]


def test_composer_is_told_not_to_pad_with_absence():
    from novelvideo.seedance2_i2v.h3_prompt import H3_COMPOSER_SYSTEM_PROMPT

    assert "never with what is absent" in H3_COMPOSER_SYSTEM_PROMPT
    assert '"no dialogue is spoken in this shot"' in H3_COMPOSER_SYSTEM_PROMPT


# ── takes: several beats in one clip ─────────────────────────────────────────

def _take_fixture():
    import json  # noqa: F401

    from novelvideo.seedance2_i2v.h3_takes import plan_h3_takes

    beats = [
        {
            "beat_number": n, "scene_ref": {"scene_id": "Platform", "variant_id": ""}, "time_of_day": "night",
            "narration_segment": "", "audio_type": "silence", "detected_identities": ["Maya"],
            "detected_props": ["__NO_PROP__"], "visual_description": f"Maya does thing {n}.",
        }
        for n in range(1, 11)
    ]
    return beats, plan_h3_takes(beats, "en")[0]


def test_limit_h3_images_drops_the_highest_numbers_and_keeps_audio():
    def asset(kind, n):
        return Seedance2ResolvedAsset(
            key=f"{kind}:{n}", label=str(n), media_type="image" if kind == "img" else "audio", path=Path("/x"),
            exists=True, selected=True, request_field="reference_images" if kind == "img" else "reference_audios",
            reference_label=f"{'图片' if kind == 'img' else '音频'}{n}")

    assets = [asset("img", 4), asset("img", 1), asset("aud", 1), asset("img", 3), asset("img", 2)]
    kept = h3_prompt.limit_h3_images(assets, 3)
    assert sorted(a.key for a in kept) == ["aud:1", "img:1", "img:2", "img:3"]


def test_prepare_multishot_returns_segments_and_refuses_a_stale_prompt(monkeypatch):
    import json

    from novelvideo.seedance2_i2v.h3_takes import take_beat

    beats, take = _take_fixture()
    beat = take_beat(take.to_dict(), beats)
    beat["seedance2_config_json"] = json.dumps({"mode": "multimodal_reference", "h3_assets_only": True})
    prompts = ["<Picture 1> a", "<Picture 1> b", "<Picture 1> c"][: len(take.segments)]
    config = {"mode": "multimodal_reference", "final_prompt": "\n\n---\n\n".join(prompts)}
    out = _prepare(monkeypatch, [_image(1, "scene:Platform")], config, beat={**beat, "seedance2_config_json": json.dumps(config)})
    assert [s["prompt"] for s in out["segments"]] == prompts
    assert {s["seconds"] for s in out["segments"]} == {take.seconds} and out["duration"] == take.seconds
    assert _prepare.build_kwargs["include_scene_reverse"] is False  # three pictures are shared by the segments
    with pytest.raises(ValueError, match="segments"):
        _prepare(monkeypatch, [_image(1, "scene:Platform")], {**config, "final_prompt": "<Picture 1> only one"},
                 beat={**beat, "seedance2_config_json": json.dumps({**config, "final_prompt": "<Picture 1> only one"})})




def test_composer_rule_keeps_a_held_phone_screen_toward_its_holder():
    rule = h3_prompt.H3_COMPOSER_SYSTEM_PROMPT
    assert "screen or page toward the person holding it" in rule and "shown to the camera" in rule


# ── image-quality rules found reviewing the first take renders ───────────────

def test_composer_rules_cover_held_phone_back_view_visible_text_and_clock_hands():
    rules = h3_prompt.H3_COMPOSER_SYSTEM_PROMPT
    assert "back view panel of its reference sheet" in rules and "only in a close-up" in rules
    assert "at most six words per line" in rules and "soft grey print" in rules
    assert "the hour hand just past 12" in rules
    # The rules say what to show: the model echoes this text, and the writing guide has no negative branch.
    new_rules = rules.split("When the back of a held phone")[1].split("Take the direction of looks")[0]
    assert "without" not in new_rules and " no " not in new_rules and "never as readable" in new_rules


async def test_identity_outfit_is_observed_once_per_sheet_and_only_for_an_identity(monkeypatch, tmp_path):
    from novelvideo.director_world import scene_analysis_gateway

    sheet = tmp_path / "edith.png"
    sheet.write_bytes(b"sheet")
    calls = []

    async def fake_analyze(**kwargs):
        calls.append(kwargs)
        return "grey wool shawl, lavender cardigan, linen blouse, long skirt, leather boots"

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", fake_analyze)
    identity = replace(_identity_image(1), path=sheet)

    first = await h3_prompt.observe_identity_outfits([identity, _image(2, "scene:s")])
    second = await h3_prompt.observe_identity_outfits([identity])

    assert first == second == "<Picture 1>: grey wool shawl, lavender cardigan, linen blouse, long skirt, leather boots"
    assert len(calls) == 1 and calls[0]["image_path"] == sheet
    assert "shawl" in calls[0]["prompt"] and not any("一" <= ch <= "鿿" for ch in calls[0]["prompt"])
    assert await h3_prompt.observe_identity_outfits([_image(2, "scene:s")]) == ""


async def test_identity_outfit_failure_leaves_the_composer_running(monkeypatch, tmp_path):
    from novelvideo.director_world import scene_analysis_gateway

    sheet = tmp_path / "x.png"
    sheet.write_bytes(b"x")

    async def boom(**_kwargs):
        raise RuntimeError("vision down")

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", boom)
    assert await h3_prompt.observe_identity_outfits([replace(_identity_image(1), path=sheet)]) == ""


def test_composer_task_carries_the_outfit_observation():
    task = h3_prompt.build_h3_prompt_composer_task(
        mode="multimodal_reference", beat={"visual_description": "x"}, assets=[], text_overlay=None,
        prompt_guidance="", draft_prompt="", duration=5, identity_outfit_observation="<Picture 1>: grey shawl")
    assert '"identity_outfit_observation": "<Picture 1>: grey shawl"' in task
    assert "every garment layer in it appears in that Subject's definition" in task


def test_long_on_screen_text_is_a_soft_issue_but_dialogue_is_not():
    body = (
        'The camera pushes in toward the paper. The headline reads "YOUNG WOMAN DIES AFTER FALLING ON CHICAGO L PLATFORM". '
        '<Subject 1> (S1) says, <d>[English] "I was running and I missed the last train home tonight."</d> '
        + "Detail words fill the target. " * 70
    )
    prompt = f"detailed_description:\n{body}\n\noverall_soundscape:\nRoom tone."
    issues = h3_prompt.h3_prompt_soft_issues(prompt)
    assert any("lines of at most 6 words" in i and "YOUNG WOMAN DIES" in i for i in issues)
    short = prompt.replace("YOUNG WOMAN DIES AFTER FALLING ON CHICAGO L PLATFORM", "YOUNG WOMAN DIES")
    assert not any("lines of at most" in i for i in h3_prompt.h3_prompt_soft_issues(short))


def test_composer_rules_stage_crossings_and_keep_still_shots_alive():
    rules = h3_prompt.H3_COMPOSER_SYSTEM_PROMPT
    assert "with its start, its direction and its end" in rules and "ends with her inside the car" in rules
    assert "at least two of them" in rules and "breathing at the chest or shoulders" in rules


def _desc(*shots):
    body = "\n".join(f"[Shot {i}] {t}" for i, t in enumerate(shots, 1))
    return f"detailed_description:\n{body}\n\noverall_soundscape:\nRoom tone."


def test_a_shot_without_any_movement_is_a_soft_issue():
    still = "The camera holds a static shot on a woman standing in a train car, lit by cold fluorescent tubes. " * 6
    alive = still + "Her chest rises with a slow breath and a loose strand of hair stirs. " * 2
    issues = h3_prompt.h3_prompt_soft_issues(_desc(alive, still))
    assert any(i.startswith("shot 2 shows no movement") for i in issues)
    assert not any("shows no movement" in i for i in h3_prompt.h3_prompt_soft_issues(_desc(alive, alive)))
