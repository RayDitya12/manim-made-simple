"""Fetch the runtimes a packaged build needs (ROADMAP task 6.3).

The script downloads, verifies and installs the two bundled runtimes of SPEC.md
section 4 into a folder that is never committed (``resources/`` is in ``.gitignore``):

* ``resources/python`` -- python-build-standalone with the pins from
  ``requirements.txt`` installed into it, so Manim, FastAPI, Uvicorn and Pydantic are
  available without the user's system Python (ROADMAP 6.4 runs the backend on it);
* ``resources/ffmpeg`` -- an FFmpeg build with its ``bin`` folder, which
  ``backend/app/render.py`` reaches through ``MTS_FFMPEG`` (SPEC.md section 7).

On Linux, two packages of ``requirements.txt`` have no wheel for that platform, so the bundled
interpreter builds them from source with the system Cairo and Pango; :func:`check_linux_build_tools`
names what has to be installed first. Windows needs no compiler because those two publish wheels
for it.

Sources were checked against the upstream release metadata on 2026-11-29 and are pinned
in the constants below:

* `python-build-standalone <https://github.com/astral-sh/python-build-standalone>`_
  (MPL-2.0), the ``install_only_stripped`` archive of one tag. A tagged release never
  changes, so its SHA-256 is pinned here and matched before the archive is unpacked.
* `FFmpeg-Builds <https://github.com/FFmpeg-Builds/FFmpeg-Builds>`_ (a GPL-3.0 build of
  FFmpeg, chosen over its LGPL variant because the gradient composite of ROADMAP 4.2
  encodes with libx264). That ``n9.1`` archive is rebuilt from time to time, so rather
  than a stale pin the script reads the release's own ``checksums.sha256`` and verifies
  the download against it.
* `imageio-ffmpeg <https://pypi.org/project/imageio-ffmpeg/>`_ (BSD-2-Clause wrapper; the
  FFmpeg inside it is a GPL build) for macOS only, because the FFmpeg-Builds release
  checked on 2026-11-30 lists 49 assets and none of them is a macOS one. The wheel is
  fetched for its binary, not installed: the digest and URL come from PyPI's own metadata
  for the pinned version, so nothing here goes stale when the release is rebuilt.

Windows, Linux and the two macOS architectures of SPEC.md section 3 have verified
coordinates. ``pycairo``, which manim needs, publishes no macOS wheel at all (checked
across every release on PyPI), so a macOS build compiles it against Homebrew's Cairo and
:func:`check_macos_build_tools` names what has to be installed first.

Usage::

    python scripts/fetch_runtimes.py                 # this machine's platform
    python scripts/fetch_runtimes.py --platform linux --dest /tmp/runtimes
    python scripts/fetch_runtimes.py --force         # fetch and install again

Standard library only, no new dependency. A destination that already holds a matching
fetch is left alone, and ``downloads/`` keeps the archives, so a second run finishes with
no network call; ``--force`` redoes everything and re-checks each digest.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = REPO_ROOT / "resources"
DOWNLOAD_DIR = REPO_ROOT / "downloads"
REQUIREMENTS_FILE = REPO_ROOT / "requirements.txt"
MANIFEST_NAME = "manifest.json"

#: Version of the manifest's meaning; bump it when a field changes interpretation.
MANIFEST_SCHEMA = "1"
PBS_TAG = "20261124"
PYTHON_VERSION = "3.11.18"
FFMPEG_RELEASE_TAG = "latest"
FFMPEG_BRANCH = "n9.1"
FFMPEG_SERIES = "9.1"
FFMPEG_CHECKSUMS_URL = (
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
    f"{FFMPEG_RELEASE_TAG}/checksums.sha256"
)
#: The macOS encoder: FFmpeg-Builds publishes no macOS asset, so this wheel's binary is
#: used instead. Its version is pinned and its digest read from PyPI's metadata at fetch time.
IMAGEIO_PACKAGE = "imageio-ffmpeg"
IMAGEIO_VERSION = "0.8.2"
IMAGEIO_PYPI_URL = f"https://pypi.org/pypi/{IMAGEIO_PACKAGE}/{IMAGEIO_VERSION}/json"
MAC_FFMPEG_MEMBER_PREFIX = "ffmpeg-macos-"
USER_AGENT = "manim-made-simple-fetch-runtimes"
CHUNK_BYTES = 1 << 20
PROGRESS_EVERY_MIB = 25
DOWNLOAD_TIMEOUT_SECONDS = 120.0
RUN_TIMEOUT_SECONDS = 60.0
PIP_TIMEOUT_SECONDS = 1800.0
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

#: Manim's two text-rendering dependencies, which PyPI lists no Linux wheel for. Their release
#: files of 2026-11-30 hold 47 downloads between them and none carries a ``linux`` tag, so a
#: Linux build compiles them against the system Cairo and Pango.
SOURCE_ONLY_ON_LINUX = ("pycairo", "manimpango")
LINUX_COMPILERS = ("cc", "gcc", "clang")
LINUX_PKG_CONFIG_MODULES = ("cairo", "pango")
#: What that compile needs on Debian/Ubuntu. ``libcairo2-dev``/``libpango1.0-dev`` are build-time
#: faces of libraries the finished modules link against at run time too, which is why the
#: AppImage ships the compiled modules and not the libraries (SPEC.md section 12, risk 1).
LINUX_BUILD_PACKAGES = "build-essential pkg-config libcairo2-dev libpango1.0-dev"
#: What the same compile needs on macOS: the command line tools plus Homebrew's Cairo.
MAC_BUILD_PACKAGES = "cairo pkg-config"

#: How URLs are read; tests replace it with an in-memory double.
Opener = Callable[[str], io.IOBase]


class FetchError(RuntimeError):
    """A runtime could not be fetched or proven usable. Carries a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Target:
    """Verified download coordinates and expected layout for one platform."""

    name: str
    arch: str
    pbs_triple: str
    python_exe_name: str
    ffmpeg_exe_name: str
    python_sha256: str
    #: ``archive``: the upstream build arrives as a zip/tar with a ``bin`` folder. ``wheel``:
    #: the encoder is one standalone binary inside a PyPI wheel, which is the macOS case.
    ffmpeg_kind: str = "archive"
    ffmpeg_slug: str = ""
    ffmpeg_extension: str = ""
    ffmpeg_release: str = FFMPEG_BRANCH
    ffmpeg_wheel: str = ""
    ffmpeg_binary_prefix: str = ""


TARGETS: dict[str, Target] = {
    "windows": Target(
        name="windows",
        arch="x86_64",
        pbs_triple="x86_64-pc-windows-msvc",
        ffmpeg_slug="win64",
        ffmpeg_extension="zip",
        python_exe_name="python.exe",
        ffmpeg_exe_name="ffmpeg.exe",
        python_sha256="ae1f5a86e700982f23eefec97fd71622a5719b5b7b952c0a43bad94c63a47825",
    ),
    "linux": Target(
        name="linux",
        arch="x86_64",
        pbs_triple="x86_64-unknown-linux-gnu",
        ffmpeg_slug="linux64",
        ffmpeg_extension="tar.xz",
        python_exe_name="python3",
        ffmpeg_exe_name="ffmpeg",
        python_sha256="d873f435e58d396a18858d4f52a335f1abe8cea385cb9d411ec511f958249d54",
    ),
    # The two macOS architectures of SPEC.md section 3. The interpreter keeps the Linux
    # layout (``bin/python3`` inside the archive), and both wheels carry a GPL FFmpeg build
    # with ``--enable-libx264``, which backend/app/render.py needs for the gradient composite.
    "macos-arm64": Target(
        name="macos-arm64",
        arch="arm64",
        pbs_triple="aarch64-apple-darwin",
        python_exe_name="python3",
        ffmpeg_exe_name="ffmpeg",
        python_sha256="e9840948169972436f80241773458cdb95923a639f652c01bdc3f1066e45f113",
        ffmpeg_kind="wheel",
        ffmpeg_release=IMAGEIO_VERSION,
        ffmpeg_wheel=f"imageio_ffmpeg-{IMAGEIO_VERSION}-py3-none-macosx_12_0_arm64.whl",
        ffmpeg_binary_prefix=MAC_FFMPEG_MEMBER_PREFIX,
    ),
    "macos-x64": Target(
        name="macos-x64",
        arch="x86_64",
        pbs_triple="x86_64-apple-darwin",
        python_exe_name="python3",
        ffmpeg_exe_name="ffmpeg",
        python_sha256="3dd4e8c5fb66e8fa9bfcf5cb79d1c199d95aa04e93f9eedcc341e9622812165f",
        ffmpeg_kind="wheel",
        ffmpeg_release=IMAGEIO_VERSION,
        ffmpeg_wheel=f"imageio_ffmpeg-{IMAGEIO_VERSION}-py3-none-macosx_10_13_x86_64.whl",
        ffmpeg_binary_prefix=MAC_FFMPEG_MEMBER_PREFIX,
    ),
}

#: What a machine type has to be called to match a :attr:`Target.arch`.
ARCH_NAMES = {
    "amd64": "x86_64",
    "x86_64": "x86_64",
    "x64": "x86_64",
    "arm64": "arm64",
    "aarch64": "arm64",
}


def host_platform() -> str:
    """The platform key of the machine running the script."""

    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform.startswith("darwin"):
        return "macos-x64" if host_arch() == "x86_64" else "macos-arm64"
    raise FetchError(
        "unsupported_platform",
        f"'{sys.platform}' has no verified runtime source; add its coordinates here "
        "rather than reusing another platform's.",
    )


def host_arch() -> str:
    """This machine's architecture in the spelling :class:`Target` uses."""

    return ARCH_NAMES.get(platform.machine().lower(), platform.machine().lower())


def target_for(platform_name: str | None = None) -> Target:
    """Return the :class:`Target` of one platform, defaulting to the host's."""

    key = platform_name or host_platform()
    try:
        target = TARGETS[key]
    except KeyError:
        raise FetchError(
            "unsupported_platform",
            f"'{key}' is not a supported target; choose from {', '.join(sorted(TARGETS))}.",
        ) from None
    if platform_name is None and host_arch() != target.arch:
        raise FetchError(
            "unsupported_arch",
            f"this machine is '{host_arch()}' but {target.name} builds for {target.arch}.",
        )
    return target


def python_url(target: Target) -> str:
    """The python-build-standalone archive URL, pinned by tag and interpreter version."""

    return (
        "https://github.com/astral-sh/python-build-standalone/releases/download/"
        f"{PBS_TAG}/cpython-{PYTHON_VERSION}%2B{PBS_TAG}-{target.pbs_triple}"
        "-install_only_stripped.tar.gz"
    )


def python_archive_name(target: Target) -> str:
    """The archive's file name, with the ``+`` its URL percent-encodes."""

    return f"cpython-{PYTHON_VERSION}+{PBS_TAG}-{target.pbs_triple}-install_only_stripped.tar.gz"


def ffmpeg_asset_name(target: Target) -> str:
    """The file the encoder arrives in: an upstream archive, or the wheel of a macOS build."""

    if target.ffmpeg_kind == "wheel":
        return target.ffmpeg_wheel
    return (
        f"ffmpeg-{target.ffmpeg_release}-latest-{target.ffmpeg_slug}-gpl-{FFMPEG_SERIES}"
        f".{target.ffmpeg_extension}"
    )


def ffmpeg_url(target: Target) -> str:
    """The download URL of :func:`ffmpeg_asset_name` for an archive encoder."""

    return (
        "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
        f"{FFMPEG_RELEASE_TAG}/{ffmpeg_asset_name(target)}"
    )


def pypi_wheel_source(metadata: str, wheel_name: str) -> tuple[str, str]:
    """The ``(url, sha256)`` PyPI records for one file of the pinned release.

    Read per fetch rather than pinned here, like the FFmpeg-Builds checksums list: the file a
    released version holds never changes, so this catches a re-upload or a wrong name instead
    of trusting a copied digest.
    """

    try:
        data = json.loads(metadata)
    except ValueError:
        raise FetchError(
            "checksum_missing", f"PyPI returned no JSON for '{IMAGEIO_PACKAGE}'."
        ) from None
    for item in data.get("urls", []):
        if not isinstance(item, dict) or item.get("filename") != wheel_name:
            continue
        url = str(item.get("url", ""))
        digest = str((item.get("digests") or {}).get("sha256", ""))
        if not url.startswith("https://files.pythonhosted.org/"):
            raise FetchError("checksum_missing", f"PyPI gave no usable URL for '{wheel_name}'.")
        if not SHA256_PATTERN.match(digest):
            raise FetchError("checksum_missing", f"PyPI lists no SHA-256 for '{wheel_name}'.")
        return url, digest
    raise FetchError("checksum_missing", f"PyPI does not list '{wheel_name}'.")


def sha256_of(path: Path) -> str:
    """The hex SHA-256 digest of a file, read in chunks."""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_url(url: str) -> io.IOBase:
    """Open one of the URLs built above; no caller-supplied text ever reaches it."""

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS)


def fetch_text(url: str, *, opener: Opener = open_url) -> str:
    """Read a small text file such as the upstream checksums listing."""

    with opener(url) as response:
        return response.read().decode("utf-8", errors="replace")


def parse_checksum(text: str, asset_name: str) -> str:
    """Pull one asset's SHA-256 out of a ``sha256sum``-style listing."""

    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1] == asset_name and SHA256_PATTERN.match(fields[0]):
            return fields[0]
    raise FetchError(
        "checksum_missing",
        f"the upstream checksums file lists no '{asset_name}'.",
    )


def fetch_archive(
    url: str,
    name: str,
    expected_sha256: str,
    *,
    cache_dir: Path = DOWNLOAD_DIR,
    opener: Opener = open_url,
    reporter: Callable[[str], None] = print,
) -> Path:
    """Return the local copy of ``url``, downloading it once and checking its digest.

    A cached file whose digest already matches is reused: that is what lets a rebuild run
    with no network at all.
    """

    if not SHA256_PATTERN.match(expected_sha256):
        raise FetchError("checksum_missing", f"no usable SHA-256 configured for '{name}'.")
    cache_dir.mkdir(parents=True, exist_ok=True)
    destination = cache_dir / name
    if destination.is_file() and sha256_of(destination) == expected_sha256:
        reporter(f"cached  {name}")
        return destination
    reporter(f"fetch   {url}")
    partial = destination.with_name(f"{name}.part")
    try:
        _download_to(url, partial, opener=opener, reporter=reporter)
        actual = sha256_of(partial)
        if actual != expected_sha256:
            raise FetchError(
                "checksum_mismatch",
                f"'{name}' downloaded as {actual}, not the expected {expected_sha256}.",
            )
        os.replace(partial, destination)
    except urllib.error.URLError as exc:
        raise FetchError("download_failed", f"could not download '{url}': {exc}") from exc
    except OSError as exc:
        raise FetchError("download_failed", f"could not write '{destination}': {exc}") from exc
    finally:
        partial.unlink(missing_ok=True)
    reporter(f"ok      {name} ({destination.stat().st_size // CHUNK_BYTES} MiB)")
    return destination


def _download_to(
    url: str,
    target: Path,
    *,
    opener: Opener,
    reporter: Callable[[str], None],
) -> None:
    """Stream one URL to ``target``, reporting progress every :data:`PROGRESS_EVERY_MIB`."""

    written = 0
    next_report = PROGRESS_EVERY_MIB
    with opener(url) as response, target.open("wb") as handle:
        for chunk in iter(lambda: response.read(CHUNK_BYTES), b""):
            handle.write(chunk)
            written += len(chunk)
            if written >= next_report * CHUNK_BYTES:
                reporter(f"        {written // CHUNK_BYTES} MiB")
                next_report += PROGRESS_EVERY_MIB


def assert_safe_member(name: str) -> None:
    """Reject an archive member that could write outside the extraction directory."""

    unified = name.replace("\\", "/")
    if unified.startswith("/") or re.match(r"^[A-Za-z]:", unified):
        raise FetchError("archive_path_unsafe", f"member '{name}' uses an absolute path.")
    parts = [part for part in unified.split("/") if part not in ("", ".")]
    if not parts:
        raise FetchError("archive_path_unsafe", f"member '{name}' has no usable path.")
    if ".." in parts:
        raise FetchError("archive_path_unsafe", f"member '{name}' escapes the output folder.")


def assert_safe_link(member_name: str, link_name: str) -> None:
    """Reject a link whose target leaves the extraction directory.

    python-build-standalone links ``bin/python3`` to ``python3.11`` inside its own tree; a
    link that walks out of the archive would let an unpack redirect a later write.
    """

    unified = link_name.replace("\\", "/")
    base = posixpath.dirname(member_name.replace("\\", "/"))
    joined = posixpath.normpath(posixpath.join(base, unified))
    if posixpath.isabs(unified) or joined.startswith(".."):
        raise FetchError(
            "archive_path_unsafe",
            f"link '{member_name}' points outside the output folder at '{link_name}'.",
        )


def _extract_tar(archive: Path, dest: Path) -> None:
    try:
        with tarfile.open(archive, mode="r:*") as bundle:
            for member in bundle.getmembers():
                assert_safe_member(member.name)
                if member.issym() or member.islnk():
                    assert_safe_link(member.name, member.linkname)
            try:
                # The stdlib 'data' filter stays as the backstop for ownership and mode bits;
                # the checks above decide first, so a hostile archive fails with our error.
                bundle.extractall(dest, filter="data")
            except TypeError:
                bundle.extractall(dest)
    except tarfile.ReadError as exc:
        raise FetchError(
            "archive_unreadable",
            f"'{archive.name}' is not a readable tar archive ({exc}). An .xz archive needs "
            "a Python built with LZMA support.",
        ) from exc


def _extract_zip(archive: Path, dest: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                assert_safe_member(info.filename)
            bundle.extractall(dest)
    except zipfile.BadZipFile as exc:
        raise FetchError(
            "archive_unreadable", f"'{archive.name}' is not a valid zip archive: {exc}"
        ) from exc


def extract_archive(archive: Path, dest: Path) -> Path:
    """Unpack one archive under ``dest`` and return the folder holding its files."""

    dest.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith((".tar.gz", ".tgz", ".tar.xz")):
        _extract_tar(archive, dest)
    elif archive.name.endswith(".zip"):
        _extract_zip(archive, dest)
    else:
        raise FetchError("archive_type_unsupported", f"cannot unpack '{archive.name}'.")
    return payload_root(dest)


def payload_root(extracted: Path) -> Path:
    """The single top-level folder both upstream archives wrap their files in."""

    entries = sorted(extracted.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return extracted


def find_executable(root: Path, exe_name: str) -> Path:
    """Locate the real executable of an unpacked runtime by name.

    The shallowest match wins: python-build-standalone ships a ``python.exe`` redirector
    under ``Lib/venv/scripts/nt`` that only works inside a virtualenv, and it sorts before
    the interpreter at the root of the tree.
    """

    if not root.is_dir():
        raise FetchError("runtime_file_missing", f"'{root}' does not exist.")
    candidates = [
        path
        for path in root.rglob(exe_name)
        if path.is_file() and "venv" not in path.relative_to(root).parts
    ]
    if not candidates:
        raise FetchError(
            "runtime_file_missing",
            f"no '{exe_name}' under '{root}'; the upstream archive layout changed.",
        )
    return min(candidates, key=lambda path: (len(path.relative_to(root).parts), str(path)))


def place(payload: Path, destination: Path) -> Path:
    """Move an unpacked runtime into ``resources/<name>``, replacing any older copy."""

    if payload == destination:
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(destination, ignore_errors=True)
    shutil.move(str(payload), str(destination))
    return destination


def place_wheel_binary(archive: Path, target: Target, dest: Path) -> Path:
    """Copy the one encoder binary out of a wheel into ``resources/ffmpeg/bin``.

    The wheel is not installed: its package would add a second copy of the same binary under
    ``site-packages`` for a program nothing imports. The mode is set explicitly because a zip
    entry's permissions are not what the backend needs -- it execs this path.
    """

    try:
        with zipfile.ZipFile(archive) as bundle:
            members = [
                name
                for name in bundle.namelist()
                if posixpath.basename(name).startswith(target.ffmpeg_binary_prefix)
            ]
            for name in members:
                assert_safe_member(name)
            if len(members) != 1:
                raise FetchError(
                    "runtime_file_missing",
                    f"'{archive.name}' holds {len(members)} files starting with "
                    f"'{target.ffmpeg_binary_prefix}', expected exactly one.",
                )
            payload = bundle.read(members[0])
    except zipfile.BadZipFile as exc:
        raise FetchError(
            "archive_unreadable", f"'{archive.name}' is not a valid zip archive: {exc}"
        ) from exc
    bin_dir = dest / "ffmpeg" / "bin"
    shutil.rmtree(dest / "ffmpeg", ignore_errors=True)
    bin_dir.mkdir(parents=True, exist_ok=True)
    exe = bin_dir / target.ffmpeg_exe_name
    exe.write_bytes(payload)
    exe.chmod(0o755)
    return exe


def run_checked(
    args: list[str],
    *,
    timeout: float = RUN_TIMEOUT_SECONDS,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> str:
    """Run a command from an argument list and return its combined output.

    Never a shell string (AGENTS.md section 5): every argument here is a constant, a path
    this script built, or a file the caller passed in.
    """

    kwargs: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "cwd": str(cwd) if cwd is not None else None,
    }
    if env is not None:
        kwargs["env"] = env
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        completed = subprocess.run(args, check=False, **kwargs)
    except subprocess.TimeoutExpired:
        raise FetchError("check_timeout", f"'{' '.join(args)}' did not finish in time.") from None
    except OSError as exc:
        raise FetchError("runtime_not_runnable", f"could not run '{args[0]}': {exc}") from exc
    if completed.returncode != 0:
        detail = (completed.stdout or "").strip()[-2000:]
        raise FetchError(
            "runtime_check_failed",
            f"'{' '.join(args)}' exited with {completed.returncode}:\n{detail}",
        )
    return completed.stdout or ""


def read_manim_pin(requirements: Path = REQUIREMENTS_FILE) -> str:
    """The Manim version the backend pins, which the bundled Python must report."""

    match = re.search(r"^manim==(\S+)$", requirements.read_text(encoding="utf-8"), re.MULTILINE)
    if match is None:
        raise FetchError("pin_missing", f"'{requirements}' does not pin an exact manim version.")
    return match.group(1)


def check_python(exe: Path, expected_version: str = PYTHON_VERSION) -> str:
    """Prove the unpacked interpreter runs and reports the version that was fetched."""

    output = run_checked([str(exe), "--version"]).strip()
    if expected_version not in output:
        raise FetchError(
            "python_version_mismatch", f"'{exe}' reported '{output}', not {expected_version}."
        )
    return output


def linux_compiler() -> str | None:
    """The C compiler installed on this machine, in the order a source build accepts."""

    return next((compiler for compiler in LINUX_COMPILERS if shutil.which(compiler)), None)


def pkg_config_exists(modules: tuple[str, ...]) -> bool:
    """Whether pkg-config is installed and finds every module a source build asks for."""

    if shutil.which("pkg-config") is None:
        return False
    try:
        run_checked(["pkg-config", "--exists", *modules])
    except FetchError:
        return False
    return True


def check_linux_build_tools() -> None:
    """Name the packages a Linux build machine needs before anything is compiled.

    ``pip`` answers a missing compiler or a missing ``.pc`` file with a Meson traceback from
    inside ``pycairo`` or ``manimpango``. This is the one place that knows why either of them is
    being built at all, so it says so once, in a code and a sentence, before the install starts.
    """

    if _local_name() != "linux":
        return
    if linux_compiler() is None:
        raise FetchError(
            "build_tools_missing",
            f"no C compiler found. A Linux build compiles {' and '.join(SOURCE_ONLY_ON_LINUX)} "
            f"because neither publishes a Linux wheel; install {LINUX_BUILD_PACKAGES} first.",
        )
    if shutil.which("pkg-config") is None:
        raise FetchError(
            "build_tools_missing",
            f"'pkg-config' is not on PATH; install it with {LINUX_BUILD_PACKAGES} so the build "
            "can find the system Cairo and Pango.",
        )
    if not pkg_config_exists(LINUX_PKG_CONFIG_MODULES):
        raise FetchError(
            "build_tools_missing",
            f"pkg-config cannot find {' and '.join(LINUX_PKG_CONFIG_MODULES)}. Install "
            f"{LINUX_BUILD_PACKAGES} (on Fedora: cairo-devel pango-devel pkgconf) before "
            "fetching the runtimes.",
        )


def check_macos_build_tools() -> None:
    """Name what a macOS build machine needs before pycairo is compiled.

    PyPI has never published a macOS wheel of pycairo (all releases checked on 2026-11-30), so
    the bundled interpreter builds it from source against Homebrew's Cairo. ``manimpango``, the
    other package that has to be compiled on Linux, does publish macOS wheels and needs nothing.
    """

    if not _local_name().startswith("macos"):
        return
    if linux_compiler() is None:
        raise FetchError(
            "build_tools_missing",
            f"no C compiler found. A macOS build compiles pycairo because PyPI has no macOS "
            f"wheel of it; install the Xcode command line tools and {MAC_BUILD_PACKAGES} first.",
        )
    if not pkg_config_exists(("cairo",)):
        raise FetchError(
            "build_tools_missing",
            f"pkg-config cannot find cairo, which pycairo is compiled against on macOS. Run "
            f"'brew install {MAC_BUILD_PACKAGES}' and point PKG_CONFIG_PATH at "
            "'$(brew --prefix)/lib/pkgconfig' before fetching the runtimes.",
        )


def install_requirements(exe: Path, requirements: Path = REQUIREMENTS_FILE) -> str:
    """Install the backend's pinned stack into the bundled interpreter.

    On Linux the compiler is named on the way in: python-build-standalone records the clang it
    was built with in ``sysconfig`` (``CC = 'clang -pthread'``), setuptools reuses that for every
    source build, and a machine that has gcc but not clang then stops inside ``manimpango`` with
    "No such file or directory: 'clang'". ``CC`` overrides the recorded name with the compiler
    that is really installed.
    """

    compiler = linux_compiler() if _local_name() == "linux" else None
    output = run_checked(
        [
            str(exe),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-input",
            "--no-color",
            "-r",
            str(requirements),
        ],
        timeout=PIP_TIMEOUT_SECONDS,
        cwd=REPO_ROOT,
        env={**os.environ, "CC": compiler} if compiler else None,
    )
    return " | ".join(output.strip().splitlines()[-2:])


def check_manim(exe: Path, expected_version: str) -> str:
    """The acceptance proof of ROADMAP 6.3: ``resources/python -m manim --version``."""

    output = run_checked([str(exe), "-m", "manim", "--version"]).strip()
    if expected_version not in output:
        raise FetchError(
            "manim_version_mismatch",
            f"the bundled Python reported '{output}', expected Manim {expected_version}.",
        )
    return output


def check_backend_imports(exe: Path) -> None:
    """Confirm the same interpreter can also run the backend, which ROADMAP 6.4 does."""

    run_checked([str(exe), "-c", "import fastapi, pydantic, uvicorn"])


def current_manifest(dest: Path) -> dict[str, object]:
    """The recorded fetch of an earlier run, or an empty dict when there is none."""

    path = dest / MANIFEST_NAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _fetch_ffmpeg(
    target: Target,
    dest: Path,
    staging: Path,
    *,
    cache_dir: Path,
    opener: Opener,
    reporter: Callable[[str], None],
) -> tuple[Path, str, str]:
    """Place the encoder under ``dest`` and return ``(binary, url, sha256)``.

    Two upstream shapes, one result: FFmpeg-Builds sends an archive with a ``bin`` folder and
    PyPI sends a wheel holding a single binary, which is what a macOS build has to use.
    """

    asset = ffmpeg_asset_name(target)
    if target.ffmpeg_kind == "wheel":
        url, sha256 = pypi_wheel_source(fetch_text(IMAGEIO_PYPI_URL, opener=opener), asset)
        archive = fetch_archive(
            url, asset, sha256, cache_dir=cache_dir, opener=opener, reporter=reporter
        )
        return place_wheel_binary(archive, target, dest), url, sha256
    sha256 = parse_checksum(fetch_text(FFMPEG_CHECKSUMS_URL, opener=opener), asset)
    url = ffmpeg_url(target)
    archive = fetch_archive(
        url, asset, sha256, cache_dir=cache_dir, opener=opener, reporter=reporter
    )
    unpacked = _stage(archive, staging, dest / "ffmpeg")
    return find_executable(unpacked, target.ffmpeg_exe_name), url, sha256


def is_complete(dest: Path, target: Target) -> bool:
    """Whether ``dest`` already holds both runtimes of exactly this fetch configuration."""

    manifest = current_manifest(dest)
    expected = {
        "manifest_schema": MANIFEST_SCHEMA,
        "platform": target.name,
        "arch": target.arch,
        "pbs_tag": PBS_TAG,
        "python_version": PYTHON_VERSION,
        "ffmpeg_release": target.ffmpeg_release,
        "manim_requirement": f"manim=={read_manim_pin()}",
    }
    if any(manifest.get(key) != value for key, value in expected.items()):
        return False
    python_exe = dest / manifest.get("python_exe", "")
    ffmpeg_exe = dest / manifest.get("ffmpeg_exe", "")
    return python_exe.is_file() and ffmpeg_exe.is_file()


def fetch_all(
    dest: Path = DEFAULT_DEST,
    *,
    target: Target | None = None,
    force: bool = False,
    cache_dir: Path = DOWNLOAD_DIR,
    requirements: Path = REQUIREMENTS_FILE,
    opener: Opener = open_url,
    reporter: Callable[[str], None] = print,
) -> dict[str, object]:
    """Fetch, unpack, install and verify both runtimes under ``dest``.

    Returns the manifest that describes the result. A destination that already holds a
    matching, complete fetch is left untouched unless ``force`` is set.
    """

    chosen = target or target_for()
    dest = Path(dest)
    if not force and is_complete(dest, chosen):
        reporter(f"resources are already in place under {dest} (--force to redo)")
        return current_manifest(dest)
    manim_pin = read_manim_pin(requirements)
    dest.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="mms-fetch-", dir=str(dest)))
    try:
        python_archive = fetch_archive(
            python_url(chosen),
            python_archive_name(chosen),
            chosen.python_sha256,
            cache_dir=cache_dir,
            opener=opener,
            reporter=reporter,
        )
        python_dir = _stage(python_archive, staging, dest / "python")
        python_exe = find_executable(python_dir, chosen.python_exe_name)
        ffmpeg_exe, ffmpeg_url_used, ffmpeg_sha256 = _fetch_ffmpeg(
            chosen, dest, staging, cache_dir=cache_dir, opener=opener, reporter=reporter
        )
        manifest = {
            "manifest_schema": MANIFEST_SCHEMA,
            "platform": chosen.name,
            "arch": chosen.arch,
            "pbs_tag": PBS_TAG,
            "python_version": PYTHON_VERSION,
            "python_url": python_url(chosen),
            "python_sha256": chosen.python_sha256,
            "python_exe": str(python_exe.relative_to(dest)),
            "ffmpeg_release": chosen.ffmpeg_release,
            "ffmpeg_asset": ffmpeg_asset_name(chosen),
            "ffmpeg_url": ffmpeg_url_used,
            "ffmpeg_sha256": ffmpeg_sha256,
            "ffmpeg_exe": str(ffmpeg_exe.relative_to(dest)),
            "manim_requirement": f"manim=={manim_pin}",
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if _runs_here(chosen):
            _prove_runtimes(python_exe, ffmpeg_exe, manifest, manim_pin, requirements, reporter)
        else:
            manifest["verified"] = False
            reporter(
                f"skipped the run checks: a {chosen.name} runtime cannot be executed here. "
                "Install the requirements on a matching machine before packaging."
            )
        (dest / MANIFEST_NAME).write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        reporter(f"wrote   {dest / MANIFEST_NAME}")
        return manifest
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _stage(archive: Path, staging: Path, destination: Path) -> Path:
    """Unpack one archive under ``staging`` and move its payload to ``destination``."""

    work = staging / destination.name
    work.mkdir(parents=True, exist_ok=True)
    payload = extract_archive(archive, work)
    placed = place(payload, destination)
    return placed


def _local_name() -> str:
    """The platform key of this machine, or an empty string when it is unsupported."""

    try:
        return host_platform()
    except FetchError:
        return ""


def _runs_here(target: Target) -> bool:
    """Whether this machine can execute the binaries of one target.

    The macOS pair is the reason architecture is part of the answer: one platform name covers
    arm64 and x86_64, and building pycairo for the other one through Rosetta would produce a
    payload that cannot load it, so only this machine's own architecture is proven here.
    """

    return _local_name() == target.name and host_arch() == target.arch


def _prove_runtimes(
    python_exe: Path,
    ffmpeg_exe: Path,
    manifest: dict[str, object],
    manim_pin: str,
    requirements: Path,
    reporter: Callable[[str], None],
) -> None:
    """Run the fetched binaries, install the stack into Python, and record what they said."""

    manifest["python_reported"] = check_python(python_exe)
    reporter(f"python  {manifest['python_reported']} ({python_exe})")
    ffmpeg_banner = run_checked([str(ffmpeg_exe), "-version"]).splitlines()
    manifest["ffmpeg_reported"] = ffmpeg_banner[0].strip()
    reporter(f"ffmpeg  {manifest['ffmpeg_reported']}")
    reporter(f"install {requirements.name} into the bundled Python (this takes a while)")
    check_linux_build_tools()
    check_macos_build_tools()
    manifest["pip_summary"] = install_requirements(python_exe, requirements)
    manifest["manim_reported"] = check_manim(python_exe, manim_pin)
    check_backend_imports(python_exe)
    reporter(f"manim   {manifest['manim_reported']}")
    manifest["verified"] = True


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point: fetch the runtimes, then report what was proven."""

    parser = argparse.ArgumentParser(description="Fetch the bundled Python and FFmpeg runtimes.")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="where to place them")
    parser.add_argument(
        "--platform",
        choices=sorted(TARGETS),
        help="target platform (default: this machine's)",
    )
    parser.add_argument("--force", action="store_true", help="download and install again")
    args = parser.parse_args(argv)

    try:
        target = target_for(args.platform)
        print(f"Fetching runtimes for {target.name} {target.arch} into {args.dest}")
        fetch_all(args.dest, target=target, force=args.force)
    except FetchError as exc:
        print(f"FAILED {exc}", file=sys.stderr)
        return 1
    print("Done. resources/python renders videos; resources/ffmpeg holds the FFmpeg binary.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
