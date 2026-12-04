import importlib.util
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / ".claude" / "skills" / "h3-prompt-review" / "contact_sheet.py"
pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")


def test_a_sheet_has_one_frame_per_interval(tmp_path):
    clip = tmp_path / "beat_01.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=64x112:rate=24:duration=6", "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    spec = importlib.util.spec_from_file_location("contact_sheet", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    duration, width, height = module.duration_and_size(clip)
    assert round(duration) == 6 and (width, height) == (64, 112)
    work = tmp_path / "frames"
    work.mkdir()
    images = module.frames(clip, 1.2, 50, work)
    assert len(images) == 5  # 6 s at one frame per 1.2 s
    canvas = module.sheet(images, cols=3)
    assert canvas.size[0] == 3 * module.Image.open(images[0]).size[0]
    assert canvas.size[1] == 2 * module.Image.open(images[0]).size[1]
