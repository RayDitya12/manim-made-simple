"""Generate the repository banner: the app icon mark plus the project name.

The "Mms" mark is the one scripts/make_icon.py renders (Manim CE, Pango, the
bundled Inter font), so the banner lettering matches the app icon exactly. The
1200x600 output serves two places: the top of both READMEs and the GitHub
social preview image (uploaded once through the repository settings page).

Run from anywhere; paths resolve from the repository root:

    python scripts/make_banner.py [--out docs/banner.png]
"""

from __future__ import annotations

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import make_icon  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs" / "banner.png"

WIDTH = 1200
HEIGHT = 600
MARK_SIZE = 300
MARK_X = 80
TEXT_X = 440
TITLE = "Manim Made Simple"
TAGLINE = "Animated text videos, no coding needed."
TITLE_BASELINE_Y = 288
TAGLINE_BASELINE_Y = 348
TITLE_FONT_SIZE = 64
TAGLINE_FONT_SIZE = 26
TITLE_COLOR = "#ffffff"
TAGLINE_COLOR = "#a0a0a0"


def render_mark() -> Image.Image:
    """The app icon at full resolution, then scaled down to the mark size."""
    mark = make_icon.render_icon()
    return mark.resize((MARK_SIZE, MARK_SIZE), Image.LANCZOS)


def build_banner(mark: Image.Image) -> Image.Image:
    banner = Image.new("RGB", (WIDTH, HEIGHT), "#000000")
    banner.paste(mark, (MARK_X, (HEIGHT - MARK_SIZE) // 2))
    draw = ImageDraw.Draw(banner)
    draw.text(
        (TEXT_X, TITLE_BASELINE_Y),
        TITLE,
        font=ImageFont.truetype(str(make_icon.FONT), TITLE_FONT_SIZE),
        fill=TITLE_COLOR,
        anchor="ls",
    )
    draw.text(
        (TEXT_X, TAGLINE_BASELINE_Y),
        TAGLINE,
        font=ImageFont.truetype(str(make_icon.FONT), TAGLINE_FONT_SIZE),
        fill=TAGLINE_COLOR,
        anchor="ls",
    )
    return banner


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    if not make_icon.FONT.is_file():
        print(f"font_missing: {make_icon.FONT}", file=sys.stderr)
        return 1

    banner = build_banner(render_mark())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    banner.save(args.out)
    print(f"wrote {args.out} ({banner.width}x{banner.height})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
