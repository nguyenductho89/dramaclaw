# SPDX-License-Identifier: Elastic-2.0
# Copyright (c) 2026 ClaymoreLab
"""What lies behind the camera of a scene master, written from the master itself.

The ``BACK`` section of a scene description is relative to the scene's own front, which is often the very
thing the master shows (a stairwell's "BACK" is the gate at the top of the stairs the master looks up at),
so it cannot say what the reversed camera sees. A vision model reads the master and the scene's facts and
writes that part.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

BACK_VIEW_PROMPT = (
    "You are looking at the master view of ONE location: the camera stands at one spot and faces one way. "
    "First say where the camera stands in the structure and which way it faces, using only the picture "
    "(for example at one end of a corridor looking along it, or at one end of a staircase looking up or down it). "
    "Then write what the same camera would see after turning 180 degrees at the same spot: the opposite end or "
    "side of that structure, never the thing the camera faces now. Use the scene facts below for what exists in "
    "the location and the picture for materials and light. 2 or 3 sentences of concrete architecture, openings, "
    "fixtures and floor, nothing the picture already shows, no people, no story. "
    "Answer in English as JSON with the keys facing and behind.\n\nSCENE FACTS:\n"
)
_cache: dict[tuple[str, int, int, str], str] = {}


async def describe_space_behind_master(master_path: Path, scene_text: str) -> str:
    """The part of the location behind the master's camera, or ``""`` when the vision call fails."""

    try:
        stat = master_path.stat()
        cache_key = (str(master_path), stat.st_mtime_ns, stat.st_size, scene_text)
        if cache_key in _cache:
            return _cache[cache_key]
        from novelvideo.director_world.scene_analysis_gateway import (
            SPATIAL_MODEL,
            SPATIAL_MODEL_ENV,
            analyze_scene_references,
        )

        answer = await analyze_scene_references(
            image_path=master_path,
            prompt=BACK_VIEW_PROMPT + scene_text.strip(),
            model_env=SPATIAL_MODEL_ENV,
            default_model=SPATIAL_MODEL,
            max_tokens=500,
            timeout_seconds=90.0,
        )
    except Exception as exc:  # noqa: BLE001 - the reverse view still has the scene text to go on
        logger.warning("Back view description skipped: %s", exc)
        return ""
    text = _behind_text(answer)
    if text:
        _cache[cache_key] = text
    return text


def _behind_text(answer: str) -> str:
    try:
        data = json.loads(answer)
    except (TypeError, ValueError):
        return str(answer or "").strip()
    if isinstance(data, dict):
        return str(data.get("behind") or "").strip()
    return ""
