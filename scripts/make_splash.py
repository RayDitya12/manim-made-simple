"""Generate the desktop splash assets through the app's own renderer (ROADMAP 10.6).

The startup animation is not hand-drawn: it is one real render of "Mms" through
``backend.app.render.render_video``, the same function the job queue calls, with the
``write`` animation the form offers. What greets every launch is therefore exactly the
kind of clip the product makes, which makes the splash a render, not a logo file.

    python scripts/make_splash.py

Writes the two committed assets the splash page uses:

    desktop/assets/splash.mp4         the finished clip, 854x480 at 60 fps
    desktop/assets/splash-still.png   its last frame, for prefers-reduced-motion

The still is FFmpeg's own read of the clip's final frame, so animation and fallback can
never drift apart. The clip is a product asset, not a user render, and is excepted in
``.gitignore`` for that reason.

The renderer takes FFmpeg from ``MTS_FFMPEG`` (the fetched payload, as
``scripts/smoke_render.py`` names it) or from PATH; this script needs it for one more
thing than a solid render does: reading the last frame back.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import render  # noqa: E402
from scripts import check_env, smoke_render  # noqa: E402

#: The splash draws the app's own name, three characters. The owner's release test asked
#: for the writing itself to carry the clip -- two seconds of letters, a blink of hold --
#: so the wait that follows happens on the loading skeleton, where it says what it is.
SPLASH_PARAMS: dict[str, Any] = {
    "text": "Mms",
    "animation": "write",
    "animation_duration": 2.0,
    "hold_duration": 0.2,
    "font": "Inter",
    "font_size": 160,
    "background": {"type": "solid", "color": "#000000"},
    "resolution": "480p",
    "fps": 60,
}

ASSETS_DIR = ROOT / "desktop" / "assets"
CLIP_FILE = ASSETS_DIR / "splash.mp4"
STILL_FILE = ASSETS_DIR / "splash-still.png"


def resolve_ffmpeg() -> str | None:
    """The encoder this run may read the finished clip with, or None."""
    from_env = os.environ.get(check_env.FFMPEG_ENV_VAR)
    if from_env and Path(from_env).is_file():
        return from_env
    if smoke_render.payload_ffmpeg(smoke_render.DEFAULT_PAYLOAD).is_file():
        return str(smoke_render.payload_ffmpeg(smoke_render.DEFAULT_PAYLOAD))
    return shutil.which("ffmpeg")


def write_last_frame(ffmpeg: str, clip: Path, dest: Path) -> None:
    """Extract the clip's final frame with FFmpeg itself.

    ``-sseof`` seeks from the end rather than trusting a computed duration (a seek that
    lands past the last frame's timestamp decodes nothing), and ``-update 1`` rewrites the
    same file for every decoded frame, so what remains on disk is the true last one.
    """
    completed = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-sseof",
            "-0.5",
            "-i",
            str(clip),
            "-update",
            "1",
            str(dest),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        stdin=subprocess.DEVNULL,
        check=False,
    )
    if completed.returncode != 0 or not dest.is_file():
        detail = (completed.stdout + completed.stderr).strip()
        raise SystemExit(f"FAIL    ffmpeg could not read the last frame: {detail}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--ffmpeg",
        default=None,
        help="encoder to read the last frame with (default: MTS_FFMPEG, payload, PATH)",
    )
    args = parser.parse_args(argv)

    ffmpeg = args.ffmpeg or resolve_ffmpeg()
    if ffmpeg is None:
        print(
            "FAIL    no FFmpeg found: run scripts/fetch_runtimes.py or set MTS_FFMPEG",
            file=sys.stderr,
        )
        return 1

    with tempfile.TemporaryDirectory(prefix="mms-splash-") as tmp:
        clip = render.render_video(SPLASH_PARAMS, Path(tmp), "splash")
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(clip, CLIP_FILE)
        write_last_frame(ffmpeg, CLIP_FILE, STILL_FILE)

    print(f"clip    {CLIP_FILE} ({CLIP_FILE.stat().st_size:,} bytes)")
    print(f"still   {STILL_FILE} ({STILL_FILE.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
