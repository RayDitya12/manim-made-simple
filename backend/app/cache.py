"""Render cache: key, file name, lookup, expiry, and clearing (ROADMAP tasks 2.2 and 6.5).

SPEC.md section 6 fixes the rule: the cache key is the SHA-256 of the canonical JSON
of the *validated* parameters, the app version, the Manim version, and the template
version, and a rendered file is named ``<sha256>-<quality>.<ext>``. Two consequences
shape this module:

*   The key is taken from :class:`~backend.app.models.RenderParams`, not from the raw
    request. Filling in the defaults means ``{"text": "Hi"}`` and
    ``{"text": "Hi", "font_size": 96}`` are the same render and share one file, while a
    field that actually changes the video always changes the key.
*   The versions belong in the key because they change the pixels the parameters
    describe: a new Manim release, a new template, or a new app build must all miss the
    old cache rather than serve it.

Files are keyed by content, so a key is a name, not a secret: nothing user-typed ever
appears in a path. The name is rebuilt from a strict pattern before it touches the
filesystem, and the resolved path is checked to stay inside the output directory.

This module does no rendering and reads no request. Deciding *when* to serve a cached
file is the job queue's (ROADMAP 2.3); keeping a hostile file name out of the directory
is the video endpoint's (ROADMAP 2.4).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from backend.app import app_meta
from backend.app.models import FRAME_RATES, RenderParams, parse_params
from backend.app.render import (
    OUTPUT_EXTENSION,
    OUTPUT_EXTENSIONS,
    RESOLUTION_SIZES,
    TEMPLATE_VERSION,
    extension_for_background,
)
from scripts import check_env

logger = logging.getLogger("mms.cache")

#: How long a cached video survives before startup cleanup removes it (SPEC.md section 6).
MAX_AGE_SECONDS = 7 * 24 * 60 * 60

KEY_HEX_LENGTH = 64
KEY_PATTERN = re.compile(rf"^[0-9a-f]{{{KEY_HEX_LENGTH}}}$")


def quality_id(resolution: str, fps: int) -> str:
    """``<resolution>-<fps>fps``, the quality part of a cached video's name."""
    return f"{resolution}-{fps}fps"


#: The id a cached file carries for one quality: `1080p-60fps`. Every combination of
#: the two SPEC.md section 5 selects is a legal id, so one id per file, no presets.
QUALITY_IDS = tuple(
    quality_id(resolution, fps) for resolution in RESOLUTION_SIZES for fps in FRAME_RATES
)

#: One cached video file name, used to recognise cache files without touching anything
#: else that happens to live in the output directory (logs, downloaded updates, ...).
#: The three groups are the key, the quality, and the extension, so the video endpoint
#: (ROADMAP 2.4) can read a name back into the arguments :func:`video_path` wants
#: instead of parsing it by hand. The extension is one of
#: :data:`~backend.app.render.OUTPUT_EXTENSIONS`: MP4 for a solid background, WebM for
#: the transparent render of ROADMAP 4.1.
VIDEO_NAME_PATTERN = re.compile(
    rf"^([0-9a-f]{{{KEY_HEX_LENGTH}}})-({'|'.join(re.escape(q) for q in QUALITY_IDS)})"
    rf"\.({'|'.join(re.escape(e) for e in OUTPUT_EXTENSIONS)})$"
)


class CacheError(ValueError):
    """A cache operation was asked for something outside its rules.

    Carries a stable SPEC.md section 6 error code, an English fallback message, and the
    numbers a translated sentence needs. No user input is put in a message.
    """

    def __init__(self, code: str, message: str, params: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.params: dict[str, Any] = dict(params or {})


def installed_manim_version() -> str:
    """The Manim CE version whose rendering the key describes.

    A missing Manim is a hard error here rather than a silent placeholder: a key built
    from an unknown version would be served files it cannot prove it produced.
    """
    version = check_env.check_manim().version
    if not version:
        raise CacheError("manim_missing", "the installed Manim version could not be determined.")
    return version


def canonical_json(document: Mapping[str, Any]) -> str:
    """Serialize with sorted keys and no incidental whitespace, so equal data is equal text."""
    return json.dumps(
        document,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def cache_key(
    params: RenderParams | Mapping[str, Any],
    *,
    app_version: str | None = None,
    manim_version: str | None = None,
    template_version: str = TEMPLATE_VERSION,
) -> str:
    """Return the 64-character lowercase hex key for one render.

    ``params`` may be a raw request or an already validated
    :class:`~backend.app.models.RenderParams`; both are normalized through the model, so
    equivalent parameters always produce one key. The three versions default to what this
    machine and this build actually have, and can be passed explicitly by a test or by a
    caller that already resolved them. Raises
    :class:`~backend.app.models.RenderParamsError` when the parameters are outside
    SPEC.md section 5 and :class:`CacheError` when the Manim version is unknowable.
    """
    validated = params if isinstance(params, RenderParams) else parse_params(dict(params))
    document = {
        "params": validated.model_dump(),
        "app_version": app_version if app_version is not None else app_meta.app_version(),
        "manim_version": manim_version if manim_version is not None else installed_manim_version(),
        "template_version": template_version,
    }
    return hashlib.sha256(canonical_json(document).encode("utf-8")).hexdigest()


def video_stem(key: str, quality: str) -> str:
    """``<sha256>-<quality>``, the name of a cached video without its extension.

    :func:`backend.app.render.render_video` takes a stem rather than a file name, so the
    job queue uses this to ask Manim for exactly the file the key describes.
    """
    return f"{key}-{quality}"


def video_file_name(key: str, quality: str, extension: str = OUTPUT_EXTENSION) -> str:
    """Return ``<sha256>-<quality>.<ext>``, the only name a cached video may have.

    The extension is the one :func:`~backend.app.render.extension_for_background`
    chose for the render's background type; an extension outside
    :data:`~backend.app.render.OUTPUT_EXTENSIONS` cannot be a cache file name.
    """
    if not KEY_PATTERN.fullmatch(key):
        raise CacheError(
            "cache_key_invalid",
            f"a cache key must be {KEY_HEX_LENGTH} hexadecimal characters.",
            {"length": KEY_HEX_LENGTH},
        )
    if quality not in QUALITY_IDS:
        raise CacheError(
            "quality_invalid",
            f"quality must be one of {', '.join(QUALITY_IDS)}.",
            {"field": "quality", "allowed": list(QUALITY_IDS)},
        )
    if extension not in OUTPUT_EXTENSIONS:
        raise CacheError(
            "extension_invalid",
            f"extension must be one of {', '.join(OUTPUT_EXTENSIONS)}.",
            {"field": "extension", "allowed": list(OUTPUT_EXTENSIONS)},
        )
    return f"{video_stem(key, quality)}.{extension}"


def video_path(output_dir: Path, key: str, quality: str, extension: str = OUTPUT_EXTENSION) -> Path:
    """Return where the cached video for ``key`` lives, guaranteed inside ``output_dir``."""
    name = video_file_name(key, quality, extension)
    directory = Path(output_dir)
    candidate = (directory / name).resolve()
    if not candidate.is_relative_to(directory.resolve()):
        # Unreachable with the pattern above, kept as the seam the 2.4 endpoint relies on.
        raise CacheError("cache_path_outside_output_dir", "the video path escapes the cache.")
    return candidate


def is_cached(path: Path) -> bool:
    """Is ``path`` a usable cached video?

    An empty file does not count: a render killed part-way can leave one behind, and
    serving it would show the user a broken video instead of a fresh render.
    """
    return path.is_file() and path.stat().st_size > 0


def find_cached(
    output_dir: Path,
    params: RenderParams | Mapping[str, Any],
    **key_kwargs: Any,
) -> Path | None:
    """Return the cached video for these parameters, or ``None`` when it must be rendered.

    The quality comes from ``params`` alone: resolution and frame rate are part of the
    validated document, so they are in the key and in the file name without a caller
    ever naming them twice. One parameter set has exactly one cache file.
    """
    validated = params if isinstance(params, RenderParams) else parse_params(dict(params))
    quality = quality_id(validated.resolution, validated.fps)
    extension = extension_for_background(validated.background.type)
    path = video_path(output_dir, cache_key(validated, **key_kwargs), quality, extension)
    return path if is_cached(path) else None


def _video_files(output_dir: Path) -> list[Path]:
    """The cache video files in one directory, in name order.

    Only a name matching :data:`VIDEO_NAME_PATTERN` is one, so render logs and whatever else
    shares the folder stay out of the list a caller is about to delete from.

    Raises :class:`CacheError` when the directory exists but cannot be listed. A caller that
    is about to report the cache as cleared has to know the list was unread rather than empty;
    :func:`cleanup_stale_videos` decides for itself what to do about that, because startup
    cleanup never refuses to start (SPEC.md section 6).
    """
    directory = Path(output_dir)
    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        raise CacheError(
            "cache_clear_failed", "the folder holding the rendered videos could not be read."
        ) from exc
    return [path for path in entries if path.is_file() and VIDEO_NAME_PATTERN.fullmatch(path.name)]


def _unlink(path: Path) -> bool:
    """Remove one cache file, answering whether it really went.

    A file the player still holds open is logged and skipped: it is a cache entry, not
    something the user made, and a render refused over it would be worse than one left behind.
    """
    try:
        path.unlink()
        return True
    except OSError as exc:
        logger.warning("could not remove the cache file %s: %s", path.name, exc)
        return False


def clear_videos(output_dir: Path) -> list[Path]:
    """Delete every cached video and return the paths that were removed (ROADMAP task 6.5).

    This is the "Clear cache" action of SPEC.md section 6. It clears the videos, not the data
    directory: the render logs of :func:`~backend.app.render._write_failure_log` stay, so a
    render that failed before is still explainable afterwards, and the settings the interface
    remembers live in the browser rather than here. A missing folder is an empty cache rather
    than an error; a folder that cannot be read is ``cache_clear_failed``.
    """
    directory = Path(output_dir)
    if not directory.is_dir():
        return []
    removed = [path for path in _video_files(directory) if _unlink(path)]
    if removed:
        logger.info("cleared %d cache file(s) from %s", len(removed), directory)
    return removed


def cleanup_stale_videos(
    output_dir: Path,
    *,
    now: float | None = None,
    max_age_seconds: float = MAX_AGE_SECONDS,
) -> list[Path]:
    """Delete cache files older than ``max_age_seconds``; return what was removed.

    Runs on startup (SPEC.md section 6). Only names matching :data:`VIDEO_NAME_PATTERN`
    are considered, so render logs and anything else in the directory are left alone. A
    file that cannot be removed, and a folder that cannot be listed, are logged and
    treated as nothing to do: a stale cache entry is not a reason to refuse to start.
    """
    directory = Path(output_dir)
    if not directory.is_dir():
        return []
    try:
        candidates = _video_files(directory)
    except CacheError as exc:
        logger.warning("%s: %s", exc.code, exc.message)
        return []
    reference = time.time() if now is None else now
    removed: list[Path] = []
    for path in candidates:
        try:
            age = reference - path.stat().st_mtime
        except OSError as exc:
            logger.warning("could not stat %s: %s", path.name, exc)
            continue
        if age <= max_age_seconds:
            continue
        if _unlink(path):
            removed.append(path)
    if removed:
        logger.info("removed %d stale cache file(s) from %s", len(removed), directory)
    return removed


__all__ = [
    "KEY_HEX_LENGTH",
    "KEY_PATTERN",
    "MAX_AGE_SECONDS",
    "QUALITY_IDS",
    "VIDEO_NAME_PATTERN",
    "CacheError",
    "cache_key",
    "canonical_json",
    "cleanup_stale_videos",
    "clear_videos",
    "find_cached",
    "installed_manim_version",
    "is_cached",
    "quality_id",
    "video_file_name",
    "video_path",
    "video_stem",
]
