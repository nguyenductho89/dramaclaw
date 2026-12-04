#!/usr/bin/env python3
"""Measure how the script writer labels camera_kind on an episode's source lines, without saving anything.

    uv run --no-sync --env-file state/local/model_profiles/active.env \\
        python scripts/eval_camera_kind.py <project> <episode> [--owner local]

Runs the literal script workflow on the episode's source text through the configured model (the Claude wrapper in
this setup), but its store never persists the script or the take plan, so beat numbers, takes and rendered clips stay
as they are. Prints how many beats got each kind, and the lines labelled long_move and montage, to compare a prompt
before and after a change (an episode where almost every beat was ``continuous`` had a camera move down a staircase).
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class ReadOnlyStore:
    """Delegates reads to the real store; keeps the script instead of saving it and never writes the take plan."""

    def __init__(self, store) -> None:
        self._store = store
        self.script = None

    def __getattr__(self, name):
        return getattr(self._store, name)

    async def persist_narration_script(self, script) -> None:
        self.script = script

    async def replace_h3_takes(self, episode_number, takes) -> None:
        return None


def summarize(beats) -> tuple[collections.Counter, list[tuple[int, str, str]]]:
    """Counts per kind (empty means continuous) and the beats that carry a non-continuous kind."""
    counts: collections.Counter = collections.Counter(b.camera_kind or "continuous" for b in beats)
    marked = [(b.beat_number, b.camera_kind, b.visual_description) for b in beats if b.camera_kind]
    return counts, marked


async def main_async(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(REPO / "src"))
    from novelvideo.cognee import CogneeStore
    from novelvideo.workflows.script_writing import create_script_writing_workflow

    label = f"{args.owner}/{args.project}"
    store = CogneeStore(label, output_dir=str(REPO / "output" / args.owner / args.project),
                        state_dir=str(REPO / "state" / args.owner / args.project))
    await store.initialize()
    try:
        guarded = ReadOnlyStore(store)
        workflow = create_script_writing_workflow(guarded)
        script = await workflow.run(episode_num=args.episode, on_log=lambda m: None)
    finally:
        await store.close()
    counts, marked = summarize(script.beats)
    print(f"{len(script.beats)} beats: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    for number, kind, text in marked:
        print(f"  beat {number} [{kind}] {text[:140]}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project")
    parser.add_argument("episode", type=int)
    parser.add_argument("--owner", default="local")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
