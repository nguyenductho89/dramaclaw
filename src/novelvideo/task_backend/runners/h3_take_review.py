"""Runner for the model review of an episode's H3 takes (reports only; it never changes a take)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from novelvideo.model_gateway_runtime import model_gateway_scope_for_runner
from novelvideo.ports import get_usage_meter
from novelvideo.project_context import ProjectContext
from novelvideo.task_backend.cancel import await_envelope_with_cancel_watch
from novelvideo.task_backend.registry import register_project_task_runner
from novelvideo.task_backend.runners.store_cleanup import close_quietly
from novelvideo.task_state import get_task_manager

TASK_TYPE = "h3_take_review"


def run_h3_take_review(envelope: dict[str, Any], ctx: ProjectContext) -> dict[str, Any] | None:
    with model_gateway_scope_for_runner(envelope):
        return asyncio.run(
            await_envelope_with_cancel_watch(_run(envelope, ctx), envelope, task_type=TASK_TYPE)
        )


async def _run(envelope: dict[str, Any], ctx: ProjectContext) -> dict[str, Any]:
    from novelvideo.seedance2_i2v.h3_take_review import apply_reviews, review_takes
    from novelvideo.sqlite_store import SQLiteStore
    from novelvideo.utils.source_language import store_asset_language

    payload = envelope.get("payload") or {}
    episode = int(envelope.get("episode") or payload.get("episode") or 0)
    if episode <= 0:
        raise ValueError("episode must be greater than 0")
    billing_metadata = envelope.get("billing_metadata") or {}
    await get_usage_meter().set_project_llm_usage_context(
        username=ctx.owner_username,
        project_name=ctx.project_name,
        resource_kind="script",
        billing_metadata=billing_metadata if isinstance(billing_metadata, dict) else None,
    )
    manager = get_task_manager()

    def update(progress: float, task: str) -> None:
        manager.update_progress_for_project(
            ctx, TASK_TYPE, episode, progress=progress, current_task=task, logs=[task]
        )

    update(0.05, "Loading the take plan")
    store = SQLiteStore(
        ctx.owner_project_label, output_dir=str(ctx.output_dir), state_dir=str(ctx.state_dir)
    )
    await store.initialize()
    try:
        takes = await store.list_h3_takes(episode)
        beats = await store.get_beats_as_dicts(episode)
        if not takes:
            raise ValueError("No takes planned for this episode: plan the takes first")
        language = store_asset_language(store)

        def progress(done: int, total: int) -> None:
            update(0.1 + 0.8 * done / total, f"Reviewed {done} of {total} scene chains")

        reviews = await review_takes(takes, beats, language, on_progress=progress)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        await store.replace_h3_takes(episode, apply_reviews(takes, reviews, stamp))
        flagged = sum(1 for issues in reviews.values() if issues)
        update(1.0, f"Review done: {flagged} of {len(takes)} takes have remarks")
        return {"episode": episode, "reviewed": len(reviews), "with_issues": flagged}
    finally:
        await close_quietly(store)


register_project_task_runner(TASK_TYPE, run_h3_take_review)
