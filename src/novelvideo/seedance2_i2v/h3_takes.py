"""Group consecutive beats into H3 takes: one clip per place and moment, not one clip per beat.

A take is a run of beats in the same scene (and variant) at the same time of day. Its beats are split into
segments of at most ``TAKE_SEGMENT_MAX_SECONDS``; a take of one segment renders as one H3 clip, a take of two to
``TAKE_MAX_SEGMENTS`` segments renders through the multishot sampler, which carries the last frame of a segment into
the next. Segments of a take all have the same length because the sampler takes a single ``frames_per_shot``.

Camera kinds follow the way ad-with-skills cut its chains: a long camera move gets a take of its own (H3 merges or
drops consecutive moves in one prompt) and a run of montage inserts gets one too.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from novelvideo.models import beat_scene_ref
from novelvideo.seedance2_i2v.prompt import _beat_spoken_text
from novelvideo.utils.source_language import DEFAULT_ASSET_LANGUAGE, AssetLanguage
from novelvideo.utils.speech_duration import estimate_speech_seconds

TAKE_SEGMENT_MAX_SECONDS = 14  # whole seconds; 14 s is 336 frames, which the 17k+5 grid rounds to 345 (14.375 s)
TAKE_MAX_SEGMENTS = 4
TAKE_MIN_SECONDS = 4
SINGLE_CLIP_MAX_REFERENCES = 9  # H3 v16 reference images
MULTISHOT_MAX_REFERENCES = 3  # the multishot sampler batches 3 reference images shared by all segments
SPEECH_PAD_SECONDS = 1.0
SILENT_BEAT_SECONDS = 3.0
MONTAGE_BEAT_SECONDS = 2.0

CameraKind = Literal["continuous", "long_move", "montage"]
TakeKind = Literal["dialogue", "continuous", "long_move", "montage"]
SplitReason = Literal[
    "start", "scene", "time_of_day", "references", "length", "long_move", "montage", "camera"
]

_NOTES = {
    "en": {
        "dialogue": "Dialogue in {place}, beats {span}",
        "continuous": "Same place and angle: {place}, beats {span}",
        "long_move": "Long camera move: {place}, beat {span}",
        "montage": "Montage: {count} inserts, beats {span}",
        "multishot": "Multishot, {segments} segments of {seconds} s",
    },
    "zh": {
        "dialogue": "对白场景：{place}，节拍 {span}",
        "continuous": "同一地点同一机位：{place}，节拍 {span}",
        "long_move": "长镜头运镜：{place}，节拍 {span}",
        "montage": "蒙太奇：{count} 个插入镜头，节拍 {span}",
        "multishot": "多镜头接力，{segments} 段，每段 {seconds} 秒",
    },
}


@dataclass
class H3Take:
    anchor: int
    beats: list[int]
    segments: list[list[int]]
    seconds: int  # length of every segment
    engine: Literal["v16", "multishot"]
    kind: TakeKind
    split_reason: SplitReason
    note: str = ""
    references: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def beat_camera_kind(beat: dict[str, Any]) -> CameraKind:
    value = str(beat.get("camera_kind") or "").strip()
    return value if value in ("long_move", "montage") else "continuous"  # type: ignore[return-value]


def demote_lone_montage(beats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A montage is a run of short inserts rendered together. A single insert between ordinary beats stays inside the
    take around it (a close-up of a phone belongs to the scene it interrupts), so it is treated as continuous."""
    kinds = [beat_camera_kind(b) for b in beats]
    out = []
    for index, beat in enumerate(beats):
        alone = (
            kinds[index] == "montage"
            and (index == 0 or kinds[index - 1] != "montage")
            and (index + 1 == len(beats) or kinds[index + 1] != "montage")
        )
        out.append({**beat, "camera_kind": ""} if alone else beat)
    return out


def beat_seconds(
    beat: dict[str, Any], language: AssetLanguage = DEFAULT_ASSET_LANGUAGE
) -> float:
    """Seconds a beat needs inside a take: its spoken line plus a pause, else a fixed beat of action."""
    speech = estimate_speech_seconds(_beat_spoken_text(beat), language)
    if speech:
        return min(max(speech + SPEECH_PAD_SECONDS, SILENT_BEAT_SECONDS), float(TAKE_SEGMENT_MAX_SECONDS))
    if beat_camera_kind(beat) == "montage":
        return MONTAGE_BEAT_SECONDS
    return SILENT_BEAT_SECONDS


def _scene_key(beat: dict[str, Any]) -> tuple[str, str]:
    ref = beat_scene_ref(beat)
    return (ref.scene_id, ref.variant_id) if ref else ("", "")


def _real_ids(values: Any) -> list[str]:
    """Ids without the `__NO_CHARACTER__` / `__NO_PROP__` placeholders, which have no picture."""
    return [
        str(v) for v in values or []
        if str(v).strip() and not (str(v).startswith("__") and str(v).endswith("__"))
    ]


def _identity_ids(beat: dict[str, Any]) -> list[str]:
    return _real_ids(beat.get("detected_identities"))


def _prop_ids(beat: dict[str, Any]) -> list[str]:
    return _real_ids(beat.get("detected_props"))


def beat_references(beat: dict[str, Any]) -> set[str]:
    """What the clip of this beat needs a reference picture for: the scene, its identities and its props."""
    scene_id, variant_id = _scene_key(beat)
    refs = {f"scene:{scene_id}:{variant_id}"} if scene_id else set()
    refs.update(f"identity:{v}" for v in _identity_ids(beat))
    refs.update(f"prop:{v}" for v in _prop_ids(beat))
    return refs


def _pack_segments(seconds: list[float]) -> tuple[list[list[int]], int]:
    """Split beat indexes into segments of at most TAKE_SEGMENT_MAX_SECONDS that carry beats whole, balanced so no
    segment is much shorter than the others; returns the segments and their common length in whole seconds."""
    total = sum(seconds)
    count = max(1, math.ceil(total / TAKE_SEGMENT_MAX_SECONDS))
    target = total / count
    segments: list[list[int]] = [[]]
    sums = [0.0]
    for index, secs in enumerate(seconds):
        if segments[-1] and (
            sums[-1] + secs > TAKE_SEGMENT_MAX_SECONDS
            or (len(segments) < count and sums[-1] + secs / 2 > target)
        ):
            segments.append([])
            sums.append(0.0)
        segments[-1].append(index)
        sums[-1] += secs
    length = min(TAKE_SEGMENT_MAX_SECONDS, max(TAKE_MIN_SECONDS, math.ceil(max(sums))))
    return segments, length


def _place(beat: dict[str, Any]) -> str:
    scene_id, _ = _scene_key(beat)
    return scene_id or "?"


def _span(numbers: list[int]) -> str:
    return str(numbers[0]) if len(numbers) == 1 else f"{numbers[0]}-{numbers[-1]}"


def _finish(
    beats: list[dict[str, Any]], reason: SplitReason, language: AssetLanguage
) -> H3Take:
    seconds = [beat_seconds(b, language) for b in beats]
    numbers = [int(b["beat_number"]) for b in beats]
    index_segments, length = _pack_segments(seconds)
    segments = [[numbers[i] for i in seg] for seg in index_segments]
    camera = beat_camera_kind(beats[0])
    spoken = any(_beat_spoken_text(b) for b in beats)
    kind: TakeKind = camera if camera != "continuous" else ("dialogue" if spoken else "continuous")
    refs: list[str] = []
    for beat in beats:
        refs.extend(r for r in sorted(beat_references(beat)) if r not in refs)
    engine = "v16" if len(segments) == 1 else "multishot"
    texts = _NOTES.get(language, _NOTES["en"])
    note = texts[kind].format(place=_place(beats[0]), span=_span(numbers), count=len(beats))
    if engine == "multishot":
        note = f"{note}. {texts['multishot'].format(segments=len(segments), seconds=length)}"
    return H3Take(
        anchor=numbers[0], beats=numbers, segments=segments, seconds=length, engine=engine,
        kind=kind, split_reason=reason, note=note, references=refs,
    )


def plan_h3_takes(
    beats: list[dict[str, Any]], language: AssetLanguage = DEFAULT_ASSET_LANGUAGE
) -> list[H3Take]:
    """Takes for beats in display order. Every beat belongs to exactly one take; the first beat is its anchor."""
    beats = demote_lone_montage(beats)
    takes: list[H3Take] = []
    run: list[dict[str, Any]] = []
    run_refs: set[str] = set()
    run_seconds: list[float] = []
    reason: SplitReason = "start"

    def flush(next_reason: SplitReason) -> None:
        nonlocal run, run_refs, run_seconds, reason
        if run:
            takes.append(_finish(run, reason, language))
        run, run_refs, run_seconds, reason = [], set(), [], next_reason

    for beat in beats:
        secs = beat_seconds(beat, language)
        camera = beat_camera_kind(beat)
        refs = beat_references(beat)
        if run:
            previous = beat_camera_kind(run[-1])
            first = run[0]
            merged = run_refs | refs
            segments = len(_pack_segments(run_seconds + [secs])[0])
            limit = SINGLE_CLIP_MAX_REFERENCES if segments == 1 else MULTISHOT_MAX_REFERENCES
            why: SplitReason | None = None
            if _scene_key(beat) != _scene_key(first):
                why = "scene"
            elif beat.get("time_of_day") != first.get("time_of_day"):
                why = "time_of_day"
            elif camera == "long_move" or previous == "long_move":
                why = "long_move"
            elif camera != previous:
                why = "montage" if "montage" in (camera, previous) else "camera"
            elif len(merged) > limit:
                why = "references"
            elif segments > TAKE_MAX_SEGMENTS:
                why = "length"
            if why:
                flush(why)
        run.append(beat)
        run_refs |= refs
        run_seconds.append(secs)
    flush("start")
    return takes


class H3TakePlanError(RuntimeError):
    """The planner produced a take plan that breaks a constraint it is meant to guarantee (a bug, not bad input)."""


def validate_takes(
    takes: list[dict[str, Any]], beats: list[dict[str, Any]], language: AssetLanguage = DEFAULT_ASSET_LANGUAGE
) -> list[str]:
    """Constraint violations of a take plan, as readable lines; an empty list means the plan holds.

    Checks what the planner promises and a render depends on: every beat in exactly one take, the beats of a take
    consecutive in display order with the first as anchor, one place and moment per take, segments of at most
    ``TAKE_SEGMENT_MAX_SECONDS`` that partition the take and share one length, at most ``TAKE_MAX_SEGMENTS`` of them,
    reference pictures within what the engine takes, and the engine matching the segment count."""
    problems: list[str] = []
    beats = demote_lone_montage(beats)
    order = [int(b["beat_number"]) for b in beats]
    position = {n: i for i, n in enumerate(order)}
    by_number = {int(b["beat_number"]): b for b in beats}

    seen: dict[int, int] = {}
    for take in takes:
        anchor = take.get("anchor")
        numbers = [int(n) for n in take.get("beats") or []]
        label = f"take {anchor}"
        if not numbers:
            problems.append(f"{label} has no beats")
            continue
        for n in numbers:
            if n not in by_number:
                problems.append(f"{label} lists beat {n}, which the episode does not have")
            elif n in seen:
                problems.append(f"beat {n} is in take {seen[n]} and take {anchor}")
            seen[n] = int(anchor) if anchor is not None else -1
        known = [n for n in numbers if n in by_number]
        if len(known) != len(numbers):
            continue
        if numbers[0] != anchor:
            problems.append(f"{label}: the anchor is not its first beat ({numbers[0]})")
        if [position[n] for n in numbers] != list(range(position[numbers[0]], position[numbers[0]] + len(numbers))):
            problems.append(f"{label}: its beats {numbers} are not consecutive in display order")
        members = [by_number[n] for n in numbers]
        if len({_scene_key(b) for b in members}) > 1:
            problems.append(f"{label}: its beats are in more than one scene or variant")
        if len({b.get("time_of_day") for b in members}) > 1:
            problems.append(f"{label}: its beats are at more than one time of day")

        segments = [[int(n) for n in seg] for seg in take.get("segments") or []]
        if [n for seg in segments for n in seg] != numbers:
            problems.append(f"{label}: its segments do not carry its beats once each in order")
        if not 1 <= len(segments) <= TAKE_MAX_SEGMENTS:
            problems.append(f"{label}: {len(segments)} segments (1 to {TAKE_MAX_SEGMENTS} allowed)")
        sums = [sum(beat_seconds(by_number[n], language) for n in seg if n in by_number) for seg in segments]
        if sums and max(sums) > TAKE_SEGMENT_MAX_SECONDS + 1e-9:
            problems.append(f"{label}: a segment needs {max(sums):.1f} s, over {TAKE_SEGMENT_MAX_SECONDS} s")
        length = take.get("seconds")
        if not isinstance(length, int) or not TAKE_MIN_SECONDS <= length <= TAKE_SEGMENT_MAX_SECONDS:
            problems.append(f"{label}: segment length {length!r} is outside {TAKE_MIN_SECONDS}-{TAKE_SEGMENT_MAX_SECONDS} s")
        elif sums and length < math.ceil(max(sums)) - 1e-9 and max(sums) <= TAKE_SEGMENT_MAX_SECONDS:
            problems.append(f"{label}: segment length {length} s is shorter than the {max(sums):.1f} s its beats need")
        refs: set[str] = set()
        for b in members:
            refs |= beat_references(b)
        limit = SINGLE_CLIP_MAX_REFERENCES if len(segments) <= 1 else MULTISHOT_MAX_REFERENCES
        if len(refs) > limit:
            problems.append(f"{label}: {len(refs)} reference pictures, the engine takes {limit}")
        engine = "v16" if len(segments) <= 1 else "multishot"
        if take.get("engine") != engine:
            problems.append(f"{label}: engine {take.get('engine')!r} for {len(segments)} segment(s), expected {engine!r}")

    for n in order:
        if n not in seen:
            problems.append(f"beat {n} is in no take")
    return problems


async def refresh_h3_takes(store: Any, episode_number: int, language: AssetLanguage) -> list[H3Take]:
    """Plan the episode's takes from its stored beats and replace the stored plan.

    A plan that breaks a promised constraint is never stored: the planner has a bug, and a render would pay for it."""
    beats = await store.get_beats_as_dicts(episode_number)
    takes = plan_h3_takes(beats, language)
    problems = validate_takes([take.to_dict() for take in takes], beats, language)
    if problems:
        raise H3TakePlanError("; ".join(problems[:5]))
    await store.replace_h3_takes(episode_number, [take.to_dict() for take in takes])
    return takes


def take_for_beat(takes: list[dict[str, Any]], beat_number: int) -> dict[str, Any] | None:
    """The stored take that contains the beat, or None when the episode has no plan (or the beat is outside it)."""
    return next((t for t in takes if int(beat_number) in (t.get("beats") or [])), None)


def _union(beats: list[dict[str, Any]], key: str) -> list[str]:
    seen: list[str] = []
    for beat in beats:
        for value in beat.get(key) or []:
            if value not in seen:
                seen.append(value)
    return seen


def take_beat(take: dict[str, Any], beats: list[dict[str, Any]]) -> dict[str, Any]:
    """One beat dict that stands for the whole take: the anchor beat's fields, the union of identities and props, and
    ``take`` with the segments and, per beat, what it shows and says. Everything downstream (assets, composer, status)
    works on this dict exactly as on a single beat."""
    by_number = {int(b["beat_number"]): b for b in beats}
    members = [by_number[n] for n in take["beats"] if n in by_number]
    anchor = dict(by_number[take["anchor"]])
    info = {
        "anchor": take["anchor"],
        "beats": list(take["beats"]),
        "segments": [list(s) for s in take["segments"]],
        "seconds": take["seconds"],
        "engine": take["engine"],
        "kind": take.get("kind", "continuous"),
        "note": take.get("note", ""),
        "split_reason": take.get("split_reason", ""),
        "review": take.get("review"),
        # A list, not a dict keyed by beat number: task envelopes only allow string keys.
        "shots": [
            {
                "beat_number": n,
                "visual_description": by_number[n].get("visual_description") or "",
                "spoken": _beat_spoken_text(by_number[n]),
                "audio_type": by_number[n].get("audio_type") or "",
                "speaker": by_number[n].get("speaker") or "",
            }
            for n in take["beats"]
            if n in by_number
        ],
    }
    anchor["take"] = info
    anchor["detected_identities"] = _union(members, "detected_identities")
    anchor["detected_props"] = _union(members, "detected_props")
    return anchor


def segment_beat(beat: dict[str, Any], index: int) -> dict[str, Any]:
    """The take beat narrowed to one segment: its beats become ``shots`` (one [Shot N] each, in order), its spoken
    lines are joined for the length estimate and the draft, and ``take_segment`` tells the composer where it sits."""
    info = beat["take"]
    numbers = info["segments"][index]
    shots = [dict(shot) for shot in info["shots"] if shot["beat_number"] in numbers]
    narrated = " ".join(s["spoken"] for s in shots if s["spoken"])
    out = {k: v for k, v in beat.items() if k != "take"}
    out["visual_description"] = " ".join(s["visual_description"] for s in shots if s["visual_description"])
    out["narration_segment"] = narrated
    out["shots"] = shots
    out["take_segment"] = {"index": index + 1, "count": len(info["segments"]), "seconds": info["seconds"]}
    return out


async def resolve_take_beat(
    store: Any, episode_number: int, beats: list[dict[str, Any]], beat_number: int
) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
    """The take beat that contains ``beat_number`` and the beat after the take, or None when the episode has no take
    plan or the beat is not in it (the caller then works on the single beat as before)."""
    take = take_for_beat(await store.list_h3_takes(episode_number), beat_number)
    if take is None:
        return None
    ordered = sorted(int(b["beat_number"]) for b in beats)
    after = next((n for n in ordered if n > max(take["beats"])), None)
    nxt = next((b for b in beats if after is not None and int(b["beat_number"]) == after), None)
    return take_beat(take, beats), nxt


VIDEO_POLLS_PER_SEGMENT = 360  # 30 minutes at the generator's 5 s poll interval, the time one segment is allowed


def video_max_polls(segments: list[Any] | None) -> int:
    """How long the generator waits for a clip: a multishot take renders its segments one after the other."""
    return VIDEO_POLLS_PER_SEGMENT * max(1, len(segments or []))
