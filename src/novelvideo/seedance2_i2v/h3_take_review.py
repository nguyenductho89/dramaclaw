# SPDX-License-Identifier: Elastic-2.0
# Copyright (c) 2026 ClaymoreLab
"""A model reads each H3 take and says where it was cut badly. Reports only: it never changes a take.

The take planner is code: it guarantees its limits (``validate_takes``) but not that a cut makes sense. A reviewer
sees what the planner cannot, the content of the beats: two places or levels of one scene in one take, a long camera
move in the middle of a take, a montage mixed with ordinary beats, a jump in time. The issues are stored with each
take and shown beside the reason it starts; a person decides what to do.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field

from novelvideo.brainclaw_contract import BrainClawProfile
from novelvideo.models import beat_scene_ref
from novelvideo.time_of_day import time_of_day_label
from novelvideo.seedance2_i2v.prompt import _beat_spoken_text
from novelvideo.utils.language_guard import language_scope
from novelvideo.utils.source_language import DEFAULT_ASSET_LANGUAGE, AssetLanguage

logger = logging.getLogger(__name__)

MAX_TAKES_PER_CALL = 8
ISSUE_CODES = ("space_change", "long_move_inside", "montage_mixed", "time_jump", "other")
IssueCode = Literal["space_change", "long_move_inside", "montage_mixed", "time_jump", "other"]


class TakeIssue(BaseModel):
    code: IssueCode = Field(description="问题类型：space_change=同一 take 内换了地点或区域（例如楼梯底与楼梯顶、站台与车厢门口）；long_move_inside=一次连续运镜被夹在 take 中间；montage_mixed=快速插入镜头与普通镜头混在一个 take；time_jump=take 内有时间跳跃；other=其他")
    beats: list[int] = Field(default_factory=list, description="涉及的 beat 编号，必须来自该 take")
    note: str = Field(default="", description="一句话说明问题所在，引用 beat 内容")


class TakeReviewItem(BaseModel):
    anchor: int = Field(description="take 的首个 beat 编号")
    issues: list[TakeIssue] = Field(default_factory=list, description="该 take 的问题；没有问题就留空")


class TakeReviewOutput(BaseModel):
    reviews: list[TakeReviewItem] = Field(default_factory=list, description="按输入顺序，每个 take 一项")


class TakeIssueEN(TakeIssue):
    model_config = ConfigDict(title="TakeIssue")
    code: IssueCode = Field(description="Kind of problem: space_change = the take covers two places or areas (the bottom and the top of a staircase, a platform and a train doorway); long_move_inside = one continuous camera move sits in the middle of a take; montage_mixed = quick inserts mixed with ordinary beats in one take; time_jump = a jump in time inside the take; other = anything else")
    beats: list[int] = Field(default_factory=list, description="The beat numbers involved, taken from that take")
    note: str = Field(default="", description="One sentence saying what is wrong, quoting what the beats show")


class TakeReviewItemEN(TakeReviewItem):
    model_config = ConfigDict(title="TakeReviewItem")
    anchor: int = Field(description="The first beat number of the take")
    issues: list[TakeIssueEN] = Field(default_factory=list, description="The take's problems; leave empty when there is none")


class TakeReviewOutputEN(TakeReviewOutput):
    model_config = ConfigDict(title="TakeReviewOutput")
    reviews: list[TakeReviewItemEN] = Field(default_factory=list, description="One entry per take, in the input order")


REVIEW_SYSTEM_PROMPT_EN = """You review how a script was cut into video takes. A take is a run of consecutive beats that is rendered as ONE continuous video: the same people stay where they are, only the framing changes between beats.

For every take in the input, decide from its beats whether it should be cut differently. Report only real problems:
- space_change: the beats of one take happen in different places or areas of the scene (the bottom and the top of a staircase, a platform and the doorway of a train, one room and the corridor outside), so the characters would have to jump position inside one video.
- long_move_inside: one beat is a continuous movement across a space with the camera following (walking down stairs, along a platform, through a door) and the take also holds other beats around it, so the move cannot play in one piece.
- montage_mixed: a quick run of short inserts (an object, a sign, a clock face, a screen) shares a take with ordinary action beats.
- time_jump: the beats jump in time (a later moment, a flashback) inside one take.
- other: anything else that makes the take a poor single video.

Rules:
- Judge from the beat texts and the camera_kind, scene and time_of_day fields given. Do not invent facts.
- A close-up insert between ordinary beats of the same place is normal; do not report it.
- Different framing of the same place and people is normal; do not report it.
- Every beat number you list must belong to that take. Give one sentence per issue, quoting what the beats show.
- A take without a real problem gets an empty issues list. Return one entry per take, in the input order."""

REVIEW_SYSTEM_PROMPT = """你负责审查剧本被切成视频 take 的方式。take 是一段连续 beat，会被渲染成一个连续的视频：人物位置保持不变，beat 之间只变景别和机位。

对输入中的每个 take，根据其 beat 判断是否应该换一种切法，只报告真实问题：
- space_change：同一 take 内的 beat 发生在场景的不同地点或区域（楼梯底与楼梯顶、站台与车厢门口、房间与门外走廊），人物需要在一个视频里瞬移。
- long_move_inside：某个 beat 是一次连续穿过空间并有镜头跟随的运动（走下楼梯、沿站台走、穿过门），而 take 里还有其他 beat，这次运动无法完整播放。
- montage_mixed：一连串快速的短插入镜头（物件、招牌、钟面、屏幕）与普通动作 beat 混在同一 take。
- time_jump：take 内的 beat 在时间上跳跃（之后的时刻、闪回）。
- other：其他使该 take 不适合作为一个视频的问题。

规则：
- 依据给出的 beat 文本以及 camera_kind、scene、time_of_day 字段判断，不要编造事实。
- 同一地点普通 beat 之间夹一个特写插入镜头是正常的，不要报告。
- 同一地点同一批人物的不同景别是正常的，不要报告。
- 列出的 beat 编号必须属于该 take；每个问题一句话，引用 beat 所示内容。
- 没有真实问题的 take，issues 留空。按输入顺序，每个 take 一项。"""


def create_take_review_agent(language: AssetLanguage = DEFAULT_ASSET_LANGUAGE):
    from pydantic_ai import Agent

    from novelvideo.config import get_newapi_structured_output_model_settings, get_newapi_text_pydantic_model
    from novelvideo.model_gateway_runtime import model_gateway_output_retries

    english = language == "en"
    return Agent(
        # The same model setting as the H3 prompt composer: both are H3 planning, and one more setting would fall back
        # to the built-in profile's model in every custom profile that does not list it.
        get_newapi_text_pydantic_model(
            "H3_PROMPT_COMPOSER_MODEL",
            brainclaw_profile=BrainClawProfile.H3_PROMPT_COMPOSITION,
            capability="text.generate.workflow",
        ),
        system_prompt=REVIEW_SYSTEM_PROMPT_EN if english else REVIEW_SYSTEM_PROMPT,
        model_settings=get_newapi_structured_output_model_settings(),
        output_type=TakeReviewOutputEN if english else TakeReviewOutput,
        retries={"output": model_gateway_output_retries(2)},
        name="H3 Take Reviewer",
    )


def review_groups(takes: list[dict[str, Any]], beats: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Chains of consecutive takes in the same scene, at most ``MAX_TAKES_PER_CALL`` each: the reviewer judges a cut
    against its neighbours, and a scene change is a cut nobody has to review."""
    by_number = {int(b["beat_number"]): b for b in beats}

    def scene(take: dict[str, Any]) -> str:
        ref = beat_scene_ref(by_number[take["anchor"]])
        return ref.scene_id if ref else ""

    groups: list[list[dict[str, Any]]] = []
    for take in sorted(takes, key=lambda t: t["anchor"]):
        if groups and scene(groups[-1][-1]) == scene(take) and len(groups[-1]) < MAX_TAKES_PER_CALL:
            groups[-1].append(take)
        else:
            groups.append([take])
    return groups


def build_review_task(
    group: list[dict[str, Any]], beats: list[dict[str, Any]], language: AssetLanguage = DEFAULT_ASSET_LANGUAGE
) -> tuple[str, list[str]]:
    """The JSON the reviewer reads, and every text it carries (for the language guard)."""
    by_number = {int(b["beat_number"]): b for b in beats}
    carried: list[str] = []
    items = []
    for take in group:
        rows = []
        for n in take["beats"]:
            beat = by_number[n]
            ref = beat_scene_ref(beat)
            text = str(beat.get("visual_description") or "")
            spoken = _beat_spoken_text(beat)
            carried += [text, spoken, ref.scene_id if ref else ""]
            rows.append({
                "beat": n, "text": text, "spoken": spoken, "camera_kind": beat.get("camera_kind") or "continuous",
                "scene": ref.scene_id if ref else "",
                # The stored key is Chinese ("夜晚"); an English project reads its English label.
                "time_of_day": time_of_day_label(beat.get("time_of_day"), "en" if language == "en" else "zh"),
            })
        items.append({"anchor": take["anchor"], "kind": take.get("kind"), "starts_because": take.get("split_reason"), "beats": rows})
    return "Review these takes.\n\n" + json.dumps({"takes": items}, ensure_ascii=False, indent=1), [c for c in carried if c]


def clean_issues(output: Any, group: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    """Issues per anchor, keeping only anchors of the group, beats of that take and known codes."""
    members = {t["anchor"]: set(t["beats"]) for t in group}
    out: dict[int, list[dict[str, Any]]] = {anchor: [] for anchor in members}
    for item in getattr(output, "reviews", []) or []:
        anchor = int(item.anchor)
        if anchor not in members:
            continue
        for issue in item.issues:
            code = issue.code if issue.code in ISSUE_CODES else "other"
            beats = [n for n in issue.beats if n in members[anchor]]
            note = str(issue.note or "").strip()
            if note:
                out[anchor].append({"code": code, "beats": beats, "note": note})
    return out


async def review_takes(
    takes: list[dict[str, Any]],
    beats: list[dict[str, Any]],
    language: AssetLanguage = DEFAULT_ASSET_LANGUAGE,
    *,
    agent: Any = None,
    on_progress: Callable[[int, int], Awaitable[None] | None] | None = None,
) -> dict[int, list[dict[str, Any]]]:
    """Review every take; returns the issues per anchor (an empty list means the reviewer found none)."""
    agent = agent or create_take_review_agent(language)
    groups = review_groups(takes, beats)
    result: dict[int, list[dict[str, Any]]] = {}
    for index, group in enumerate(groups, 1):
        task, carried = build_review_task(group, beats, language)
        with language_scope(language, supplied=carried):
            run = await agent.run(task)
        result.update(clean_issues(run.output, group))
        if on_progress is not None:
            maybe = on_progress(index, len(groups))
            if maybe is not None:
                await maybe
    return result


def apply_reviews(
    takes: list[dict[str, Any]], reviews: dict[int, list[dict[str, Any]]], reviewed_at: str
) -> list[dict[str, Any]]:
    """The takes with ``review: {issues, reviewed_at}`` set for every reviewed anchor; the rest is left as it is."""
    out = []
    for take in takes:
        if take["anchor"] in reviews:
            take = {**take, "review": {"issues": reviews[take["anchor"]], "reviewed_at": reviewed_at}}
        out.append(take)
    return out
