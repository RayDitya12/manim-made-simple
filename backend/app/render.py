"""Render function: parameters in, MP4 (or WebM, for a transparent background) out
(ROADMAP task 1.4, SPEC.md section 7).

The pipeline is fixed by the spec and has exactly three steps:

1. validate a raw parameter document with :func:`backend.app.models.parse_params`;
2. write it as JSON and hand the template its path through ``MTS_PARAMS``, so no
   value is ever interpolated into a command string or into source code;
3. run Manim as a child process from an argument list, with the quality preset's
   timeout, and move the finished MP4 into the caller's output directory.

A gradient background (ROADMAP 4.2) adds a fourth step before the move: Manim's
alpha WebM stays in the throwaway directory, and an FFmpeg composite command writes
the finished MP4 over a generated two-color gradient.

``params`` is a plain mapping, not a model: callers validate at their own edge and
pass ``RenderParams.model_dump()``. The template re-validates the same document a
second time inside its own process.

Only ``sys.executable`` and the paths built here reach the command line; the user's
text, colors, and font id never do. Rendering happens in a throwaway working
directory so Manim's partial movie files and logs stay out of the output directory,
which is reserved for the videos the API serves (SPEC.md section 6).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.app.models import GRADIENT, TRANSPARENT, RenderParamsError, parse_params
from scripts import check_env

logger = logging.getLogger("mms.render")

PARAMS_ENV_VAR = "MTS_PARAMS"
#: Absolute path to the FFmpeg binary the gradient composite step runs. Packaged
#: builds point this at the runtime fetched by ROADMAP 6.3, and a packaged build never
#: looks at PATH (SPEC.md section 7, ROADMAP 6.4); the lookup itself lives in
#: :func:`scripts.check_env.resolve_ffmpeg_cli`, which ``/api/health`` uses too.
FFMPEG_ENV_VAR = check_env.FFMPEG_ENV_VAR
SCENE_PATH = Path(__file__).resolve().parents[1] / "scenes" / "text_scene.py"
SCENE_CLASS = "MmsTextScene"
OUTPUT_EXTENSION = "mp4"
#: H.264 has no alpha plane, so a transparent render leaves MP4 for WebM/VP9, the
#: one container Manim CE encodes with a real alpha channel that browsers also play
#: (SPEC.md section 7, ROADMAP 4.1). Verified on Manim 0.22.1: `-t --format webm`
#: writes yuva420p VP9 whose alpha needs the libvpx-vp9 decoder to read back.
TRANSPARENT_EXTENSION = "webm"
OUTPUT_EXTENSIONS: tuple[str, ...] = (OUTPUT_EXTENSION, TRANSPARENT_EXTENSION)

#: The WebM a gradient render produces is only the alpha intermediate: SPEC.md
#: section 7 composites it over an FFmpeg-generated gradient, and the finished clip
#: is the opaque MP4 that step writes.
ALPHA_INTERMEDIATE = "alpha.webm"
#: Extra seconds the gradient source runs past the text's own length; the overlay's
#: ``eof_action=endall`` stops the output with the alpha clip, so the generator only
#: needs to outlast it (verified against Manim 0.22.1 WebM, which carries no duration
#: metadata of its own).
GRADIENT_SOURCE_SLACK_SECONDS = 2.0

#: VP9 encodes far slower than x264 by default; these two options keep a transparent
#: preview inside its timeout without a visible quality loss on flat text (verified
#: by timing a real 480p and 1080p render in ROADMAP 4.1).
TRANSPARENT_ENCODER_OPTIONS: tuple[str, ...] = (
    "--encoder-option",
    "cpu-used=4",
    "--encoder-option",
    "row-mt=1",
)


def extension_for_background(kind: str) -> str:
    """The video extension one SPEC.md section 5 background type finishes in.

    A gradient clip ends as an MP4: its transparent WebM is an intermediate the
    composite step consumes, never a file the cache or the UI sees (ROADMAP 4.2).
    """
    return TRANSPARENT_EXTENSION if kind == TRANSPARENT else OUTPUT_EXTENSION


def alpha_extension_for_background(kind: str) -> str:
    """The extension Manim itself writes for one background type.

    Transparent and gradient renders both leave Manim as WebM/VP9 alpha; only for
    the transparent type is that also the finished file.
    """
    return TRANSPARENT_EXTENSION if kind in (TRANSPARENT, GRADIENT) else OUTPUT_EXTENSION


#: What the template produces, not what its source looks like. Bump this when a change
#: to ``backend/scenes/text_scene.py`` would render a different video for identical
#: parameters, so SPEC.md section 6 makes old cached files miss instead of being served
#: for a render they did not produce. Comment-only edits need no bump.
TEMPLATE_VERSION = "1"

#: The executable Manim is launched from. ROADMAP 6.4 points this at the bundled
#: Python runtime; during development it is the interpreter running the backend.
MANIM_COMMAND: tuple[str, ...] = (sys.executable, "-m", "manim")

FILE_STEM_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
LOG_TAIL_CHARS = 20_000
WAIT_AFTER_KILL_SECONDS = 10.0


@dataclass(frozen=True)
class QualityPreset:
    """One resolution and frame rate, with the render timeout they earn."""

    width: int
    height: int
    fps: int
    timeout_seconds: float


#: The SPEC.md section 5 resolution ids, each a 16:9 frame. Manim takes them through
#: `-r W,H --fps N` (verified on 0.22.1: both flags accept arbitrary values), so the
#: app is not limited to the presets the `-q` flag ships.
RESOLUTION_SIZES: dict[str, tuple[int, int]] = {
    "360p": (640, 360),
    "480p": (854, 480),
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "1440p": (2560, 1440),
    "2160p": (3840, 2160),
}

#: The two timeouts the old `preview`/`hd` presets carried, kept as the anchors of
#: the formula below: 60 s for a small slow render, 120 s for 1080p at 60 fps.
_TIMEOUT_FLOOR_SECONDS = 60.0
_TIMEOUT_1080P60_SECONDS = 120.0


def preset_for(resolution: str, fps: int) -> QualityPreset:
    """The pixel shape and render timeout for one validated resolution and fps.

    Render cost is roughly frames times pixels, so the timeout scales from the
    1080p60 anchor by both, with a floor that keeps a small render at 60 s:
    1440p60 gets just under twice the 1080p budget, 360p15 the floor.
    """
    width, height = RESOLUTION_SIZES[resolution]
    scaled = _TIMEOUT_1080P60_SECONDS * (width * height) / (1920 * 1080) * fps / 60.0
    return QualityPreset(width, height, fps, max(_TIMEOUT_FLOOR_SECONDS, scaled))


class RenderError(RuntimeError):
    """Rendering produced no video. Carries a stable SPEC.md section 6 error code."""

    def __init__(self, code: str, message: str, params: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.params: dict[str, Any] = dict(params or {})


def render_video(params: Mapping[str, Any], output_dir: Path, file_stem: str) -> Path:
    """Validate ``params``, render them with Manim, and return the finished clip's path.

    The finished clip is written next to ``output_dir / file_stem`` under the extension
    :func:`extension_for_background` picks for the background type, and returned. A
    gradient background takes the two-step route of SPEC.md section 7: Manim renders the
    alpha WebM, then FFmpeg composites it over a generated gradient into the MP4.
    Raises :class:`RenderParamsError` for input outside SPEC.md section 5 and
    :class:`RenderError` when the render itself does not produce a file.
    """
    validated = parse_params(dict(params))
    preset = preset_for(validated.resolution, validated.fps)
    kind = validated.background.type
    needs_alpha = kind in (TRANSPARENT, GRADIENT)
    stem = _validated_stem(file_stem)
    final_name = f"{stem}.{extension_for_background(kind)}"
    manim_name = f"{stem}.{alpha_extension_for_background(kind)}"
    ffmpeg = _resolve_ffmpeg() if kind == GRADIENT else None
    destination_dir = Path(output_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / final_name

    work_dir = Path(tempfile.mkdtemp(prefix="mms-render-"))
    try:
        params_path = work_dir / "params.json"
        params_path.write_text(
            json.dumps(validated.model_dump(), ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        media_dir = work_dir / "media"
        command = build_manim_command(preset, media_dir, manim_name, transparent=needs_alpha)
        outcome = _run_manim(command, params_path, work_dir, preset.timeout_seconds)
        if outcome.timed_out:
            raise _failure(
                destination_dir,
                stem,
                outcome.output,
                "render_timeout",
                f"the render took longer than {preset.timeout_seconds:g} seconds and was stopped.",
                {"limit": preset.timeout_seconds},
            )
        if outcome.returncode != 0:
            raise _failure(
                destination_dir,
                stem,
                outcome.output,
                "render_failed",
                "the video could not be rendered.",
            )
        produced = _find_output(media_dir, manim_name)
        if produced is None:
            raise _failure(
                destination_dir,
                stem,
                outcome.output,
                "render_output_missing",
                "the video file could not be created.",
            )
        if kind == GRADIENT:
            assert ffmpeg is not None
            intermediate = work_dir / ALPHA_INTERMEDIATE
            shutil.move(str(produced), str(intermediate))
            _composite_gradient(
                ffmpeg,
                preset,
                validated.background.colors or [],
                validated.animation_duration + validated.hold_duration,
                intermediate,
                destination,
                destination_dir,
                stem,
            )
            logger.info(
                "rendered %s (%s at %s fps, gradient background)",
                destination,
                validated.resolution,
                validated.fps,
            )
            return destination
        shutil.move(str(produced), str(destination))
        logger.info(
            "rendered %s (%s at %s fps)",
            destination,
            validated.resolution,
            validated.fps,
        )
        return destination
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


#: What the user is told per reason, keyed by ``check_env.FfmpegLookup.reason``. The
#: stable code is what the UI translates; these are the English fallbacks.
FFMPEG_MISSING_MESSAGE: dict[str, str] = {
    "env_file_missing": "the FFmpeg program this app was configured to use does not exist.",
    "packaged_unconfigured": "the app did not receive the location of its own FFmpeg.",
    "not_found": "a gradient background needs the FFmpeg program, which is not installed.",
}


def _resolve_ffmpeg() -> str:
    """The FFmpeg binary the gradient composite step may run (SPEC.md section 7).

    One rule for every caller: :func:`scripts.check_env.resolve_ffmpeg_cli`. ``MTS_FFMPEG``
    wins, and a packaged build never falls back to a program found on PATH (ROADMAP 6.4).
    A gradient render is the one route that truly needs the CLI: PyAV's libraries encode the
    clips but no composite command can be built from them here.
    """
    lookup = check_env.resolve_ffmpeg_cli()
    if lookup.path is None:
        raise RenderError(
            "ffmpeg_missing",
            FFMPEG_MISSING_MESSAGE.get(lookup.reason, FFMPEG_MISSING_MESSAGE["not_found"]),
        )
    return str(lookup.path)


def _channel_expression(low: int, high: int, height: int) -> str:
    """``start+slope*Y`` interpolating one channel top (low) to bottom (high)."""
    slope = (high - low) / (height - 1)
    return f"{low:g}{slope:+g}*Y"


def build_gradient_source(preset: QualityPreset, colors: list[str], duration: float) -> str:
    """The lavfi source string for one vertical two-color gradient.

    ``geq`` computes every pixel from ``start+slope*Y``, so the ramp is a plain
    expression over the row number. The ``gradients`` filter looks like the direct
    choice, but its slice-threaded interpolation renders a different ramp geometry on
    each run of the same command line (observed three ways on FFmpeg 9.1, even with
    ``-filter_threads 1``), which a render cache cannot tolerate.

    ``colors`` are SPEC.md section 5 hex strings, validated before they get here; only
    the integers parsed from them enter the filtergraph, and the file path and every
    other argument stay out of it.
    """
    width, height = preset.width, preset.height
    top = int(colors[0].lstrip("#"), 16)
    bottom = int(colors[1].lstrip("#"), 16)
    channels = ":".join(
        f"{name}='{_channel_expression((top >> shift) & 0xFF, (bottom >> shift) & 0xFF, height)}'"
        for name, shift in (("r", 16), ("g", 8), ("b", 0))
    )
    return (
        f"nullsrc=s={width}x{height}:r={preset.fps}"
        f":d={duration + GRADIENT_SOURCE_SLACK_SECONDS:g},format=gbrp,geq={channels}"
    )


def build_composite_command(
    ffmpeg: str,
    preset: QualityPreset,
    colors: list[str],
    duration: float,
    source: Path,
    destination: Path,
) -> list[str]:
    """Return the FFmpeg argument list compositing an alpha clip over a gradient.

    Never a shell string (AGENTS.md section 5). ``-c:v libvpx-vp9`` before the second
    input is what makes Manim's WebM alpha visible: FFmpeg's native VP9 decoder drops
    the alpha plane (the fact ROADMAP 4.1 recorded with ffprobe). ``endall`` ends the
    output with the alpha clip even though the gradient source runs a little longer,
    because Manim's WebM carries no duration metadata for ``-shortest`` to read.
    """
    return [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        build_gradient_source(preset, colors, duration),
        "-c:v",
        "libvpx-vp9",
        "-i",
        str(source),
        "-filter_complex",
        "[0:v][1:v]overlay=0:0:eof_action=endall",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(destination),
    ]


def _composite_gradient(
    ffmpeg: str,
    preset: QualityPreset,
    colors: list[str],
    duration: float,
    source: Path,
    destination: Path,
    output_dir: Path,
    stem: str,
) -> None:
    """Run the two-color gradient composite of SPEC.md section 7 over the alpha clip."""
    command = build_composite_command(ffmpeg, preset, colors, duration, source, destination)
    run_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": preset.timeout_seconds,
    }
    if os.name == "nt":
        run_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        completed = subprocess.run(command, check=False, **run_kwargs)
    except subprocess.TimeoutExpired:
        raise _failure(
            output_dir,
            f"{stem}-composite",
            "",
            "render_timeout",
            f"the render took longer than {preset.timeout_seconds:g} seconds and was stopped.",
            {"limit": preset.timeout_seconds},
        ) from None
    except OSError as exc:
        raise _failure(
            output_dir,
            f"{stem}-composite",
            str(exc),
            "render_failed",
            "the video could not be rendered.",
        ) from exc
    if completed.returncode != 0:
        raise _failure(
            output_dir,
            f"{stem}-composite",
            completed.output or "",
            "render_failed",
            "the video could not be rendered.",
        )
    if not destination.is_file() or destination.stat().st_size == 0:
        raise _failure(
            output_dir,
            f"{stem}-composite",
            completed.output or "",
            "render_output_missing",
            "the video file could not be created.",
        )


def _failure(
    output_dir: Path,
    stem: str,
    output: str,
    code: str,
    message: str,
    params: dict[str, Any] | None = None,
) -> RenderError:
    """Turn a bad Manim run into a user-safe error, keeping the detail in a log."""
    log_path = _write_failure_log(output_dir, stem, output)
    logger.error("%s: manim output kept in %s", code, log_path)
    return RenderError(code, message, params)


def build_manim_command(
    preset: QualityPreset,
    media_dir: Path,
    file_name: str,
    scene_path: Path = SCENE_PATH,
    *,
    transparent: bool = False,
) -> list[str]:
    """Return the Manim argument list. Never a shell string (AGENTS.md section 5).

    ``transparent`` adds ``-t`` and the WebM speed options; the output format follows
    the file name's extension, so the caller picks it through
    :func:`extension_for_background` instead of a second flag.
    """
    format_flags: list[str] = []
    if transparent:
        format_flags = ["-t", *TRANSPARENT_ENCODER_OPTIONS]
    return [
        *MANIM_COMMAND,
        "render",
        "--verbosity",
        "WARNING",
        "--disable_caching",
        "--media_dir",
        str(media_dir),
        "--format",
        Path(file_name).suffix.lstrip("."),
        *format_flags,
        "-r",
        f"{preset.width},{preset.height}",
        "--fps",
        str(preset.fps),
        "-o",
        file_name,
        str(scene_path),
        SCENE_CLASS,
    ]


def _validated_stem(file_stem: str) -> str:
    """Reject anything that could escape the output directory when joined onto it."""
    if not FILE_STEM_PATTERN.fullmatch(file_stem):
        raise RenderError(
            "file_name_invalid",
            "the output name may only contain letters, digits, dot, dash and underscore.",
        )
    return file_stem


@dataclass(frozen=True)
class _RunOutcome:
    """What one Manim child process did: exit code, output, and whether it was killed."""

    returncode: int
    output: str
    timed_out: bool = False


def _run_manim(
    command: list[str],
    params_path: Path,
    work_dir: Path,
    timeout_seconds: float,
) -> _RunOutcome:
    """Run the Manim child process and report its exit code and combined output."""
    popen_kwargs: dict[str, Any] = {
        "cwd": str(work_dir),
        "env": {**os.environ, PARAMS_ENV_VAR: str(params_path)},
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        # SPEC.md section 7: no console window flashes behind the app on Windows.
        popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        # Lets a timeout kill the whole process group, not just the leader.
        popen_kwargs["start_new_session"] = True

    process = subprocess.Popen(command, **popen_kwargs)
    try:
        output, _ = process.communicate(timeout=timeout_seconds)
        return _RunOutcome(process.returncode, output or "")
    except subprocess.TimeoutExpired:
        logger.warning("render timed out after %s s", timeout_seconds)
        return _RunOutcome(-1, _terminate(process), timed_out=True)


def _terminate(process: subprocess.Popen[str]) -> str:
    """Stop a timed-out render and return whatever it managed to print.

    Manim CE 0.22.1 encodes through PyAV inside its own process, so on Windows
    killing the child is enough. On POSIX the process group is killed too, in
    case a renderer step spawns helpers.
    """
    with contextlib.suppress(OSError):
        if os.name == "nt":
            process.kill()
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
        # Drains and closes the pipes, so the killed child is reaped.
        output, _ = process.communicate(timeout=WAIT_AFTER_KILL_SECONDS)
        return output or ""
    return ""


def _find_output(media_dir: Path, file_name: str) -> Path | None:
    """Return the finished video inside Manim's media tree, ignoring partial clips.

    Only the path below ``media_dir`` is inspected, so a parent directory that
    happens to contain "partial" in its name cannot hide every result.
    """
    for path in sorted(media_dir.rglob(file_name)):
        relative_parts = path.relative_to(media_dir).parts
        if any("partial" in part for part in relative_parts):
            continue
        if path.is_file() and path.stat().st_size > 0:
            return path
    return None


def _write_failure_log(output_dir: Path, stem: str, output: str) -> Path | None:
    """Keep Manim's own report on disk; only the error code goes to the user."""
    log_dir = output_dir / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{stem}.log"
        log_path.write_text(output[-LOG_TAIL_CHARS:], encoding="utf-8")
    except OSError as exc:
        logger.warning("could not write the render log: %s", exc)
        return None
    return log_path


__all__ = [
    "ALPHA_INTERMEDIATE",
    "FFMPEG_ENV_VAR",
    "MANIM_COMMAND",
    "OUTPUT_EXTENSION",
    "OUTPUT_EXTENSIONS",
    "RESOLUTION_SIZES",
    "TRANSPARENT_ENCODER_OPTIONS",
    "TRANSPARENT_EXTENSION",
    "RenderError",
    "RenderParamsError",
    "SCENE_CLASS",
    "SCENE_PATH",
    "TEMPLATE_VERSION",
    "QualityPreset",
    "alpha_extension_for_background",
    "build_composite_command",
    "build_gradient_source",
    "build_manim_command",
    "extension_for_background",
    "preset_for",
    "render_video",
]
