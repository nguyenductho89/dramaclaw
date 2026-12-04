import pytest

from novelvideo.generators import prop_print as pp
from novelvideo.generators.nanobanana_prop import build_prop_reference_prompt

BEATS = [
    {"visual_description": 'Maya sits. The [[newspaper]] headline reads: "YOUNG WOMAN DIES AFTER FALLING ON CHICAGO L PLATFORM," held in her hands.'},
    {"visual_description": 'She says "Hello there" as the [[phone]] screen shows "GET ON". The [[newspaper]] photo is her own face.'},
    {"visual_description": 'The [[newspaper]] headline reads: "YOUNG WOMAN DIES AFTER FALLING ON CHICAGO L PLATFORM," again.'},
]


@pytest.mark.parametrize("name,prompt,kind", [
    ("newspaper", "", "print"), ("Poster", "", "print"), ("phone", "a glowing slab", "screen"),
    ("smartphone", "", "screen"), ("lantern", "a brass lantern", "plain"),
    ("prop_7", "A folded newspaper with grey newsprint.", "print"),   # the name says nothing, the description does
    ("bag", "A canvas ad bag", "print"),
    ("adapter", "a travel adapter", "plain"),  # "ad" inside another word is not an advert
])
def test_print_kind_from_the_name_then_the_description(name, prompt, kind):
    assert pp.prop_print_kind(name, prompt) == kind


def test_print_lines_are_split_to_six_words_and_cjk_to_twelve_characters():
    assert pp.split_print_lines("YOUNG WOMAN DIES AFTER FALLING ON CHICAGO L PLATFORM") == [
        "YOUNG WOMAN DIES AFTER FALLING ON", "CHICAGO L PLATFORM"]
    assert pp.split_print_lines("  ") == []
    assert pp.split_print_lines("一二三四五六七八九十甲乙丙丁") == ["一二三四五六七八九十甲乙", "丙丁"]


def test_script_print_lines_come_from_quotes_in_sentences_that_name_the_prop():
    lines = pp.script_print_lines("newspaper", BEATS)
    assert lines == ["YOUNG WOMAN DIES AFTER FALLING ON", "CHICAGO L PLATFORM"]  # once, in script order
    assert pp.script_print_lines("phone", BEATS) == ["GET ON"]  # callers skip screens; the function only reads quotes
    assert "Hello there" not in sum((pp.script_print_lines(n, BEATS) for n in ("newspaper", "phone")), [])
    assert pp.script_print_lines("lantern", BEATS) == []


def test_sheet_prompt_for_a_print_prop_lists_its_lines_and_drops_the_blanket_ban():
    prompt = build_prop_reference_prompt("A folded broadsheet newspaper", prop_name="newspaper",
                                         print_lines=["YOUNG WOMAN DIES AFTER FALLING ON", "CHICAGO L PLATFORM"])
    assert '1. "YOUNG WOMAN DIES AFTER FALLING ON"' in prompt and '2. "CHICAGO L PLATFORM"' in prompt
    assert "No readable writing anywhere" not in prompt and "No text," not in prompt
    assert "its own back page, back cover or reverse side" in prompt and "straps, seams" not in prompt
    assert "other than the lines listed above" in prompt


def test_sheet_prompt_keeps_the_ban_for_plain_props_and_blanks_screens():
    plain = build_prop_reference_prompt("A brass lantern", prop_name="lantern")
    assert "No readable writing anywhere" in plain and "straps, seams" in plain
    assert "readable letters, Chinese characters, or English words" in plain
    screen = build_prop_reference_prompt("A black smartphone", prop_name="phone", print_lines=["GET ON"])
    assert "GET ON" not in screen and "dark glass or a plain neutral lock screen" in screen
    unwritten = build_prop_reference_prompt("A folded newspaper", prop_name="newspaper")  # no text in the script
    assert "No readable writing anywhere" in unwritten and "its own back page" in unwritten


def test_print_mismatch_finds_missing_lines_and_invented_ones():
    expected = ["YOUNG WOMAN DIES AFTER FALLING ON", "CHICAGO L PLATFORM"]
    ok = pp.print_mismatch(expected, "YOUNG WOMAN DIES AFTER FALLING ON\nCHICAGO L PLATFORM")
    assert ok == {"missing": [], "extra": []}
    bad = pp.print_mismatch(expected, "PRODIEGRAPHY\nYOUNG WOMAN DIES AFTER FALLING ON")
    assert bad == {"missing": ["CHICAGO L PLATFORM"], "extra": ["PRODIEGRAPHY"]}
    assert pp.print_mismatch([], "PRODIEGRAPHY") == {"missing": [], "extra": ["PRODIEGRAPHY"]}


@pytest.mark.asyncio
async def test_reading_print_returns_nothing_when_the_vision_call_fails_or_sees_none(monkeypatch, tmp_path):
    from novelvideo.director_world import scene_analysis_gateway

    async def none(**_):
        return "NONE"

    async def boom(**_):
        raise RuntimeError("down")

    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", none)
    assert await pp.read_print(tmp_path / "x.png") == ""
    monkeypatch.setattr(scene_analysis_gateway, "analyze_scene_references", boom)
    assert await pp.read_print(tmp_path / "x.png") == ""
