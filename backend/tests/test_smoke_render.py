"""Tests for the macOS smoke render script (ROADMAP task 8.2).

The script renders one real clip, which is far too slow and too toolchain-dependent to do in a
test run. What these tests pin instead is everything that decides whether that render means
anything: the payload path it names, the two variables it hands the backend, a request body the
backend's own validator accepts, the stream lines it reads back from FFmpeg, and the fact that a
missing encoder or a failed render exits non-zero instead of printing a table and calling it a
pass. The renders themselves -- one here on Windows, two on the macOS runners -- are the
acceptance.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from backend.app import models, render
from scripts import check_env, smoke_render


@pytest.fixture
def runtime_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Undo the packaged variables the script sets for the render process.

    The script must write them into its own environment, because that is how the backend finds
    them, so a test that runs it has to put the process back the way it found it.
    """
    monkeypatch.setenv(check_env.PACKAGED_ENV_VAR, "")
    monkeypatch.setenv(check_env.FFMPEG_ENV_VAR, "")
    yield


def test_the_encoder_name_follows_the_platform(tmp_path: Path) -> None:
    assert smoke_render.ffmpeg_file_name("win32") == "ffmpeg.exe"
    assert smoke_render.ffmpeg_file_name("darwin") == "ffmpeg"
    assert smoke_render.ffmpeg_file_name("linux") == "ffmpeg"
    assert smoke_render.payload_ffmpeg(tmp_path / "resources", "darwin") == (
        tmp_path / "resources" / "ffmpeg" / "bin" / "ffmpeg"
    )


def test_the_environment_is_the_one_the_packaged_shell_sets(tmp_path: Path) -> None:
    """Absolute, packaged, and inside the payload: the three rules of ROADMAP 6.4."""
    env = smoke_render.packaged_environment(tmp_path / "resources", "darwin")
    assert env[check_env.PACKAGED_ENV_VAR] == "1"
    ffmpeg = Path(env[check_env.FFMPEG_ENV_VAR])
    assert ffmpeg.is_absolute(), "a relative path would let the render take any FFmpeg"
    assert ffmpeg.parent.name == "bin"
    assert ffmpeg.parent.parent.name == "ffmpeg"
    assert ffmpeg.name == "ffmpeg"


def test_a_relative_payload_still_names_an_absolute_encoder() -> None:
    env = smoke_render.packaged_environment(Path("resources"), "linux")
    assert Path(env[check_env.FFMPEG_ENV_VAR]).is_absolute()


def test_the_request_body_is_one_the_backend_accepts() -> None:
    """The whole point of the smoke render is that it goes through the real validation."""
    params = smoke_render.smoke_params()
    validated = models.parse_params(params)
    assert validated.resolution == "480p"
    assert validated.fps == 15
    assert validated.background.type == "gradient"
    assert validated.background.colors is not None
    assert len(validated.background.colors) == 2


def test_the_gradient_route_is_the_one_that_needs_the_bundled_encoder() -> None:
    """A solid background never runs FFmpeg, so it would prove nothing about the payload."""
    params = smoke_render.smoke_params("1080p", 60)
    assert params["resolution"] == "1080p"
    assert params["fps"] == 60
    assert params["background"]["type"] == "gradient"


def test_the_file_stem_is_one_the_renderer_writes() -> None:
    assert render.FILE_STEM_PATTERN.fullmatch(smoke_render.SMOKE_STEM)


def test_stream_summary_keeps_only_the_telling_lines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ffmpeg = tmp_path / "ffmpeg"
    ffmpeg.write_text("not a binary", encoding="utf-8")
    printed = "\n".join(
        [
            "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'smoke-render.mp4':",
            "  Duration: 00:00:01.47, start: 0.000000, bitrate: 85 kb/s",
            "  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 854x480",
            "At least one output file must be specified",
        ]
    )
    seen: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen["command"] = command
        seen["shell"] = kwargs.get("shell", False)
        return subprocess.CompletedProcess(command, 1, "", printed)

    monkeypatch.setattr(smoke_render.subprocess, "run", fake_run)
    env = {check_env.FFMPEG_ENV_VAR: str(ffmpeg)}
    lines = smoke_render.stream_summary(tmp_path / "smoke-render.mp4", env)
    assert len(lines) == 2
    assert "Duration:" in lines[0]
    assert "h264" in lines[1]
    assert seen["shell"] is False, "AGENTS.md section 5: an argument list, never a shell string"
    assert seen["command"][1] == "-hide_banner"


def test_stream_summary_says_nothing_without_a_readable_encoder(tmp_path: Path) -> None:
    missing = tmp_path / "no-ffmpeg"
    env = {check_env.FFMPEG_ENV_VAR: str(missing)}
    assert smoke_render.stream_summary(tmp_path / "v.mp4", env) == []
    assert smoke_render.stream_summary(tmp_path / "v.mp4", {}) == []


def test_a_missing_encoder_is_refused_before_anything_renders(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert smoke_render.main(["--payload", str(tmp_path / "nothing-here")]) == 1
    assert "no encoder" in capsys.readouterr().out


def test_a_failed_render_reports_its_code_and_exits_non_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runtime_env: None,
) -> None:
    def refuse(*args: object, **kwargs: object) -> Path:
        raise render.RenderError("render_timeout", "the render took longer than 60 seconds.")

    monkeypatch.setattr(smoke_render.render, "render_video", refuse)
    assert smoke_render.run_smoke(tmp_path, tmp_path / "out", "preview") == 1
    printed = capsys.readouterr().out
    assert "render_timeout" in printed
    assert "smoke render ok" not in printed


def test_a_clip_without_an_h264_stream_is_a_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runtime_env: None,
) -> None:
    """The check has to be able to fail, or it is decoration around a passing test."""
    video = tmp_path / "smoke-render.mp4"
    video.write_bytes(b"x" * 4096)
    monkeypatch.setattr(smoke_render.render, "render_video", lambda *a, **k: video)
    monkeypatch.setattr(
        smoke_render,
        "stream_summary",
        lambda path, env: ["Stream #0:0: Video: vp9 (Profile 0)"],
    )
    assert smoke_render.run_smoke(tmp_path, tmp_path / "out", "preview") == 1
    printed = capsys.readouterr().out
    assert "no h264 stream" in printed
    assert "smoke render ok" not in printed


def test_a_clip_too_small_to_be_a_video_is_a_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runtime_env: None,
) -> None:
    video = tmp_path / "smoke-render.mp4"
    video.write_bytes(b"x" * 12)
    monkeypatch.setattr(smoke_render.render, "render_video", lambda *a, **k: video)
    monkeypatch.setattr(
        smoke_render,
        "stream_summary",
        lambda path, env: ["Stream #0:0(und): Video: h264 (High)"],
    )
    assert smoke_render.run_smoke(tmp_path, tmp_path / "out", "preview") == 1
    assert "too small" in capsys.readouterr().out


def test_a_real_clip_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runtime_env: None,
) -> None:
    video = tmp_path / "smoke-render.mp4"
    video.write_bytes(b"x" * 4096)
    monkeypatch.setattr(smoke_render.render, "render_video", lambda *a, **k: video)
    monkeypatch.setattr(
        smoke_render,
        "stream_summary",
        lambda path, env: [
            "Duration: 00:00:01.47, start: 0.000000, bitrate: 85 kb/s",
            "Stream #0:0(und): Video: h264 (High) (avc1 / 0x31637661), yuv420p, 854x480",
        ],
    )
    assert smoke_render.run_smoke(tmp_path, tmp_path / "out", "preview") == 0
    printed = capsys.readouterr().out
    assert "4,096 bytes" in printed
    assert "smoke render ok" in printed
