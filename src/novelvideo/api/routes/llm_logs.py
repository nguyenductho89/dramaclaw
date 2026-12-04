"""LLM Logs: browse and clear the full text-LLM call log (``novelvideo.llm_call_log``).

The log holds raw prompts and model output, so only the owner may read it, and
agent-key sessions are refused.
"""

from __future__ import annotations

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from novelvideo import llm_call_log
from novelvideo.api.auth import get_api_user, is_external_agent_key_session

router = APIRouter(prefix="/llm-logs")


def require_log_owner(user: dict = Depends(get_api_user)) -> dict:
    if is_external_agent_key_session(user) or user.get("role") != "owner":
        raise HTTPException(status_code=403, detail="LLM logs are available to the owner only")
    return user


@router.get("")
async def list_llm_logs(
    task_type: Annotated[str, Query(max_length=128)] = "",
    project_id: Annotated[str, Query(max_length=128)] = "",
    task_id: Annotated[str, Query(max_length=128)] = "",
    status: Annotated[str, Query(max_length=16)] = "",
    q: Annotated[str, Query(max_length=256)] = "",
    violations_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    _user: dict = Depends(require_log_owner),
):
    data = await asyncio.to_thread(
        llm_call_log.list_calls,
        task_type=task_type,
        project_id=project_id,
        task_id=task_id,
        status=status,
        q=q,
        violations_only=violations_only,
        limit=limit,
        before_id=before_id,
    )
    return {"ok": True, "data": data}


@router.get("/stats")
async def get_llm_log_stats(_user: dict = Depends(require_log_owner)):
    stats = await asyncio.to_thread(llm_call_log.stats)
    options = await asyncio.to_thread(llm_call_log.filter_options)
    return {"ok": True, "data": {**stats, **options}}


@router.get("/{call_id}")
async def get_llm_log(call_id: int, _user: dict = Depends(require_log_owner)):
    item = await asyncio.to_thread(llm_call_log.get_call, call_id)
    if item is None:
        raise HTTPException(status_code=404, detail="LLM log entry not found")
    return {"ok": True, "data": item}


@router.delete("")
async def clear_llm_logs(
    before: Annotated[str | None, Query(max_length=40)] = None,
    _user: dict = Depends(require_log_owner),
):
    data = await asyncio.to_thread(llm_call_log.clear_calls, before)
    return {"ok": True, "data": data}
