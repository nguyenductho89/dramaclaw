import json

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

from novelvideo.utils.tool_call_json import (
    repair_prompted_json_answer,
    repair_prompted_json_text,
    repair_tool_call_arguments,
    strip_trailing_closers,
)

GOOD = json.dumps({"characters": [{"name": "Maya", "evidence": [{"quote": "Hi."}]}]})


def test_valid_json_is_untouched():
    assert strip_trailing_closers(GOOD) == GOOD


def test_stray_closing_brace_is_removed():
    assert strip_trailing_closers(GOOD + "}") == GOOD
    assert strip_trailing_closers(GOOD + "}\n") == GOOD


def test_truncated_or_broken_json_is_left_for_the_retry():
    cut = GOOD[:-2]
    assert strip_trailing_closers(cut) == cut
    junk = GOOD + "} extra"
    assert strip_trailing_closers(junk) == junk
    assert strip_trailing_closers("") == ""


def test_response_parts_are_repaired_and_dict_args_are_ignored():
    fixed = ToolCallPart("final_result", GOOD + "}")
    as_dict = ToolCallPart("final_result", {"characters": []})
    response = ModelResponse(parts=[TextPart("x"), fixed, as_dict])
    repair_tool_call_arguments(response)
    assert fixed.args == GOOD
    assert as_dict.args == {"characters": []}


RAW_NEWLINE = '{"scenes": [{"environment_prompt": "FRONT: a hall\nLEFT: a door"}]}'.replace("\\n", "\n")


def test_a_raw_line_break_inside_a_string_is_repaired():
    assert "\n" in RAW_NEWLINE
    repaired = repair_prompted_json_text(RAW_NEWLINE)
    assert json.loads(repaired) == {
        "scenes": [{"environment_prompt": "FRONT: a hall\nLEFT: a door"}]
    }


def test_a_fenced_answer_is_repaired_and_comes_back_without_the_fence():
    repaired = repair_prompted_json_text("```json\n" + RAW_NEWLINE + "\n```")
    assert not repaired.startswith("```")
    assert json.loads(repaired)["scenes"][0]["environment_prompt"].startswith("FRONT")


def test_valid_prose_and_unfixable_text_are_returned_as_given():
    fenced = "```json\n" + GOOD + "\n```"
    for text in (GOOD, fenced, "A plain sentence.", '{"a": "unescaped "quote" here"}', '{"a": 1', ""):
        assert repair_prompted_json_text(text) == text


def test_only_text_parts_are_repaired():
    response = ModelResponse(
        parts=[TextPart(content=RAW_NEWLINE), ToolCallPart(tool_name="t", args=RAW_NEWLINE)]
    )
    repair_prompted_json_answer(response)
    assert json.loads(response.parts[0].content)
    assert response.parts[1].args == RAW_NEWLINE
