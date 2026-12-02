"""Seedance 2.0 panel-domain helpers shared by REST API and legacy UI."""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

import anyio
from anyio.lowlevel import RunVar

from novelvideo.manual_shots import resolve_target_video_duration
from novelvideo.models import build_scene_effective_prompt
from novelvideo.project_config import set_narrator_reference_audio_in_state_dir
from novelvideo.scene_headings import without_scene_heading
from novelvideo.seedance2_i2v.assets import (
    Seedance2ResolvedAsset,
    apply_prompt_audio_selection,
    build_seedance2_project_assets,
    selected_reference_paths,
    validate_seedance2_reference_image,
)
from novelvideo.seedance2_i2v.character_voice_storage import (
    VOICE_SAMPLE_EXTENSIONS,
    narrator_voice_resource_key,
    run_voice_media_operation,
    seedance2_asset_resource_key,
    trim_voice_sample_content,
    voice_resource_lock,
    voice_content_sha256,
)
from novelvideo.seedance2_i2v.h3_prompt import (
    H3_MAX_SECONDS,
    H3_MIN_SECONDS,
    H3_RATIO_OPTIONS,
    H3_SUPPORTED_MODES,
    generate_h3_prompt,
    h3_min_duration,
    h3_reference_label,
    limit_h3_images,
    review_h3_prompt,
    select_h3_reference_assets,
)
from novelvideo.seedance2_i2v.h3_takes import MULTISHOT_MAX_REFERENCES, segment_beat
from novelvideo.seedance2_i2v.models import (
    SEEDANCE2_PROMPT_GUIDANCE_TEMPLATE_KEYS,
    Seedance2I2VMode,
    dump_seedance2_config,
    parse_seedance2_config,
)
from novelvideo.seedance2_i2v.prompt import (
    build_seedance2_prompt_draft,
    compute_seedance2_prompt_inputs_hash,
    generate_seedance2_prompt,
)
from novelvideo.seedance2_i2v.voice_clone import normalize_seedance2_audio_type
from novelvideo.utils.async_ops import metadata_io_limiter
from novelvideo.utils.media_io import (
    crop_image_to_path_sync as _crop_image_to_path_sync,
    get_audio_duration,
)
from novelvideo.utils.path_resolver import PathResolver
from novelvideo.utils.source_language import (
    DEFAULT_ASSET_LANGUAGE,
    AssetLanguage,
    project_asset_language,
)

logger = logging.getLogger(__name__)


SEEDANCE2_PROMPT_GUIDANCE_TEMPLATES: dict[str, str] = {
    "主体": "主体：明确画面核心人物或物体、当前动作和状态，避免多个主体争抢焦点。",
    "场景": "场景：补充空间背景、地点关系、关键道具和环境材质，保持与参考图一致。",
    "光影": "光影：描述主光源、明暗层次、色温和氛围，避免忽明忽暗。",
    "镜头": "镜头：说明景别、视角、运镜速度和运动方向，保持镜头运动清晰可执行。",
    "风格": "风格：限定画面质感、时代感、色彩倾向和真实度，避免风格漂移。",
    "无字幕": "无字幕：避免生成任何文字或字幕，保持画面纯净。",
}
_SEEDANCE2_ASSET_CONCURRENCY = 2
_seedance2_asset_limiter_var: RunVar[anyio.CapacityLimiter] = RunVar(
    "seedance2_asset_limiter"
)


def _seedance2_asset_limiter() -> anyio.CapacityLimiter:
    limiter = _seedance2_asset_limiter_var.get(None)
    if limiter is None:
        limiter = anyio.CapacityLimiter(_SEEDANCE2_ASSET_CONCURRENCY)
        _seedance2_asset_limiter_var.set(limiter)
    return limiter


@dataclass(frozen=True)
class Seedance2VideoPanelState:
    mode: str
    duration: int
    duration_floor: int
    resolution: str
    ratio: str
    generate_audio: bool
    return_last_frame: bool
    human_review: bool
    prompt_guidance: str
    final_prompt: str
    prompt_source: str
    text_overlay: dict[str, Any]
    assets: list[Seedance2ResolvedAsset]
    storyboard_context: list[tuple[str, str]]
    prompt_inputs_hash: str
    current_prompt_inputs_hash: str
    prompt_status: str


async def save_seedance2_video_panel_config(
    *,
    store: Any,
    state_dir: str | Path,
    episode: int,
    beat: dict[str, Any],
    mode: str | None = None,
    duration: int | float | None = None,
    resolution: str | None = None,
    ratio: str | None = None,
    generate_audio: bool | None = None,
    return_last_frame: bool | None = None,
    human_review: bool | None = None,
    prompt_guidance: str | None = None,
    final_prompt: str | None = None,
    text_overlay: dict[str, Any] | None = None,
    project_dir: Path | None = None,
    next_beat: dict[str, Any] | None = None,
    prop_menu: list[Any] | None = None,
) -> str:
    beat_num = int(beat.get("beat_number") or 0)
    root = _seedance2_panel_project_dir(
        project_dir=project_dir,
        store=store,
        fallback=state_dir,
    )
    resource_key = seedance2_asset_resource_key(
        project_dir=root,
        episode=episode,
        beat_number=beat_num,
    )

    async def finalize(saved_json: str) -> str:
        await store.update_beat_asset(
            episode_number=episode,
            beat_number=beat_num,
            seedance2_config_json=saved_json,
        )
        beat["seedance2_config_json"] = saved_json
        return saved_json

    async with voice_resource_lock(resource_key):
        return await run_voice_media_operation(
            _prepare_seedance2_video_panel_config,
            state_dir=state_dir,
            episode=episode,
            beat=beat,
            mode=mode,
            duration=duration,
            resolution=resolution,
            ratio=ratio,
            generate_audio=generate_audio,
            return_last_frame=return_last_frame,
            human_review=human_review,
            prompt_guidance=prompt_guidance,
            final_prompt=final_prompt,
            text_overlay=text_overlay,
            project_dir=project_dir,
            next_beat=next_beat,
            prop_menu=prop_menu,
            worker_limiter=metadata_io_limiter(),
            finalize=finalize,
        )


def _prepare_seedance2_video_panel_config(
    *,
    state_dir: str | Path,
    episode: int,
    beat: dict[str, Any],
    mode: str | None,
    duration: int | float | None,
    resolution: str | None,
    ratio: str | None,
    generate_audio: bool | None,
    return_last_frame: bool | None,
    human_review: bool | None,
    prompt_guidance: str | None,
    final_prompt: str | None,
    text_overlay: dict[str, Any] | None,
    project_dir: Path | None,
    next_beat: dict[str, Any] | None,
    prop_menu: list[Any] | None,
) -> str:
    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    if mode is not None:
        config.mode = Seedance2I2VMode(mode)
    if duration is not None:
        config.duration = int(duration)
    if resolution is not None:
        config.resolution = str(resolution or "720p").strip()
    if ratio is not None:
        config.ratio = str(ratio or "9:16").strip()
    if generate_audio is not None:
        config.generate_audio = bool(generate_audio)
        config.generate_audio_user_set = True
    if return_last_frame is not None:
        config.return_last_frame = bool(return_last_frame)
    if human_review is not None:
        config.human_review = bool(human_review)
        config.human_review_user_set = True
    if prompt_guidance is not None:
        config.prompt_guidance = str(prompt_guidance or "").strip()
    if final_prompt is not None:
        config.final_prompt = str(final_prompt or "").strip()
        config.prompt_source = "manual" if config.final_prompt else ""
    if text_overlay is not None:
        overlay = dict(config.text_overlay or {})
        overlay.update(text_overlay)
        config.text_overlay = overlay
    if project_dir is not None:
        _sync_seedance2_asset_paths(
            config=config,
            project_dir=project_dir,
            episode=episode,
            beat=beat,
            state_dir=state_dir,
            next_beat=next_beat,
            prop_menu=prop_menu,
        )

    saved_json = dump_seedance2_config(config)
    return saved_json


async def append_seedance2_prompt_guidance_template(
    *,
    store: Any | None,
    episode: int,
    beat: dict[str, Any],
    label: str,
    prompt_guidance: str | None = None,
    project_dir: Path | None = None,
) -> str:
    beat_num = int(beat.get("beat_number") or 0)
    root = _seedance2_panel_project_dir(
        project_dir=project_dir,
        store=store,
    )
    resource_key = seedance2_asset_resource_key(
        project_dir=root,
        episode=episode,
        beat_number=beat_num,
    )

    async def finalize(saved_json: str) -> str:
        if store is not None:
            await store.update_beat_asset(
                episode_number=episode,
                beat_number=beat_num,
                seedance2_config_json=saved_json,
            )
        beat["seedance2_config_json"] = saved_json
        return saved_json

    async with voice_resource_lock(resource_key):
        return await run_voice_media_operation(
            _prepare_seedance2_prompt_guidance_template,
            beat=beat,
            label=label,
            prompt_guidance=prompt_guidance,
            worker_limiter=metadata_io_limiter(),
            finalize=finalize,
        )


def _prepare_seedance2_prompt_guidance_template(
    *,
    beat: dict[str, Any],
    label: str,
    prompt_guidance: str | None,
) -> str:
    template = SEEDANCE2_PROMPT_GUIDANCE_TEMPLATES.get(str(label or "").strip())
    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    if prompt_guidance is not None:
        config.prompt_guidance = str(prompt_guidance or "").strip()
    if template and template not in config.prompt_guidance:
        parts = [part for part in [config.prompt_guidance, template] if part]
        config.prompt_guidance = "\n".join(parts)

    saved_json = dump_seedance2_config(config)
    return saved_json


SEGMENT_SEPARATOR = "\n\n---\n\n"  # between the prompts of the segments of a multishot take


def _is_multishot(beat: dict[str, Any]) -> bool:
    return (beat.get("take") or {}).get("engine") == "multishot"


def _limit_take_assets(assets: list[Any], beat: dict[str, Any]) -> list[Any]:
    """A multishot take shares three reference pictures between its segments."""
    return limit_h3_images(assets, MULTISHOT_MAX_REFERENCES) if _is_multishot(beat) else assets


async def _h3_scene_description(
    store: Any, assets: list[Any], language: AssetLanguage
) -> tuple[str, str]:
    """The scene asset's key and the text that generated its picture, without the ban list."""

    asset = next((a for a in assets if str(getattr(a, "key", "")).startswith("scene:")), None)
    if asset is None:
        return "", ""
    scene = await store.get_scene(asset.key[len("scene:") :])
    if scene is None:
        return "", ""
    base_id = str(getattr(scene, "base_scene_id", "") or "").strip()
    base = await store.get_scene(base_id) if base_id else None
    text = build_scene_effective_prompt(scene, base, language=language)
    return asset.key, without_scene_heading(text, "禁止元素")


async def generate_seedance2_prompt_for_panel(
    *,
    store: Any,
    state_dir: str | Path,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    next_beat: dict[str, Any] | None = None,
    composer=None,
    manual_prompt_reference: str | None = None,
    prompt_guidance: str | None = None,
    prompt_guidance_template_keys: list[str] | None = None,
    language: AssetLanguage | None = None,
    prop_menu: list[Any] | None = None,
    video_backend: str | None = None,
    assets_only: bool = False,
) -> str:
    """Generate and persist a panel prompt; ``video_backend`` selects the H3 composer (None = Seedance 2.0)."""
    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    if prompt_guidance is not None:
        config.prompt_guidance = str(prompt_guidance or "").strip()
    if video_backend:
        config.h3_assets_only = assets_only
        if assets_only:
            config.mode = Seedance2I2VMode.MULTIMODAL_REFERENCE
    if prompt_guidance_template_keys is not None:
        config.prompt_guidance_template_keys = list(
            dict.fromkeys(
                key
                for value in prompt_guidance_template_keys
                if (key := str(value or "").strip())
                in SEEDANCE2_PROMPT_GUIDANCE_TEMPLATE_KEYS
            )
        )
    assets = build_seedance2_project_assets(
        project_output=Path(project_dir),
        episode=episode,
        beat=beat,
        mode=config.mode,
        state_dir=state_dir,
        next_beat=next_beat,
        prop_menu=prop_menu,
        include_render=not config.h3_assets_only,
        include_scene_reverse=bool(video_backend) and not _is_multishot(beat),
    )
    assets = _limit_take_assets(assets, beat)
    _append_seedance2_user_reference_assets(assets, config)
    initial_prompt = _seedance2_initial_prompt(beat)
    reference_prompt = str(
        manual_prompt_reference
        if manual_prompt_reference is not None
        else (config.final_prompt or initial_prompt or "")
    ).strip()
    prompt_beat = _beat_with_seedance2_initial_prompt(beat, initial_prompt)
    output_language = language or project_asset_language(state_dir)
    if video_backend:
        config.duration = max(config.duration, h3_min_duration(prompt_beat, output_language))
    if video_backend and beat.get("take"):
        config.duration = int(beat["take"]["seconds"])  # every segment of a take has this length
    inputs_hash = _seedance2_prompt_inputs_hash(
        config=config,
        beat=prompt_beat,
        assets=assets,
        language=output_language,
    )
    request_params = {
        "duration": int(config.duration),
        "resolution": config.resolution,
        "ratio": config.ratio,
    }
    if video_backend:
        inputs_hash = f"h3:{inputs_hash}"
        scene_key, scene_text = await _h3_scene_description(store, assets, output_language)
        if scene_text:
            assets = [
                replace(asset, fallback_text=scene_text) if asset.key == scene_key else asset
                for asset in assets
            ]
        if beat.get("take"):
            result = await _generate_take_prompt(
                prompt_beat, assets, config, request_params, composer, output_language
            )
        else:
            result = await generate_h3_prompt(
                mode=config.mode,
                beat=prompt_beat,
                assets=assets,
                text_overlay=config.text_overlay,
                prompt_guidance=config.prompt_guidance,
                prompt_guidance_template_keys=config.prompt_guidance_template_keys,
                duration=config.duration,
                request_params=request_params,
                manual_prompt_reference=reference_prompt,
                composer=composer,
                language=output_language,
            )
    else:
        result = await generate_seedance2_prompt(
            mode=config.mode,
            beat=prompt_beat,
            assets=assets,
            text_overlay=config.text_overlay,
            prompt_guidance=config.prompt_guidance,
            prompt_guidance_template_keys=config.prompt_guidance_template_keys,
            request_params=request_params,
            manual_prompt_reference=reference_prompt,
            composer=composer,
            language=output_language,
        )
    config.final_prompt = mark_seedance2_prompt_references_for_editor(result.prompt)
    config.prompt_source = "generated" if result.used_ai else "fallback"
    config.prompt_fallback_reason = "" if result.used_ai or not video_backend else result.error
    if config.prompt_fallback_reason:
        logger.warning(
            "H3 prompt fell back to the rule-based draft (episode %s beat %s): %s",
            episode,
            beat.get("beat_number"),
            config.prompt_fallback_reason,
        )
    config.prompt_inputs_hash = inputs_hash
    config.prompt_updated_at = datetime.now().isoformat(timespec="seconds")
    saved_json = dump_seedance2_config(config)
    beat["seedance2_config_json"] = saved_json
    await store.update_beat_asset(
        episode_number=episode,
        beat_number=int(beat.get("beat_number") or 0),
        seedance2_config_json=saved_json,
    )
    return saved_json


async def _generate_take_prompt(
    beat: dict[str, Any],
    assets: list[Any],
    config: Any,
    request_params: dict[str, Any],
    composer: Any,
    language: AssetLanguage,
):
    """One prompt per segment of the take, joined into the saved prompt; the references are the same for all."""
    from novelvideo.seedance2_i2v.prompt import Seedance2PromptGeneration

    results = []
    for index in range(len(beat["take"]["segments"])):
        results.append(
            await generate_h3_prompt(
                mode=config.mode,
                beat=segment_beat(beat, index),
                assets=assets,
                text_overlay=config.text_overlay if index == 0 else {},
                prompt_guidance=config.prompt_guidance,
                prompt_guidance_template_keys=config.prompt_guidance_template_keys,
                duration=config.duration,
                request_params=request_params,
                manual_prompt_reference="",
                composer=composer,
                language=language,
            )
        )
    return Seedance2PromptGeneration(
        prompt=SEGMENT_SEPARATOR.join(r.prompt for r in results),
        used_ai=all(r.used_ai for r in results),
        draft_prompt=SEGMENT_SEPARATOR.join(r.draft_prompt for r in results),
        error=next((r.error for r in results if r.error), ""),
    )


def prepare_h3_beat_request(
    *,
    project_dir: str | Path,
    state_dir: str | Path,
    episode: int,
    beat: dict[str, Any],
    next_beat: dict[str, Any] | None,
    prompt: str,
    duration: float,
    ratio: str | None,
    prop_menu: list[Any] | None = None,
) -> dict[str, Any]:
    """Prompt, ordered references and saved config for one MiniMax H3 render.

    Rebuilds the asset list exactly as ``generate_seedance2_prompt_for_panel`` did, so the
    ``<Picture N>``/``<Audio N>`` labels in the prompt match the references sent.
    """
    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    if config.mode not in H3_SUPPORTED_MODES:
        raise ValueError("MiniMax H3 至少需要一张参考图且不支持尾帧，请改用首帧模式或多参模式")
    final_prompt = str(config.final_prompt or prompt or "").strip()
    if not final_prompt:
        beat_num = int(beat.get("beat_number") or 0)
        prefix = f"Beat {beat_num} " if beat_num else ""
        raise ValueError(f"{prefix}缺少视频提示词，请先生成或填写视频提示词")
    assets = build_seedance2_project_assets(
        project_output=Path(project_dir),
        episode=episode,
        beat=beat,
        mode=config.mode,
        state_dir=state_dir,
        next_beat=next_beat,
        prop_menu=prop_menu,
        include_render=not config.h3_assets_only,
        include_scene_reverse=not _is_multishot(beat),
    )
    assets = _limit_take_assets(assets, beat)
    _append_seedance2_user_reference_assets(assets, config)
    if review_h3_prompt(final_prompt, assets):
        raise ValueError("H3 提示词引用了不会发送的参考素材，请重新生成或修改提示词")
    images, audios = select_h3_reference_assets(assets, final_prompt)
    if not images:
        raise ValueError("MiniMax H3 需要至少一张参考图")
    config.final_prompt = final_prompt
    take = beat.get("take")
    if take:
        config.duration = int(take["seconds"])
    else:
        config.duration = min(
            max(
                int(math.ceil(float(config.duration or duration or H3_MIN_SECONDS))),
                h3_min_duration(beat, project_asset_language(state_dir)),
            ),
            H3_MAX_SECONDS,
        )
    chosen_ratio = str(ratio or config.ratio or "").strip()
    config.ratio = chosen_ratio if chosen_ratio in H3_RATIO_OPTIONS else "16:9"
    segments: list[dict[str, Any]] = []
    if _is_multishot(beat):
        prompts = [p.strip() for p in re.split(r"(?m)^---\s*$", final_prompt) if p.strip()]
        if len(prompts) != len(take["segments"]):
            raise ValueError(
                f"The take has {len(take['segments'])} segments but the saved prompt has {len(prompts)}: generate the prompt again"
            )
        if len(images) > MULTISHOT_MAX_REFERENCES:
            raise ValueError(f"A multishot take sends at most {MULTISHOT_MAX_REFERENCES} reference pictures")
        segments = [{"prompt": p, "seconds": config.duration} for p in prompts]
    return {
        "prompt": final_prompt,
        "segments": segments,
        "duration": config.duration,
        "ratio": config.ratio,
        "references": [
            {"type": asset.media_type, "path": str(asset.path), "role": h3_reference_label(asset.reference_label)}
            for asset in (*images, *audios)
        ],
        "config_json": dump_seedance2_config(config),
    }


async def save_seedance2_uploaded_asset(
    *,
    store: Any,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    filename: str,
    content: bytes,
    content_type: str = "",
) -> Path | None:
    media_kind = _seedance2_uploaded_media_kind(filename, content_type)
    if not media_kind or not content:
        return None
    beat_num = int(beat.get("beat_number") or 0)
    resource_key = seedance2_asset_resource_key(
        project_dir=project_dir,
        episode=episode,
        beat_number=beat_num,
    )

    async def finalize(prepared: tuple[Path, int, str] | None) -> Path | None:
        if prepared is None:
            return None
        target, beat_num, saved_json = prepared
        await store.update_beat_asset(
            episode_number=episode,
            beat_number=beat_num,
            seedance2_config_json=saved_json,
        )
        beat["seedance2_config_json"] = saved_json
        return target

    async with voice_resource_lock(resource_key):
        return await run_voice_media_operation(
            _prepare_seedance2_uploaded_asset,
            episode=episode,
            beat=beat,
            project_dir=project_dir,
            filename=filename,
            content=content,
            content_type=content_type,
            worker_limiter=_seedance2_asset_limiter(),
            finalize=finalize,
        )


async def save_seedance2_uploaded_file(
    *,
    store: Any,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    filename: str,
    upload_stream: Any,
    content_type: str = "",
) -> Path | None:
    """Read and publish an upload in one bounded voice-worker transaction."""

    beat_num = int(beat.get("beat_number") or 0)
    resource_key = seedance2_asset_resource_key(
        project_dir=project_dir,
        episode=episode,
        beat_number=beat_num,
    )

    async def finalize(prepared: tuple[Path, int, str] | None) -> Path | None:
        if prepared is None:
            return None
        target, prepared_beat_num, saved_json = prepared
        await store.update_beat_asset(
            episode_number=episode,
            beat_number=prepared_beat_num,
            seedance2_config_json=saved_json,
        )
        beat["seedance2_config_json"] = saved_json
        return target

    async with voice_resource_lock(resource_key):
        return await run_voice_media_operation(
            _read_and_prepare_seedance2_uploaded_asset,
            upload_stream=upload_stream,
            episode=episode,
            beat=beat,
            project_dir=project_dir,
            filename=filename,
            content_type=content_type,
            worker_limiter=_seedance2_asset_limiter(),
            finalize=finalize,
        )


def _read_and_prepare_seedance2_uploaded_asset(
    *,
    upload_stream: Any,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    filename: str,
    content_type: str,
) -> tuple[Path, int, str] | None:
    return _prepare_seedance2_uploaded_asset(
        episode=episode,
        beat=beat,
        project_dir=project_dir,
        filename=filename,
        content=upload_stream.read(),
        content_type=content_type,
    )


def _prepare_seedance2_uploaded_asset(
    *,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    filename: str,
    content: bytes,
    content_type: str,
) -> tuple[Path, int, str] | None:
    """Publish an upload and prepare its metadata entirely in a voice worker."""

    media_kind = _seedance2_uploaded_media_kind(filename, content_type)
    if not media_kind or not content:
        return None

    beat_num = int(beat.get("beat_number") or 0)
    upload_dir = (
        Path(project_dir)
        / "seedance2_uploads"
        / f"ep{episode:03d}"
        / f"beat_{beat_num:02d}"
        / media_kind
    )
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = _next_available_upload_path(upload_dir, filename)

    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    path_value = str(target)
    if media_kind == "images":
        config.reference_image_paths = _unique_paths(
            list(config.reference_image_paths) + [path_value]
        )
    else:
        config.reference_audio_paths = _unique_paths(
            list(config.reference_audio_paths) + [path_value]
        )

    saved_json = dump_seedance2_config(config)
    target.write_bytes(bytes(content))
    return target, beat_num, saved_json


async def crop_seedance2_asset_to_reference(
    *,
    store: Any,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    asset_key: str,
    source_path: str | Path,
    crop_data: dict[str, Any],
) -> Path | None:
    beat_num = int(beat.get("beat_number") or 0)
    resource_key = seedance2_asset_resource_key(
        project_dir=project_dir,
        episode=episode,
        beat_number=beat_num,
    )

    async def finalize(
        prepared: tuple[Path | None, str | None]
    ) -> Path | None:
        output_path, saved_json = prepared
        if output_path is None:
            return None
        if saved_json is not None:
            await store.update_beat_asset(
                episode_number=episode,
                beat_number=beat_num,
                seedance2_config_json=saved_json,
            )
            beat["seedance2_config_json"] = saved_json
        return output_path

    async with voice_resource_lock(resource_key):
        return await run_voice_media_operation(
            _prepare_cropped_seedance2_asset,
            episode=episode,
            beat=beat,
            project_dir=project_dir,
            asset_key=asset_key,
            source_path=source_path,
            crop_data=crop_data,
            worker_limiter=_seedance2_asset_limiter(),
            finalize=finalize,
        )


def _prepare_cropped_seedance2_asset(
    *,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    asset_key: str,
    source_path: str | Path,
    crop_data: dict[str, Any],
) -> tuple[Path | None, str | None]:
    source = Path(source_path)
    if not source.exists():
        return None, None
    width = int(crop_data.get("width") or 0)
    height = int(crop_data.get("height") or 0)
    if width <= 0 or height <= 0:
        return None, None

    beat_num = int(beat.get("beat_number") or 0)
    target = str(crop_data.get("target") or "reference_image")
    if target in {"first_frame", "last_frame"}:
        paths = PathResolver(project_dir, episode)
        output_path = paths.video_input_frame(beat_num, slot=target)
        saved_json = None
    else:
        output_path = (
            Path(project_dir)
            / "seedance2_crops"
            / f"ep{episode:03d}"
            / f"beat_{beat_num:02d}"
            / f"{_seedance2_safe_asset_key(str(asset_key or 'asset'))}.png"
        )
        config = parse_seedance2_config(beat.get("seedance2_config_json"))
        config.reference_image_paths = _unique_paths(
            list(config.reference_image_paths) + [str(output_path)]
        )
        saved_json = dump_seedance2_config(config)

    _crop_image_to_path_sync(
        source,
        x=int(crop_data.get("x") or 0),
        y=int(crop_data.get("y") or 0),
        width=width,
        height=height,
        output_path=output_path,
    )
    if validate_seedance2_reference_image(output_path):
        return None, None
    if target in {"first_frame", "last_frame"}:
        paths.write_video_input_frame_meta(beat_num, slot=target, source_path=source)
    return output_path, saved_json


def _project_relative_path(project_dir: Path, path: Path) -> str:
    try:
        return path.relative_to(project_dir).as_posix()
    except ValueError:
        return str(path)


def _archive_narrator_voice_siblings(target: Path) -> None:
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    for ext in VOICE_SAMPLE_EXTENSIONS:
        sibling = target.with_suffix(ext)
        if sibling.exists():
            sibling.replace(sibling.with_name(f"{sibling.stem}_{stamp}{sibling.suffix}"))


def _resolve_project_audio_source(project_dir: Path, source_path: str | Path) -> Path:
    root = Path(project_dir).resolve()
    raw_path = Path(source_path)
    source = raw_path if raw_path.is_absolute() else root / raw_path
    source = source.resolve()
    try:
        source.relative_to(root)
    except ValueError as exc:
        raise ValueError("请选择项目内有效的音频文件") from exc
    if not source.exists() or not source.is_file() or source.suffix.lower() not in VOICE_SAMPLE_EXTENSIONS:
        raise ValueError("请选择项目内有效的音频文件")
    return source


async def trim_seedance2_audio_to_reference(
    *,
    store: Any,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    asset_key: str,
    source_path: str | Path,
    start_seconds: float = 0.0,
    duration_seconds: float = 4.0,
) -> Path | None:
    beat_num = int(beat.get("beat_number") or 0)
    if str(asset_key or "").strip() == "voice:narrator":
        resource_key = narrator_voice_resource_key(
            project_dir=project_dir,
            state_dir=str(getattr(store, "state_dir", "") or ""),
        )
    else:
        resource_key = seedance2_asset_resource_key(
            project_dir=project_dir,
            episode=episode,
            beat_number=beat_num,
        )

    async def finalize(prepared: tuple[Path, int | None, str | None]) -> Path:
        target, beat_num, saved_json = prepared
        if beat_num is not None and saved_json is not None:
            await store.update_beat_asset(
                episode_number=episode,
                beat_number=beat_num,
                seedance2_config_json=saved_json,
            )
            beat["seedance2_config_json"] = saved_json
        return target

    async with voice_resource_lock(resource_key):
        return await run_voice_media_operation(
            _prepare_trimmed_seedance2_audio,
            store=store,
            episode=episode,
            beat=beat,
            project_dir=project_dir,
            asset_key=asset_key,
            source_path=source_path,
            start_seconds=start_seconds,
            duration_seconds=duration_seconds,
            finalize=finalize,
        )


def _prepare_trimmed_seedance2_audio(
    *,
    store: Any,
    episode: int,
    beat: dict[str, Any],
    project_dir: Path,
    asset_key: str,
    source_path: str | Path,
    start_seconds: float,
    duration_seconds: float,
) -> tuple[Path, int | None, str | None]:
    """Read, trim, publish, and prepare config in one bounded worker."""

    source = _resolve_project_audio_source(Path(project_dir), source_path)
    content, _filename = trim_voice_sample_content(
        source.read_bytes(),
        filename=source.name,
        start_seconds=start_seconds,
        duration_seconds=duration_seconds,
    )

    if str(asset_key or "").strip() == "voice:narrator":
        state_dir = str(getattr(store, "state_dir", "") or "")
        if not state_dir:
            raise ValueError("项目 state_dir 未解析，无法保存解说声线")
        target = Path(project_dir) / "assets" / "narrator" / "voice.mp3"
        target.parent.mkdir(parents=True, exist_ok=True)
        _archive_narrator_voice_siblings(target)
        target.write_bytes(content)
        set_narrator_reference_audio_in_state_dir(
            state_dir,
            relative_path=_project_relative_path(Path(project_dir), target),
            sha256=voice_content_sha256(content),
        )
        return target, None, None

    beat_num = int(beat.get("beat_number") or 0)
    output_path = (
        Path(project_dir)
        / "seedance2_crops"
        / f"ep{episode:03d}"
        / f"beat_{beat_num:02d}"
        / f"{_seedance2_safe_asset_key(str(asset_key or 'audio'))}_trimmed.mp3"
    )

    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    config.reference_audio_paths = _unique_paths(
        list(config.reference_audio_paths) + [str(output_path)]
    )
    saved_json = dump_seedance2_config(config)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(content)
    return output_path, beat_num, saved_json


async def remove_seedance2_uploaded_asset(
    *,
    store: Any,
    episode: int,
    beat: dict[str, Any],
    media_kind: str,
    path: str,
    project_dir: Path | None = None,
) -> bool:
    beat_num = int(beat.get("beat_number") or 0)
    root = _seedance2_asset_project_dir(
        project_dir=project_dir,
        store=store,
        asset_path=path,
    )
    resource_key = seedance2_asset_resource_key(
        project_dir=root,
        episode=episode,
        beat_number=beat_num,
    )

    async def finalize(prepared: tuple[bool, str | None]) -> bool:
        removed, saved_json = prepared
        if not removed or saved_json is None:
            return False
        await store.update_beat_asset(
            episode_number=episode,
            beat_number=beat_num,
            seedance2_config_json=saved_json,
        )
        beat["seedance2_config_json"] = saved_json
        return True

    async with voice_resource_lock(resource_key):
        return await run_voice_media_operation(
            _prepare_removed_seedance2_asset,
            beat=beat,
            media_kind=media_kind,
            path=path,
            worker_limiter=metadata_io_limiter(),
            finalize=finalize,
        )


def _prepare_removed_seedance2_asset(
    *, beat: dict[str, Any], media_kind: str, path: str
) -> tuple[bool, str | None]:
    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    paths = config.reference_image_paths if media_kind == "images" else config.reference_audio_paths
    path_value = str(path)
    if path_value not in paths:
        return False, None
    paths[:] = [existing for existing in paths if existing != path_value]
    _seedance2_unlink_user_reference_file(path_value)
    return True, dump_seedance2_config(config)


def _seedance2_asset_project_dir(
    *, project_dir: Path | None, store: Any, asset_path: str | Path
) -> Path:
    if project_dir is not None:
        return Path(project_dir)
    stored_project_dir = str(getattr(store, "project_dir", "") or "")
    if stored_project_dir:
        return Path(stored_project_dir)
    candidate = Path(asset_path)
    for parent in candidate.parents:
        if parent.name in {"seedance2_uploads", "seedance2_crops"}:
            return parent.parent
    return candidate.parent


def _seedance2_panel_project_dir(
    *,
    project_dir: Path | None,
    store: Any,
    fallback: str | Path | None = None,
) -> Path:
    """Resolve the canonical project root used by all per-beat asset writers."""

    if project_dir is not None:
        return Path(project_dir)
    stored_project_dir = str(getattr(store, "project_dir", "") or "")
    if stored_project_dir:
        return Path(stored_project_dir)
    if fallback is not None:
        return Path(fallback)
    return Path(".")


def build_seedance2_video_panel_state(
    *,
    project_dir: Path,
    episode: int,
    beat: dict[str, Any],
    state_dir: str | Path,
    next_beat: dict[str, Any] | None = None,
    characters: list[Any] | None = None,
    prop_menu: list[Any] | None = None,
    language: AssetLanguage | None = None,
    assets_only: bool = False,
) -> Seedance2VideoPanelState:
    config = parse_seedance2_config(beat.get("seedance2_config_json"))
    duration_floor = _seedance2_duration_floor(
        project_dir=project_dir,
        episode=episode,
        beat=beat,
    )
    duration = max(int(config.duration or 4), duration_floor)
    if beat.get("take"):
        duration = duration_floor = int(beat["take"]["seconds"])
    assets = build_seedance2_project_assets(
        project_output=project_dir,
        episode=episode,
        beat=beat,
        mode=Seedance2I2VMode.MULTIMODAL_REFERENCE if assets_only else config.mode,
        next_beat=next_beat,
        characters=characters,
        prop_menu=prop_menu,
        state_dir=state_dir,
        include_render=not assets_only,
        include_scene_reverse=assets_only and not _is_multishot(beat),
    )
    assets = _limit_take_assets(assets, beat)
    _append_seedance2_user_reference_assets(assets, config)
    prompt_source = config.prompt_source or "saved"
    final_prompt = config.final_prompt
    initial_prompt = _seedance2_initial_prompt(beat)
    output_language = language or project_asset_language(state_dir)
    if not final_prompt and initial_prompt:
        final_prompt = _seedance2_default_prompt(
            beat=_beat_with_seedance2_initial_prompt(beat, initial_prompt),
            config=config,
            assets=assets,
            text_overlay=config.text_overlay,
            language=output_language,
        )
        prompt_source = "fallback"
    assets = apply_prompt_audio_selection(assets, final_prompt)
    current_prompt_inputs_hash = _seedance2_prompt_inputs_hash(
        config=config,
        beat=beat,
        assets=assets,
        language=output_language,
    )
    return Seedance2VideoPanelState(
        mode=config.mode.value,
        duration=duration,
        duration_floor=duration_floor,
        resolution=config.resolution,
        ratio=config.ratio,
        generate_audio=config.generate_audio,
        return_last_frame=config.return_last_frame,
        human_review=config.human_review,
        prompt_guidance=config.prompt_guidance,
        final_prompt=final_prompt,
        prompt_source=prompt_source,
        text_overlay=dict(config.text_overlay or {}),
        assets=assets,
        storyboard_context=_seedance2_storyboard_context(beat),
        prompt_inputs_hash=config.prompt_inputs_hash,
        current_prompt_inputs_hash=current_prompt_inputs_hash,
        prompt_status=_seedance2_prompt_status(config, current_prompt_inputs_hash),
    )


def mark_seedance2_prompt_references_for_editor(prompt: str) -> str:
    text = str(prompt or "")
    text = re.sub(r"@@+(图片|音频)\s*(\d+)", r"@\1\2", text)
    text = re.sub(r"@?(图片|音频)\s+(\d+)", r"@\1\2", text)
    text = re.sub(r"(?<!@)(图片|音频)(\d+)", r"@\1\2", text)
    return text


def _unique_paths(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _sync_seedance2_asset_paths(
    *,
    config: Any,
    project_dir: Path,
    episode: int,
    beat: dict[str, Any],
    state_dir: str | Path,
    next_beat: dict[str, Any] | None = None,
    prop_menu: list[Any] | None = None,
) -> None:
    assets = build_seedance2_project_assets(
        project_output=Path(project_dir),
        episode=episode,
        beat=beat,
        mode=config.mode,
        state_dir=state_dir,
        next_beat=next_beat,
        prop_menu=prop_menu,
    )
    _append_seedance2_user_reference_assets(assets, config)
    assets = apply_prompt_audio_selection(assets, str(config.final_prompt or ""))
    auto_images = selected_reference_paths(assets, "reference_images")
    auto_audios = selected_reference_paths(assets, "reference_audios")
    extra_images = [path for path in config.reference_image_paths if path not in auto_images]
    extra_audios: list[str] = []
    config.reference_image_paths = _unique_paths(auto_images + extra_images)
    config.reference_audio_paths = _unique_paths(auto_audios + extra_audios)


def _seedance2_user_reference_paths(
    config_paths: list[str],
    auto_paths: set[str],
) -> list[str]:
    return [
        str(path)
        for path in config_paths
        if str(path or "").strip() and str(path) not in auto_paths
    ]


def _append_seedance2_user_reference_assets(
    assets: list[Seedance2ResolvedAsset],
    config: Any,
) -> None:
    auto_image_paths = {
        str(asset.path)
        for asset in assets
        if asset.selected and asset.request_field == "reference_images"
    }
    auto_audio_paths = {
        str(asset.path)
        for asset in assets
        if asset.selected and asset.request_field == "reference_audios"
    }
    image_count = sum(
        1 for asset in assets if asset.selected and asset.request_field == "reference_images"
    )
    audio_count = sum(
        1 for asset in assets if asset.selected and asset.request_field == "reference_audios"
    )
    for path in _seedance2_user_reference_paths(
        list(config.reference_image_paths),
        auto_image_paths,
    ):
        image_count += 1
        item_path = Path(path)
        validation_error = (
            validate_seedance2_reference_image(item_path) if item_path.exists() else ""
        )
        assets.append(
            Seedance2ResolvedAsset(
                key=f"user_image:{path}",
                label=item_path.name,
                media_type="image",
                path=item_path,
                exists=item_path.exists(),
                selected=item_path.exists() and not validation_error,
                request_field="reference_images",
                reference_label=f"图片{image_count}",
                validation_error=validation_error,
            )
        )
    for path in _seedance2_user_reference_paths(
        list(config.reference_audio_paths),
        auto_audio_paths,
    ):
        audio_count += 1
        item_path = Path(path)
        assets.append(
            Seedance2ResolvedAsset(
                key=f"user_audio:{path}",
                label=item_path.name,
                media_type="audio",
                path=item_path,
                exists=item_path.exists(),
                selected=item_path.exists(),
                request_field="reference_audios",
                reference_label=f"音频{audio_count}",
            )
        )


def _seedance2_default_prompt(
    *,
    beat: dict[str, Any],
    config: Any,
    assets: list[Seedance2ResolvedAsset],
    text_overlay: dict[str, Any],
    language: AssetLanguage = DEFAULT_ASSET_LANGUAGE,
) -> str:
    return build_seedance2_prompt_draft(
        mode=config.mode,
        beat=beat,
        assets=assets,
        text_overlay=text_overlay,
        prompt_guidance=config.prompt_guidance,
        prompt_guidance_template_keys=config.prompt_guidance_template_keys,
        language=language,
    )


def _seedance2_initial_prompt(beat: dict[str, Any]) -> str:
    return str(beat.get("video_prompt") or beat.get("keyframe_prompt") or "").strip()


def _beat_with_seedance2_initial_prompt(
    beat: dict[str, Any],
    initial_prompt: str,
) -> dict[str, Any]:
    if not initial_prompt:
        return beat
    updated = dict(beat)
    if not str(updated.get("video_prompt") or updated.get("keyframe_prompt") or "").strip():
        updated["video_prompt"] = initial_prompt
    return updated


def _seedance2_uploaded_media_kind(filename: str, content_type: str) -> str | None:
    name = str(filename or "").lower()
    mime = str(content_type or "").lower()
    if mime.startswith("image/"):
        return "images"
    if mime.startswith("audio/"):
        return "audios"
    if name.endswith((".png", ".jpg", ".jpeg", ".webp")):
        return "images"
    if name.endswith((".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")):
        return "audios"
    return None


def _safe_upload_name(filename: str, default: str = "seedance2_asset") -> str:
    name = Path(str(filename or default)).name.strip()
    return name or default


def _next_available_upload_path(upload_dir: Path, filename: str) -> Path:
    target = upload_dir / _safe_upload_name(filename)
    if not target.exists():
        return target
    for index in range(1, 1000):
        candidate = target.with_name(f"{target.stem}_{index}{target.suffix}")
        if not candidate.exists():
            return candidate
    return target.with_name(f"{target.stem}_latest{target.suffix}")


def _seedance2_safe_asset_key(asset_key: str) -> str:
    return (
        "".join(
            char if char.isalnum() or char in {"_", ".", "-"} else "_" for char in asset_key
        ).strip(".")
        or "asset"
    )


def _seedance2_unlink_user_reference_file(path: str | Path) -> bool:
    text = str(path or "").strip()
    if not text or text.startswith(("http://", "https://")):
        return False
    file_path = Path(text)
    if not file_path.exists() or not file_path.is_file():
        return False
    if "seedance2_uploads" not in file_path.parts and "seedance2_crops" not in file_path.parts:
        return False
    try:
        file_path.unlink()
    except OSError:
        return False
    return True


def _seedance2_prompt_inputs_hash(
    *,
    config: Any,
    beat: dict[str, Any],
    assets: list[Seedance2ResolvedAsset],
    language: AssetLanguage = DEFAULT_ASSET_LANGUAGE,
) -> str:
    return compute_seedance2_prompt_inputs_hash(
        mode=config.mode,
        beat=beat,
        assets=assets,
        text_overlay=config.text_overlay,
        prompt_guidance=config.prompt_guidance,
        prompt_guidance_template_keys=config.prompt_guidance_template_keys,
        language=language,
    )


def seedance2_prompt_inputs_stale(saved_hash: str, current_hash: str) -> bool:
    """Whether the inputs changed since the prompt was generated.

    An H3 prompt stores its hash with an ``h3:`` prefix that marks the backend; the status
    side computes the plain hash, so the prefix is dropped before comparing.
    """

    saved = str(saved_hash or "").removeprefix("h3:")
    return bool(saved) and saved != current_hash


def _seedance2_prompt_status(config: Any, current_hash: str) -> str:
    if not str(config.final_prompt or "").strip():
        return "未生成"
    if str(config.prompt_source or "") in {"manual", "edited"}:
        return "已手动编辑"
    if seedance2_prompt_inputs_stale(config.prompt_inputs_hash, current_hash):
        return "Prompt 已过期"
    if config.prompt_source == "generated":
        return "AI 生成"
    if config.prompt_source == "fallback":
        return "规则草稿"
    return "旧提示词"


def _seedance2_storyboard_context(beat: dict[str, Any]) -> list[tuple[str, str]]:
    spoken_text = ""
    if normalize_seedance2_audio_type(beat) in {"narration", "dialogue"}:
        spoken_text = str(
            beat.get("narration_segment") or beat.get("dialogue") or beat.get("narration") or ""
        ).strip()
    rows = [
        (
            "分镜概要",
            str(beat.get("synopsis") or beat.get("visual_description") or "").strip(),
        ),
        (
            "旧视频提示词",
            str(beat.get("video_prompt") or beat.get("keyframe_prompt") or "").strip(),
        ),
        ("旁白/对话", spoken_text),
    ]
    return [(label, value) for label, value in rows if value]


def _seedance2_duration_floor(*, project_dir: Path, episode: int, beat: dict[str, Any]) -> int:
    beat_num = int(beat.get("beat_number") or 0)
    audio_duration = None
    audio_path = project_dir / "audio" / f"ep{episode:03d}" / f"beat_{beat_num:02d}.mp3"
    if normalize_seedance2_audio_type(beat) in {"narration", "dialogue"} and audio_path.exists():
        try:
            audio_duration = get_audio_duration(str(audio_path))
        except Exception:
            audio_duration = None
    floor = resolve_target_video_duration(beat, audio_duration)
    try:
        return max(4, int(math.ceil(float(floor))))
    except (TypeError, ValueError):
        return 4


__all__ = [
    "SEEDANCE2_PROMPT_GUIDANCE_TEMPLATES",
    "Seedance2VideoPanelState",
    "append_seedance2_prompt_guidance_template",
    "build_seedance2_video_panel_state",
    "crop_seedance2_asset_to_reference",
    "generate_seedance2_prompt_for_panel",
    "mark_seedance2_prompt_references_for_editor",
    "remove_seedance2_uploaded_asset",
    "save_seedance2_uploaded_asset",
    "save_seedance2_video_panel_config",
    "trim_seedance2_audio_to_reference",
]
