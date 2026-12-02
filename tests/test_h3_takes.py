import pytest

from novelvideo.seedance2_i2v.h3_takes import (
    TAKE_MAX_SEGMENTS,
    TAKE_SEGMENT_MAX_SECONDS,
    beat_seconds,
    plan_h3_takes,
    refresh_h3_takes,
)
from novelvideo.sqlite_store import SQLiteStore


def _beat(n, *, scene="Platform", variant="", tod="night", speech="", kind="", ids=("Maya",), props=()):
    return {
        "beat_number": n,
        "scene_ref": {"scene_id": scene, "variant_id": variant},
        "time_of_day": tod,
        "narration_segment": speech,
        "audio_type": "dialogue" if speech else "silence",
        "detected_identities": list(ids),
        "detected_props": list(props) or ["__NO_PROP__"],
        "camera_kind": kind,
    }


def test_silent_and_spoken_beats_have_seconds():
    assert beat_seconds(_beat(1)) == 3.0
    assert beat_seconds(_beat(1, speech="Hello? Is anyone here?"), "en") == 3.0  # 4 words + pause is under a beat
    assert beat_seconds(_beat(1, speech=" ".join(["word"] * 10)), "en") == pytest.approx(5.0)
    assert beat_seconds(_beat(1, kind="montage")) == 2.0


def test_beats_of_one_place_and_time_become_one_single_clip_take():
    takes = plan_h3_takes([_beat(n) for n in range(1, 5)])
    assert len(takes) == 1
    take = takes[0]
    assert (take.anchor, take.beats, take.engine, take.seconds) == (1, [1, 2, 3, 4], "v16", 12)
    assert take.segments == [[1, 2, 3, 4]] and take.kind == "continuous" and take.split_reason == "start"


def test_a_take_longer_than_one_clip_becomes_multishot_with_equal_segments():
    takes = plan_h3_takes([_beat(n) for n in range(1, 11)])  # 30 s
    assert len(takes) == 1 and takes[0].engine == "multishot"
    assert [len(s) for s in takes[0].segments] == [4, 3, 3] or len(takes[0].segments) == 3
    assert all(sum(beat_seconds(_beat(n)) for n in seg) <= takes[0].seconds for seg in takes[0].segments)
    assert takes[0].seconds <= TAKE_SEGMENT_MAX_SECONDS
    assert "Multishot" in takes[0].note


def test_scene_variant_and_time_of_day_split_takes():
    beats = [_beat(1), _beat(2, scene="Train Car"), _beat(3, scene="Train Car", variant="dawn"),
             _beat(4, scene="Train Car", variant="dawn", tod="day")]
    takes = plan_h3_takes(beats)
    assert [t.beats for t in takes] == [[1], [2], [3], [4]]
    assert [t.split_reason for t in takes] == ["start", "scene", "scene", "time_of_day"]


def test_a_long_move_is_a_take_of_its_own_and_montage_inserts_are_grouped():
    beats = [_beat(1), _beat(2, kind="long_move"), _beat(3), _beat(4, kind="montage"), _beat(5, kind="montage"), _beat(6)]
    takes = plan_h3_takes(beats)
    assert [(t.beats, t.kind) for t in takes] == [
        ([1], "continuous"), ([2], "long_move"), ([3], "continuous"), ([4, 5], "montage"), ([6], "continuous")]
    assert [t.split_reason for t in takes] == ["start", "long_move", "long_move", "montage", "montage"]
    assert takes[3].seconds == 4 and "Montage" in takes[3].note


def test_references_over_the_multishot_limit_split_a_take_that_would_need_it():
    # Two identities and a prop make four pictures with the scene: fine for one clip (9), too many for multishot (3).
    crowded = lambda n: _beat(n, ids=("Maya", "Ben"), props=("phone",))  # noqa: E731
    takes = plan_h3_takes([crowded(n) for n in range(1, 9)])  # 24 s
    assert all(t.engine == "v16" for t in takes) and len(takes) >= 2
    assert takes[1].split_reason == "references"
    assert all(len(t.references) == 4 for t in takes)


def test_placeholders_without_a_picture_are_not_references():
    takes = plan_h3_takes([_beat(n, ids=("__NO_CHARACTER__",)) for n in range(1, 11)])
    assert takes[0].references == ["scene:Platform:"] and takes[0].engine == "multishot"


def test_a_take_never_has_more_than_four_segments():
    takes = plan_h3_takes([_beat(n) for n in range(1, 41)])  # 120 s
    assert all(len(t.segments) <= TAKE_MAX_SEGMENTS for t in takes)
    assert sorted(b for t in takes for b in t.beats) == list(range(1, 41))
    assert takes[1].split_reason == "length"


def test_dialogue_is_not_cut_across_segments_and_marks_the_take():
    line = "I was running and I missed the last train home tonight, then everything went quiet."
    beats = [_beat(1), _beat(2, speech=line), _beat(3), _beat(4, speech=line), _beat(5, speech=line)]
    take = plan_h3_takes(beats, "en")[0]
    assert take.kind == "dialogue"
    assert sorted(b for seg in take.segments for b in seg) == [1, 2, 3, 4, 5]
    for seg in take.segments:
        assert sum(beat_seconds(beats[b - 1], "en") for b in seg) <= TAKE_SEGMENT_MAX_SECONDS


def test_chinese_notes_follow_the_project_language():
    take = plan_h3_takes([_beat(1, kind="long_move")], "zh")[0]
    assert "长镜头" in take.note


@pytest.mark.asyncio
async def test_takes_are_stored_per_episode_and_replaced(tmp_path):
    store = SQLiteStore("alice/demo", output_dir=str(tmp_path / "o"), state_dir=str(tmp_path / "s"))
    await store.initialize()
    try:
        class Beats:
            async def get_beats_as_dicts(self, episode):
                return [_beat(1), _beat(2, scene="Train Car")]

            async def replace_h3_takes(self, episode, takes):
                await store.replace_h3_takes(episode, takes)

        await refresh_h3_takes(Beats(), 1, "en")
        assert [t["anchor"] for t in await store.list_h3_takes(1)] == [1, 2]
        await store.replace_h3_takes(1, [{"anchor": 1, "beats": [1, 2]}])
        assert await store.list_h3_takes(1) == [{"anchor": 1, "beats": [1, 2]}]
        assert await store.list_h3_takes(2) == []
        await store.delete_beats_for_episode(1)
        assert await store.list_h3_takes(1) == []
    finally:
        await store.close()
