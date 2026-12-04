"""剧本生成与 Beat 编辑端点。

2.0 主线以 SQLite/Cognee 为唯一脚本状态源；不再读写 scripts/epXXX_script.json。
"""

import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

logger = logging.getLogger("novelvideo.api.scripts")

from novelvideo.api.auth import get_api_user
from novelvideo.api.deps import (
    make_cognee_store,
    make_cognee_store_for_context,
    make_sqlite_store_for_context,
    make_sqlite_store,
    resolve_project_scope,
)
from novelvideo.api.schemas import (
    BeatUpdate,
    BeatVideoPromptGenerateRequest,
    Seedance2PromptGenerateRequest,
    ScriptGenerateRequest,
    ScriptSaveRequest,
)
from novelvideo.models import sync_beat_asset_refs
from novelvideo.ports import get_task_backend, get_usage_meter
from novelvideo.task_identity import project_task_state_key
from novelvideo.utils.source_language import store_asset_language
from novelvideo.video_prompt_prerequisite import (
    VideoPromptPrerequisiteError,
    video_prompt_prerequisite_response,
)

router = APIRouter()

SEEDANCE2_PROMPT_FEATURE_KEY = "mainline.seedance2_prompt"
SEEDANCE2_PROMPT_TASK_TYPE = "seedance2_prompt"
H3_PROMPT_FEATURE_KEY = "mainline.h3_prompt"
MODEL_CALL_CREDIT_POLICY_FEATURE_INCLUDED = "feature_included"


def _requester_user_id_for_billing(resolved: Any, user: dict) -> str:
    ctx = getattr(resolved, "ctx", None)
    return str(
        getattr(ctx, "requester_user_id", "")
        or user.get("id")
        or user.get("user_id")
        or user.get("username")
        or ""
    )


async def _audio_duration_seconds(output_dir: str | Path, episode: int, beat_num: int):
    """Duration of one beat's audio, or ``None`` if there isn't one to report.

    ``None`` already means "no duration for this beat" here (the file may simply
    not have been generated yet), so a probe that fails or times out reports the
    same thing rather than failing the whole beat list. On network storage an
    unreadable file is a routine condition, not a request-level error.
    """
    from novelvideo.utils.media_io import get_audio_duration_async
    from novelvideo.utils.path_resolver import PathResolver

    audio_path = PathResolver(str(output_dir), episode).audio(beat_num)
    if not audio_path.exists():
        return None
    try:
        return await get_audio_duration_async(str(audio_path))
    except Exception:
        return None


def _first_existing_path(*paths: Path) -> str:
    for path in paths:
        if path.exists():
            return str(path)
    return ""


def _require_beat_video_prompt_prerequisites(
    *,
    output_dir: str | Path,
    episode: int,
    beat: dict[str, Any],
    next_beat: dict[str, Any] | None,
    field: str,
) -> None:
    from novelvideo.utils.path_resolver import PathResolver

    paths = PathResolver(str(output_dir), episode)
    beat_num = int(beat.get("beat_number") or 0)
    if field == "keyframe_prompt":
        current_path = _first_existing_path(paths.frame(beat_num), paths.sketch(beat_num))
        if not current_path:
            raise VideoPromptPrerequisiteError(
                f"Beat {beat_num} 缺少首帧或草图，请先生成预览或草图"
            )
        next_beat_num = int((next_beat or {}).get("beat_number") or beat_num + 1)
        next_path = _first_existing_path(
            paths.frame(next_beat_num), paths.sketch(next_beat_num)
        )
        if not next_path:
            raise VideoPromptPrerequisiteError(
                f"Beat {next_beat_num} 缺少首帧或草图，请先生成预览或草图"
            )
        return

    current_path = _first_existing_path(paths.sketch(beat_num), paths.frame(beat_num))
    if not current_path:
        raise VideoPromptPrerequisiteError(
            f"Beat {beat_num} 缺少草图或首帧，请先生成草图或预览"
        )


async def _generate_single_beat_video_prompt(
    *,
    store: Any | None = None,
    output_dir: str | Path,
    project_name: str = "",
    episode: int,
    beat: dict[str, Any],
    all_beats: list[dict[str, Any]] | None = None,
    prev_beat: dict[str, Any] | None = None,
    next_beat: dict[str, Any] | None = None,
    language: str = "en",
) -> str:
    """为 1.x 首帧视频模式生成单 Beat SuperPower 运动提示词。"""
    from novelvideo.agents.global_video_optimizer import (
        _build_color_appearance_map,
        get_global_video_optimizer,
    )
    from novelvideo.utils.path_resolver import PathResolver

    beat_num = int(beat.get("beat_number") or 0)
    paths = PathResolver(str(output_dir), episode)
    sketch_image_path = _first_existing_path(paths.sketch(beat_num), paths.frame(beat_num))
    if not sketch_image_path:
        raise VideoPromptPrerequisiteError(
            f"Beat {beat_num} 缺少草图或首帧，请先生成草图或预览"
        )

    beats = list(all_beats or [beat])
    characters = []
    if store is not None and hasattr(store, "get_all_characters"):
        characters = [
            c.model_dump() if hasattr(c, "model_dump") else dict(c)
            for c in (store.get_all_characters() or [])
        ]

    character_color_map = _build_color_appearance_map(
        beats,
        characters,
        str(output_dir),
        project_name,
        episode=episode,
        cognee_store=store,
    )
    result = await get_global_video_optimizer().optimize_single_beat(
        beat=beat,
        sketch_image_path=sketch_image_path,
        character_color_map=character_color_map,
        language=language,
        prev_beat=prev_beat,
        next_beat=next_beat,
        prev_prompt=None,
        total_beats=len(beats),
    )
    return str(result.get("prompt") or "").strip()


async def _generate_single_beat_keyframe_prompt(
    *,
    output_dir: str | Path,
    episode: int,
    beat: dict[str, Any],
    next_beat: dict[str, Any],
    language: str = "en",
) -> str:
    """为 1.x 首尾帧模式生成单 Beat 过渡提示词。"""
    from novelvideo.agents.keyframe_prompt_builder import get_keyframe_prompt_builder
    from novelvideo.models import format_beat_narration
    from novelvideo.utils.path_resolver import PathResolver

    beat_num = int(beat.get("beat_number") or 0)
    next_beat_num = int(next_beat.get("beat_number") or beat_num + 1)
    paths = PathResolver(str(output_dir), episode)
    first_frame_path = _first_existing_path(paths.frame(beat_num), paths.sketch(beat_num))
    last_frame_path = _first_existing_path(
        paths.frame(next_beat_num), paths.sketch(next_beat_num)
    )
    if not first_frame_path:
        raise VideoPromptPrerequisiteError(
            f"Beat {beat_num} 缺少首帧或草图，请先生成预览或草图"
        )
    if not last_frame_path:
        raise VideoPromptPrerequisiteError(
            f"Beat {next_beat_num} 缺少首帧或草图，请先生成预览或草图"
        )

    audio_type = str(beat.get("audio_type") or "narration")
    narration = str(beat.get("narration_segment") or "")
    next_narration = str(next_beat.get("narration_segment") or "")
    speaker = str(beat.get("speaker") or "")
    narration_text = format_beat_narration(audio_type, speaker, narration, language)

    return await get_keyframe_prompt_builder().build(
        first_frame_path=first_frame_path,
        last_frame_path=last_frame_path,
        narration=narration_text,
        next_narration=next_narration,
        language=language,
        visual_description=str(beat.get("visual_description") or ""),
        next_visual_description=str(next_beat.get("visual_description") or ""),
        audio_type=audio_type,
        dialogue_line=narration if audio_type == "dialogue" else "",
        allow_fallback=False,
    )


async def _resolve_beat_video_prompt_target(
    *,
    store: Any,
    episode_num: int,
    beat_num: int,
) -> tuple[dict[str, Any], dict[str, Any] | None, str]:
    script_data = await store.get_script_as_dict(episode_num)
    if not script_data:
        raise LookupError("Script not found")

    beats = list(script_data.get("beats") or [])
    target = next((beat for beat in beats if int(beat.get("beat_number") or 0) == beat_num), None)
    if target is None:
        raise LookupError(f"Beat {beat_num} not found")

    video_mode = str(target.get("video_mode") or "first_frame")
    next_beat = next(
        (beat for beat in beats if int(beat.get("beat_number") or 0) == beat_num + 1),
        None,
    )
    field = "keyframe_prompt" if video_mode == "keyframe" else "video_prompt"
    if field == "keyframe_prompt" and next_beat is None:
        raise ValueError("这是最后一个 Beat，无法生成首尾帧过渡提示词")
    return target, next_beat, field


async def _generate_and_save_beat_video_prompt(
    *,
    store: Any,
    output_dir: str | Path,
    project_name: str = "",
    episode_num: int,
    beat_num: int,
    language: str,
) -> dict[str, Any]:
    script_data = await store.get_script_as_dict(episode_num)
    if not script_data:
        raise LookupError("Script not found")

    beats = list(script_data.get("beats") or [])
    target, next_beat, field = await _resolve_beat_video_prompt_target(
        store=store,
        episode_num=episode_num,
        beat_num=beat_num,
    )
    prev_beat = next(
        (beat for beat in beats if int(beat.get("beat_number") or 0) == beat_num - 1),
        None,
    )

    if field == "keyframe_prompt":
        prompt = await _generate_single_beat_keyframe_prompt(
            output_dir=output_dir,
            episode=episode_num,
            beat=target,
            next_beat=next_beat,
            language=language,
        )
    else:
        prompt = await _generate_single_beat_video_prompt(
            store=store,
            output_dir=output_dir,
            project_name=project_name,
            episode=episode_num,
            beat=target,
            all_beats=beats,
            prev_beat=prev_beat,
            next_beat=next_beat,
            language=language,
        )

    target[field] = prompt
    sync_beat_asset_refs(target)
    saved = await store.update_beat_asset(
        episode_number=episode_num,
        beat_number=beat_num,
        **{field: prompt},
    )
    if not saved:
        raise RuntimeError(f"Beat {beat_num} was not updated")

    return {
        "beat": target,
        "field": field,
        "prompt": prompt,
    }


@router.get("/projects/{project}/episodes/{episode_num}/script")
async def get_script(project: str, episode_num: int, user: dict = Depends(get_api_user)):
    """获取指定集数的剧本。"""
    resolved = await resolve_project_scope(project, user, required_role="viewer")

    try:
        store = (
            await make_sqlite_store_for_context(resolved.ctx)
            if resolved.ctx
            else await make_sqlite_store(resolved.username, resolved.project_name)
        )
        script_data = await store.get_script_as_dict(episode_num)
        if script_data:
            return {"ok": True, "data": script_data}
    except Exception as exc:
        logger.exception("从 store 读取剧本失败: episode=%s", episode_num)
        raise HTTPException(status_code=500, detail=f"Script store read failed: {exc}") from exc

    return {"ok": True, "data": None, "message": "Script not generated yet"}


@router.post("/projects/{project}/episodes/{episode_num}/script/generate")
async def generate_script(
    project: str,
    episode_num: int,
    body: ScriptGenerateRequest | None = None,
    user: dict = Depends(get_api_user),
):
    """生成指定集数的剧本。"""
    logger.info("[%s] EP%d generate_script", project, episode_num)
    resolved = await resolve_project_scope(project, user, required_role="editor")
    ctx = resolved.ctx
    username = resolved.username
    project_name = resolved.project_name
    output_dir = resolved.output_dir
    store = (
        await make_sqlite_store_for_context(ctx)
        if ctx
        else await make_sqlite_store(username, project_name)
    )
    episode = store.get_episode(episode_num)
    if not getattr(episode, "identity_ids", None):
        return {
            "ok": False,
            "code": "identity_plan_required",
            "error": f"第 {episode_num} 集尚未规划角色身份，请先规划身份",
        }

    config = {}

    # 启动前清理旧 sketch 展示文件，确保即使任务失败画廊也不展示旧草图
    from novelvideo.utils.path_resolver import PathResolver

    paths = PathResolver(output_dir, episode_num)
    paths.clean_sketches()

    if ctx is not None:
        queued = await get_task_backend().enqueue_project_task(
            ctx,
            product_surface="mainline",
            task_type="script_writer",
            queue_kind="default",
            episode=episode_num,
            payload={"episode": episode_num, "config": config, "output_dir": output_dir},
        )
        return {
            "ok": True,
            "task_type": "script_writer",
            "task_id": queued.task_state.task_id,
            "task_key": project_task_state_key("script_writer", ctx.project_id, episode_num),
            "backend": queued.backend,
            "queue": queued.queue,
            "message": f"第 {episode_num} 集剧本生成任务已进入队列",
        }

    return {"ok": False, "error": "剧本生成需要 project context"}


@router.patch("/projects/{project}/episodes/{episode_num}/beats/{beat_num}")
async def update_beat(
    project: str,
    episode_num: int,
    beat_num: int,
    body: BeatUpdate,
    user: dict = Depends(get_api_user),
):
    """编辑指定 Beat。"""
    resolved = await resolve_project_scope(project, user, required_role="editor")
    logger.info(
        "[%s] EP%d update_beat: beat=%d, fields=%s",
        project,
        episode_num,
        beat_num,
        list(body.model_dump(exclude_none=True).keys()),
    )
    store = (
        await make_sqlite_store_for_context(resolved.ctx)
        if resolved.ctx
        else await make_sqlite_store(resolved.username, resolved.project_name)
    )
    script_data = await store.get_script_as_dict(episode_num)
    if not script_data:
        raise HTTPException(status_code=404, detail="Script not found")
    beats = list(script_data.get("beats") or [])
    target = next((beat for beat in beats if int(beat.get("beat_number") or 0) == beat_num), None)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Beat {beat_num} not found")

    updates = body.model_dump(exclude_none=True)
    for key, value in updates.items():
        target[key] = value
    sync_beat_asset_refs(target)

    try:
        saved = await store.update_beat_asset(
            episode_number=episode_num,
            beat_number=beat_num,
            **{
                k: v
                for k, v in updates.items()
                if k
                in (
                    "narration_segment",
                    "visual_description",
                    "audio_type",
                    "speaker",
                    "detected_identities",
                    "detected_props",
                    "scene_ref",
                    "time_of_day",
                    "video_mode",
                    "video_prompt",
                    "keyframe_prompt",
                    "seedance2_config_json",
                )
            },
        )
        if not saved:
            raise RuntimeError(f"Beat {beat_num} was not updated")
    except Exception as exc:
        logger.exception(
            "Beat 保存失败: episode=%s beat=%s", episode_num, beat_num
        )
        raise HTTPException(status_code=500, detail=f"Beat store update failed: {exc}") from exc

    return {"ok": True, "data": target}


@router.post("/projects/{project}/episodes/{episode_num}/beats/{beat_num}/video-prompt/generate")
async def generate_beat_video_prompt(
    project: str,
    episode_num: int,
    beat_num: int,
    body: BeatVideoPromptGenerateRequest | None = None,
    user: dict = Depends(get_api_user),
):
    """AI 生成 1.x 单个 Beat 的视频提示词并保存。"""
    resolved = await resolve_project_scope(project, user, required_role="editor")
    body = body or BeatVideoPromptGenerateRequest()

    store = (
        await make_sqlite_store_for_context(resolved.ctx)
        if resolved.ctx
        else await make_sqlite_store(resolved.username, resolved.project_name)
    )

    try:
        target, next_beat, field = await _resolve_beat_video_prompt_target(
            store=store,
            episode_num=episode_num,
            beat_num=beat_num,
        )
        _require_beat_video_prompt_prerequisites(
            output_dir=resolved.output_dir,
            episode=episode_num,
            beat=target,
            next_beat=next_beat,
            field=field,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except VideoPromptPrerequisiteError as exc:
        return JSONResponse(
            status_code=409,
            content=video_prompt_prerequisite_response(exc),
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    language = store_asset_language(store)

    if resolved.ctx is not None:
        queued = await get_task_backend().enqueue_project_task(
            resolved.ctx,
            product_surface="mainline",
            task_type="beat_video_prompt",
            queue_kind="default",
            episode=episode_num,
            beat_num=beat_num,
            payload={
                "episode": episode_num,
                "beat_num": beat_num,
                "field": field,
                "language": language,
                "output_dir": str(resolved.output_dir),
                "display_name": f"生成提示词 · EP{episode_num} / Beat {beat_num}",
            },
        )
        return {
            "ok": True,
            "task_type": "beat_video_prompt",
            "task_id": queued.task_state.task_id,
            "task_key": project_task_state_key(
                "beat_video_prompt",
                resolved.ctx.project_id,
                episode_num,
                beat_num=beat_num,
            ),
            "backend": queued.backend,
            "queue": queued.queue,
            "message": f"第 {episode_num} 集 Beat {beat_num} 提示词生成已入队",
        }

    try:
        data = await _generate_and_save_beat_video_prompt(
            store=store,
            output_dir=resolved.output_dir,
            project_name=resolved.project_name,
            episode_num=episode_num,
            beat_num=beat_num,
            language=language,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        logger.exception(
            "Beat 视频提示词生成失败: episode=%s beat=%s", episode_num, beat_num
        )
        raise HTTPException(status_code=500, detail=f"Beat video prompt generation failed: {exc}") from exc

    return {
        "ok": True,
        "data": data,
    }


async def _take_store(project: str, user: dict, role: str):
    resolved = await resolve_project_scope(project, user, required_role=role)
    store = (
        await make_sqlite_store_for_context(resolved.ctx)
        if resolved.ctx
        else await make_sqlite_store(resolved.username, resolved.project_name)
    )
    return store


@router.get("/projects/{project}/episodes/{episode_num}/h3-takes")
async def list_h3_takes(project: str, episode_num: int, user: dict = Depends(get_api_user)):
    """The episode's H3 takes: runs of beats rendered as one clip, with kind, note and why each one starts."""
    store = await _take_store(project, user, "viewer")
    return {"ok": True, "data": {"takes": await store.list_h3_takes(episode_num)}}


@router.post("/projects/{project}/episodes/{episode_num}/h3-takes/plan")
async def plan_h3_takes_for_episode(project: str, episode_num: int, user: dict = Depends(get_api_user)):
    """Plan the takes again from the stored beats (the script run does this too)."""
    from novelvideo.seedance2_i2v.h3_takes import refresh_h3_takes

    store = await _take_store(project, user, "editor")
    if not await store.get_beats_as_dicts(episode_num):
        raise HTTPException(status_code=404, detail="Script not found")
    takes = await refresh_h3_takes(store, episode_num, store_asset_language(store))
    return {"ok": True, "data": {"takes": [take.to_dict() for take in takes]}}


@router.post("/projects/{project}/episodes/{episode_num}/h3-takes/review")
async def review_h3_takes(project: str, episode_num: int, user: dict = Depends(get_api_user)):
    """Have a model read each take and report where it was cut badly (reports only; takes are not changed)."""
    resolved = await resolve_project_scope(project, user, required_role="editor")
    store = await _take_store(project, user, "editor")
    if not await store.list_h3_takes(episode_num):
        return {"ok": False, "error": "No takes planned for this episode: plan the takes first"}
    if resolved.ctx is None:
        return {"ok": False, "error": "Reviewing takes needs a project context"}
    queued = await get_task_backend().enqueue_project_task(
        resolved.ctx,
        product_surface="mainline",
        task_type="h3_take_review",
        queue_kind="default",
        episode=episode_num,
        payload={"episode": episode_num},
    )
    return {
        "ok": True,
        "task_type": "h3_take_review",
        "task_id": queued.task_state.task_id,
        "task_key": project_task_state_key("h3_take_review", resolved.ctx.project_id, episode_num),
        "backend": queued.backend,
        "queue": queued.queue,
        "message": f"Take review for episode {episode_num} queued",
    }


@router.post("/projects/{project}/episodes/{episode_num}/beats/{beat_num}/seedance2-prompt/generate")
async def generate_seedance2_prompt(
    project: str,
    episode_num: int,
    beat_num: int,
    body: Seedance2PromptGenerateRequest | None = None,
    user: dict = Depends(get_api_user),
):
    """AI 生成单个 Beat 的 Seedance2 final_prompt 并保存回配置 JSON。"""
    resolved = await resolve_project_scope(project, user, required_role="editor")
    project_dir = resolved.project_dir
    body = body or Seedance2PromptGenerateRequest()

    store = (
        await make_sqlite_store_for_context(resolved.ctx)
        if resolved.ctx
        else await make_sqlite_store(resolved.username, resolved.project_name)
    )
    script_data = await store.get_script_as_dict(episode_num)
    if not script_data:
        raise HTTPException(status_code=404, detail="Script not found")

    beats = list(script_data.get("beats") or [])
    target = next((beat for beat in beats if int(beat.get("beat_number") or 0) == beat_num), None)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Beat {beat_num} not found")

    next_beat = next(
        (beat for beat in beats if int(beat.get("beat_number") or 0) == beat_num + 1),
        None,
    )
    language = store_asset_language(store)

    from novelvideo.seedance2_i2v.models import parse_seedance2_config

    config = parse_seedance2_config(target.get("seedance2_config_json"))
    mode = getattr(config.mode, "value", str(config.mode))
    if mode == "first_last_frame" and next_beat is None:
        return {"ok": False, "error": "这是最后一个 Beat，无法使用首尾帧模式"}
    from novelvideo.seedance2_i2v.pipeline import is_minimax_h3_backend

    is_h3 = is_minimax_h3_backend(body.video_backend)
    if is_h3:
        # A beat inside a take is prompted as the whole take, on its anchor beat.
        from novelvideo.seedance2_i2v.h3_takes import resolve_take_beat

        if in_take := await resolve_take_beat(store, episode_num, beats, beat_num):
            target, next_beat = in_take
            config = parse_seedance2_config(target.get("seedance2_config_json"))
            beat_num = int(target["beat_number"])
    if body.assets_only and not is_h3:
        return {"ok": False, "error": "仅使用素材（H3 Shots）需要选择 MiniMax H3 模型"}
    if body.assets_only:
        mode = "multimodal_reference"
    if is_h3 and mode not in {"first_frame", "multimodal_reference"}:
        return {
            "ok": False,
            "error": "MiniMax H3 至少需要一张参考图且不支持尾帧，请改用首帧模式或多参模式",
        }
    feature_key = H3_PROMPT_FEATURE_KEY if is_h3 else SEEDANCE2_PROMPT_FEATURE_KEY

    usage_meter = get_usage_meter()
    ctx = getattr(resolved, "ctx", None)
    project_id = str(getattr(ctx, "project_id", "") or "")
    reservation = await usage_meter.reserve_feature_start_credits(
        user_id=_requester_user_id_for_billing(resolved, user),
        feature_key=feature_key,
        product_surface="mainline",
        project_id=project_id,
        resource_kind="script",
        task_type=SEEDANCE2_PROMPT_TASK_TYPE,
        metadata={
            "source": "sync_api",
            "endpoint": "generate_seedance2_prompt",
            "episode": episode_num,
            "beat_num": beat_num,
            "mode": mode,
            "target": "h3" if is_h3 else "seedance2",
        },
        require_price_rule=not is_h3,
        require_positive_cost=not is_h3,
    )
    reservation_id = str(reservation.get("id") or "")
    billing_metadata: dict[str, Any] = {
        "model_call_credit_policy": MODEL_CALL_CREDIT_POLICY_FEATURE_INCLUDED,
        "feature_key": feature_key,
        "source": "sync_api",
    }
    if reservation_id:
        billing_metadata.update(
            {
                "feature_credit_reservation_id": reservation_id,
                "feature_credit_charge_id": reservation_id,
                "feature_credit_cost": str(reservation.get("cost") or 0),
            }
        )

    try:
        usage_meter.set_llm_usage_context(
            _requester_user_id_for_billing(resolved, user),
            project_id=project_id,
            resource_kind="script",
            billing_metadata=billing_metadata,
        )
        from novelvideo.seedance2_i2v.panel_service import generate_seedance2_prompt_for_panel

        saved_json = await generate_seedance2_prompt_for_panel(
            store=store,
            state_dir=Path(resolved.state_dir),
            episode=episode_num,
            beat=target,
            project_dir=project_dir,
            next_beat=next_beat,
            manual_prompt_reference=body.manual_prompt_reference,
            prompt_guidance=body.prompt_guidance,
            prompt_guidance_template_keys=body.prompt_guidance_template_keys,
            language=language,
            prop_menu=list(script_data.get("prop_menu") or []),
            video_backend=body.video_backend if is_h3 else None,
            assets_only=body.assets_only,
        )
    except ValueError as exc:
        if reservation_id:
            try:
                await usage_meter.settle_cancelled_feature_credit_reservation(
                    reservation_id,
                    metadata={
                        "source": "sync_api",
                        "endpoint": "generate_seedance2_prompt",
                        "episode": episode_num,
                        "beat_num": beat_num,
                        "error": str(exc),
                    },
                )
            except Exception:
                logger.exception(
                    "Failed to settle interrupted Seedance2 prompt reservation"
                )
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        if reservation_id:
            try:
                await usage_meter.settle_cancelled_feature_credit_reservation(
                    reservation_id,
                    metadata={
                        "source": "sync_api",
                        "endpoint": "generate_seedance2_prompt",
                        "episode": episode_num,
                        "beat_num": beat_num,
                        "error": str(exc),
                    },
                )
            except Exception:
                logger.exception(
                    "Failed to settle interrupted Seedance2 prompt reservation"
                )
        raise
    finally:
        usage_meter.clear_llm_usage_context()

    try:
        target["seedance2_config_json"] = saved_json
        sync_beat_asset_refs(target)
        updated_config = parse_seedance2_config(saved_json)
    except Exception as exc:
        if reservation_id:
            try:
                await usage_meter.settle_cancelled_feature_credit_reservation(
                    reservation_id,
                    metadata={
                        "source": "sync_api",
                        "endpoint": "generate_seedance2_prompt",
                        "episode": episode_num,
                        "beat_num": beat_num,
                        "error": str(exc),
                    },
                )
            except Exception:
                logger.exception(
                    "Failed to settle interrupted Seedance2 prompt reservation"
                )
        raise

    if reservation_id:
        try:
            await usage_meter.settle_feature_credit_reservation(
                reservation_id,
                action="confirm",
                metadata={
                    "source": "sync_api",
                    "endpoint": "generate_seedance2_prompt",
                    "episode": episode_num,
                    "beat_num": beat_num,
                    "mode": mode,
                },
            )
        except Exception:
            logger.exception(
                "Seedance2 prompt succeeded but credit confirmation remains pending"
            )

    return {
        "ok": True,
        "data": {
            "beat": target,
            "seedance2_config_json": saved_json,
            "final_prompt": updated_config.final_prompt,
            "prompt_source": updated_config.prompt_source,
        },
    }


@router.put("/projects/{project}/episodes/{episode_num}/script")
async def save_script(
    project: str,
    episode_num: int,
    body: ScriptSaveRequest,
    user: dict = Depends(get_api_user),
):
    """保存（覆盖）指定集数的完整剧本。"""
    resolved = await resolve_project_scope(project, user, required_role="editor")
    logger.info("[%s] EP%d save_script: %d beats", project, episode_num, len(body.beats))

    store = (
        await make_cognee_store_for_context(resolved.ctx)
        if resolved.ctx
        else await make_cognee_store(resolved.username, resolved.project_name)
    )
    await store.load_graph_state()

    normalized_beats = []
    for beat in body.beats:
        beat_payload = dict(beat)
        sync_beat_asset_refs(beat_payload)
        normalized_beats.append(beat_payload)

    try:
        await store.persist_beats_from_script(episode_num, normalized_beats)
    except Exception as e:
        logger.exception("完整脚本保存后回写图谱失败: episode=%s", episode_num)
        raise HTTPException(
            status_code=500,
            detail=f"Script store sync failed: {e}",
        )

    return {
        "ok": True,
        "data": {
            "episode": episode_num,
            "beats_count": len(body.beats),
        },
    }
