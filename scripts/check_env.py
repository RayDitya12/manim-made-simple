"""Environment self-check for Manim Made Simple (ROADMAP task 1.1).

Verifies the interpreter, Manim Community Edition, and FFmpeg are usable,
printing each version. Exits non-zero when a required component is missing.
A missing FFmpeg command line binary is a warning rather than a failure:
Manim CE 0.22 writes video through PyAV, whose wheel bundles the FFmpeg
libraries, so rendering works without it. The CLI is only needed from
ROADMAP Phase 4 (ffprobe checks, gradient compositing).

Where that CLI comes from is decided by :func:`resolve_ffmpeg_cli`: ``MTS_FFMPEG``
names it, and with ``MTS_PACKAGED`` set -- the installed app, ROADMAP 6.4 -- nothing
on PATH is acceptable, so a missing or broken ``MTS_FFMPEG`` is a failure there.

Run it with the same Python that the backend will use, e.g. from an activated
virtualenv:

    python scripts/check_env.py

Standard library only; no new dependencies.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MIN_PYTHON = (3, 11)
MANIM_IMPORT_NAME = "manim"

#: Names the FFmpeg command line binary a build is expected to use. The packaged app is
#: started with this pointing inside its own `resources/` folder (ROADMAP 6.3 fetches it).
FFMPEG_ENV_VAR = "MTS_FFMPEG"

#: Set by the Electron shell when it started the bundled interpreter. In that mode a
#: program found on the user's PATH is not an acceptable answer (ROADMAP 6.4, SPEC.md
#: section 4), so an unset or broken :data:`FFMPEG_ENV_VAR` is a failure, not a warning.
PACKAGED_ENV_VAR = "MTS_PACKAGED"

#: Values of :data:`PACKAGED_ENV_VAR` that mean "this is the installed app".
TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


def is_packaged(environ: Mapping[str, str] | None = None) -> bool:
    """Whether this process was started by the packaged Electron shell."""
    env: Mapping[str, str] = os.environ if environ is None else environ
    return env.get(PACKAGED_ENV_VAR, "").strip().lower() in TRUTHY_VALUES


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a single environment check.

    ``version`` and ``source`` carry the same facts ``detail`` states in prose, so a
    caller that needs the value (the ``/api/health`` endpoint, ROADMAP 2.1) does not
    have to parse a sentence meant for a terminal.
    """

    name: str
    ok: bool
    detail: str
    hint: str = ""
    warn_only: bool = False
    version: str = ""
    source: str = ""


def check_python(version_info: tuple[int, ...] | None = None) -> CheckResult:
    """Confirm the running interpreter is at least ``MIN_PYTHON``."""

    info = version_info if version_info is not None else sys.version_info
    version_text = ".".join(str(part) for part in info[:3])
    if tuple(info[:2]) < MIN_PYTHON:
        required = ".".join(str(part) for part in MIN_PYTHON)
        return CheckResult(
            "Python",
            ok=False,
            detail=f"{version_text} is older than {required}",
            hint=f"Install Python {required} or newer and run this script with it.",
            version=version_text,
            source="interpreter",
        )
    return CheckResult(
        "Python", ok=True, detail=version_text, version=version_text, source="interpreter"
    )


def check_manim() -> CheckResult:
    """Confirm Manim Community Edition is importable and report its version."""

    try:
        import manim
    except ImportError:
        return CheckResult(
            "Manim CE",
            ok=False,
            detail="the 'manim' package is not importable",
            hint="Install it with 'python -m pip install -r requirements.txt'.",
        )
    version = getattr(manim, "__version__", "unknown")
    return CheckResult(
        "Manim CE", ok=True, detail=str(version), version=str(version), source="package"
    )


def _parse_ffmpeg_version(output: str) -> str:
    """Pull the version token out of the ``ffmpeg -version`` header line.

    The first line looks like ``ffmpeg version 6.1.1 Copyright (c) ...``.
    """

    first_line = output.splitlines()[0] if output.splitlines() else ""
    parts = first_line.split()
    # Find the token that follows the word "version".
    for index, token in enumerate(parts):
        if token == "version" and index + 1 < len(parts):
            return parts[index + 1]
    return "unknown"


def pyav_ffmpeg_version() -> str | None:
    """Return the FFmpeg version PyAV links against, or None when unavailable.

    Manim CE 0.22 encodes through PyAV, so its bundled FFmpeg libraries are what
    actually produce the MP4 files even when no 'ffmpeg' binary exists.
    """

    if importlib.util.find_spec("av") is None:
        return None
    try:
        import av
    except ImportError:
        return None
    version = getattr(av, "ffmpeg_version_info", None) or getattr(av, "__version__", None)
    return str(version) if version else None


@dataclass(frozen=True)
class FfmpegLookup:
    """Where the FFmpeg command line binary came from, and why that is the answer.

    ``path`` is set only when a usable binary was located. ``source`` is ``bundled`` for
    one named by :data:`FFMPEG_ENV_VAR` and ``path`` for a PATH lookup; when ``path`` is
    ``None``, ``reason`` says which lookup failed.
    """

    path: str | None
    source: str = ""
    reason: str = ""


def resolve_ffmpeg_cli(environ: Mapping[str, str] | None = None) -> FfmpegLookup:
    """Locate the FFmpeg binary the rules of SPEC.md section 7 allow this process to use.

    An explicit :data:`FFMPEG_ENV_VAR` always wins, which is what keeps a packaged build
    on the runtime it shipped with. Without it, PATH is consulted only when this is *not*
    the installed app: ROADMAP 6.4 forbids the packaged app from using a program the user
    happens to have installed, so a missing variable names a broken install instead of
    quietly falling back to it.
    """
    env: Mapping[str, str] = os.environ if environ is None else environ
    configured = env.get(FFMPEG_ENV_VAR, "").strip()
    if configured:
        if Path(configured).is_file():
            return FfmpegLookup(configured, source="bundled")
        return FfmpegLookup(None, reason="env_file_missing")
    if is_packaged(env):
        return FfmpegLookup(None, reason="packaged_unconfigured")
    found = shutil.which("ffmpeg")
    if found is None:
        return FfmpegLookup(None, reason="not_found")
    return FfmpegLookup(found, source="path")


#: The one sentence per lookup reason, so the terminal and the API say the same thing.
MISSING_FFMPEG_DETAIL: dict[str, str] = {
    "env_file_missing": f"{FFMPEG_ENV_VAR} names a file that does not exist",
    "packaged_unconfigured": f"this is the packaged app and {FFMPEG_ENV_VAR} is not set",
    "not_found": "'ffmpeg' was not found on PATH",
}

MISSING_FFMPEG_HINT: dict[str, str] = {
    "env_file_missing": f"Point {FFMPEG_ENV_VAR} at a working ffmpeg program, or re-run "
    "scripts/fetch_runtimes.py to recreate the bundled runtime.",
    "packaged_unconfigured": "Reinstall the app: it should ship its own FFmpeg under its "
    "resources folder. See ROADMAP task 6.3.",
    "not_found": "Install FFmpeg and put 'ffmpeg' on PATH, or install the Manim "
    "requirements, which bring PyAV with them.",
}

#: Development keeps a missing CLI as a warning, because plain renders still work.
PYAV_FALLBACK_HINT = (
    "Install the FFmpeg CLI before ROADMAP Phase 4 (ffprobe checks and gradient "
    "compositing). Packaged builds bundle their own; see ROADMAP task 6.3."
)


def check_ffmpeg(runner=subprocess.run, environ: Mapping[str, str] | None = None) -> CheckResult:
    """Report the FFmpeg situation: a CLI binary, or the PyAV libraries instead.

    A missing CLI is a warning only in development, where a user's own install is a
    reasonable thing to fall back to. In the packaged app it is a failure, because the
    missing program is one the installer was supposed to bring.
    """
    lookup = resolve_ffmpeg_cli(environ)
    packaged = is_packaged(environ)
    if lookup.path is None:
        detail = MISSING_FFMPEG_DETAIL[lookup.reason]
        hint = MISSING_FFMPEG_HINT[lookup.reason]
        if packaged:
            # The installer was supposed to bring this program, so its absence is the
            # install being broken, not a machine without FFmpeg.
            return CheckResult("FFmpeg", ok=False, detail=detail, hint=hint)
        library_version = pyav_ffmpeg_version()
        if library_version is None:
            return CheckResult(
                "FFmpeg",
                ok=False,
                warn_only=True,
                detail=f"{detail} and no PyAV fallback was detected",
                hint=hint,
            )
        return CheckResult(
            "FFmpeg",
            ok=False,
            warn_only=True,
            detail=f"{detail}; rendering uses FFmpeg {library_version} bundled with PyAV",
            # Only a plain "nothing configured, nothing installed" leaves the generic
            # advice standing: a broken MTS_FFMPEG needs to be fixed, not worked around.
            hint=PYAV_FALLBACK_HINT if lookup.reason == "not_found" else hint,
            version=library_version,
            source="pyav",
        )
    executable = str(lookup.path)
    broken_hint = (
        f"Re-run scripts/fetch_runtimes.py, or point {FFMPEG_ENV_VAR} at a working program."
        if lookup.source == "bundled"
        else "Reinstall FFmpeg or fix the 'ffmpeg' entry on PATH."
    )
    try:
        completed = runner(
            [executable, "-version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return CheckResult(
            "FFmpeg",
            ok=False,
            detail=f"found '{executable}' but running it failed: {exc}",
            hint=broken_hint,
        )
    if completed.returncode != 0:
        return CheckResult(
            "FFmpeg",
            ok=False,
            detail=f"'{executable}' exited with code {completed.returncode}",
            hint=broken_hint,
        )
    version = _parse_ffmpeg_version(completed.stdout)
    return CheckResult(
        "FFmpeg",
        ok=True,
        detail=f"{version} ({executable})",
        version=version,
        source="cli",
    )


def run_checks() -> list[CheckResult]:
    """Run every check and return their results in order."""

    return [check_python(), check_manim(), check_ffmpeg()]


def format_line(result: CheckResult) -> str:
    if result.ok:
        status = "ok"
    elif result.warn_only:
        status = "WARN"
    else:
        status = "MISSING"
    line = f"[{status:^7}] {result.name:<9} {result.detail}"
    if not result.ok and result.hint:
        line += f"\n            -> {result.hint}"
    return line


def main() -> int:
    """Print all check results and return a process exit code."""

    print("Manim Made Simple - environment check")
    print("")
    results = run_checks()
    for result in results:
        print(format_line(result))

    warnings = [result for result in results if not result.ok and result.warn_only]
    missing = [result for result in results if not result.ok and not result.warn_only]
    print("")
    if missing:
        print(f"Result: {len(missing)} of {len(results)} checks FAILED.")
        return 1
    if warnings:
        print(f"Result: {len(results)} checks usable, {len(warnings)} warning(s).")
        return 0
    print(f"Result: all {len(results)} checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
