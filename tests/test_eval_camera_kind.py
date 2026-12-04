import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location("eval_camera_kind", Path(__file__).parents[1] / "scripts" / "eval_camera_kind.py")
ev = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ev
SPEC.loader.exec_module(ev)


def _beat(n, kind="", text="x"):
    return SimpleNamespace(beat_number=n, camera_kind=kind, visual_description=text)


def test_summary_counts_empty_as_continuous_and_lists_the_marked_beats():
    counts, marked = ev.summarize([_beat(1), _beat(2, "long_move", "runs down"), _beat(3), _beat(4, "montage", "clock")])
    assert dict(counts) == {"continuous": 2, "long_move": 1, "montage": 1}
    assert marked == [(2, "long_move", "runs down"), (4, "montage", "clock")]


@pytest.mark.asyncio
async def test_the_read_only_store_keeps_the_script_and_never_writes_the_take_plan():
    class Real:
        def __init__(self):
            self.wrote = []

        async def get_beats_as_dicts(self, episode):
            return [{"beat_number": 1}]

        async def persist_narration_script(self, script):
            self.wrote.append("script")

        async def replace_h3_takes(self, episode, takes):
            self.wrote.append("takes")

    real = Real()
    guarded = ev.ReadOnlyStore(real)
    await guarded.persist_narration_script("S")
    await guarded.replace_h3_takes(1, [])
    assert real.wrote == [] and guarded.script == "S"
    assert await guarded.get_beats_as_dicts(1) == [{"beat_number": 1}]  # reads go to the real store
