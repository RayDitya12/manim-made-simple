"""Generate the desktop app icon: "Mms" caught mid-Write, one real Manim render.

The icon is drawn by the same Text pipeline the app uses for videos (Manim CE,
Pango, the bundled Inter font), so the lettering is exactly what a render of
"Mms" looks like two seconds in: the M is filled, the m is still fading up, and
the s is only its outline.

Run from anywhere; paths resolve from the repository root:

    python scripts/make_icon.py [--out desktop/build/icon.png]

electron-builder picks desktop/build/icon.png up without any configuration and
converts it to .ico/.icns per platform (verified against the installed
app-builder-lib iconConverter, which searches build/icon.png by default).
"""

from __future__ import annotations

import argparse
import pathlib
import sys

# manim 0.22.1 builds the still-image camera inside Mobject.get_image() without
# importing Camera into that module; inject it before the lazy name lookup.
import manim.mobject.mobject as _manim_mobject
import manimpango
from manim import ORIGIN, WHITE, Camera, Text, config
from PIL import Image

_manim_mobject.Camera = Camera

ROOT = pathlib.Path(__file__).resolve().parents[1]
FONT = ROOT / "backend" / "fonts" / "Inter.ttf"
DEFAULT_OUT = ROOT / "desktop" / "build" / "icon.png"

SIZE = 1024
TEXT_WIDTH = 9.2
M_OPACITY = 0.55
OUTLINE_WIDTH = 4.0
OUTLINE_OPACITY = 1.0


def build_icon_text() -> Text:
    text = Text("Mms", font="Inter", font_size=200, color=WHITE)
    text.chars[1].set_fill(WHITE, opacity=M_OPACITY)
    text.chars[2].set_fill(opacity=0)
    text.chars[2].set_stroke(WHITE, width=OUTLINE_WIDTH, opacity=OUTLINE_OPACITY)
    text.set_width(TEXT_WIDTH).move_to(ORIGIN)
    return text


def render_icon() -> Image.Image:
    """One real render of the mid-Write "Mms", as an RGB image (SIZE square)."""
    manimpango.register_font(str(FONT))
    config.pixel_width = SIZE
    config.pixel_height = SIZE
    config.background_color = "#000000"
    return build_icon_text().get_image().convert("RGB")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    if not FONT.is_file():
        print(f"font_missing: {FONT}", file=sys.stderr)
        return 1

    image = render_icon()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.out)
    print(f"wrote {args.out} ({image.width}x{image.height})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
