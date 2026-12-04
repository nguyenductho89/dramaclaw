"""Model profiles: what can be saved, how it is applied, and the supervised restart."""
from __future__ import annotations

import io
import os
import re
import subprocess
from pathlib import Path

import pytest
from dotenv import dotenv_values
from fastapi import FastAPI
from fastapi.testclient import TestClient

from novelvideo import model_profiles as profiles
from novelvideo.api.auth import get_api_user
from novelvideo.api.routes import model_profiles as route

REPO = Path(__file__).resolve().parents[1]
BASE = profiles.DEFAULT_PROFILE
PRO_TASK = "EPISODE_SCENE_PLANNER_MODEL"


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "store_dir", lambda: tmp_path / "model_profiles")
    return tmp_path / "model_profiles"


def env_of(text: str) -> dict:
    return dotenv_values(stream=io.StringIO(text))


def test_the_default_is_active_until_another_profile_is_chosen():
    assert profiles.active_name() == BASE
    profiles.save_profile("cheap", BASE, {PRO_TASK: "deepseek-flash"})
    profiles.set_active("cheap")

    assert profiles.active_name() == "cheap"


def test_rendering_changes_only_the_chosen_models():
    profiles.save_profile("cheap", BASE, {PRO_TASK: "deepseek-flash"})
    original = dotenv_values(profiles.BUILTIN_DIR / f"{BASE}.env")

    rendered = env_of(profiles.render("cheap"))

    assert rendered == {**original, PRO_TASK: "deepseek-flash", profiles.RUNNING_PROFILE_ENV: "cheap"}


def test_only_differences_are_stored(isolated_store):
    models = {**profiles.load_profile(BASE).models, PRO_TASK: "deepseek-flash"}

    profiles.save_profile("cheap", BASE, models)

    assert (isolated_store / "cheap.json").read_text().count("_MODEL") == 1


@pytest.mark.parametrize("name, models, code", [
    ("../escape", {}, "invalid_name"),
    ("Upper Case", {}, "invalid_name"),
    (BASE, {}, "read_only"),
    ("mine", {"S3_RELAY_ENDPOINT": "deepseek-flash"}, "unknown_task"),
    ("mine", {PRO_TASK: "deepseek-flash\nTEXT_LLM_BACKEND=claude_wrapper"}, "unknown_model"),
    ("mine", {"VIDEO_PROMPT_MODEL": "deepseek-v4-pro"}, "needs_vision"),
    ("mine", {"MODEL_NAME": "deepseek-v4-pro"}, "needs_vision"),
    ("mine", {"COGNEE_LLM_MODEL": "sonnet"}, "gateway_only"),
])
def test_requests_that_cannot_be_honoured_write_nothing(isolated_store, name, models, code):
    with pytest.raises(profiles.ProfileError) as error:
        profiles.save_profile(name, BASE, models)

    assert error.value.code == code
    assert not isolated_store.exists()


def test_a_damaged_profile_falls_back_to_the_default(isolated_store):
    profiles.save_profile("mine", BASE, {})
    profiles.set_active("mine")
    # Hand edit that would send images to a model without vision.
    (isolated_store / "mine.json").write_text(
        '{"base": "%s", "models": {"VIDEO_PROMPT_MODEL": "deepseek-v4-pro"}}' % BASE)

    assert profiles.active_name() == BASE
    assert [profile.name for profile in profiles.list_profiles()] == profiles.builtin_names()


def test_the_profile_in_use_cannot_be_deleted():
    profiles.save_profile("mine", BASE, {})
    profiles.set_active("mine")
    with pytest.raises(profiles.ProfileError):
        profiles.delete_profile("mine")
    profiles.set_active(BASE)
    with pytest.raises(profiles.ProfileError):
        profiles.delete_profile("mine", in_use=("mine",))

    profiles.delete_profile("mine")

    assert [profile.name for profile in profiles.list_profiles()] == profiles.builtin_names()


# --- API ---------------------------------------------------------------------


class Backend:
    def __init__(self, active=0, queued=0):
        self.counts = {"active": active, "queued": queued, "concurrency": 1}

    def lane_snapshot(self):
        return {"default": self.counts}


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(route.router)
    app.dependency_overrides[get_api_user] = lambda: {"username": "local"}
    restarts: list[bool] = []
    monkeypatch.setattr(route, "is_ce_effective", lambda: True)
    monkeypatch.setattr(route, "get_task_backend", lambda: Backend())
    monkeypatch.setattr(route, "_restart_scheduled", False)
    monkeypatch.setattr(route, "_schedule_restart", lambda: restarts.append(True))
    monkeypatch.setenv(route.SUPERVISED_ENV, "1")
    client = TestClient(app)
    client.restarts = restarts
    return client


SAVE = {"name": "cheap", "base": BASE, "models": {PRO_TASK: "deepseek-flash"}}


def test_saving_activates_the_profile_and_restarts(api):
    response = api.post("/model-profiles/apply", json=SAVE)

    assert response.json()["data"]["restarting"] is True
    assert profiles.active_name() == "cheap"
    assert api.restarts == [True]


def test_running_tasks_block_the_restart_and_nothing_changes(api, monkeypatch, isolated_store):
    monkeypatch.setattr(route, "get_task_backend", lambda: Backend(active=1, queued=2))

    response = api.post("/model-profiles/apply", json=SAVE)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "tasks_running"
    assert response.json()["detail"]["unfinishedTasks"] == 3
    assert not isolated_store.exists() and api.restarts == []


def test_without_a_supervisor_it_saves_but_does_not_exit(api, monkeypatch):
    monkeypatch.delenv(route.SUPERVISED_ENV)

    response = api.post("/model-profiles/apply", json=SAVE)

    assert response.json()["data"]["restarting"] is False
    assert profiles.active_name() == "cheap" and api.restarts == []


def test_a_builtin_profile_can_be_selected_but_not_edited(api):
    edited = api.post("/model-profiles/apply", json={**SAVE, "name": BASE})
    selected = api.post("/model-profiles/apply", json={"name": BASE})

    assert edited.status_code == 400 and edited.json()["detail"]["code"] == "read_only"
    assert selected.status_code == 200


def test_the_listing_marks_the_tasks_that_need_vision(api):
    data = api.get("/model-profiles").json()["data"]

    assert data["active"] == BASE and "VIDEO_PROMPT_MODEL" in data["visionTasks"]
    assert data["profiles"][0]["models"][PRO_TASK] == "deepseek-v4-pro"


def test_the_enterprise_edition_has_no_profiles(api, monkeypatch):
    monkeypatch.setattr(route, "is_ce_effective", lambda: False)

    assert api.get("/model-profiles").status_code == 404
    assert api.post("/model-profiles/apply", json=SAVE).status_code == 404


def test_the_route_is_registered_on_the_app():
    from novelvideo.api import api_router

    app = FastAPI()
    app.include_router(api_router)

    assert any(path.endswith("/model-profiles/apply") for path in app.openapi()["paths"])


# --- scripts/start-gpu-stack.sh ----------------------------------------------

# Stands in for `uv`: each "API start" runs the next step of the scenario.
FAKE_UV = """#!/usr/bin/env bash
case "$*" in
  *"model_profiles marker"*) echo "$WORK/marker" ;;
  *"model_profiles render"*) echo "$WORK/active.env" ;;
  *"novelvideo api"*)
    echo "start supervised=$DRAMACLAW_API_SUPERVISED" >> "$WORK/log"
    if [ "$(grep -c start "$WORK/log")" -lt "$STARTS" ]; then touch "$WORK/marker"; exit 143; fi
    exit "$LAST_STATUS" ;;
esac
"""


def run_supervisor(tmp_path, starts: int, last_status: int):
    script = (REPO / "scripts" / "start-gpu-stack.sh").read_text()
    function = re.search(r"^supervise_api\(\) \{\n.*?^\}\n", script, re.M | re.S).group(0)
    uv = tmp_path / "uv"
    uv.write_text(FAKE_UV)
    uv.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", f"set -euo pipefail\nUV={uv}\n{function}\nsupervise_api"],
        env={**os.environ, "WORK": str(tmp_path), "STARTS": str(starts), "LAST_STATUS": str(last_status)},
        capture_output=True, text=True, timeout=30,
    )
    return result.returncode, (tmp_path / "log").read_text().splitlines()


def test_the_api_is_started_again_when_it_asks_for_a_restart(tmp_path):
    status, log = run_supervisor(tmp_path, starts=3, last_status=0)

    assert status == 0 and log == ["start supervised=1"] * 3
    assert not (tmp_path / "marker").exists()


def test_a_crash_ends_the_script_instead_of_looping(tmp_path):
    status, log = run_supervisor(tmp_path, starts=1, last_status=3)

    assert status == 3 and len(log) == 1


def test_claude_models_are_accepted_for_text_and_vision_tasks(isolated_store):
    saved = profiles.save_profile("claude-mix", BASE, {PRO_TASK: "sonnet", "VIDEO_PROMPT_MODEL": "opus"})

    assert saved.models[PRO_TASK] == "sonnet" and saved.models["VIDEO_PROMPT_MODEL"] == "opus"
    assert f"{PRO_TASK}=sonnet" in profiles.render("claude-mix")
    assert "TEXT_LLM_BACKEND=\n" in profiles.render("claude-mix")
