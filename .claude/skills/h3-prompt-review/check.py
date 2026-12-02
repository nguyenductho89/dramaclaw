"""Run the app's own H3 prompt checks on the saved prompts of some beats (read-only).

    uv run --no-sync python .claude/skills/h3-prompt-review/check.py <project_id> <episode> <beat> [<beat> ...]

API base: DRAMACLAW_API_URL (default http://localhost:8780).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

from novelvideo.seedance2_i2v.h3_prompt import (
    h3_effective_duration,
    h3_min_duration,
    h3_prompt_soft_issues,
    h3_reference_label,
    validate_h3_prompt,
)


def get(path: str) -> dict:
    base = os.environ.get("DRAMACLAW_API_URL", "http://localhost:8780").rstrip("/")
    with urllib.request.urlopen(f"{base}/api/v1{path}", timeout=60) as response:
        data = json.load(response)
    return data.get("data", data)


def review(project: str, episode: int, beat_number: int, beats: list[dict]) -> dict:
    status = get(f"/projects/{project}/episodes/{episode}/beats/{beat_number}/seedance2-status?assets_only=true")
    config = json.loads(status["seedance2_config_json"] or "{}")
    prompt = str(config.get("final_prompt") or "")
    beat = beats[beat_number - 1]
    items = [i for i in status["assets"]["items"] if i["selected"] and i["exists"]]
    pictures = [i for i in items if i["media_type"] == "image"]
    result = {
        "beat": beat_number,
        "source": config.get("prompt_source"),
        "fallback_reason": config.get("prompt_fallback_reason") or "",
        "guidance": config.get("prompt_guidance") or "",
        "stale": status["prompt"]["inputs_stale"],
        "reference_issues": status["prompt"].get("issues") or [],
        "pictures": [f'{h3_reference_label(i["reference_label"])}={i["key"]}' for i in pictures],
        "duration": config.get("duration"),
        "duration_needed": h3_min_duration(beat),
        "hard_error": "",
        "soft_issues": [],
    }
    try:
        validate_h3_prompt(
            prompt,
            n_pictures=len(pictures),
            n_audios=len([i for i in items if i["media_type"] == "audio"]),
            duration=h3_effective_duration(config.get("duration")),
            allow_storyboard_line=any(i["key"] == "first_frame" for i in pictures),
        )
        result["soft_issues"] = h3_prompt_soft_issues(prompt)
    except ValueError as exc:
        result["hard_error"] = str(exc)
    return result


def main() -> None:
    project, episode, numbers = sys.argv[1], int(sys.argv[2]), [int(n) for n in sys.argv[3:]]
    beats = get(f"/projects/{project}/episodes/{episode}/beats")
    for number in numbers:
        print(json.dumps(review(project, episode, number, beats), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
