"""Tests for scripts/make_banner.py (ROADMAP task 10.2)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from PIL import Image

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "make_banner.py"


@pytest.fixture(scope="module")
def make_banner():
    spec = importlib.util.spec_from_file_location("make_banner", _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_banner"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def rendered_banner(make_banner, tmp_path_factory) -> Image.Image:
    out = tmp_path_factory.mktemp("banner") / "banner.png"
    assert make_banner.main(["--out", str(out)]) == 0
    assert out.is_file()
    with Image.open(out) as image:
        return image.convert("RGB")


def test_banner_is_social_preview_sized(rendered_banner) -> None:
    assert rendered_banner.size == (1200, 600)


def test_background_is_black(rendered_banner) -> None:
    for corner in ((4, 4), (1195, 4), (4, 595), (1195, 595)):
        assert sum(rendered_banner.getpixel(corner)) < 30


def test_the_mark_is_on_the_left(rendered_banner) -> None:
    mark = rendered_banner.crop((80, 150, 380, 450)).resize((1, 1))
    assert sum(mark.getpixel((0, 0))) > 30


def test_the_title_is_written_on_the_right(rendered_banner) -> None:
    title = rendered_banner.crop((440, 220, 1160, 300)).resize((1, 1))
    assert sum(title.getpixel((0, 0))) > 30
