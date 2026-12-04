# SPDX-License-Identifier: Elastic-2.0
# Copyright (c) 2026 ClaymoreLab
"""Section headings of the scene ``environment_prompt`` 360-degree contract.

The headings are both parser markers and text the user reads, so a stored prompt carries
the set matching the project's asset language and every reader accepts both sets. Code
that works with parsed sections uses the Chinese heading as the section key.
"""

from __future__ import annotations

import re

from novelvideo.utils.source_language import AssetLanguage

# Contract order. The English set is written upper case, but a marker is read
# case-insensitively (see SCENE_HEADING_RE); what keeps ordinary prose such as
# "back:" from being taken for a section is that a marker must open the text or
# follow a newline or sentence break.
SCENE_HEADINGS_EN = {
    "正面": "FRONT",
    "左侧": "LEFT",
    "右侧": "RIGHT",
    "背面": "BACK",
    "光源": "LIGHTING",
    "材质/风格": "MATERIALS/STYLE",
    "禁止元素": "FORBIDDEN",
}
SCENE_HEADINGS = tuple(SCENE_HEADINGS_EN)
_KEY_BY_MARKER = {
    **{heading: heading for heading in SCENE_HEADINGS},
    **{english: heading for heading, english in SCENE_HEADINGS_EN.items()},
}
_MARKERS = "|".join(re.escape(marker) for marker in _KEY_BY_MARKER)

# A heading may open the text or follow a newline or a sentence break. Models routinely
# emit the whole contract on one line, so line starts alone are not enough.
# Case-insensitive: the model writes "Front:" as often as "FRONT:", and a heading it
# wrote correctly must not be discarded for its capitalisation.
SCENE_HEADING_RE = re.compile(
    r"(?P<lead>(?:^|[\n。；;]|\.(?=[ \t]))[ \t]*)(?P<marker>" + _MARKERS + r")[ \t]*[:：][ \t]*",
    re.IGNORECASE,
)
# Any occurrence, for removing markers from text before inspecting the bodies.
SCENE_HEADING_MARKER_RE = re.compile(r"(?:" + _MARKERS + r")\s*[:：]", re.IGNORECASE)


def scene_heading_key(marker: str) -> str:
    """The section key for a marker written in either language."""
    return _KEY_BY_MARKER.get(marker) or _KEY_BY_MARKER[marker.upper()]


def localize_scene_headings(text: str, language: AssetLanguage) -> str:
    """Rewrite the section markers in ``language``; section bodies are left untouched."""

    def replace(match: re.Match[str]) -> str:
        key = scene_heading_key(match.group("marker"))
        heading = f"{SCENE_HEADINGS_EN[key]}: " if language == "en" else f"{key}："
        return f"{match.group('lead')}{heading}"

    return SCENE_HEADING_RE.sub(replace, str(text or ""))


def without_scene_heading(text: str, key: str) -> str:
    """``text`` with the section whose Chinese heading is ``key`` removed; the rest is kept as written."""

    text = str(text or "")
    matches = list(SCENE_HEADING_RE.finditer(text))
    if not matches:
        return text.strip()
    parts = [text[: matches[0].start()]]
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        if scene_heading_key(match.group("marker")) != key:
            parts.append(text[match.start() : end])
    return "".join(parts).strip()


def scene_heading_body(text: str, key: str) -> str:
    """The body of the section whose Chinese heading is ``key``, or ``""`` when the text has none."""

    text = str(text or "")
    matches = list(SCENE_HEADING_RE.finditer(text))
    for index, match in enumerate(matches):
        if scene_heading_key(match.group("marker")) == key:
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            return text[match.end() : end].strip()
    return ""
