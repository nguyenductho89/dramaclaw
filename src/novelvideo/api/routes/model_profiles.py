"""Community Edition: choose and edit the model profile, then restart the API to apply it."""

from __future__ import annotations

import asyncio
import os
import signal
import urllib.request
import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from novelvideo import model_profiles
from novelvideo.api.auth import get_api_user
from novelvideo.ports import get_task_backend
from novelvideo.shared.runtime_env import is_ce_effective

router = APIRouter(prefix="/model-profiles")

# Set by scripts/start-gpu-stack.sh, which starts the API again after a requested exit.
SUPERVISED_ENV = "DRAMACLAW_API_SUPERVISED"
# Changes on every start, so the UI can tell that the new process is answering.
_BOOT_ID = uuid.uuid4().hex
_RESTART_DELAY_SECONDS = 0.8  # lets the response reach the browser first
_restart_scheduled = False


class ApplyProfileBody(BaseModel):
    name: str = Field(max_length=40)
    base: str | None = Field(default=None, max_length=40)
    models: dict[str, str] | None = None


def _require_ce() -> None:
    if not is_ce_effective():
        raise HTTPException(status_code=404, detail="Not Found")


def _supervised() -> bool:
    return os.environ.get(SUPERVISED_ENV) == "1"


def _running_profile() -> str:
    return os.environ.get(model_profiles.RUNNING_PROFILE_ENV, "")


def _unfinished_tasks() -> int:
    snapshot = getattr(get_task_backend(), "lane_snapshot", None)
    if snapshot is None:
        return 0
    return sum(lane["active"] + lane["queued"] for lane in snapshot().values())


def _error(exc: model_profiles.ProfileError) -> HTTPException:
    status = 404 if exc.code == "not_found" else 400
    return HTTPException(status_code=status, detail={"code": exc.code, "message": str(exc)})


def _exit_for_restart() -> None:
    os.kill(os.getpid(), signal.SIGTERM)


def _schedule_restart() -> None:
    global _restart_scheduled
    model_profiles.restart_marker().write_text("model profile changed\n", encoding="utf-8")
    _restart_scheduled = True
    asyncio.get_running_loop().call_later(_RESTART_DELAY_SECONDS, _exit_for_restart)


def _claude_wrapper_up() -> bool:
    """Whether the Claude wrapper answers; a down wrapper fails every Claude task."""
    from novelvideo.config import get_claude_wrapper_credentials

    api_key, base_url = get_claude_wrapper_credentials()
    try:
        request = urllib.request.Request(f"{base_url}/models", headers={"Authorization": f"Bearer {api_key}"})
        with urllib.request.urlopen(request, timeout=1.0) as response:  # noqa: S310 - local URL from settings
            return response.status == 200
    except (OSError, ValueError):
        return False


def _state() -> dict:
    return {
        "bootId": _BOOT_ID,
        # Empty when the API was not started with a profile; choices then have no effect.
        "running": _running_profile(),
        "active": model_profiles.active_name(),
        "supervised": _supervised(),
        "unfinishedTasks": _unfinished_tasks(),
        "allowedModels": list(model_profiles.ALLOWED_MODELS),
        "visionModel": model_profiles.VISION_MODEL,
        "visionModels": list(model_profiles.VISION_MODELS),
        "claudeModels": list(model_profiles.CLAUDE_MODELS),
        "claudeWrapperUp": _claude_wrapper_up(),
        "gatewayOnlyTasks": sorted(model_profiles.GATEWAY_ONLY_TASKS),
        "visionTasks": sorted(model_profiles.VISION_TASKS),
        "profiles": [asdict(profile) for profile in model_profiles.list_profiles()],
    }


@router.get("")
async def get_model_profiles(user: dict = Depends(get_api_user)) -> dict:
    _require_ce()
    return {"ok": True, "data": _state()}


@router.post("/apply")
async def apply_model_profile(body: ApplyProfileBody, user: dict = Depends(get_api_user)) -> dict:
    """Save the profile when models are given, make it active, and restart if possible."""
    _require_ce()
    if _restart_scheduled:
        raise HTTPException(409, detail={"code": "restarting", "message": "The API is already restarting."})
    unfinished = _unfinished_tasks()
    # Checked before anything is written: a refused request changes nothing.
    if _supervised() and unfinished:
        raise HTTPException(409, detail={
            "code": "tasks_running",
            "message": f"{unfinished} task(s) are running or queued; a restart would interrupt them.",
            "unfinishedTasks": unfinished,
        })
    try:
        if body.models is not None and body.name not in model_profiles.builtin_names():
            model_profiles.save_profile(body.name, body.base or model_profiles.DEFAULT_PROFILE, body.models)
        elif body.models is not None and body.models != model_profiles.load_profile(body.name).models:
            raise model_profiles.ProfileError(
                "read_only", "Built-in profiles cannot be changed. Save under a new name.")
        model_profiles.set_active(body.name)
    except model_profiles.ProfileError as exc:
        raise _error(exc) from None
    restarting = _supervised()
    if restarting:
        _schedule_restart()
    return {"ok": True, "data": {"restarting": restarting, "bootId": _BOOT_ID, "active": body.name}}


@router.delete("/{name}")
async def delete_model_profile(name: str, user: dict = Depends(get_api_user)) -> dict:
    _require_ce()
    try:
        model_profiles.delete_profile(name, in_use=(_running_profile(),))
    except model_profiles.ProfileError as exc:
        raise _error(exc) from None
    return {"ok": True, "data": _state()}
