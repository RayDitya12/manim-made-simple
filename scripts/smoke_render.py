"""Render one real video through the app's own code path (ROADMAP task 8.2).

The macOS runners of task 8.1 assemble a payload and hand back a disk image, which says
nothing about whether a frame is ever drawn. This script asks the question the installers
cannot: it calls ``backend.app.render.render_video``, the same function the job queue calls,
under the same two environment variables the Electron shell gives a packaged backend
(``MTS_PACKAGED`` and an ``MTS_FFMPEG`` inside the payload). Run it with the interpreter from
that payload and the render uses the bundled Python, the bundled Manim, and the bundled
FFmpeg -- nothing found on this machine's PATH.

    resources/python/python.exe scripts/smoke_render.py          # Windows
    resources/python/bin/python3 scripts/smoke_render.py         # Linux and macOS

A gradient background is chosen on purpose: it is the one route that needs both Manim's
transparent WebM and the FFmpeg command line (SPEC.md section 7), so one render covers the
two things a packaged build can get wrong. The output is a file a person can play, and what
this prints is its size and the stream summary FFmpeg reads back from it.

Standard library only, and no render logic of its own: everything that draws a frame lives in
the backend.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app import models, render  # noqa: E402
from scripts import check_env  # noqa: E402

#: The two colors of the gradient this script asks for: dark blue behind, cream in front.
SMOKE_COLORS = ["#0b1f3a", "#f5f1e6"]

#: The text drawn in the clip, kept short so the render stays a few seconds long.
SMOKE_TEXT = "Smoke render"

#: The file name this script asks the backend to produce, validated by the backend itself.
SMOKE_STEM = "smoke-render"

#: The default payload folder written by scripts/fetch_runtimes.py.
DEFAULT_PAYLOAD = REPO_ROOT / "resources"

#: The default output folder, gitignored like every other render.
DEFAULT_DEST = REPO_ROOT / "media" / "smoke"


def ffmpeg_file_name(platform: str | None = None) -> str:
    """The encoder file name inside ``<payload>/ffmpeg/bin`` for this platform."""
    system = sys.platform if platform is None else platform
    return "ffmpeg.exe" if system.startswith("win") else "ffmpeg"


def payload_ffmpeg(payload: Path, platform: str | None = None) -> Path:
    """The encoder inside a payload folder written by ``scripts/fetch_runtimes.py``.

    Only the encoder is named here: the interpreter running this script is the payload's own,
    so ``sys.executable`` already is the proof of it.
    """
    return payload / "ffmpeg" / "bin" / ffmpeg_file_name(platform)


def packaged_environment(payload: Path, platform: str | None = None) -> dict[str, str]:
    """The variables the Electron shell hands a packaged backend (ROADMAP 6.4).

    ``MTS_FFMPEG`` is resolved to an absolute path so the render cannot take some other
    FFmpeg, and ``MTS_PACKAGED`` is set so a missing file is reported instead of PATH being
    searched -- the same rule the installed app is held to.
    """
    return {
        check_env.PACKAGED_ENV_VAR: "1",
        check_env.FFMPEG_ENV_VAR: str(payload_ffmpeg(payload, platform).resolve()),
    }


def smoke_params(resolution: str = "480p", fps: int = 15) -> dict[str, Any]:
    """One request body for SPEC.md section 5: short text, gradient, chosen quality."""
    return {
        "text": SMOKE_TEXT,
        "animation": "fade_in",
        "animation_duration": 1.0,
        "hold_duration": 0.5,
        "background": {"type": "gradient", "colors": list(SMOKE_COLORS)},
        "resolution": resolution,
        "fps": fps,
    }


def stream_summary(video: Path, environ: Mapping[str, str]) -> list[str]:
    """The lines FFmpeg prints about a finished file: its duration and its streams.

    FFmpeg exits non-zero when asked for information only, so the return code is ignored and
    the text is read back. An unreadable file yields no lines, which the caller treats as a
    failure rather than as a passing check.
    """
    ffmpeg = environ.get(check_env.FFMPEG_ENV_VAR, "")
    if not ffmpeg or not Path(ffmpeg).is_file():
        return []
    completed = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    printed = completed.stdout + completed.stderr
    return [
        line.strip() for line in printed.splitlines() if "Duration:" in line or "Stream #" in line
    ]


def report(video: Path, streams: list[str]) -> list[str]:
    """What a run prints, one line at a time, so the log reads as evidence."""
    size = video.stat().st_size
    lines = [f"video   {video} ({size:,} bytes)"]
    lines.extend(f"stream  {line}" for line in streams)
    return lines


def run_smoke(payload: Path, dest: Path, resolution: str = "480p", fps: int = 15) -> int:
    """Render the clip and report it, returning the process exit code."""
    environ = packaged_environment(payload)
    os.environ.update(environ)
    print(f"python  {sys.version.split()[0]} ({sys.executable})")
    print(f"ffmpeg  {environ[check_env.FFMPEG_ENV_VAR]}")
    try:
        video = render.render_video(smoke_params(resolution, fps), dest, SMOKE_STEM)
    except (render.RenderError, models.RenderParamsError) as error:
        print(f"FAIL    render failed ({error.code}): {error.message}")
        return 1
    streams = stream_summary(video, environ)
    print("\n".join(report(video, streams)))
    if video.stat().st_size < 1024:
        print(f"FAIL    {video} is too small to be a video")
        return 1
    if not any("h264" in line.lower() for line in streams):
        print("FAIL    FFmpeg found no h264 stream in the file")
        return 1
    print("smoke render ok: a real video came out of the bundled interpreter and encoder")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description="Render one video through the backend's own path.")
    parser.add_argument(
        "--payload", type=Path, default=DEFAULT_PAYLOAD, help="fetched runtime folder"
    )
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="where to write the video")
    parser.add_argument("--resolution", choices=render.RESOLUTION_SIZES, default="480p")
    parser.add_argument("--fps", type=int, choices=models.FRAME_RATES, default=15)
    args = parser.parse_args(argv)
    ffmpeg = payload_ffmpeg(args.payload)
    if not ffmpeg.is_file():
        print(f"FAIL    the payload has no encoder at {ffmpeg}")
        return 1
    return run_smoke(args.payload, args.dest, args.resolution, args.fps)


if __name__ == "__main__":
    raise SystemExit(main())
