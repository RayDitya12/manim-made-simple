"""Tests for scripts/make_icon.py (ROADMAP task 10.1)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from PIL import Image

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "make_icon.py"


@pytest.fixture(scope="module")
def make_icon():
    spec = importlib.util.spec_from_file_location("make_icon", _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_icon"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def rendered_icon(make_icon, tmp_path_factory) -> Image.Image:
    out = tmp_path_factory.mktemp("icon") / "icon.png"
    assert make_icon.main(["--out", str(out)]) == 0
    assert out.is_file()
    with Image.open(out) as image:
        return image.convert("RGB")


def test_icon_is_a_square_png(rendered_icon) -> None:
    assert rendered_icon.size == (1024, 1024)


def test_background_is_black(rendered_icon) -> None:
    for corner in ((4, 4), (1019, 4), (4, 1019), (1019, 1019)):
        assert sum(rendered_icon.getpixel(corner)) < 30


def test_the_written_part_is_brighter_than_the_outline_part(rendered_icon) -> None:
    """The M and m are filled; the s is only its outline, so the left is brighter."""
    left = rendered_icon.crop((0, 300, 640, 724)).resize((1, 1))
    right = rendered_icon.crop((640, 300, 1024, 724)).resize((1, 1))
    assert sum(left.getpixel((0, 0))) > sum(right.getpixel((0, 0)))
