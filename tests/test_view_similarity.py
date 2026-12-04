import asyncio

import numpy as np
import pytest
from PIL import Image

from novelvideo.generators import scene_reference_images
from novelvideo.generators.scene_reference_images import build_scene_reference_prompt
from novelvideo.models import NovelScene
from novelvideo.scene_headings import scene_heading_body
from novelvideo.utils.view_similarity import view_repeat_score, view_repeats_source


def _picture(path, seed, mirror=False, noise=0):
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 255, (72, 128), dtype=np.uint8)
    base = np.kron(base[::8, ::8], np.ones((8, 8), dtype=np.uint8))
    if noise:
        base = np.clip(base.astype(int) + rng.integers(-noise, noise, base.shape), 0, 255).astype(np.uint8)
    if mirror:
        base = base[:, ::-1]
    Image.fromarray(base).convert("RGB").save(path)
    return path


def test_copy_mirror_and_other_view(tmp_path):
    master = _picture(tmp_path / "m.png", 1)
    assert view_repeats_source(master, _picture(tmp_path / "copy.png", 1, noise=10))
    assert view_repeats_source(master, _picture(tmp_path / "mirror.png", 1, mirror=True))
    other = _picture(tmp_path / "other.png", 2)
    assert not view_repeats_source(master, other)
    assert view_repeat_score(master, other) < 0.5


def test_unreadable_image_is_not_judged(tmp_path):
    master = _picture(tmp_path / "m.png", 1)
    (tmp_path / "bad.png").write_bytes(b"not an image")
    assert not view_repeats_source(master, tmp_path / "bad.png")


def test_scene_heading_body():
    text = "FRONT: a stair going up. BACK: a tiled archway to the platform.\nLIGHTING: dim."
    assert scene_heading_body(text, "背面") == "a tiled archway to the platform."
    assert scene_heading_body(text, "左侧") == ""


def test_reverse_prompt_leads_with_what_the_back_shows():
    scene = NovelScene(
        name="Stairwell", scene_type="interior",
        environment_prompt="FRONT: a stair going up. BACK: a tiled archway to the platform.",
    )
    prompt = build_scene_reference_prompt("reverse_master", scene, has_master_reference=True, language="en")
    assert "The view shows this part" in prompt and "a tiled archway to the platform" in prompt
    assert "must not appear" in prompt and "STRICT STYLE LOCK" not in prompt
    assert len(prompt.split()) < 200
    without_ref = build_scene_reference_prompt("reverse_master", scene, has_master_reference=False, language="en")
    assert "The view shows this part" not in without_ref


def test_reverse_master_that_repeats_the_master_is_discarded(monkeypatch, tmp_path):
    scene_dir = tmp_path / "assets" / "scenes" / "Stairwell"
    scene_dir.mkdir(parents=True)
    master = _picture(scene_dir / "master.png", 1)
    scene = NovelScene(name="Stairwell", scene_type="interior", environment_prompt="BACK: an archway.")

    async def fake_call(**kwargs):
        return master.read_bytes(), "", ""

    monkeypatch.setattr(scene_reference_images, "_call_newapi_image_api", fake_call)
    monkeypatch.setattr(scene_reference_images, "SCENE_REVERSE_MASTER_IMAGE_PROVIDER", "newapi")
    monkeypatch.setattr(scene_reference_images, "SCENE_REVERSE_MASTER_IMAGE_MODEL", "m")
    from test_newapi_image_gateway import _isolate_settings_db, _patch_scene_newapi_gateway

    _isolate_settings_db(monkeypatch, tmp_path)
    _patch_scene_newapi_gateway(monkeypatch)
    calls = []
    real = fake_call

    async def counting(**kwargs):
        calls.append(1)
        return await real(**kwargs)

    monkeypatch.setattr(scene_reference_images, "_call_newapi_image_api", counting)
    with pytest.raises(RuntimeError, match="repeats the master"):
        asyncio.run(scene_reference_images.generate_scene_reference_image(
            project_dir=tmp_path, scene=scene, kind="reverse_master", language="en"))
    assert not (scene_dir / "reverse_master.png").exists()
    assert len(calls) == scene_reference_images.REVERSE_MASTER_ATTEMPTS


def test_reverse_master_retries_until_the_view_differs(monkeypatch, tmp_path):
    scene_dir = tmp_path / "assets" / "scenes" / "Stairwell"
    scene_dir.mkdir(parents=True)
    master = _picture(scene_dir / "master.png", 1)
    other = _picture(tmp_path / "other.png", 2)
    answers = [master.read_bytes(), other.read_bytes()]
    scene = NovelScene(name="Stairwell", scene_type="interior", environment_prompt="BACK: an archway.")

    async def fake_call(**kwargs):
        return answers.pop(0), "", ""

    monkeypatch.setattr(scene_reference_images, "_call_newapi_image_api", fake_call)
    monkeypatch.setattr(scene_reference_images, "SCENE_REVERSE_MASTER_IMAGE_PROVIDER", "newapi")
    monkeypatch.setattr(scene_reference_images, "SCENE_REVERSE_MASTER_IMAGE_MODEL", "m")
    from test_newapi_image_gateway import _isolate_settings_db, _patch_scene_newapi_gateway

    _isolate_settings_db(monkeypatch, tmp_path)
    _patch_scene_newapi_gateway(monkeypatch)
    path = asyncio.run(scene_reference_images.generate_scene_reference_image(
        project_dir=tmp_path, scene=scene, kind="reverse_master", language="en"))
    assert path.read_bytes() == other.read_bytes() and not answers


def test_reverse_prompt_prefers_the_vision_description_of_the_back():
    scene = NovelScene(name="Stairwell", scene_type="interior", environment_prompt="BACK: a gate at the top of the stairs.")
    prompt = build_scene_reference_prompt(
        "reverse_master", scene, has_master_reference=True, language="en",
        view_behind="A landing at the foot of the stairs and a tiled archway.",
    )
    assert "tiled archway" in prompt and "a gate at the top" not in prompt


def test_back_view_answer_is_read_from_json():
    from novelvideo.generators.scene_back_view import _behind_text

    assert _behind_text('{"behind": " A landing. "}') == "A landing."
    assert _behind_text("plain text") == "plain text"
    assert _behind_text('{"other": 1}') == ""


def test_back_view_is_cached_per_master_and_survives_a_vision_failure(monkeypatch, tmp_path):
    from novelvideo.director_world import scene_analysis_gateway
    from novelvideo.generators import scene_back_view

    master = _picture(tmp_path / "m.png", 1)
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs["prompt"])
        return '{"behind": "A landing at the foot of the stairs."}'

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", fake)
    scene_back_view._cache.clear()
    first = asyncio.run(scene_back_view.describe_space_behind_master(master, "FRONT: stairs."))
    again = asyncio.run(scene_back_view.describe_space_behind_master(master, "FRONT: stairs."))
    assert first == again == "A landing at the foot of the stairs." and len(calls) == 1
    assert "FRONT: stairs." in calls[0]

    async def boom(**kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", boom)
    assert asyncio.run(scene_back_view.describe_space_behind_master(master, "other facts")) == ""
