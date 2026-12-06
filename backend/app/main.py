"""The FastAPI app: the API contract of the design.

Endpoints so far:

``GET /api/health``
    Reports whether this machine can render, plus the interpreter, Manim and
    FFmpeg versions Electron polls before it opens the window.

``GET /api/options``
    Reports every allowed value and limit from the design. The UI builds its
    controls from this response instead of repeating the numbers, so a limit changed
    here is the only change needed.

``POST /api/render``
    Validates the parameters, hands them to the job queue and answers
    ``202 {job_id, cached}`` without waiting for the render.

``GET /api/jobs/{job_id}``
    Reports ``queued | running | done | failed``, the ``video_url`` when the file exists,
    and the stable error code when the render failed.

``GET /api/videos/{name}``
    Streams one file out of the render cache. The name has to be one this app
    produced, and ``?download=1`` asks for it as an attachment instead of inline.

``POST /api/cache/clear``
    Deletes the cached videos from the data directory and answers how many went.
    the design asks for this action; the render logs stay, so a failed render is still
    explainable after the cache is cleared.

``GET /api/settings`` and ``PUT /api/settings``
    Read and store the interface memory (chosen language, last settings) as one document in
    the data directory (the design). localStorage cannot hold it: the desktop shell
    serves the UI from a fresh random port every launch, which the browser reads as a
    different site every time.

The ``/api`` routes above are the whole API. Alongside them the app also serves the
interface itself (:mod:`backend.app.webui`), so stage one of the design
is a single command and one browser tab.

FFmpeg follows the rule established by ``scripts/check_env.py``: a missing
``ffmpeg`` command line binary is a warning, not a failure, because Manim CE 0.22.1
encodes through PyAV, whose wheel bundles the FFmpeg libraries. That leniency is for
development only: in the packaged app the binary is one the installer itself shipped,
so its absence is ``ffmpeg_missing`` and a degraded status. The versions come
from the installed packages at request time rather than from the lockfile, so a
report that names a version is a report about the interpreter that is really running.

The app owns one :class:`~backend.app.jobs.JobQueue`, whose cache lives in the data
directory of :mod:`backend.app.data_dir`. File serving is
:mod:`backend.app.videos`; :mod:`backend.app.security` puts the loopback ``Host`` guard and
the localhost-only CORS policy around every route.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from backend.app import app_meta, cache, data_dir, fonts, jobs, security, settings, videos, webui
from backend.app.models import (
    ANIMATIONS,
    FONTS,
    FRAME_RATES,
    GRADIENT,
    HEX_COLOR_PATTERN,
    NUMERIC_RANGES,
    SOLID,
    TEXT_MAX_CHARS,
    TEXT_MAX_LINES,
    TOTAL_DURATION_MAX,
    TRANSPARENT,
    RenderParams,
    RenderParamsError,
    parse_params,
)
from backend.app.render import (
    OUTPUT_EXTENSION,
    RESOLUTION_SIZES,
    TRANSPARENT_EXTENSION,
)
from scripts import check_env

logger = logging.getLogger("mms.api")

#: Background types the UI may offer (the design, 4.2). Each
#: names the file extension its finished render arrives in -- a transparent clip
#: leaves MP4 for WebM/VP9 to carry the alpha channel -- and how many colors the UI
#: shows for it: a gradient is the two-color ramp of the design, composited
#: with FFmpeg into an MP4 like a solid background.
BACKGROUND_TYPES: tuple[dict[str, Any], ...] = (
    {"id": SOLID, "available": True, "extension": OUTPUT_EXTENSION, "color_count": 1},
    {"id": TRANSPARENT, "available": True, "extension": TRANSPARENT_EXTENSION, "color_count": 0},
    {
        "id": GRADIENT,
        "available": True,
        "extension": OUTPUT_EXTENSION,
        "color_count": 2,
        "default_colors": ["#000000", "#FFFFFF"],
    },
)


def python_version() -> str:
    """The version of the interpreter running the backend."""
    return ".".join(str(part) for part in sys.version_info[:3])


def manim_version() -> str:
    """The installed Manim CE version.

    Raises :class:`ImportError` when Manim is absent, which is what makes
    ``/api/health`` report ``degraded`` instead of naming a version that is not there.
    """
    import manim

    return str(getattr(manim, "__version__", "unknown"))


def ffmpeg_info(check_ffmpeg: Callable[[], check_env.CheckResult] | None = None) -> dict[str, Any]:
    """Classify the FFmpeg situation the way ``scripts/check_env.py`` does.

    A missing ``ffmpeg`` binary is still usable when PyAV supplies the libraries, so
    ``available`` follows the version found rather than ``ok`` alone.
    """

    result = (check_ffmpeg or check_env.check_ffmpeg)()
    if not result.ok and not result.warn_only:
        # A hard failure -- a binary that will not run, or a packaged app whose bundled
        # FFmpeg is missing. No version string makes that usable.
        return {"available": False, "version": None, "source": None}
    if not result.version:
        return {"available": False, "version": None, "source": None}
    return {"available": True, "version": result.version, "source": result.source}


def health_payload(
    *,
    python: Callable[[], str] = python_version,
    manim: Callable[[], str] = manim_version,
    ffmpeg: Callable[[], dict[str, Any]] = ffmpeg_info,
) -> dict[str, Any]:
    """Assemble the ``/api/health`` body from the three environment probes.

    the design defines the shape as ``{status, python_version, manim_version,
    ffmpeg_version, ffmpeg_source, error}``. When a component is missing its version is
    ``null`` rather than a guess and ``error`` carries one of the stable codes below, so
    the UI can show a translated sentence instead of a stack trace. The app's name is not
    repeated here: ``/api/options`` carries it.
    """
    try:
        manim_value: str | None = manim()
    except ImportError:
        manim_value = None
    ffmpeg_value = ffmpeg()
    if manim_value is None:
        error = error_object("manim_missing", "Manim is not installed in this Python.")
    elif not ffmpeg_value["available"]:
        # Deliberately free of paths and variable names: this is the English fallback the
        # UI shows only when a locale lacks the translation, and the same sentence has to
        # be true for a machine without FFmpeg and for a packaged app whose own bundle
        # is broken -- which is also why it no longer mentions PyAV.
        error = error_object(
            "ffmpeg_missing", "FFmpeg is missing, so this app has no FFmpeg it can run."
        )
    else:
        error = None
    return {
        "status": "ok" if error is None else "degraded",
        "python_version": python(),
        "manim_version": manim_value,
        "ffmpeg_version": ffmpeg_value["version"],
        "ffmpeg_source": ffmpeg_value["source"],
        "error": error,
    }


def error_object(code: str, message: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    """The documented error object: a stable code plus an English fallback.

    ``params`` carries the numbers a translated sentence needs. No user input is put in a
    message, and none is echoed back here: the UI shows the translation of ``code``.
    """
    return {"code": code, "message": message, "params": dict(params or {})}


def _error_response(
    status_code: int,
    code: str,
    message: str,
    params: dict[str, Any] | None = None,
) -> JSONResponse:
    """An error the API layer produces itself, in the same shape as a render failure."""
    return JSONResponse(
        status_code=status_code,
        content={"error": error_object(code, message, params)},
    )


def _range(low: float | int, high: float | int) -> dict[str, float | int]:
    return {"min": low, "max": high}


def options_payload() -> dict[str, Any]:
    """The API schema as data: allowed values, limits, and defaults.

    Every number is read from :mod:`backend.app.models`, the same module that
    validates a render request, so what the UI offers and what the backend accepts
    cannot drift apart.
    """
    defaults = RenderParams().model_dump()
    return {
        "app": {"name": app_meta.app_name(), "slug": app_meta.app_slug()},
        "animations": list(ANIMATIONS),
        "fonts": list(FONTS),
        "resolutions": [
            {"id": resolution_id, "width": width, "height": height}
            for resolution_id, (width, height) in RESOLUTION_SIZES.items()
        ],
        "frame_rates": list(FRAME_RATES),
        "background_types": list(BACKGROUND_TYPES),
        "limits": {
            "text": {
                "min_chars": 1,
                "max_chars": TEXT_MAX_CHARS,
                "max_lines": TEXT_MAX_LINES,
            },
            "animation_duration": _range(*NUMERIC_RANGES["animation_duration"]),
            "hold_duration": _range(*NUMERIC_RANGES["hold_duration"]),
            "font_size": _range(*NUMERIC_RANGES["font_size"]),
            "outline_width": _range(*NUMERIC_RANGES["outline_width"]),
            "total_duration_max": TOTAL_DURATION_MAX,
        },
        "hex_color_pattern": HEX_COLOR_PATTERN,
        "defaults": defaults,
    }


def create_app(job_queue: jobs.JobQueue | None = None) -> FastAPI:
    """Build the backend app.

    ``job_queue`` is injected by a test that wants a temporary cache directory and a stub
    renderer; production gets a queue whose videos live in the data directory of
    :mod:`backend.app.data_dir` (the design).
    """
    render_queue = job_queue if job_queue is not None else jobs.JobQueue(data_dir.video_dir())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Startup prepares the cache and drops videos older than seven days; shutdown asks
        # the worker to stop so a quit does not leave a render thread behind.
        render_queue.start()
        try:
            yield
        finally:
            render_queue.stop()

    app = FastAPI(
        title=app_meta.app_name(),
        version=app_meta.app_version(),
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.jobs = render_queue
    security.install(app)
    webui.install(app)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return health_payload()

    @app.get("/api/options")
    def options() -> dict[str, Any]:
        return options_payload()

    @app.get("/api/fonts")
    def font_lists() -> dict[str, Any]:
        """Bundled families first, then every family installed on this machine."""
        return {"bundled": list(FONTS), "system": fonts.system_fonts()}

    @app.post("/api/render")
    async def render(request: Request) -> JSONResponse:
        """Accept a render request and answer ``202 {job_id, cached}`` (the design).

        Nothing here waits for Manim: the parameters are validated, the cache is consulted,
        and the job is either already done or queued for the single worker.
        """
        try:
            body = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return _error_response(
                422, "params_not_json", "the request body must be a JSON object."
            )
        try:
            params = parse_params(body)
        except RenderParamsError as exc:
            return _error_response(422, exc.code, exc.message, exc.params)
        if params.font not in fonts.known_fonts():
            # Pango would quietly fall back to the default face, and the clip would
            # look like a different font was chosen. Refuse instead.
            return _error_response(
                422, "font_unavailable", "the font is not installed on this machine."
            )
        try:
            job, cached = render_queue.submit(params)
        except cache.CacheError as exc:
            # The machine cannot key a render, so it cannot render one either.
            return _error_response(503, exc.code, exc.message, exc.params)
        logger.info("%s job %s", "cached" if cached else "queued", job.id)
        return JSONResponse(
            status_code=202,
            content={"job_id": job.id, "cached": cached},
        )

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str) -> JSONResponse:
        """Poll one job. An unknown or malformed id is a 404 with a stable code."""
        payload = render_queue.payload(job_id)
        if payload is None:
            return _error_response(404, "job_not_found", "no render job has this id.")
        return JSONResponse(status_code=200, content=payload)

    @app.api_route("/api/videos/{name}", methods=["GET", "HEAD"])
    def video_file(name: str, download: str | None = None) -> Response:
        """Stream one cached video (the design).

        :func:`backend.app.videos.serve` rebuilds the path from the pieces of a name it
        matched completely, so this handler never receives a path derived from the request,
        and an unusable name comes back as a stable error code. ``HEAD`` is listed because
        a file endpoint that answers ``GET`` has to (RFC 9110 section 9.3.2), and
        ``FileResponse`` already sends the headers without the body.
        """
        try:
            return videos.serve(
                render_queue.output_dir,
                name,
                download=download == videos.DOWNLOAD_QUERY_VALUE,
            )
        except (videos.VideoError, cache.CacheError) as exc:
            return _error_response(videos.ERROR_STATUS.get(exc.code, 500), exc.code, exc.message)

    @app.post("/api/cache/clear")
    def clear_cache() -> JSONResponse:
        """Delete the cached videos and answer how many went (the design).

        :func:`backend.app.cache.clear_videos` only takes names the cache itself wrote, so the
        render logs beside them survive and nothing outside the output directory is reachable:
        this route reads no request body and no path. A job already finished keeps its status,
        and its ``video_url`` then answers ``video_not_found`` until the same settings are
        rendered again.
        """
        try:
            removed = cache.clear_videos(render_queue.output_dir)
        except cache.CacheError as exc:
            return _error_response(500, exc.code, exc.message, exc.params)
        logger.info("cleared %d cached video(s)", len(removed))
        return JSONResponse(status_code=200, content={"removed": len(removed)})

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        """The remembered document, or ``{"settings": null}`` the first time around.

        The data directory is resolved per request, exactly as the video routes resolve
        their cache folder, so a process that starts before ``MTS_DATA_DIR`` means anything
        still answers correctly later.
        """
        return {"settings": settings.load()}

    @app.put("/api/settings")
    async def put_settings(request: Request) -> JSONResponse:
        """Store one settings document, refusing anything this app cannot remember.

        The body is size-capped before it is parsed -- a request is external input, and
        reading an endless stream into memory to then reject it is not validation. What
        survives is the strict path of :func:`backend.app.settings.save`: known keys only,
        a known locale, and parameters that pass the same schema a render must pass.
        """
        raw = await request.body()
        if len(raw) > settings.MAX_DOCUMENT_BYTES:
            return _error_response(
                422,
                "settings_invalid",
                "the settings document is too large.",
            )
        try:
            candidate = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return _error_response(
                422,
                "settings_not_json",
                "the request body must be a JSON object.",
            )
        try:
            saved = settings.save(candidate)
        except settings.SettingsError as exc:
            return _error_response(422, exc.code, exc.message)
        return JSONResponse(status_code=200, content={"settings": saved})

    @app.api_route("/api/videos/{requested_path:path}", methods=["GET", "HEAD"])
    def video_name_with_slashes(requested_path: str) -> JSONResponse:
        """Answer a request that got this far with a name containing a slash.

        ``{name}`` matches one path segment, so a traversal attempt arrives as a longer path
        that route cannot match. Returning the documented error object here, rather
        than leaving it to the framework's bare 404, keeps one shape for every API error and
        makes the rejection testable. Nothing is resolved or stat'ed: the path is unread.
        """
        return _error_response(400, "video_name_invalid", videos.NAME_INVALID_MESSAGE)

    return app


app = create_app()


#: Port the terminal workflow uses when nothing names another one.
DEFAULT_PORT = 8000

#: Environment variable Electron sets to the random free port it picked.
PORT_ENV_VAR = "MTS_PORT"


def entry_port(environ: Mapping[str, str] | None = None) -> int:
    """The port this entry point should bind.

    ``MTS_PORT`` lets the Electron shell send this process to the free port it chose
    without the shell rewriting command lines. A value that is not a
    TCP port number falls back to :data:`DEFAULT_PORT` rather than failing: the
    terminal workflow never sets the variable, and a typo there should not stop the
    backend from starting.
    """
    env: Mapping[str, str] = os.environ if environ is None else environ
    raw = str(env.get(PORT_ENV_VAR, "")).strip()
    try:
        port = int(raw)
    except ValueError:
        return DEFAULT_PORT
    return port if 1 <= port <= 65535 else DEFAULT_PORT


def main() -> int:
    """Run the backend for development: ``python -m backend.app.main``.

    Bound to ``127.0.0.1`` only (the design); the port comes from
    :func:`entry_port`, so Electron can raise this same module on its own free
    port while an unset ``MTS_PORT`` keeps the fixed 8000 of the
    terminal workflow from the design, stage 1.
    """
    import uvicorn

    host = security.LOOPBACK_HOST
    port = entry_port()
    cache_dir = data_dir.describe()
    print(f"{app_meta.app_name()} backend on http://{host}:{port} (Ctrl+C to stop)")
    print(f"interface: http://{host}:{port}/")
    print(f"render cache: {cache_dir['video_dir']} (from {cache_dir['source']})")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "BACKGROUND_TYPES",
    "DEFAULT_PORT",
    "PORT_ENV_VAR",
    "app",
    "create_app",
    "entry_port",
    "error_object",
    "ffmpeg_info",
    "health_payload",
    "main",
    "manim_version",
    "options_payload",
    "python_version",
]
