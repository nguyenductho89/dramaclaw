# SPDX-License-Identifier: Elastic-2.0
# Copyright (c) 2026 ClaymoreLab
"""Detect a generated "other side" view that only repeats the view it was made from."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

_SIZE = (128, 72)
# Measured on 4 scenes x 2 seeds: views that really face the other way scored 0.12-0.69 against the
# master or its mirror image, copies and mirror copies 0.81-1.00.
COPY_THRESHOLD = 0.8


def _signature(image: Image.Image) -> np.ndarray:
    pixels = np.asarray(ImageOps.grayscale(image.convert("RGB").resize(_SIZE)), dtype=np.float32)
    pixels = pixels - pixels.mean()
    norm = float(np.linalg.norm(pixels))
    return pixels / norm if norm else pixels


def view_repeat_score(source: Path, candidate: Path) -> float:
    """Highest normalised correlation of ``candidate`` with ``source`` or the mirror image of ``source``."""

    with Image.open(source) as a, Image.open(candidate) as b:
        sig_b = _signature(b)
        return max(
            float((_signature(a) * sig_b).sum()),
            float((_signature(ImageOps.mirror(a.convert("RGB"))) * sig_b).sum()),
        )


def view_repeats_source(source: Path, candidate: Path, threshold: float = COPY_THRESHOLD) -> bool:
    """False when either file is not a readable image: the check only judges pictures it can compare."""

    try:
        return view_repeat_score(source, candidate) >= threshold
    except OSError:
        return False
