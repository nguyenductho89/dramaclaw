"""MiniMax H3 full-reference (Ref2VA) prompt composition helpers.

The H3 gateway only runs the ``omni_reference`` workflow: every image/audio is a
numbered reference (``<Picture N>`` / ``<Audio N>``), so one prompt format covers
the first-frame and the multi-reference panel modes.
"""

from __future__ import annotations

import json
import logging
import math
import re
from functools import partial
from pathlib import Path
from typing import Any

from novelvideo.brainclaw_contract import BrainClawProfile
from novelvideo.models import real_detected_identities, real_detected_props
from novelvideo.seedance2_i2v.models import Seedance2I2VMode
from novelvideo.seedance2_i2v.prompt import (
    Seedance2PromptComposer,
    Seedance2PromptGeneration,
    _beat_spoken_text,
    _asset_value,
    _localized_prompt_guidance,
    _prompt_available_assets,
    _sentence_text,
    _text,
    _text_with_asset_references,
    build_seedance2_asset_fallback_manifest,
    build_seedance2_asset_manifest,
    build_text_overlay_prompt_fragment,
    normalize_seedance2_editor_prompt,
)
from novelvideo.time_of_day import time_of_day_label
from novelvideo.utils.speech_duration import estimate_speech_seconds
from novelvideo.utils.source_language import DEFAULT_ASSET_LANGUAGE, AssetLanguage

logger = logging.getLogger(__name__)

H3_FPS = 24
H3_MIN_SECONDS = 4
H3_MAX_SECONDS = 15
H3_MAX_IMAGES = 9
H3_MAX_AUDIOS = 3
H3_MIN_CUT_GAP_SECONDS = 1.2
H3_COMPOSE_ATTEMPTS = 3
H3_SPEECH_PAD_SECONDS = 1.0
H3_DESCRIPTION_WORDS = (350, 500)
H3_SMALL_MOTION_RE = re.compile(
    r"\b(?:breath\w*|blink\w*|sway\w*|shift\w*|stir\w*|tremb\w*|flicker\w*|flutter\w*|drift\w*|rais\w*|lift\w*|"
    r"lower\w*|turn\w*|step\w*|walk\w*|reach\w*|gestur\w*|nod\w*|tilt\w*|glanc\w*|ris(?:e|es|ing)|"
    r"swing\w*|settl\w*|rock\w*|exhal\w*|inhal\w*|quiver\w*|twitch\w*|slid\w*|mov\w*|"
    r"say\w*|speak\w*|talk\w*|mouth\w*|lips|gaz\w*|look\w*|stare\w*|stari\w*|watch\w*)\b",
    re.IGNORECASE,
)
H3_PRINT_MAX_WORDS = 6  # longer lines of on-screen text come out garbled (a nine-word headline lost and repeated words)
# Panel layout of the sheets the app generates: identity (nanobanana_character) and prop (nanobanana_prop).
H3_SHEET_PANELS = {
    "identity:": "4 panels from left to right: face close-up, front full body, three-quarter full body, back full body",
    "prop:": "3 panels from left to right: front view, side view, back view",
}
H3_RATIO_OPTIONS = ("21:9", "16:9", "4:3", "1:1", "3:4", "9:16")
H3_SUPPORTED_MODES = frozenset(
    {Seedance2I2VMode.FIRST_FRAME, Seedance2I2VMode.MULTIMODAL_REFERENCE}
)
H3_SECTIONS = (
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
)

H3_COMPOSER_SYSTEM_PROMPT = """You write MiniMax H3 full-reference (Ref2VA) video prompts.
Use the reference manifest, storyboard context, user guidance, and rule-based draft to write the final prompt.

Output exactly six sections, each starting a line with its name and a colon, in this order:
subject_definitions, summary, retention_analysis, detailed_description, overall_soundscape, non_diegetic_music.

Reference labels:
- Only use <Picture N> and <Audio N> labels listed in the manifest; never add, renumber, or reorder them.
- <Subject N> names visible content (a person, scene, prop) taken from one or more pictures. Define each Subject once in subject_definitions, one line each, and keep its meaning in every later section.
- A picture used as a concrete frame (first_frame_label) gets its own line in subject_definitions, e.g. "<Picture 1> is the first frame of [Shot 1], showing ...".
- Do not force every manifest asset into the prompt; define only what the shot needs. Audio labels you use must start at <Audio 1> and not skip numbers.
- asset_fallbacks are text-only constraints and never receive picture numbers.
- Asset roles by manifest key: identity:*, prop:* and scene:* pictures define a person, prop or environment through a <Subject N> that cites them ("<Subject 1> is the woman in <Picture 2>, ..."). An identity:* or prop:* picture is a multi-panel reference sheet (see sheet_panels): besides its Subject definition, give it one standalone line "<Picture N> is the reference sheet of <Subject M>, with panels from left to right: ...", and when a view matters point the shot at that panel ("seen from behind, following the back view in <Picture N>"). A scene:* picture gets no standalone line. A scene_reverse:* picture shows the same location from the same camera position turned 180 degrees (the space behind the scene:* picture's camera): cite it in the same <Subject N> as the scene:* picture ("<Subject 2> is the stairwell seen forward in <Picture 2> and backward in <Picture 3>"), give it no standalone line, choose each shot's camera from one of the two views, and never invent space that neither picture shows. When first_frame_label is empty, the picture with key first_frame is the current storyboard render: give it a standalone line "<Picture N> is a storyboard reference for [Shot 1], defining viewpoint, subject placement and shot order." and use it for composition only, never as a first frame. voice:* audio is a timbre reference for that speaker.
- A manifest item may carry a description: it is the text that generated that picture, so it is authoritative. Write the matching <Subject N> definition and its first appearance in detailed_description from it (face, hair, outfit, materials, colours, lighting, layout) in the same words in every prompt, and add no feature that neither the description nor the picture give. An item without a description is defined only as "as shown in <Picture N>", with no invented materials, colours or layout.
- When has_storyboard_render is false there is no storyboard picture: write no storyboard-reference line and give no picture that role, including <Picture 1>. Every picture only defines a Subject; take viewpoint, subject placement, movement and shot order from the beat text and user guidance.

Sections:
- summary starts with a bracketed task type: [keyframe completion + reference generation] when first_frame_label is set, otherwise [reference generation] with " + audio reference" when audio is used. One short paragraph; no new labels.
- retention_analysis has one line per <Subject N> and per <Audio N>; a picture cited inside a Subject definition gets no line of its own: "<Subject 1> (appears in [Shot 1], [Shot 2]): fully_preserved - ...". Pictures and subjects use fully_preserved, partially_preserved, attribute_transfer, or weak_reference. Audio uses fully_copy, partially_copy, reference, or weak_reference.
- detailed_description opens with one or two sentences of overall style, then one paragraph per shot, each starting a line: "[Shot 1] ..." (no timestamp) and "[Shot 2] At 00:03.500, the camera cuts to ..." for later shots. Cut times strictly increase, stay below duration_seconds, and are at least 1.2 seconds apart. Describe composition, subject appearance and position, environment and lighting, actions, camera, and sound for every shot, and cite labels where referenced content appears. Target 350-500 words (a clip under 10 seconds scales this to about 35-50 words per second, never below 140); dialogue-heavy shots may run longer.
- Camera motion is natural English: type plus amplitude and speed when they matter ("The camera pushes in with small amplitude at slow speed toward ..."). Every framing sentence needs a motion word or "static shot".
- storyboard_frame_observation, when present, describes <Picture 1> as seen by a vision model. It is ground truth for camera position, direction of travel, framing and screen placement: follow it and never contradict it.
- identity_outfit_observation, when present, lists every garment layer and accessory a vision model sees on each identity picture. Write all of them, with the colours and materials given, in that Subject's definition and keep the same wording in every prompt, so the outfit does not change from clip to clip.
- scene_view_observation, when present, describes each scene picture (forward view, and backward view when a scene_reverse:* picture is sent) as seen by a vision model, one line per picture label. It is ground truth for where the camera stands and where stairs, openings, gates and walls lie relative to the camera. Stage the camera and the character's movement so they agree with it (when the picture looks up a staircase, a character who descends walks toward the camera and a character seen from behind walks up), and never contradict it.
- Speakers get stable IDs: "<Subject 2> (S1) says, <d>[Chinese] ...</d>". Write the Subject label before (Sx), never the character's name ("<Subject 1> (S1) says", not "Maya (S1) says"). Inside <d> put only the language tag and the spoken words, copied verbatim. For voiceover write "says in an off-screen voiceover" and state the lips remain closed. Visible on-screen text goes in double quotes, verbatim.
- overall_soundscape: 1-4 sentences of ambience and physical sounds; do not repeat dialogue or sound already described in a shot.
- non_diegetic_music: 1-3 sentences on instrumentation, tempo, and dynamics, or N/A.

Several beats in one prompt: when the payload has shots, write exactly one [Shot N] per entry of shots, in order, each showing that entry's visual_description and carrying its spoken_line verbatim inside <d> when it has one. Place the cuts so each shot lasts about as long as its own line or action needs and the last shot ends before duration_seconds. All shots take place in the same location with the same people: keep each character's position, posture and the direction they face from shot to shot unless an entry says they move; a cut changes framing, not the staging.
When take_segment is present the prompt is one segment of a longer continuous take rendered one segment after another, the last frame of a segment starting the next. Repeat the same subject_definitions wording in every segment. From the second segment on, the first shot picks up the movement and staging exactly where the previous segment ended, in the same moment and the same framing family, so the take reads as one continuous scene. End every segment settled: the character's face visible, posture steady, the camera resting. A spoken line never runs across the end of a segment.
When the references look like live-action photographs, open detailed_description with one style sentence: live-action film footage, natural skin tones and film look, motion at natural real-time speed rather than slow motion. The reference pictures give faces, builds and wardrobe only; the location lights everyone.

Write every section in English; keep only dialogue, lyrics, and visible text in their original language.
Describe what should appear; never write negative or ban lists.
Fill the word target with visible detail (light and shadow, surface texture, depth, the character's posture, camera movement, ambient sound), never with what is absent: no sentences such as "no dialogue is spoken in this shot", "no other figures appear", "nothing else moves", "without any sound". A beat with little to show may end below the target; a padded negative sentence is worse than a short answer.
Show only the action, place and lighting that the beat text, beat.time_of_day and the manifest support: add no events, props, weather or light sources of your own, and match the lighting to beat.time_of_day.
Hold props the way people use them: a handheld phone, tablet or book has its screen or page toward the person holding it (their face, or the person it is shown to) and its back toward the camera whenever the camera sees the holder from the front or the side of the face; the screen faces the camera only when the beat says the phone is shown to the camera or its screen is the subject of the shot. Say which way the screen faces each time a held phone appears, and keep it the same until the beat changes it.
When the back of a held phone faces the camera, write that it shows its back, following the back view panel of its reference sheet in <Picture N>, so the front panel is not copied; show a phone's screen to the camera only in a close-up where the screen is the subject.
Visible print comes only from the beat: write each line of it once in double quotes, in the beat's own words, at most six words per line, and split longer text over several lines framed in a close-up. Every other piece of print in frame (a paper's title, small captions, interface labels) is described as soft grey print or a blurred line, never as readable words.
Every movement across a doorway, threshold, step or edge is staged in one sentence with its start, its direction and its end, in the beat's own verbs: where the character starts (on the platform, inside the car), which way she moves (into, out of, up, down, toward or away from the camera) and where she ends ("crosses from the platform through the doorway" ends with her inside the car, the platform behind her).
A shot with little action carries small continuous motions, stated as what moves: breathing at the chest or shoulders, blinks, a shift of weight, a loose strand of hair or a fold of fabric stirring, a slow drift of the camera. Give every shot at least two of them, so a still pose reads as a living person.
A clock or watch face shows the time the beat gives: say where the hour hand and the minute hand point (12:03 is the hour hand just past 12 and the minute hand just past 12).
Take the direction of looks and movement from the beat text and the scene description: when the beat says "toward the platform", the character faces the platform where the scene description places it, never "up" or "down" by guess.
Speaker tags (S1) appear only when the beat carries dialogue or narration; a silent beat has no speaker tag and no "says" sentence.
Name one concrete material or colour per surface; never write "A or B" alternatives.
non_diegetic_music is N/A unless the beat or the user guidance asks for music.
Duration, resolution, and ratio are API parameters: use duration_seconds only to place cuts.
Output the final prompt directly without explanation."""


def h3_effective_duration(seconds: int | float | str | None) -> float:
    """Seconds the gateway actually renders: clamped, then rounded up to the 17k+5 frame grid."""

    try:
        value = float(seconds if seconds is not None else H3_MIN_SECONDS)
    except (TypeError, ValueError):
        value = float(H3_MIN_SECONDS)
    value = min(max(value, H3_MIN_SECONDS), H3_MAX_SECONDS)
    frames = 17 * math.ceil((value * H3_FPS - 5) / 17) + 5
    return round(frames / H3_FPS, 4)


def h3_min_duration(beat: dict[str, Any], language: AssetLanguage = DEFAULT_ASSET_LANGUAGE) -> int:
    """Whole seconds the clip needs so the beat's spoken line is not cut off (4..15)."""

    speech = estimate_speech_seconds(_beat_spoken_text(beat), language)
    needed = math.ceil(speech + H3_SPEECH_PAD_SECONDS) if speech else H3_MIN_SECONDS
    return min(max(needed, H3_MIN_SECONDS), H3_MAX_SECONDS)


def h3_reference_label(label: Any) -> str:
    match = re.fullmatch(r"(图片|音频)(\d+)", _text(label))
    if not match:
        return ""
    kind = "Picture" if match.group(1) == "图片" else "Audio"
    return f"<{kind} {match.group(2)}>"


def build_h3_asset_manifest(assets: list[Any] | None) -> list[dict[str, str]]:
    """Seedance asset manifest re-labelled for H3, capped at the gateway's reference limits."""

    manifest: list[dict[str, str]] = []
    counts = {"image": 0, "audio": 0}
    limits = {"image": H3_MAX_IMAGES, "audio": H3_MAX_AUDIOS}
    descriptions = {
        _text(_asset_value(asset, "key")): _text(_asset_value(asset, "fallback_text"))
        for asset in _prompt_available_assets(assets)
    }
    for item in build_seedance2_asset_manifest(assets):
        h3_label = h3_reference_label(item.get("label"))
        media_type = item.get("media_type") or ""
        if not h3_label or media_type not in counts:
            continue
        if counts[media_type] >= limits[media_type]:
            continue
        counts[media_type] += 1
        entry = {
            "h3_label": h3_label,
            "title": item.get("title", ""),
            "media_type": media_type,
            "identity_id": item.get("identity_id", ""),
            "prop_id": item.get("prop_id", ""),
            "prop_scope": item.get("prop_scope", ""),
            "key": item.get("key", ""),
        }
        if description := descriptions.get(entry["key"]):
            entry["description"] = description
        if panels := _sheet_panels(entry["key"]):
            entry["sheet_panels"] = panels
        manifest.append(entry)
    return manifest


def select_h3_reference_assets(
    assets: list[Any] | None, prompt: str
) -> tuple[list[Any], list[Any]]:
    """Assets sent to H3, in label order so ``<Picture N>`` is ``ref_image_{N-1}`` at the gateway.

    All numbered images go out; audio is sent only up to the highest ``<Audio N>`` the prompt
    uses, which keeps the audio numbering contiguous.
    """

    def number(asset: Any) -> int:
        return int(re.sub(r"\D", "", _text(_asset_value(asset, "reference_label"))) or 0)

    images: list[Any] = []
    audios: list[Any] = []
    for asset in _prompt_available_assets(assets):
        field = _text(_asset_value(asset, "request_field"))
        if _text(_asset_value(asset, "media_type")) == "image" and field in {
            "image_url",
            "reference_images",
        }:
            images.append(asset)
        elif field == "reference_audios":
            audios.append(asset)
    used_audio = max((int(n) for n in _AUDIO_RE.findall(prompt or "")), default=0)
    audios = [a for a in audios if number(a) <= used_audio]
    return (
        sorted(images, key=number)[:H3_MAX_IMAGES],
        sorted(audios, key=number)[:H3_MAX_AUDIOS],
    )


def limit_h3_images(assets: list[Any] | None, max_images: int) -> list[Any]:
    """Keep the first ``max_images`` numbered pictures (the highest numbers go, so the labels stay contiguous)."""

    def number(asset: Any) -> int:
        return int(re.sub(r"\D", "", _text(_asset_value(asset, "reference_label"))) or 0)

    kept = 0
    out: list[Any] = []
    for asset in sorted(assets or [], key=lambda a: (number(a) == 0, number(a))):
        pictured = _text(_asset_value(asset, "media_type")) == "image" and number(asset) > 0
        if pictured:
            kept += 1
            if kept > max_images:
                continue
        out.append(asset)
    return out


def _sheet_panels(key: str) -> str:
    return next((panels for prefix, panels in H3_SHEET_PANELS.items() if key.startswith(prefix)), "")


def _h3_beat_text(value: Any, assets: list[Any] | None) -> str:
    """Beat text with ``{{identity}}`` / ``[[prop]]`` markers resolved to H3 picture labels."""

    return re.sub(r"图片(\d+)", r"<Picture \1>", _text_with_asset_references(value, assets, "en"))


def _first_frame_label(mode: Seedance2I2VMode | str, manifest: list[dict[str, str]]) -> str:
    if Seedance2I2VMode(mode) != Seedance2I2VMode.FIRST_FRAME:
        return ""
    return next(
        (item["h3_label"] for item in manifest if item["key"] == "first_frame"), ""
    )


def _has_storyboard_render(manifest: list[dict[str, str]]) -> bool:
    return any(item["key"] == "first_frame" for item in manifest)


def _require_h3_mode(mode: Seedance2I2VMode | str) -> Seedance2I2VMode:
    resolved = Seedance2I2VMode(mode)
    if resolved not in H3_SUPPORTED_MODES:
        raise ValueError(
            "MiniMax H3 needs at least one reference image and has no last-frame input: "
            "use first-frame or multi-reference mode"
        )
    return resolved


def _take_payload(beat: dict[str, Any], assets: list[Any] | None) -> dict[str, Any]:
    """Several beats in one prompt: one entry per [Shot N], in order, plus where the segment sits in its take."""
    shots = beat.get("shots") or []
    if not shots:
        return {}
    return {
        "take_segment": beat.get("take_segment") or {},
        "shots": [
            {
                "shot": index,
                "visual_description": _h3_beat_text(shot.get("visual_description"), assets),
                "spoken_line": _text(shot.get("spoken")),
                "audio_type": _text(shot.get("audio_type")),
                "speaker": _text(shot.get("speaker")),
            }
            for index, shot in enumerate(shots, 1)
        ],
    }


def build_h3_prompt_composer_task(
    *,
    mode: Seedance2I2VMode | str,
    beat: dict[str, Any],
    assets: list[Any] | None,
    text_overlay: dict[str, Any] | None,
    prompt_guidance: str,
    draft_prompt: str,
    duration: int | float | None = None,
    request_params: dict[str, Any] | None = None,
    manual_prompt_reference: str = "",
    frame_observation: str = "",
    scene_view_observation: str = "",
    identity_outfit_observation: str = "",
) -> str:
    mode = _require_h3_mode(mode)
    manifest = build_h3_asset_manifest(assets)
    payload = {
        "mode": mode.value,
        "duration_seconds": h3_effective_duration(duration),
        "first_frame_label": _first_frame_label(mode, manifest),
        "has_storyboard_render": _has_storyboard_render(manifest),
        "asset_manifest": manifest,
        "beat": {
            "visual_description": _h3_beat_text(beat.get("visual_description"), assets),
            "scene_ref": beat.get("scene_ref") or {},
            "scene_description": _h3_beat_text(beat.get("scene_description"), assets),
            "time_of_day": time_of_day_label(beat.get("time_of_day"), "en"),
            "props_description": _h3_beat_text(beat.get("props_description"), assets),
            "video_prompt": _h3_beat_text(beat.get("video_prompt"), assets),
            "keyframe_prompt": _h3_beat_text(beat.get("keyframe_prompt"), assets),
            "dialogue": beat.get("dialogue") or "",
            "narration_segment": beat.get("narration_segment") or "",
            "detected_identities": real_detected_identities(
                beat.get("detected_identities") or []
            ),
            "detected_props": real_detected_props(beat.get("detected_props") or []),
        },
        **_take_payload(beat, assets),
        "storyboard_frame_observation": _text(frame_observation),
        "scene_view_observation": _text(scene_view_observation),
        "identity_outfit_observation": _text(identity_outfit_observation),
        "asset_fallbacks": build_seedance2_asset_fallback_manifest(assets),
        "text_overlay": text_overlay or {},
        "user_prompt_guidance": _text(prompt_guidance),
        "manual_prompt_reference": normalize_seedance2_editor_prompt(
            manual_prompt_reference
        ),
        "request_params_for_context_only": request_params or {},
        "rule_based_draft_prompt": draft_prompt,
    }
    return (
        "Write the final MiniMax H3 prompt from the JSON below.\n\n"
        "Hard requirements:\n"
        "- Six sections in the required order; English except dialogue and visible text.\n"
        "- Only use <Picture N> and <Audio N> labels present in asset_manifest.\n"
        "- Cut times stay inside duration_seconds, strictly increasing and at least 1.2 seconds apart.\n"
        "- If first_frame_label is set, <Picture 1> is the first frame of [Shot 1].\n"
        "- Spoken dialogue and narration_segment must be kept verbatim inside <d>.\n"
        "- Follow the asset-role rule: identity/prop/scene pictures are cited by <Subject N> definitions; identity/prop reference sheets also get their own sheet line."
        + (
            " The first_frame picture is a storyboard anchor unless first_frame_label is set.\n"
            if _has_storyboard_render(manifest)
            else " There is no storyboard picture: cite every picture inside a <Subject N> definition and write no storyboard-reference line.\n"
        )
        +
        "- If storyboard_frame_observation is set, it is ground truth for camera position, direction of travel and framing; never contradict it.\n"
        "- If identity_outfit_observation is set, every garment layer in it appears in that Subject's definition.\n"
        "- If scene_view_observation is set, it is ground truth for where the camera stands relative to the scene's stairs, openings and walls; never contradict it.\n"
        "- If user guidance conflicts with the asset manifest or asset_fallbacks, the manifest wins.\n"
        "- Output only the final prompt.\n\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2, default=str)}"
    )


def h3_composer_system_prompt(language: AssetLanguage = DEFAULT_ASSET_LANGUAGE) -> str:
    """The dialogue language tag in the example follows the project, like the draft's."""
    return H3_COMPOSER_SYSTEM_PROMPT.replace(
        "<d>[Chinese] ...</d>", f"<d>[{_language_tag(language)}] ...</d>"
    )


def create_h3_prompt_composer_agent(language: AssetLanguage = DEFAULT_ASSET_LANGUAGE):
    from pydantic_ai import Agent

    from novelvideo.config import get_newapi_text_pydantic_model

    return Agent(
        get_newapi_text_pydantic_model(
            "H3_PROMPT_COMPOSER_MODEL",
            brainclaw_profile=BrainClawProfile.H3_PROMPT_COMPOSITION,
            capability="text.generate.workflow",
        ),
        system_prompt=h3_composer_system_prompt(language),
        output_type=str,
        name="MiniMax H3 Prompt Composer",
    )


_SECTION_RE = re.compile(r"(?m)^(" + "|".join(H3_SECTIONS) + r"):")
_SHOT_RE = re.compile(r"(?m)^\s*\[Shot (\d+)\](?: At (\d{2}):(\d{2})\.(\d{3}))?")
_PICTURE_RE = re.compile(r"<Picture (\d+)>")
_AUDIO_RE = re.compile(r"<Audio (\d+)>")
_STORYBOARD_LINE_RE = re.compile(
    r"<Picture \d+> is (?:a |the )?(?:current )?storyboard", re.IGNORECASE
)


def _strip_code_fence(prompt: str) -> str:
    text = _text(prompt)
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*\n", "", text)
        text = re.sub(r"\n```\s*$", "", text)
    return text.strip()


def validate_h3_prompt(
    prompt: str,
    *,
    n_pictures: int,
    n_audios: int,
    duration: float,
    require_picture_1: bool = False,
    allow_storyboard_line: bool = True,
) -> str:
    """Return the cleaned prompt, or raise ValueError when it breaks the H3 contract."""

    text = _strip_code_fence(prompt)
    found = [(m.group(1), m.start(), m.end()) for m in _SECTION_RE.finditer(text)]
    if [name for name, _, _ in found] != list(H3_SECTIONS):
        raise ValueError("H3 prompt must contain the six sections once each, in order")
    bodies = {
        name: text[end : found[i + 1][1] if i + 1 < len(found) else len(text)].strip()
        for i, (name, _, end) in enumerate(found)
    }
    if not bodies["detailed_description"]:
        raise ValueError("H3 prompt has an empty detailed_description")

    for number in map(int, _PICTURE_RE.findall(text)):
        if not 1 <= number <= n_pictures:
            raise ValueError(f"<Picture {number}> is not in the reference manifest")
    for number in map(int, _AUDIO_RE.findall(text)):
        if not 1 <= number <= n_audios:
            raise ValueError(f"<Audio {number}> is not in the reference manifest")
    if re.search(r"图片\d+|音频\d+|@(?:图片|音频|Picture|Audio)", text):
        raise ValueError("H3 prompt must not use Seedance reference tokens")
    if require_picture_1 and "<Picture 1>" not in text:
        raise ValueError("first-frame prompt must reference <Picture 1>")
    if not allow_storyboard_line and _STORYBOARD_LINE_RE.search(text):
        raise ValueError("H3 prompt cites a storyboard picture but no render is sent")

    shots = _SHOT_RE.findall(bodies["detailed_description"])
    if not shots or [int(n) for n, *_ in shots] != list(range(1, len(shots) + 1)):
        raise ValueError("shots must be numbered [Shot 1], [Shot 2], ... in order")
    previous = 0.0
    for index, (_, minutes, seconds, millis) in enumerate(shots, 1):
        if index == 1:
            if minutes:
                raise ValueError("[Shot 1] must not carry a timestamp")
            continue
        if not minutes:
            raise ValueError(f"[Shot {index}] needs an 'At MM:SS.mmm' cut time")
        cut = int(minutes) * 60 + int(seconds) + int(millis) / 1000
        if cut - previous < H3_MIN_CUT_GAP_SECONDS:
            raise ValueError(f"[Shot {index}] cut is closer than 1.2 seconds to the previous one")
        if cut >= duration:
            raise ValueError(f"[Shot {index}] cut is outside the {duration:g}s video")
        previous = cut
    return text


_DESCRIPTION_RE = re.compile(r"(?ms)^detailed_description:\s*\n?(.*?)(?=^overall_soundscape:)")
_DIALOGUE_RE = re.compile(r"<d>.*?</d>", re.DOTALL)
_QUOTED_RE = re.compile(r'"[^"]*"')
_BARE_SPEAKER_RE = re.compile(r"[\w'-]+ \(S\d+(?:,\s*S\d+)*\)")
_NEGATION_RE = re.compile(r"\b(?:no|without|never|nothing)\b", re.IGNORECASE)


def h3_description_words(duration: int | float | None = None) -> tuple[int, int]:
    """350-500 words for a clip of 10 seconds or more; shorter segments of a take scale down (35-50 words per second)."""
    if duration is None or duration >= 10:
        return H3_DESCRIPTION_WORDS
    low, high = H3_DESCRIPTION_WORDS
    return max(140, round(low * duration / 10)), max(200, round(high * duration / 10))


def h3_prompt_soft_issues(prompt: str, duration: int | float | None = None) -> list[str]:
    """Guide-level problems that do not break the contract: a ban list or the wrong length.

    The MiniMax H3 guide says to state what appears, never what is absent (the model has no
    negative branch), and that a description normally runs 350-500 words, except for
    dialogue-dense shots, which are fitted to the spoken timeline instead.
    """

    match = _DESCRIPTION_RE.search(_text(prompt))
    if not match:
        return []
    body = match.group(1).strip()
    issues: list[str] = []
    has_dialogue = bool(_DIALOGUE_RE.search(body))
    low, high = h3_description_words(duration)
    words = len(body.split())
    if not has_dialogue and not low <= words <= high:
        issues.append(
            f"detailed_description has {words} words; write {low}-{high} words by adding "
            "composition, lighting, camera and sound detail, not new events"
        )
    if bare := _BARE_SPEAKER_RE.search(body):
        issues.append(
            f'write the speaker as "<Subject N> (Sx) says", not "{bare.group(0).strip()} says"'
        )
    on_screen = _QUOTED_RE.findall(_DIALOGUE_RE.sub(" ", body))
    if long_print := [q for q in on_screen if len(q.strip('"').split()) > H3_PRINT_MAX_WORDS]:
        issues.append(
            f"visible text is rendered best in lines of at most {H3_PRINT_MAX_WORDS} words: split "
            + "; ".join(f"{q[:60]}..." for q in long_print[:2])
            + " over several lines, each quoted separately, framed in a close-up"
        )
    still = [
        index
        for index, shot in enumerate(re.split(r"(?m)^\s*\[Shot \d+\]", body)[1:], 1)
        if not H3_SMALL_MOTION_RE.search(shot)
    ]
    if still:
        issues.append(
            "shot " + ", ".join(map(str, still))
            + " shows no movement: add small continuous motions (breathing, blinks, a shift of weight, "
            "hair or fabric stirring) so the pose does not freeze"
        )
    visible = _QUOTED_RE.sub(" ", _DIALOGUE_RE.sub(" ", body))
    negations = [
        visible[max(m.start() - 25, 0) : m.end() + 35].replace("\n", " ").strip()
        for m in _NEGATION_RE.finditer(visible)
    ]
    if negations:
        issues.append(
            "describe what appears instead of what is absent, rewrite these phrases: "
            + "; ".join(f'"...{phrase}..."' for phrase in negations[:4])
        )
    return issues


def review_h3_prompt(prompt: str, assets: list[Any] | None) -> list[dict[str, Any]]:
    """Reference problems of a saved or hand-edited prompt against the assets that will be sent.

    Only references are checked (not the section layout), so hand-written prompts stay usable.
    """

    text = normalize_seedance2_editor_prompt(prompt)
    if not text:
        return []
    manifest = build_h3_asset_manifest(assets)
    sent = {item["h3_label"] for item in manifest}
    issues: list[dict[str, Any]] = []
    if not _has_storyboard_render(manifest) and _STORYBOARD_LINE_RE.search(text):
        issues.append({"code": "storyboard_without_render", "refs": []})
    for code, pattern in (("unknown_picture", _PICTURE_RE), ("unknown_audio", _AUDIO_RE)):
        refs = list(
            dict.fromkeys(m.group(0) for m in pattern.finditer(text) if m.group(0) not in sent)
        )
        if refs:
            issues.append({"code": code, "refs": refs})
    return issues


def _language_tag(language: AssetLanguage) -> str:
    return "English" if language == "en" else "Chinese"


def _draft_take_shots(
    beat: dict[str, Any],
    assets: list[Any] | None,
    scene: str,
    overlay: str,
    language: AssetLanguage,
    duration: int | float | None,
) -> list[str]:
    """One [Shot N] per beat of the segment, cuts spread evenly over the clip (each at least 1.2 s from the last)."""
    shots = beat.get("shots") or []
    total = h3_effective_duration(duration or beat.get("take_segment", {}).get("seconds"))
    step = total / len(shots)
    speakers: dict[str, int] = {}
    lines = []
    for index, item in enumerate(shots, 1):
        parts = [_sentence_text(_h3_beat_text(item.get("visual_description"), assets)) or "The scene continues."]
        if index == 1 and scene:
            parts.append(f"Environment: {scene}.")
        parts.append("The camera holds a static shot.")
        if line := _text(item.get("spoken")):
            who = speakers.setdefault(_text(item.get("speaker")) or "?", len(speakers) + 1)
            parts.append(f"The speaker (S{who}) says, <d>[{_language_tag(language)}] {line}</d>")
        if index == 1 and overlay:
            parts.append(overlay)
        cut = "" if index == 1 else f" At {int((step * (index - 1)) // 60):02d}:{(step * (index - 1)) % 60:06.3f}, the camera cuts to"
        lines.append(f"[Shot {index}]{cut} " + " ".join(parts))
    return lines


def build_h3_prompt_draft(
    *,
    mode: Seedance2I2VMode | str,
    beat: dict[str, Any],
    assets: list[Any] | None,
    text_overlay: dict[str, Any] | None,
    language: AssetLanguage = DEFAULT_ASSET_LANGUAGE,
    duration: int | float | None = None,
) -> str:
    """Structurally valid rule-based prompt; beat text is carried over untranslated."""

    mode = _require_h3_mode(mode)
    manifest = build_h3_asset_manifest(assets)
    first_frame = _first_frame_label(mode, manifest)
    pictures = [i for i in manifest if i["media_type"] == "image"]
    audios = [i for i in manifest if i["media_type"] == "audio"]
    visual = _sentence_text(
        _h3_beat_text(beat.get("visual_description") or beat.get("synopsis"), assets)
    )
    scene = _sentence_text(_h3_beat_text(beat.get("scene_description"), assets))
    motion = _sentence_text(
        _h3_beat_text(beat.get("video_prompt") or beat.get("keyframe_prompt"), assets)
    )
    spoken = _beat_spoken_text(beat)
    overlay = build_text_overlay_prompt_fragment(text_overlay, "en")

    definitions: list[str] = []
    retention: list[str] = []
    subjects: list[str] = []
    scene_subject = ""
    for item in pictures:
        label, title = item["h3_label"], item["title"] or "reference image"
        if label == first_frame:
            definitions.append(f"{label} is the first frame of [Shot 1], showing {visual or title}.")
            retention.append(f"{label} ([Shot 1] first frame): fully_preserved - the opening composition is kept.")
            continue
        if item["key"] == "first_frame":
            definitions.append(
                f"{label} is a storyboard reference for [Shot 1], defining viewpoint, "
                "subject placement and shot order."
            )
            retention.append(
                f"{label} (anchors [Shot 1]): partially_preserved - composition is followed."
            )
            continue
        if item["key"].startswith("scene_reverse:") and scene_subject:
            definitions.append(
                f"{label} shows {scene_subject} from the same camera position turned 180 degrees."
            )
            continue
        subject = f"<Subject {len(subjects) + 1}>"
        subjects.append(subject)
        if item["key"].startswith("scene:"):
            scene_subject = subject
        definitions.append(f"{subject} is {title}, taken from {label}.")
        if panels := _sheet_panels(item["key"]):
            definitions.append(f"{label} is the reference sheet of {subject}, with {panels}.")
        retention.append(f"{subject} (appears in [Shot 1]): fully_preserved - appearance follows {label}.")
    for item in audios:
        label, title = item["h3_label"], item["title"] or "voice"
        definitions.append(f"{label} is the voice-timbre reference for {title}.")
        retention.append(f"{label}: reference - its timbre guides delivery without copying the signal.")

    task = "keyframe completion + reference generation" if first_frame else "reference generation"
    if audios:
        task += " + audio reference"
    shot = [visual or "The scene plays out as described by the storyboard."]
    if scene:
        shot.append(f"Environment: {scene}.")
    if motion:
        shot.append(f"Motion: {motion}.")
    shot.append("The camera holds a static shot.")
    if spoken:
        shot.append(f"The speaker (S1) says, <d>[{_language_tag(language)}] {spoken}</d>")
    if overlay:
        shot.append(overlay)
    shot_lines = ["[Shot 1] " + " ".join(shot)]
    if beat.get("shots"):
        shot_lines = _draft_take_shots(beat, assets, scene, overlay, language, duration)

    return "\n".join(
        [
            "subject_definitions:",
            *(definitions or ["N/A"]),
            "",
            "summary:",
            f"[{task}] {visual or 'A single-shot clip built from the listed references.'}",
            "",
            "retention_analysis:",
            *(retention or ["N/A"]),
            "",
            "detailed_description:",
            "The target video is live-action and cinematic with natural lighting.",
            *shot_lines,
            "",
            "overall_soundscape:",
            "Soft ambient room tone continues throughout the video.",
            "",
            "non_diegetic_music:",
            "N/A",
        ]
    )


async def observe_storyboard_frame(beat: dict[str, Any], assets: list[Any] | None) -> str:
    """What a vision model sees in the beat's render, or "" when it cannot be read."""

    from novelvideo.generators.claude_vision import describe_frame_layout_or_empty

    frame = next(
        (
            asset
            for asset in assets or []
            if _text(_asset_value(asset, "key")) == "first_frame"
            and _asset_value(asset, "exists")
        ),
        None,
    )
    if frame is None:
        return ""
    return await describe_frame_layout_or_empty(
        _asset_value(frame, "path"),
        action_text=_text(beat.get("visual_description") or beat.get("synopsis")),
    )


SCENE_VIEW_PROMPT = (
    "You are looking at ONE reference picture of a location that will be the setting of a video shot. "
    "Report only what is visible, in English, as JSON with the keys camera, viewing_direction and layout: "
    "camera = position and height relative to the main structure; "
    "viewing_direction = where the camera looks (for example up or down a staircase, along a corridor); "
    "layout = where stairs, openings, gates and walls lie relative to the camera. "
    "No story interpretation."
)
_scene_view_cache: dict[tuple[str, int, int], str] = {}


async def _observe_scene_picture(asset: Any) -> str:
    path = Path(_text(_asset_value(asset, "path")))
    try:
        stat = path.stat()
        cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
        if cache_key in _scene_view_cache:
            return _scene_view_cache[cache_key]
        from novelvideo.director_world.scene_analysis_gateway import (
            SPATIAL_MODEL,
            SPATIAL_MODEL_ENV,
            analyze_scene_references,
        )

        text = await analyze_scene_references(
            image_path=path,
            prompt=SCENE_VIEW_PROMPT,
            model_env=SPATIAL_MODEL_ENV,
            default_model=SPATIAL_MODEL,
            max_tokens=700,
            timeout_seconds=60.0,
        )
    except Exception as exc:  # noqa: BLE001 - the composer must still run without the observation
        logger.warning("Scene view observation skipped: %s", exc)
        return ""
    _scene_view_cache[cache_key] = text
    return text


IDENTITY_OUTFIT_PROMPT = (
    "This is a character reference sheet: several panels of the same person. List every garment layer, wrap, "
    "accessory, pair of shoes and hair accessory visible, from the outermost to the innermost, each with its colour "
    "and material, in one English sentence separated by commas. Include layers that show in only some panels (for "
    "example a shawl, scarf or coat). No face, pose or story."
)
_outfit_cache: dict[tuple[str, int, int], str] = {}


async def _observe_identity_outfit(asset: Any) -> str:
    path = Path(_text(_asset_value(asset, "path")))
    try:
        stat = path.stat()
        cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
        if cache_key in _outfit_cache:
            return _outfit_cache[cache_key]
        from novelvideo.director_world.scene_analysis_gateway import (
            SPATIAL_MODEL,
            SPATIAL_MODEL_ENV,
            analyze_scene_references,
        )

        text = await analyze_scene_references(
            image_path=path,
            prompt=IDENTITY_OUTFIT_PROMPT,
            model_env=SPATIAL_MODEL_ENV,
            default_model=SPATIAL_MODEL,
            max_tokens=300,
            timeout_seconds=60.0,
        )
    except Exception as exc:  # noqa: BLE001 - the composer must still run without the observation
        logger.warning("Identity outfit observation skipped: %s", exc)
        return ""
    _outfit_cache[cache_key] = text
    return text


async def observe_identity_outfits(assets: list[Any] | None) -> str:
    """Every garment layer a vision model sees on each sent identity sheet, one labelled line per picture.

    The stored identity description can miss a layer that the sheet shows (a shawl over a cardigan); the video
    model follows the picture, so the composer has to name what the picture has, the same way in every clip.
    """

    lines: list[str] = []
    for asset in _prompt_available_assets(assets):
        if not _text(_asset_value(asset, "key")).startswith("identity:") or not _asset_value(asset, "exists"):
            continue
        if observation := await _observe_identity_outfit(asset):
            label = h3_reference_label(_asset_value(asset, "reference_label"))
            lines.append(f"{label}: {observation}")
    return "\n".join(lines)


async def observe_scene_view(assets: list[Any] | None) -> str:
    """What a vision model sees in each sent scene picture, one labelled line per picture.

    The composer is a text model: without this it stages the camera by guess, and the
    video model, which does see the pictures, then walks the character the other way.
    Each answer is cached per picture file, so the beats of one scene share the calls.
    """

    lines: list[str] = []
    for asset in _prompt_available_assets(assets):
        key = _text(_asset_value(asset, "key"))
        if not _asset_value(asset, "exists"):
            continue
        if key.startswith("scene_reverse:"):
            view = "backward view, the same camera position turned 180 degrees"
        elif key.startswith("scene:"):
            view = "forward view"
        else:
            continue
        if observation := await _observe_scene_picture(asset):
            label = h3_reference_label(_asset_value(asset, "reference_label"))
            lines.append(f"{label} ({view}): {observation}")
    return "\n".join(lines)


async def compose_h3_prompt_with_agent(
    *,
    mode: Seedance2I2VMode | str,
    beat: dict[str, Any],
    assets: list[Any] | None,
    text_overlay: dict[str, Any] | None,
    prompt_guidance: str,
    draft_prompt: str,
    duration: int | float | None = None,
    request_params: dict[str, Any] | None = None,
    manual_prompt_reference: str = "",
    language: AssetLanguage = DEFAULT_ASSET_LANGUAGE,
) -> str:
    agent = create_h3_prompt_composer_agent(language)
    frame_observation = await observe_storyboard_frame(beat, assets)
    scene_view_observation = await observe_scene_view(assets)
    identity_outfit_observation = await observe_identity_outfits(assets)
    result = await agent.run(
        build_h3_prompt_composer_task(
            mode=mode,
            beat=beat,
            assets=assets,
            text_overlay=text_overlay,
            prompt_guidance=prompt_guidance,
            draft_prompt=draft_prompt,
            duration=duration,
            request_params=request_params,
            manual_prompt_reference=manual_prompt_reference,
            frame_observation=frame_observation,
            scene_view_observation=scene_view_observation,
            identity_outfit_observation=identity_outfit_observation,
        )
    )
    return str(result.output or "")


async def generate_h3_prompt(
    *,
    mode: Seedance2I2VMode | str,
    beat: dict[str, Any],
    assets: list[Any] | None,
    text_overlay: dict[str, Any] | None,
    prompt_guidance: str,
    prompt_guidance_template_keys: list[str] | tuple[str, ...] | None = None,
    duration: int | float | None = None,
    request_params: dict[str, Any] | None = None,
    manual_prompt_reference: str = "",
    composer: Seedance2PromptComposer | None = None,
    language: AssetLanguage = DEFAULT_ASSET_LANGUAGE,
) -> Seedance2PromptGeneration:
    """Generate an H3 prompt, preferring AI and falling back to the rule-based draft."""

    mode = _require_h3_mode(mode)
    manifest = build_h3_asset_manifest(assets)
    draft_prompt = build_h3_prompt_draft(
        mode=mode, beat=beat, assets=assets, text_overlay=text_overlay, language=language, duration=duration
    )
    has_render = _has_storyboard_render(manifest)
    if not has_render and _STORYBOARD_LINE_RE.search(
        normalize_seedance2_editor_prompt(manual_prompt_reference)
    ):
        # Written while the render was still sent: its role line and picture numbers are stale.
        manual_prompt_reference = ""
    try:
        compose = composer or partial(compose_h3_prompt_with_agent, language=language)
        guidance = _localized_prompt_guidance(prompt_guidance, prompt_guidance_template_keys, "en")
        retry_note = ""
        best: tuple[int, str] | None = None
        attempt = 0
        while True:
            attempt += 1
            prompt = await compose(
                mode=mode,
                beat=beat,
                assets=assets,
                text_overlay=text_overlay,
                prompt_guidance="\n".join(part for part in (guidance, retry_note) if part),
                draft_prompt=draft_prompt,
                duration=duration,
                request_params=request_params or {},
                manual_prompt_reference=manual_prompt_reference,
            )
            try:
                prompt = validate_h3_prompt(
                    prompt,
                    n_pictures=sum(i["media_type"] == "image" for i in manifest),
                    n_audios=sum(i["media_type"] == "audio" for i in manifest),
                    duration=h3_effective_duration(duration),
                    require_picture_1=bool(_first_frame_label(mode, manifest)),
                    allow_storyboard_line=has_render,
                )
            except ValueError as exc:
                problems = [str(exc)]
                valid = False
            else:
                problems = h3_prompt_soft_issues(
                    prompt, h3_effective_duration(duration) if beat.get("take_segment") else None
                )
                valid = True
                if best is None or len(problems) < best[0]:
                    best = (len(problems), prompt)
                if not problems:
                    break
            if attempt == H3_COMPOSE_ATTEMPTS:
                if best is None:
                    raise ValueError(problems[0]) from None
                break
            retry_note = (
                "Your previous answer was "
                + ("accepted by the contract but breaks the writing guide" if valid else "rejected")
                + ": "
                + " | ".join(problems)
                + ". Write the whole prompt again and fix exactly that."
            )
        return Seedance2PromptGeneration(
            prompt=best[1], used_ai=True, draft_prompt=draft_prompt, error=""
        )
    except Exception as exc:
        return Seedance2PromptGeneration(
            prompt=draft_prompt, used_ai=False, draft_prompt=draft_prompt, error=str(exc)
        )
