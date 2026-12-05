"""Tests for scripts/make_splash.py (ROADMAP task 10.6).

The clip itself is not re-rendered here: it goes through the full backend render path,
which ``test_smoke_render.py`` already exercises with a real render, and a second video
per test run buys nothing. What is pinned instead is the request the script sends (the
backend's own validator must accept it), the two committed assets it produced, and the
encoder lookup that reads the still frame back.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from backend.app import models
from scripts import check_env, make_splash


def test_the_splash_request_is_one_the_backend_accepts() -> None:
    """The splash is a render of the app's own contract, not a private dialect."""
    validated = models.parse_params(make_splash.SPLASH_PARAMS)
    assert validated.text == "Mms"
    assert validated.animation == "write"
    assert validated.resolution == "480p"
    assert validated.fps == 60
    assert validated.background.type == "solid"
    assert validated.animation_duration == 2.0
    assert validated.hold_duration == 0.2
    assert validated.animation_duration + validated.hold_duration <= 2.5, (
        "a startup clip longer than two and a half seconds is waiting, not greeting"
    )


def test_the_committed_clip_is_an_asset_not_a_render_dump() -> None:
    clip = make_splash.CLIP_FILE
    assert clip.is_file(), "run scripts/make_splash.py to produce the splash clip"
    size = clip.stat().st_size
    assert 1_000 < size < 500_000, f"{size} bytes is not a shipped splash asset"


def test_the_still_shows_the_finished_name() -> None:
    assert make_splash.STILL_FILE.is_file(), (
        "run scripts/make_splash.py to produce the reduced-motion still"
    )
    with Image.open(make_splash.STILL_FILE) as image:
        rgb = image.convert("RGB")
    assert rgb.size == (854, 480)
    for corner in ((4, 4), (849, 4), (4, 475), (849, 475)):
        assert sum(rgb.getpixel(corner)) < 30, "the splash canvas stays black"
    middle = rgb.crop((250, 160, 604, 320)).resize((1, 1))
    assert sum(middle.getpixel((0, 0))) > 60, "the written name must be visible"


def test_the_encoder_lookup_prefers_the_variable_the_shell_sets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "ffmpeg.exe"
    fake.write_bytes(b"")
    monkeypatch.setenv(check_env.FFMPEG_ENV_VAR, str(fake))
    assert make_splash.resolve_ffmpeg() == str(fake)
