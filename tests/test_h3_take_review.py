import json
from types import SimpleNamespace

import pytest

from novelvideo import config
from novelvideo.seedance2_i2v import h3_take_review as rv

try:
    from tests.english_request_harness import RequestRecorder
except ImportError:  # run from the tests directory
    from english_request_harness import RequestRecorder


def _beat(n, scene="Platform", text=None, kind="", tod="night", spoken=""):
    return {
        "beat_number": n, "scene_ref": {"scene_id": scene, "variant_id": ""}, "time_of_day": tod,
        "visual_description": text or f"Maya does thing {n}.", "camera_kind": kind,
        "narration_segment": spoken, "audio_type": "dialogue" if spoken else "silence",
    }


def _take(anchor, beats, kind="continuous"):
    return {"anchor": anchor, "beats": beats, "kind": kind, "split_reason": "start"}


def test_takes_are_chained_by_scene_and_chunked_to_eight():
    beats = [_beat(n, scene="A" if n <= 12 else "B") for n in range(1, 16)]
    takes = [_take(n, [n]) for n in range(1, 16)]
    groups = rv.review_groups(takes, beats)
    assert [[t["anchor"] for t in g] for g in groups] == [list(range(1, 9)), list(range(9, 13)), [13, 14, 15]]


def test_the_task_carries_every_beat_text_and_lists_what_the_guard_must_trust():
    beats = [_beat(1, text="Maya runs down the stairs.", kind="long_move"), _beat(2, spoken="Hello there")]
    task, carried = rv.build_review_task([_take(1, [1, 2])], beats)
    payload = json.loads(task[task.index("{"):])
    assert payload["takes"][0]["anchor"] == 1 and payload["takes"][0]["beats"][0]["camera_kind"] == "long_move"
    assert payload["takes"][0]["beats"][1]["spoken"] == "Hello there"
    assert "Maya runs down the stairs." in carried and "Hello there" in carried and "Platform" in carried


def _output(*items):
    def issue(code, beats, note):
        return SimpleNamespace(code=code, beats=beats, note=note)

    return SimpleNamespace(reviews=[SimpleNamespace(anchor=a, issues=[issue(*i) for i in issues]) for a, issues in items])


def test_cleaning_keeps_only_anchors_and_beats_of_the_group_and_known_codes():
    group = [_take(1, [1, 2, 3]), _take(4, [4, 5])]
    out = rv.clean_issues(
        _output(
            (1, [("space_change", [2, 9], "bottom and top of the stairs"), ("bogus", [1], "odd"), ("other", [1], "  ")]),
            (4, []),
            (77, [("other", [1], "not a take of this group")]),
        ),
        group,
    )
    assert out == {
        1: [{"code": "space_change", "beats": [2], "note": "bottom and top of the stairs"},
            {"code": "other", "beats": [1], "note": "odd"}],  # unknown code becomes other, an empty note is dropped
        4: [],
    }


def test_reviews_are_stored_per_take_and_leave_the_rest_alone():
    takes = [{"anchor": 1, "beats": [1], "engine": "v16"}, {"anchor": 2, "beats": [2], "engine": "v16"}]
    out = rv.apply_reviews(takes, {1: [{"code": "other", "beats": [1], "note": "x"}]}, "2026-12-04T00:00:00+00:00")
    assert out[0]["review"] == {"issues": [{"code": "other", "beats": [1], "note": "x"}], "reviewed_at": "2026-12-04T00:00:00+00:00"}
    assert "review" not in out[1] and out[1]["engine"] == "v16"


@pytest.mark.asyncio
async def test_review_runs_one_call_per_chain_and_reports_progress():
    beats = [_beat(n, scene="A" if n <= 2 else "B") for n in range(1, 5)]
    takes = [_take(n, [n]) for n in range(1, 5)]
    answers = iter([_output((1, [("space_change", [1], "x")]), (2, [])), _output((3, []), (4, []))])
    calls, steps = [], []

    class Agent:
        async def run(self, task):
            calls.append(task)
            return SimpleNamespace(output=next(answers))

    result = await rv.review_takes(takes, beats, "en", agent=Agent(), on_progress=lambda i, n: steps.append((i, n)))
    assert len(calls) == 2 and steps == [(1, 2), (2, 2)]
    assert [bool(result[a]) for a in (1, 2, 3, 4)] == [True, False, False, False]


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["Maya runs down the stairs.", "玛雅跑下楼梯。"])
async def test_the_request_is_english_for_an_english_project_even_with_chinese_beats(monkeypatch, text):
    recorder = RequestRecorder()
    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", lambda *a, **k: recorder.model({"reviews": []}))
    beats = [_beat(1, text=text, tod="夜晚"), _beat(2, text=text, tod="夜晚")]  # the stored key is Chinese
    await rv.review_takes([_take(1, [1, 2])], beats, "en")
    recorder.assert_english_in_scope()


@pytest.mark.asyncio
async def test_the_agent_uses_the_h3_prompt_composer_model_setting(monkeypatch):
    seen = []
    recorder = RequestRecorder()

    def fake(env, *args, **kwargs):
        seen.append(env)
        return recorder.model({"reviews": []})

    monkeypatch.setattr(config, "get_newapi_text_pydantic_model", fake)
    await rv.review_takes([_take(1, [1])], [_beat(1)], "en")
    assert seen == ["H3_PROMPT_COMPOSER_MODEL"]


def test_the_time_of_day_is_the_english_label_for_an_english_project_and_the_key_otherwise():
    beats = [_beat(1, tod="夜晚")]
    en, _ = rv.build_review_task([_take(1, [1])], beats, "en")
    zh, _ = rv.build_review_task([_take(1, [1])], beats, "zh")
    assert "夜晚" not in en and '"time_of_day": "night"' in en
    assert "夜晚" in zh
