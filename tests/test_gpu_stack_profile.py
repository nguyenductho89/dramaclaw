"""profiles/deepseek-qwen-h3.env covers every text task and carries no secret."""
from __future__ import annotations

from pathlib import Path

from dotenv import dotenv_values

from novelvideo.official_defaults import ADVANCED_TEXT_MODEL_BY_ENV

PROFILE = dotenv_values(Path(__file__).resolve().parents[1] / "profiles" / "deepseek-qwen-h3.env")
# The chat agent needs the OpenAI Responses API, which DeepSeek does not offer.
CHAT_AGENT = {"HERMES_MODEL"}
SENDS_IMAGES = {
    "FREEZONE_VISION_MODEL", "STYLE_ANALYZER_MODEL", "KEYFRAME_PROMPT_MODEL", "VIDEO_PROMPT_MODEL",
    "GLOBAL_VIDEO_OPTIMIZER_MODEL", "GLOBAL_VIDEO_IDENTITY_DETECTOR_MODEL",
    "SCENE_OVERLAP_ANALYSIS_MODEL", "SCENE_SPATIAL_CONTRACT_MODEL",
}
OUTSIDE_THE_DEFAULTS_MAP = {
    "SCENE_OVERLAP_ANALYSIS_MODEL", "SCENE_SPATIAL_CONTRACT_MODEL", "VIDEO_PROMPT_MODEL",
    "MODEL_NAME", "SUPERPOWER_MODEL",
}


def test_every_text_task_has_a_deepseek_model():
    tasks = (set(ADVANCED_TEXT_MODEL_BY_ENV) - CHAT_AGENT) | OUTSIDE_THE_DEFAULTS_MAP

    unset = {name: PROFILE.get(name) for name in tasks
             if PROFILE.get(name) not in {"deepseek-flash", "deepseek-v4-pro"}}

    assert unset == {}


def test_tasks_that_send_images_use_the_model_with_vision():
    assert {name: PROFILE[name] for name in SENDS_IMAGES if PROFILE[name] != "deepseek-flash"} == {}


def test_the_committed_profile_holds_no_credential():
    secretive = [name for name in PROFILE
                 if name.endswith(("_API_KEY", "_TOKEN", "_PASSWORD", "_SECRET", "_AK"))]

    assert secretive == []
    assert PROFILE["S3_RELAY_SK"] == "unused-by-local-relay"


def test_h3_has_a_duration_range():
    assert PROFILE["NEWAPI_VIDEO_DURATION_BOUNDS"] == "MiniMax-H3:4-15"
    assert PROFILE["VIDEO_BACKEND"] == "newapi_MiniMax-H3"
