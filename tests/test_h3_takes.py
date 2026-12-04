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


# ── take beat, composer, references, export ──────────────────────────────────

import json  # noqa: E402

from novelvideo.seedance2_i2v import h3_prompt  # noqa: E402
from novelvideo.seedance2_i2v.h3_takes import resolve_take_beat, segment_beat, take_beat, take_for_beat  # noqa: E402


def _take_fixture(count=10, **kw):
    beats = [_beat(n, speech="Hello there, is anyone here?" if n == 3 else "", **kw) for n in range(1, count + 1)]
    for beat in beats:
        beat["visual_description"] = f"{{{{Maya}}}} does thing {beat['beat_number']}."
    take = plan_h3_takes(beats, "en")[0]
    return beats, take


def test_take_beat_unions_cast_and_segment_beat_lists_its_shots():
    beats, take = _take_fixture(ids=("Maya",))
    beats[4]["detected_identities"] = ["Maya", "Ben"]
    beat = take_beat(take.to_dict(), beats)
    assert beat["detected_identities"] == ["Maya", "Ben"] and beat["take"]["engine"] == "multishot"
    segment = segment_beat(beat, 0)
    assert [s["beat_number"] for s in segment["shots"]] == take.segments[0]
    assert segment["take_segment"] == {"index": 1, "count": len(take.segments), "seconds": take.seconds}
    assert "Hello there" in segment["narration_segment"] and "take" not in segment


def test_composer_task_carries_one_entry_per_shot_and_the_segment_position():
    beats, take = _take_fixture()
    segment = segment_beat(take_beat(take.to_dict(), beats), 1)
    task = h3_prompt.build_h3_prompt_composer_task(
        mode="multimodal_reference", beat=segment, assets=[], text_overlay=None, prompt_guidance="",
        draft_prompt="", duration=take.seconds)
    payload = json.loads(task[task.index("{\n"):])
    assert [s["shot"] for s in payload["shots"]] == list(range(1, len(take.segments[1]) + 1))
    assert payload["take_segment"]["index"] == 2


def test_system_prompt_has_the_take_and_realism_rules():
    prompt = h3_prompt.H3_COMPOSER_SYSTEM_PROMPT
    assert "exactly one [Shot N] per entry of shots" in prompt and "take_segment" in prompt
    assert "natural real-time speed" in prompt and "the location lights everyone" in prompt


def test_draft_of_a_segment_has_one_valid_shot_per_beat():
    beats, take = _take_fixture()
    segment = segment_beat(take_beat(take.to_dict(), beats), 0)
    draft = h3_prompt.build_h3_prompt_draft(
        mode="multimodal_reference", beat=segment, assets=[], text_overlay=None, duration=take.seconds)
    h3_prompt.validate_h3_prompt(draft, n_pictures=0, n_audios=0, duration=h3_prompt.h3_effective_duration(take.seconds))
    assert draft.count("[Shot ") == len(take.segments[0])
    assert "At 00:" in draft


def test_short_segments_are_asked_for_fewer_words():
    assert h3_prompt.h3_description_words(None) == (350, 500)
    assert h3_prompt.h3_description_words(14) == (350, 500)
    assert h3_prompt.h3_description_words(4) == (140, 200)


@pytest.mark.asyncio
async def test_resolve_take_beat_finds_the_take_and_the_beat_after_it():
    beats = [_beat(n) for n in range(1, 4)] + [_beat(4, scene="Train Car")]

    class Store:
        async def list_h3_takes(self, episode):
            return [t.to_dict() for t in plan_h3_takes(beats, "en")]

    beat, after = await resolve_take_beat(Store(), 1, beats, 2)
    assert beat["beat_number"] == 1 and beat["take"]["beats"] == [1, 2, 3] and after["beat_number"] == 4
    assert await resolve_take_beat(type("S", (), {"list_h3_takes": lambda *_: _empty()})(), 1, beats, 2) is None
    assert take_for_beat([], 1) is None


async def _empty():
    return []


@pytest.mark.asyncio
async def test_srt_times_the_beats_of_a_take_inside_its_clip(tmp_path):
    from novelvideo.export.episode_export import build_srt_content

    beats = [{**_beat(n), "narration_segment": f"line {n}"} for n in (1, 2, 3)]
    takes = [t.to_dict() for t in plan_h3_takes(beats, "en")]
    srt = await build_srt_content(tmp_path, 1, beats, takes)
    clip = takes[0]["seconds"] * len(takes[0]["segments"])
    last_end = srt.strip().split("\n")[-2].split(" --> ")[1]
    assert last_end.startswith("00:00:") and abs(float(last_end[6:].replace(",", ".")) - clip) < 0.01
    assert srt.count(" --> ") == 3


@pytest.mark.asyncio
async def test_a_project_database_from_before_takes_gets_the_table_and_camera_kind(tmp_path):
    import sqlite3

    args = dict(output_dir=str(tmp_path / "o"), state_dir=str(tmp_path / "s"))
    first = SQLiteStore("alice/demo", **args)
    await first.initialize()
    await first.close()
    conn = sqlite3.connect(tmp_path / "s" / "data.db")
    conn.execute("DROP TABLE h3_takes")
    conn.execute("ALTER TABLE beats DROP COLUMN camera_kind")
    conn.execute("UPDATE novelvideo_schema_components SET version = 5 WHERE component = 'project_store'")
    conn.commit()
    conn.close()

    second = SQLiteStore("alice/demo", **args)
    await second.initialize()
    try:
        assert await second.list_h3_takes(1) == []
        assert "camera_kind" in [r[1] for r in sqlite3.connect(tmp_path / "s" / "data.db").execute("PRAGMA table_info(beats)")]
    finally:
        await second.close()


def test_take_beat_can_travel_in_a_task_envelope():
    from novelvideo.task_backend.envelope import _canonical_json

    beats, take = _take_fixture()
    _canonical_json({"beat": take_beat(take.to_dict(), beats)})  # raises on a non-string key or a non-JSON value


def test_a_multishot_take_waits_for_its_clip_once_per_segment():
    from novelvideo.seedance2_i2v.h3_takes import video_max_polls

    assert video_max_polls(None) == 360 and video_max_polls([]) == 360
    assert video_max_polls([{}, {}, {}]) == 1080  # 90 minutes at 5 s per poll


# ── validate_takes ───────────────────────────────────────────────────────────

import copy  # noqa: E402

from novelvideo.seedance2_i2v.h3_takes import H3TakePlanError, validate_takes  # noqa: E402


def _plan(count=12, **kw):
    beats = [_beat(n, **kw) for n in range(1, count + 1)]
    return beats, [t.to_dict() for t in plan_h3_takes(beats, "en")]


def test_a_planned_episode_has_no_violations():
    beats = [_beat(n, scene="A" if n < 7 else "B", kind="montage" if n in (4, 5) else "") for n in range(1, 25)]
    takes = [t.to_dict() for t in plan_h3_takes(beats, "en")]
    assert validate_takes(takes, beats, "en") == []


@pytest.mark.parametrize("mutate,needle", [
    (lambda t: t[0].update(anchor=2), "anchor is not its first beat"),
    (lambda t: t[0].update(beats=[1, 2, 4]), "not consecutive"),
    (lambda t: t[0].update(seconds=3), "outside 4-14"),
    (lambda t: t[0].update(seconds=5), "shorter than"),
    (lambda t: t[0].update(engine="v16"), "engine 'v16' for"),
    (lambda t: t[0].update(segments=[[1, 2], [3]]), "do not carry its beats"),
    (lambda t: t[0].update(segments=[list(range(1, 13))]), "needs 36.0 s, over 14"),
])
def test_each_broken_promise_is_reported(mutate, needle):
    beats, takes = _plan(12)
    takes = copy.deepcopy(takes)
    mutate(takes)
    assert any(needle in p for p in validate_takes(takes, beats, "en")), validate_takes(takes, beats, "en")


def test_beats_in_two_takes_or_in_none_are_reported():
    beats = [_beat(n, scene="A" if n < 4 else "B") for n in range(1, 7)]
    takes = [t.to_dict() for t in plan_h3_takes(beats, "en")]
    twice = copy.deepcopy(takes)
    twice[1]["beats"] = [3, *twice[1]["beats"]]
    assert any("beat 3 is in take 1 and take" in p for p in validate_takes(twice, beats, "en"))
    gone = copy.deepcopy(takes)[:1]
    assert any("beat 4 is in no take" in p for p in validate_takes(gone, beats, "en"))


def test_a_take_across_scenes_times_or_with_too_many_pictures_is_reported():
    merged = {"anchor": 1, "beats": [1, 2], "segments": [[1, 2]], "seconds": 6, "engine": "v16"}
    assert any("more than one scene" in p for p in validate_takes([merged], [_beat(1), _beat(2, scene="Train")], "en"))
    assert any("more than one time of day" in p for p in validate_takes([merged], [_beat(1), _beat(2, tod="day")], "en"))
    crowded = [_beat(n, ids=("Maya", "Ben", "Ann"), props=("phone",)) for n in range(1, 7)]  # 5 pictures with the scene
    multi = {"anchor": 1, "beats": [1, 2, 3, 4, 5, 6], "segments": [[1, 2, 3], [4, 5, 6]], "seconds": 9, "engine": "multishot"}
    assert any("5 reference pictures, the engine takes 3" in p for p in validate_takes([multi], crowded, "en"))


@pytest.mark.asyncio
async def test_refresh_refuses_to_store_a_plan_that_breaks_its_promises(monkeypatch):
    from novelvideo.seedance2_i2v import h3_takes

    saved = []

    class Store:
        async def get_beats_as_dicts(self, episode):
            return [_beat(n) for n in range(1, 4)]

        async def replace_h3_takes(self, episode, takes):
            saved.append(takes)

    broken = h3_takes.H3Take(anchor=1, beats=[1, 2, 3], segments=[[1, 2, 3]], seconds=99, engine="v16", kind="continuous", split_reason="start")
    monkeypatch.setattr(h3_takes, "plan_h3_takes", lambda beats, language: [broken])
    with pytest.raises(H3TakePlanError, match="outside 4-14"):
        await refresh_h3_takes(Store(), 1, "en")
    assert saved == []


def test_a_single_montage_insert_stays_inside_the_take_around_it_but_a_run_is_a_take():
    beats = [_beat(1), _beat(2, kind="montage"), _beat(3)]
    takes = plan_h3_takes(beats, "en")
    assert [t.beats for t in takes] == [[1, 2, 3]] and takes[0].kind == "continuous"
    run = [_beat(1), _beat(2, kind="montage"), _beat(3, kind="montage"), _beat(4)]
    assert [(t.beats, t.kind) for t in plan_h3_takes(run, "en")] == [([1], "continuous"), ([2, 3], "montage"), ([4], "continuous")]
    assert validate_takes([t.to_dict() for t in plan_h3_takes(beats, "en")], beats, "en") == []


def test_a_take_beat_carries_the_review_of_its_take():
    beats, take = _take_fixture()
    plain = take_beat(take.to_dict(), beats)
    assert plain["take"]["review"] is None
    reviewed = {**take.to_dict(), "review": {"issues": [{"code": "other", "beats": [1], "note": "x"}], "reviewed_at": "t"}}
    assert take_beat(reviewed, beats)["take"]["review"]["issues"][0]["note"] == "x"


@pytest.mark.asyncio
async def test_srt_of_a_single_beat_take_follows_its_clip_not_a_voice_file(tmp_path):
    from novelvideo.export.episode_export import build_srt_content

    audio = tmp_path / "audio" / "ep001"
    audio.mkdir(parents=True)
    (audio / "beat_01.mp3").write_bytes(b"not audio")  # an old TTS file: ignored for a take
    beats = [{**_beat(1), "narration_segment": "Hello there"}, {**_beat(2, scene="B"), "narration_segment": "Next"}]
    takes = [t.to_dict() for t in plan_h3_takes(beats, "en")]
    srt = await build_srt_content(tmp_path, 1, beats, takes)
    clip = takes[0]["seconds"]
    assert f"00:00:00,000 --> 00:00:{clip:02d},000\nHello there" in srt
    assert f"00:00:{clip:02d},000 --> 00:00:{clip + takes[1]['seconds']:02d},000\nNext" in srt
