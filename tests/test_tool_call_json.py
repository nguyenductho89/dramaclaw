import json

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

from novelvideo.utils.tool_call_json import repair_tool_call_arguments, strip_trailing_closers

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
