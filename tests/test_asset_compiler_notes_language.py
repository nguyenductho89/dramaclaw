"""Annotations AssetCompiler writes on scenes are shown to the user, so they follow the project language."""

from __future__ import annotations

import pytest

from novelvideo.agents.asset_compiler import AssetCompiler, DerivedSceneRequirement, _compiler_note
from novelvideo.models import NovelScene
from novelvideo.utils.language_guard import foreign_han_runs


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("ai_reconcile", {"episode": 1}),
        ("narrated", {"episode": 2}),
        ("derived", {"parent": "Platform"}),
        ("plate", {"parent": "Platform", "episode": 3}),
    ],
)
def test_notes_are_english_for_english_projects_and_chinese_otherwise(kind, values):
    english = _compiler_note(kind, "en", **values)
    chinese = _compiler_note(kind, "zh", **values)

    assert not foreign_han_runs(english)
    assert "AssetCompiler" in english and "AssetCompiler" in chinese
    assert foreign_han_runs(chinese)


def test_a_derived_scene_note_follows_the_language_it_is_built_for():
    parent = NovelScene(name="Platform", scene_type="interior")
    requirement = DerivedSceneRequirement(label="Snowy", description="Snow on the rails")

    english = AssetCompiler._build_derived_scene(parent, requirement, "en")
    default = AssetCompiler._build_derived_scene(parent, requirement)

    assert english.notes == "Derived by AssetCompiler from scene Platform"
    assert default.notes == english.notes  # the project default is English


async def test_an_upper_case_heading_finds_the_scene_stored_in_title_case():
    """English screenplay headings are upper case; the stored scene name is not."""
    from novelvideo.agents.asset_compiler import AssetCompiler

    scene = NovelScene(name="Chicago L Platform", aliases=["the platform"], scene_type="interior")

    class _Store:
        async def get_scene(self, name):
            return scene if name == scene.name else None

        async def list_scenes(self):
            return [scene]

    compiler = AssetCompiler(_Store())

    assert await compiler._find_matching_scene("CHICAGO L PLATFORM") is scene
    assert await compiler._find_matching_scene("THE PLATFORM") is scene
    assert await compiler._find_existing_base_scene_by_name_or_alias(["CHICAGO L PLATFORM"]) is scene
    assert await compiler._find_matching_scene("CHICAGO L TRAIN CAR") is None
