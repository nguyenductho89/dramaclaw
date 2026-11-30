"""Built-in recipes and skills have an English version, and English projects use it."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from english_request_harness import RequestRecorder  # noqa: E402
from novelvideo.freezone import recipe_runtime  # noqa: E402
from novelvideo.freezone.agent_catalog_schema import validate_agent_config_item  # noqa: E402
from novelvideo.utils.language_guard import foreign_han_runs  # noqa: E402

BUILTINS = Path(__file__).resolve().parents[1] / "src/novelvideo/freezone/agent_catalog/builtins"
HAN = re.compile(r"[㐀-鿿　-〿＀-￯]")


def _items(kind: str) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((BUILTINS / kind).glob("*.json"))]


@pytest.mark.parametrize("kind", ["recipes", "skills"])
def test_every_builtin_has_a_complete_english_version(kind):
    for item in _items(kind):
        validated = validate_agent_config_item(kind, item)
        english = validated.get("en")
        assert english, f"{kind}/{item['id']} has no en block"
        assert not HAN.search(json.dumps(english, ensure_ascii=False)), item["id"]
        if kind == "recipes":
            assert len(english.get("must_have_items", [])) == len(item.get("must_have_items", [])), item["id"]
            assert not item.get("description") or english.get("description"), item["id"]
        else:
            assert len(english["planning"]["conduct_rules"]) == len(item["planning"]["conduct_rules"])
            assert len(english["evaluation"]["domain_constraints"]) == len(
                item["evaluation"]["domain_constraints"]
            )


def test_localizing_swaps_model_facing_text_only_for_english():
    recipe = _items("recipes")[0]
    english = recipe_runtime.localize_catalog_item(recipe, "en")

    assert english["system_prompt"] == recipe["en"]["system_prompt"]
    assert english["id"] == recipe["id"] and english["output_kind"] == recipe["output_kind"]
    assert recipe_runtime.localize_catalog_item(recipe, "zh") is recipe
    user_authored = {k: v for k, v in recipe.items() if k != "en"}
    assert recipe_runtime.localize_catalog_item(user_authored, "en") is user_authored

    skill = _items("skills")[0]
    localized = recipe_runtime.localize_catalog_item(skill, "en")
    assert localized["planning"]["conduct_rules"] == skill["en"]["planning"]["conduct_rules"]
    assert localized["planning"]["planning_notes"] == skill["en"]["planning"]["planning_notes"]
    assert localized["triggers"] == skill["triggers"]


def test_the_cache_key_depends_on_the_language():
    recipe = {"id": "r", "version": "1", "system_prompt": "p"}
    keys = {
        recipe_runtime._cache_key(recipe=recipe, task="t", node_kind="image", language=lang)
        for lang in ("zh", "en")
    }
    assert len(keys) == 2


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr(
        recipe_runtime,
        "list_user_agent_config_items",
        lambda _user, kind: _items(kind),
    )
    monkeypatch.setattr(recipe_runtime, "_read_persistent_prompt", lambda *_a: None)
    monkeypatch.setattr(recipe_runtime, "_write_persistent_prompt", lambda *_a: None)
    recipe_runtime._prompt_cache.clear()


@pytest.mark.parametrize("node_prompt", ["A fox in the snow.", "雪地里的狐狸。"])
async def test_english_projects_send_the_english_recipe_and_skill(monkeypatch, catalog, node_prompt):
    recorder = RequestRecorder()
    shared = recorder.model("a compiled prompt")
    monkeypatch.setattr("novelvideo.config.get_newapi_text_pydantic_model", lambda *a, **k: shared)
    skill = next(s for s in _items("skills") if "ad-ip-character-anchor" in s["allowed_recipe_ids"])

    await recipe_runtime.compile_recipe_prompt_result(
        username="tester",
        recipe_id="ad-ip-character-anchor",
        node_kind="image",
        node_prompt=node_prompt,
        user_goal="Make an ad.",
        skill_id=skill["id"],
        language="en",
    )

    recorder.assert_english_in_scope()
    template, carried = recorder.requests[0]
    sent = " ".join(text for _, text in [*template, *carried])
    assert "Trusted Recipe instructions" in sent


async def test_chinese_projects_still_send_the_chinese_recipe(monkeypatch, catalog):
    recorder = RequestRecorder()
    shared = recorder.model("compiled")
    monkeypatch.setattr("novelvideo.config.get_newapi_text_pydantic_model", lambda *a, **k: shared)

    await recipe_runtime.compile_recipe_prompt_result(
        username="tester",
        recipe_id="ad-ip-character-anchor",
        node_kind="image",
        node_prompt="一只狐狸",
        language="zh",
    )

    template, carried = recorder.requests[0]
    assert foreign_han_runs(" ".join(text for _, text in [*template, *carried]))


async def test_a_user_authored_chinese_recipe_is_carried_data_in_an_english_project(
    monkeypatch, catalog
):
    custom = {
        "schema_version": "dramaclaw.recipe.v1",
        "id": "my-own",
        "enabled": True,
        "version": "1",
        "name": "我的配方",
        "output_kind": "image",
        "action_keys": ["my-own"],
        "system_prompt": "你是我的助手。",
        "planning_prompt": "规划",
        "result_summary": "摘要",
    }
    monkeypatch.setattr(
        recipe_runtime,
        "list_user_agent_config_items",
        lambda _user, kind: [custom] if kind == "recipes" else [],
    )
    recorder = RequestRecorder()
    shared = recorder.model("compiled")
    monkeypatch.setattr("novelvideo.config.get_newapi_text_pydantic_model", lambda *a, **k: shared)

    await recipe_runtime.compile_recipe_prompt_result(
        username="tester", recipe_id="my-own", node_kind="image", node_prompt="A fox.", language="en"
    )

    recorder.assert_english_in_scope()
