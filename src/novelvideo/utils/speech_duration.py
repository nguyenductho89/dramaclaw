"""Seconds a spoken line takes, shared by the beat duration estimate and the H3 video length."""

from __future__ import annotations

import re

from novelvideo.utils.source_language import DEFAULT_ASSET_LANGUAGE, AssetLanguage

ENGLISH_WORDS_PER_SECOND = 2.5
CHINESE_CHARS_PER_SECOND = 4.0


def estimate_speech_seconds(text: str | None, language: AssetLanguage = DEFAULT_ASSET_LANGUAGE) -> float:
    spoken = str(text or "").strip()
    if not spoken:
        return 0.0
    if language == "en":
        return len(spoken.split()) / ENGLISH_WORDS_PER_SECOND
    return len(re.sub(r"\s+", "", spoken)) / CHINESE_CHARS_PER_SECOND
