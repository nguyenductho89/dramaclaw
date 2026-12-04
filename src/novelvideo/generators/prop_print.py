# SPDX-License-Identifier: Elastic-2.0
# Copyright (c) 2026 ClaymoreLab
"""Printed text on prop reference sheets.

A prop that carries print (a newspaper, book, sign, poster, label) is rendered with exactly the lines its script
gives, spelled letter for letter; every other piece of print on it stays soft and unreadable. The video model copies
whatever a reference picture shows, so a title the image model invented on a sheet ("PRODIEGRAPHY") came back in
every clip that used the prop. Screens (a phone) change from shot to shot, so their text belongs to the shot prompt
and the sheet shows a dark or neutral screen.
"""

from __future__ import annotations

import re
from typing import Any, Literal

PrintKind = Literal["print", "screen", "plain"]

PRINT_MAX_WORDS = 6  # a longer line of print comes out garbled (a nine-word headline lost and repeated words)
CJK_MAX_CHARS = 12

_PRINT_WORDS = (
    "newspaper", "paper", "magazine", "book", "novel", "notebook", "diary", "journal", "sign", "signboard",
    "poster", "billboard", "banner", "advert", "advertisement", "ad", "flyer", "leaflet", "brochure", "label",
    "letter", "note", "card", "menu", "ticket", "map", "notice", "plaque", "envelope", "document", "headline",
    "报纸", "报", "书", "杂志", "海报", "招牌", "标牌", "广告", "传单", "信", "便条", "卡片", "菜单", "车票", "地图", "告示",
)
_SCREEN_WORDS = (
    "phone", "smartphone", "cellphone", "mobile", "tablet", "laptop", "monitor", "screen", "tv", "television",
    "手机", "平板", "电脑", "显示器", "屏幕", "电视",
)
_QUOTE_RE = re.compile(r'"([^"]{1,300})"|“([^”]{1,300})”|「([^」]{1,300})」|『([^』]{1,300})』')
_MARKER_RE = re.compile(r"\[\[([^\]]+)\]\]")
_SENTENCE_RE = re.compile(r"(?<=[.!?。！？])\s+")


def _has_word(text: str, words: tuple[str, ...]) -> bool:
    lowered = text.lower()
    for word in words:
        if word.isascii():
            if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", lowered):
                return True
        elif word in lowered:
            return True
    return False


def prop_print_kind(name: str, visual_prompt: str = "") -> PrintKind:
    """What kind of text a prop carries: a screen (text changes per shot), print (fixed text), or none."""
    if _has_word(name, _SCREEN_WORDS):
        return "screen"
    if _has_word(name, _PRINT_WORDS):
        return "print"
    first = visual_prompt.strip().split(".")[0] if visual_prompt else ""
    if _has_word(first, _SCREEN_WORDS):
        return "screen"
    return "print" if _has_word(first, _PRINT_WORDS) else "plain"


def split_print_lines(text: str) -> list[str]:
    """Lines of at most six words (twelve characters in Chinese), split on the words, never inside one."""
    text = " ".join(text.split())
    if not text:
        return []
    if re.search(r"[一-鿿]", text):
        return [text[i : i + CJK_MAX_CHARS] for i in range(0, len(text), CJK_MAX_CHARS)]
    words = text.split()
    return [" ".join(words[i : i + PRINT_MAX_WORDS]) for i in range(0, len(words), PRINT_MAX_WORDS)]


def script_print_lines(prop_name: str, beats: list[dict[str, Any]]) -> list[str]:
    """The quoted text the script gives for a prop: quotes that follow its ``[[marker]]`` in the same sentence, up to
    the next marker (so a character's quoted speech earlier in the sentence is not taken for print). Order of the
    script, duplicates dropped; each quote is split into lines of at most six words."""
    lines: list[str] = []
    wanted = prop_name.strip().lower()
    for beat in beats:
        for sentence in _SENTENCE_RE.split(str(beat.get("visual_description") or "")):
            marks = list(_MARKER_RE.finditer(sentence))
            for index, mark in enumerate(marks):
                if mark.group(1).strip().lower() != wanted:
                    continue
                end = marks[index + 1].start() if index + 1 < len(marks) else len(sentence)
                for match in _QUOTE_RE.finditer(sentence[mark.end() : end]):
                    quoted = next(g for g in match.groups() if g).strip(" ,.;:")
                    for line in split_print_lines(quoted):
                        if line and line not in lines:
                            lines.append(line)
    return lines


def print_instruction(kind: PrintKind, lines: list[str]) -> str:
    """The sheet prompt's rule about writing, replacing the blanket ban for a prop that carries print."""
    if kind == "print" and lines:
        listed = "\n".join(f'  {index}. "{line}"' for index, line in enumerate(lines, 1))
        return (
            "- The front shows exactly these lines of text, spelled letter for letter, in this order, in bold "
            f"uppercase print, each line whole:\n{listed}\n"
            "- All other print on the object (small captions, columns, bylines) is soft grey lines of unreadable "
            "texture; only the lines above are readable words"
        )
    if kind == "screen":
        return (
            "- The screen is dark glass or a plain neutral lock screen with no readable text; what a screen shows "
            "is set in each shot"
        )
    return (
        "- No readable writing anywhere, even if the description mentions a cover title, sign, label, document text, "
        "engraving, or lettering\n"
        "- If text-like markings are necessary for the prop design, render them as abstract unreadable strokes or "
        "blank surface texture"
    )


def back_view_line(kind: PrintKind) -> str:
    """Print props are flat media: their back is their own rear, never straps or clasps."""
    if kind == "print":
        return (
            "BACK VIEW: Straight-on rear view of the same object: its own back page, back cover or reverse side, "
            "with no straps, buckles, clasps or added hardware"
        )
    return (
        "BACK VIEW: Straight-on rear view of the same prop, showing rear-side details, straps, seams, closures, "
        "ports, or worn backside surfaces"
    )


def normalize_text(text: str) -> str:
    return re.sub(r"[^a-z0-9一-鿿]+", " ", text.lower()).strip()


def print_mismatch(expected: list[str], read: str) -> dict[str, list[str]]:
    """Compare the lines the sheet should show with what a vision model read from it.

    ``missing``: expected lines not found. ``extra``: readable lines (of three letters or more) that are not expected,
    such as an invented title."""
    wanted = [normalize_text(line) for line in expected]
    seen = [normalize_text(line) for line in read.splitlines() if normalize_text(line)]
    missing = [line for line, norm in zip(expected, wanted) if not any(norm in s or s in norm for s in seen if len(s) >= 3)]
    extra = [
        line.strip()
        for line in read.splitlines()
        if len(normalize_text(line)) >= 3 and not any(w in normalize_text(line) or normalize_text(line) in w for w in wanted)
    ]
    return {"missing": missing, "extra": extra}


READ_PRINT_PROMPT = (
    "List every readable word or line of text visible in this image, one line per row, exactly as printed (keep the "
    "spelling, including mistakes). Ignore unreadable texture and tiny grey columns. If there is no readable text, "
    "answer NONE."
)


async def read_print(image_path: Any) -> str:
    """The text a vision model reads from a sheet, one line per row ("" when it reads none or the call fails)."""
    import logging
    from pathlib import Path

    try:
        from novelvideo.director_world.scene_analysis_gateway import (
            SPATIAL_MODEL,
            SPATIAL_MODEL_ENV,
            analyze_scene_references,
        )

        answer = await analyze_scene_references(
            image_path=Path(image_path),
            prompt=READ_PRINT_PROMPT,
            model_env=SPATIAL_MODEL_ENV,
            default_model=SPATIAL_MODEL,
            max_tokens=300,
            timeout_seconds=60.0,
        )
    except Exception as exc:  # noqa: BLE001 - the sheet is still usable without the check
        logging.getLogger(__name__).warning("Prop print check skipped: %s", exc)
        return ""
    text = str(answer or "").strip()
    return "" if text.upper() == "NONE" else text
