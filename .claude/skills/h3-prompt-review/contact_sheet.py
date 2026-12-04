"""Contact sheets of rendered clips for the image review (read-only; needs ffmpeg and Pillow).

    uv run --no-sync python .claude/skills/h3-prompt-review/contact_sheet.py <out_dir> <clip.mp4> [<clip.mp4> ...]
        [--every 1.2] [--width 250] [--cols 8]

Writes ``<out_dir>/<clip name>.png`` with one frame every ``--every`` seconds (1.5 s or less: a 2.5 s sampling missed a
phone shown screen-out, a clock with the wrong hands and garbled print), and prints each clip's duration and size.
"""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path

from PIL import Image


def duration_and_size(clip: Path) -> tuple[float, int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
         "-of", "default=nw=1:nk=1", str(clip)],
        capture_output=True, text=True, check=True,
    ).stdout.split()
    width, height, duration = int(out[0]), int(out[1]), float(out[2])
    return duration, width, height


def frames(clip: Path, every: float, width: int, workdir: Path) -> list[Path]:
    pattern = workdir / "%03d.png"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-vf", f"fps=1/{every},scale={width}:-1", str(pattern)],
        check=True,
    )
    return sorted(workdir.glob("*.png"))


def sheet(images: list[Path], cols: int) -> Image.Image:
    tiles = [Image.open(p) for p in images]
    w, h = tiles[0].size
    rows = (len(tiles) + cols - 1) // cols
    canvas = Image.new("RGB", (w * min(cols, len(tiles)), h * rows))
    for index, tile in enumerate(tiles):
        canvas.paste(tile, ((index % cols) * w, (index // cols) * h))
    return canvas


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir")
    parser.add_argument("clips", nargs="+")
    parser.add_argument("--every", type=float, default=1.2)
    parser.add_argument("--width", type=int, default=250)
    parser.add_argument("--cols", type=int, default=8)
    args = parser.parse_args()
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name in args.clips:
        clip = Path(name)
        duration, width, height = duration_and_size(clip)
        with tempfile.TemporaryDirectory() as tmp:
            images = frames(clip, args.every, args.width, Path(tmp))
            target = out / f"{clip.stem}.png"
            sheet(images, args.cols).save(target)
        print(f"{clip.name}: {duration:.1f} s, {width}x{height}, {len(images)} frames -> {target}")


if __name__ == "__main__":
    main()
