"""Whole-word matching for names that contain no Han characters.

Han names are matched as substrings, because a short name really is part of a
longer one. Latin names are not: "key" is not in "Monkey Wrench". The boundary is
ASCII-only on purpose, so a Latin name written straight against Chinese text
("Tom拿起杯子", "A4纸") still counts as a whole word.
"""

from __future__ import annotations

import re

_HAN_RE = re.compile(r"[㐀-鿿]")
_PUNCTUATION_RE = re.compile(r"[^\w]+", re.UNICODE)


def has_han(text: str) -> bool:
    return bool(_HAN_RE.search(str(text or "")))


def _fold(text: str) -> str:
    """Casefold, with punctuation and runs of spaces collapsed to one space."""
    return " ".join(_PUNCTUATION_RE.sub(" ", str(text or "").casefold()).split())


def word_match(needle: str, haystack: str) -> bool:
    """Whole-word, case-insensitive, punctuation-insensitive containment."""
    folded = _fold(needle)
    if not folded:
        return False
    pattern = r"(?<![a-z0-9_])" + re.escape(folded) + r"(?![a-z0-9_])"
    return re.search(pattern, _fold(haystack)) is not None
