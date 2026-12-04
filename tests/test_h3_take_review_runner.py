from types import SimpleNamespace

import pytest

from novelvideo.task_backend.runners import h3_take_review as runner


class _Store:
    instances: list = []

    def __init__(self, *args, **kwargs):
        self.saved = None
        self.closed = False
        _Store.instances.append(self)

    async def initialize(self):
        return None

    async def list_h3_takes(self, episode):
        return [{"anchor": 1, "beats": [1], "engine": "v16"}, {"anchor": 2, "beats": [2], "engine": "v16"}]

    async def get_beats_as_dicts(self, episode):
        return [{"beat_number": 1}, {"beat_number": 2}]

    async def replace_h3_takes(self, episode, takes):
        self.saved = takes

    async def close(self):
        self.closed = True


class _Manager:
    def __init__(self):
        self.updates = []

    def update_progress_for_project(self, ctx, task_type, episode, **kwargs):
        self.updates.append((task_type, kwargs.get("current_task")))


class _Meter:
    async def set_project_llm_usage_context(self, **kwargs):
        return None


def _patch(monkeypatch, reviews):
    from novelvideo import sqlite_store
    from novelvideo.seedance2_i2v import h3_take_review
    from novelvideo.utils import source_language

    _Store.instances.clear()
    manager = _Manager()
    monkeypatch.setattr(sqlite_store, "SQLiteStore", _Store)
    monkeypatch.setattr(source_language, "store_asset_language", lambda store: "en")
    monkeypatch.setattr(runner, "get_task_manager", lambda: manager)
    monkeypatch.setattr(runner, "get_usage_meter", lambda: _Meter())

    async def fake_review(takes, beats, language, on_progress=None):
        on_progress(1, 1)
        return reviews

    monkeypatch.setattr(h3_take_review, "review_takes", fake_review)
    return manager


CTX = SimpleNamespace(owner_username="u", project_name="p", owner_project_label="u/p", output_dir="/o", state_dir="/s")


@pytest.mark.asyncio
async def test_the_runner_stores_the_issues_with_each_take_and_closes_the_store(monkeypatch):
    manager = _patch(monkeypatch, {1: [{"code": "space_change", "beats": [1], "note": "x"}], 2: []})
    result = await runner._run({"episode": 1, "payload": {}}, CTX)

    assert result == {"episode": 1, "reviewed": 2, "with_issues": 1}
    store = _Store.instances[0]
    assert store.closed is True
    assert store.saved[0]["review"]["issues"][0]["code"] == "space_change" and store.saved[1]["review"]["issues"] == []
    assert store.saved[0]["engine"] == "v16"  # the plan itself is untouched
    assert manager.updates[-1][1] == "Review done: 1 of 2 takes have remarks"


@pytest.mark.asyncio
async def test_the_runner_refuses_an_episode_without_takes_and_still_closes(monkeypatch):
    _patch(monkeypatch, {})

    async def none(self, episode):
        return []

    monkeypatch.setattr(_Store, "list_h3_takes", none)
    with pytest.raises(ValueError, match="plan the takes first"):
        await runner._run({"episode": 1, "payload": {}}, CTX)
    assert _Store.instances[0].closed is True
