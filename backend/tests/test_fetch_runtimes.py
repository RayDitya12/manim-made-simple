"""Tests for scripts/fetch_runtimes.py (ROADMAP task 6.3).

Everything here runs offline: the URLs, the digest checks, the archive safety rules and
the whole fetch flow are exercised against in-memory archives and a stubbed opener, so CI
proves the script's logic without downloading a runtime on every push.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import stat
import sys
import tarfile
import urllib.error
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

_MODULE_PATH = Path(__file__).resolve().parents[2] / "scripts" / "fetch_runtimes.py"


@pytest.fixture(scope="module")
def fetch_runtimes():
    spec = importlib.util.spec_from_file_location("fetch_runtimes", _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_runtimes"] = module
    spec.loader.exec_module(module)
    return module


def _tar_gz(files: dict[str, bytes]) -> bytes:
    """Build an in-memory tar.gz whose members are ``files``."""

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, payload in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, payload in files.items():
            bundle.writestr(name, payload)
    return buffer.getvalue()


class RecordingOpener:
    """Serve fixed bytes per URL and remember which URLs were asked for."""

    def __init__(self, blobs: dict[str, bytes]) -> None:
        self.blobs = blobs
        self.calls: list[str] = []

    def __call__(self, url: str) -> io.BytesIO:
        self.calls.append(url)
        if url not in self.blobs:
            raise urllib.error.URLError(f"no fixture for {url}")
        return io.BytesIO(self.blobs[url])


def test_python_url_is_the_pinned_release(fetch_runtimes) -> None:
    target = fetch_runtimes.TARGETS["linux"]
    url = fetch_runtimes.python_url(target)
    assert url.startswith("https://github.com/astral-sh/python-build-standalone/releases/")
    assert f"/download/{fetch_runtimes.PBS_TAG}/" in url
    # '+' is legal in a path but the release host expects it percent-encoded.
    assert f"cpython-{fetch_runtimes.PYTHON_VERSION}%2B{fetch_runtimes.PBS_TAG}" in url
    assert "x86_64-unknown-linux-gnu-install_only_stripped.tar.gz" in url
    assert "+" not in url.split("/download/")[1]


def test_ffmpeg_urls_name_the_pinned_branch_asset(fetch_runtimes) -> None:
    windows = fetch_runtimes.TARGETS["windows"]
    assert fetch_runtimes.ffmpeg_asset_name(windows) == "ffmpeg-n9.1-latest-win64-gpl-9.1.zip"
    assert fetch_runtimes.ffmpeg_url(windows).endswith(
        "/releases/download/latest/ffmpeg-n9.1-latest-win64-gpl-9.1.zip"
    )
    linux = fetch_runtimes.TARGETS["linux"]
    assert fetch_runtimes.ffmpeg_asset_name(linux) == "ffmpeg-n9.1-latest-linux64-gpl-9.1.tar.xz"


def test_only_platforms_with_verified_sources_are_configured(fetch_runtimes) -> None:
    assert set(fetch_runtimes.TARGETS) == {"windows", "linux", "macos-arm64", "macos-x64"}
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.target_for("freebsd")
    assert info.value.code == "unsupported_platform"


def test_the_mac_targets_are_the_two_architectures_spec_names(fetch_runtimes) -> None:
    """SPEC.md section 3 builds macOS as arm64 and x64, from different archives."""
    arm = fetch_runtimes.TARGETS["macos-arm64"]
    intel = fetch_runtimes.TARGETS["macos-x64"]
    assert (arm.arch, intel.arch) == ("arm64", "x86_64")
    assert fetch_runtimes.python_url(arm).endswith(
        "-aarch64-apple-darwin-install_only_stripped.tar.gz"
    )
    assert fetch_runtimes.python_url(intel).endswith(
        "-x86_64-apple-darwin-install_only_stripped.tar.gz"
    )
    for target in (arm, intel):
        assert target.ffmpeg_kind == "wheel", "FFmpeg-Builds publishes no macOS asset"
        assert target.ffmpeg_exe_name == "ffmpeg"
        assert target.python_exe_name == "python3", "the apple archive nests the interpreter"
        assert re.fullmatch(r"[0-9a-f]{64}", target.python_sha256)
        assert target.ffmpeg_wheel in fetch_runtimes.ffmpeg_asset_name(target)


@pytest.mark.parametrize(
    ("machine", "expected"),
    [("arm64", "macos-arm64"), ("aarch64", "macos-arm64"), ("x86_64", "macos-x64")],
)
def test_a_mac_machine_of_each_architecture_names_its_own_target(
    fetch_runtimes, monkeypatch, machine: str, expected: str
) -> None:
    monkeypatch.setattr(fetch_runtimes.sys, "platform", "darwin")
    monkeypatch.setattr(fetch_runtimes.platform, "machine", lambda: machine)
    assert fetch_runtimes.host_platform() == expected
    assert fetch_runtimes.target_for().name == expected


def test_a_machine_of_an_unconfigured_architecture_is_refused(fetch_runtimes, monkeypatch) -> None:
    """Every configured target is an x86_64 Linux/Windows or an arm64/x64 macOS build."""

    monkeypatch.setattr(fetch_runtimes.sys, "platform", "darwin")
    monkeypatch.setattr(fetch_runtimes.platform, "machine", lambda: "arm64")
    assert fetch_runtimes.target_for("macos-arm64").arch == "arm64"

    monkeypatch.setattr(fetch_runtimes.sys, "platform", "linux")
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.target_for()
    assert info.value.code == "unsupported_arch"
    assert "arm64" in info.value.message


def test_pypi_wheel_source_reads_the_url_and_digest(fetch_runtimes) -> None:
    digest = "c" * 64
    metadata = json.dumps(
        {
            "urls": [
                {"filename": "other.whl", "url": "https://x/y", "digests": {"sha256": "x" * 64}},
                {
                    "filename": "imageio_ffmpeg-0.8.2-py3-none-macosx_12_0_arm64.whl",
                    "url": "https://files.pythonhosted.org/packages/a/b/file.whl",
                    "digests": {"sha256": digest},
                },
            ]
        }
    )
    url, sha256 = fetch_runtimes.pypi_wheel_source(
        metadata, "imageio_ffmpeg-0.8.2-py3-none-macosx_12_0_arm64.whl"
    )
    assert (url, sha256) == ("https://files.pythonhosted.org/packages/a/b/file.whl", digest)


@pytest.mark.parametrize(
    "metadata",
    [
        "not json",
        json.dumps({"urls": []}),
        json.dumps(
            {
                "urls": [
                    {"filename": "w.whl", "url": "http://insecure/w.whl", "digests": {"sha256": ""}}
                ]
            }
        ),
    ],
)
def test_pypi_wheel_source_refuses_what_it_cannot_verify(fetch_runtimes, metadata: str) -> None:
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.pypi_wheel_source(metadata, "w.whl")
    assert info.value.code == "checksum_missing"


def test_place_wheel_binary_lays_the_encoder_where_the_shell_looks(
    fetch_runtimes, tmp_path
) -> None:
    """``runtime.js`` reaches for ``resources/ffmpeg/bin/ffmpeg``; a wheel has no such folder."""

    target = fetch_runtimes.TARGETS["macos-arm64"]
    archive = tmp_path / target.ffmpeg_wheel
    archive.write_bytes(
        _zip(
            {
                "imageio_ffmpeg/binaries/README.md": b"docs",
                "imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-v9.0": b"#!/macho\n",
            }
        )
    )
    exe = fetch_runtimes.place_wheel_binary(archive, target, tmp_path / "resources")
    assert exe == tmp_path / "resources" / "ffmpeg" / "bin" / "ffmpeg"
    assert exe.read_bytes() == b"#!/macho\n"
    if os.name != "nt":
        assert exe.stat().st_mode & stat.S_IXUSR, "the backend execs this path"


def test_place_wheel_binary_needs_exactly_one_encoder(fetch_runtimes, tmp_path) -> None:
    target = fetch_runtimes.TARGETS["macos-x64"]
    archive = tmp_path / target.ffmpeg_wheel
    archive.write_bytes(_zip({"imageio_ffmpeg/binaries/README.md": b"docs"}))
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.place_wheel_binary(archive, target, tmp_path / "resources")
    assert info.value.code == "runtime_file_missing"


def test_place_wheel_binary_refuses_an_escape(fetch_runtimes, tmp_path) -> None:
    target = fetch_runtimes.TARGETS["macos-x64"]
    archive = tmp_path / target.ffmpeg_wheel
    archive.write_bytes(_zip({"../../ffmpeg-macos-x86_64-v9": b"no"}))
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.place_wheel_binary(archive, target, tmp_path / "resources")
    assert info.value.code == "archive_path_unsafe"
    assert not (tmp_path.parent / "ffmpeg-macos-x86_64-v9").exists()


def test_a_mac_build_without_cairo_names_homebrew(fetch_runtimes, monkeypatch) -> None:
    """PyPI has no macOS wheel of pycairo, so pip's Meson error would otherwise stand alone."""

    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "macos-arm64")
    monkeypatch.setattr(fetch_runtimes, "linux_compiler", lambda: "clang")
    monkeypatch.setattr(fetch_runtimes, "pkg_config_exists", lambda _modules: False)
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.check_macos_build_tools()
    assert info.value.code == "build_tools_missing"
    assert fetch_runtimes.MAC_BUILD_PACKAGES in info.value.message
    assert "brew install" in info.value.message


def test_a_mac_build_without_a_compiler_is_the_same_code(fetch_runtimes, monkeypatch) -> None:
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "macos-x64")
    monkeypatch.setattr(fetch_runtimes, "linux_compiler", lambda: None)
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.check_macos_build_tools()
    assert info.value.code == "build_tools_missing"
    assert "command line tools" in info.value.message


def test_a_linux_machine_never_asks_for_homebrew(fetch_runtimes, monkeypatch) -> None:
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "linux")

    def explode(*_args, **_kwargs):  # pragma: no cover - proves the check is not reached
        raise AssertionError("the macOS probe belongs to macOS only")

    monkeypatch.setattr(fetch_runtimes, "pkg_config_exists", explode)
    monkeypatch.setattr(fetch_runtimes, "linux_compiler", explode)
    fetch_runtimes.check_macos_build_tools()


def test_archive_names_match_their_urls(fetch_runtimes) -> None:
    for target in fetch_runtimes.TARGETS.values():
        url = fetch_runtimes.python_url(target).replace("%2B", "+")
        assert fetch_runtimes.python_archive_name(target) in url


def test_parse_checksum_reads_the_listed_asset(fetch_runtimes) -> None:
    digest = "a" * 64
    text = f"{digest}  ffmpeg-n9.1-latest-win64-gpl-9.1.zip\n{'b' * 64}  other.zip\n"
    assert fetch_runtimes.parse_checksum(text, "ffmpeg-n9.1-latest-win64-gpl-9.1.zip") == digest
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.parse_checksum(text, "missing.zip")
    assert info.value.code == "checksum_missing"


@pytest.mark.parametrize(
    "name",
    [
        "../escape.txt",
        "python/../../escape.txt",
        "/etc/passwd",
        "C:\\Users\\x\\python.exe",
        "\\\\server\\share\\x",
        ".",
        "./",
    ],
)
def test_unsafe_archive_members_are_refused(fetch_runtimes, name: str) -> None:
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.assert_safe_member(name)
    assert info.value.code == "archive_path_unsafe"


@pytest.mark.parametrize("name", ["python/python.exe", "python/Lib/site-packages/x.py", "a"])
def test_normal_archive_members_are_allowed(fetch_runtimes, name: str) -> None:
    fetch_runtimes.assert_safe_member(name)


def test_links_must_stay_inside_the_archive(fetch_runtimes) -> None:
    fetch_runtimes.assert_safe_link("python/bin/python3", "python3.11")
    fetch_runtimes.assert_safe_link("python/share/terminfo/1/1178", "../a/adm1178")
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.assert_safe_link("python/bin/python3", "../../../etc/shadow")
    assert info.value.code == "archive_path_unsafe"
    with pytest.raises(fetch_runtimes.FetchError):
        fetch_runtimes.assert_safe_link("python/bin/python3", "/usr/bin/python3")


def test_extract_tar_rejects_traversal_without_writing_outside(fetch_runtimes, tmp_path) -> None:
    archive = tmp_path / "evil.tar.gz"
    archive.write_bytes(_tar_gz({"../outside.txt": b"pwned", "python/python.exe": b"pe"}))
    dest = tmp_path / "resources" / "python"
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.extract_archive(archive, dest)
    assert info.value.code == "archive_path_unsafe"
    assert not (tmp_path / "outside.txt").exists()


def test_extract_zip_rejects_absolute_member(fetch_runtimes, tmp_path) -> None:
    archive = tmp_path / "evil.zip"
    archive.write_bytes(_zip({"/abs/file.txt": b"no"}))
    with pytest.raises(fetch_runtimes.FetchError):
        fetch_runtimes.extract_archive(archive, tmp_path / "out")


def test_extract_unsupported_extension(fetch_runtimes, tmp_path) -> None:
    archive = tmp_path / "runtime.rar"
    archive.write_bytes(b"junk")
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.extract_archive(archive, tmp_path / "out")
    assert info.value.code == "archive_type_unsupported"


def test_payload_root_unwraps_the_single_folder(fetch_runtimes, tmp_path) -> None:
    (tmp_path / "python" / "Lib").mkdir(parents=True)
    (tmp_path / "python" / "python.exe").write_bytes(b"pe")
    assert fetch_runtimes.payload_root(tmp_path) == tmp_path / "python"
    (tmp_path / "loose.txt").write_text("x")
    assert fetch_runtimes.payload_root(tmp_path) == tmp_path


def test_find_executable_reports_a_clear_error(fetch_runtimes, tmp_path) -> None:
    (tmp_path / "bin").mkdir()
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.find_executable(tmp_path, "ffmpeg.exe")
    assert info.value.code == "runtime_file_missing"


def test_find_executable_skips_the_venv_redirector(fetch_runtimes, tmp_path) -> None:
    """python-build-standalone ships a python.exe that only works inside a virtualenv."""

    stub = tmp_path / "Lib" / "venv" / "scripts" / "nt"
    stub.mkdir(parents=True)
    (stub / "python.exe").write_bytes(b"redirector")
    (tmp_path / "python.exe").write_bytes(b"interpreter")
    assert fetch_runtimes.find_executable(tmp_path, "python.exe") == tmp_path / "python.exe"


def test_find_executable_takes_the_shallowest_candidate(fetch_runtimes, tmp_path) -> None:
    (tmp_path / "bin").mkdir(parents=True)
    (tmp_path / "bin" / "ffmpeg").write_bytes(b"binary")
    doc = tmp_path / "usr" / "share" / "doc"
    doc.mkdir(parents=True)
    (doc / "ffmpeg").write_bytes(b"documentation")
    assert fetch_runtimes.find_executable(tmp_path, "ffmpeg") == tmp_path / "bin" / "ffmpeg"


def test_fetch_archive_verifies_a_bad_digest(fetch_runtimes, tmp_path) -> None:
    payload = _tar_gz({"python/python.exe": b"pe"})
    opener = RecordingOpener({"https://x/y.tar.gz": payload})
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.fetch_archive(
            "https://x/y.tar.gz",
            "y.tar.gz",
            "0" * 64,
            cache_dir=tmp_path,
            opener=opener,
            reporter=lambda _msg: None,
        )
    assert info.value.code == "checksum_mismatch"
    # The rejected download must not survive as a usable cache entry.
    assert not (tmp_path / "y.tar.gz").exists()


def test_fetch_archive_reuses_a_verified_cache_hit(fetch_runtimes, tmp_path) -> None:
    payload = _tar_gz({"python/python.exe": b"pe"})
    digest = hashlib.sha256(payload).hexdigest()
    opener = RecordingOpener({"https://x/y.tar.gz": payload})
    first = fetch_runtimes.fetch_archive(
        "https://x/y.tar.gz",
        "y.tar.gz",
        digest,
        cache_dir=tmp_path,
        opener=opener,
        reporter=lambda _msg: None,
    )
    second = fetch_runtimes.fetch_archive(
        "https://x/y.tar.gz",
        "y.tar.gz",
        digest,
        cache_dir=tmp_path,
        opener=opener,
        reporter=lambda _msg: None,
    )
    assert first == second == tmp_path / "y.tar.gz"
    assert len(opener.calls) == 1, "the cached archive is read from disk, not fetched again"


def test_missing_checksum_for_an_asset_is_refused(fetch_runtimes, tmp_path) -> None:
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.fetch_archive(
            "https://x/y.zip",
            "y.zip",
            "not-a-digest",
            cache_dir=tmp_path,
            opener=RecordingOpener({}),
            reporter=lambda _msg: None,
        )
    assert info.value.code == "checksum_missing"


def _fetch_fixtures(fetch_runtimes):
    """Return the three bodies a full fetch asks for, and the target describing them.

    The target carries the digest of the fake Python archive: the pinned SHA-256 belongs to
    the upstream file, which these tests deliberately never download.
    """

    python_payload = _tar_gz(
        {"python/python.exe": b"fake-interpreter", "python/Lib/os.py": b"# stdlib"}
    )
    ffmpeg_payload = _zip({"ffmpeg-n9.1/bin/ffmpeg.exe": b"fake-ffmpeg"})
    target = replace(
        fetch_runtimes.TARGETS["windows"],
        python_sha256=hashlib.sha256(python_payload).hexdigest(),
    )
    blobs = {
        fetch_runtimes.python_url(target): python_payload,
        fetch_runtimes.FFMPEG_CHECKSUMS_URL: (
            f"{hashlib.sha256(ffmpeg_payload).hexdigest()}"
            f"  {fetch_runtimes.ffmpeg_asset_name(target)}\n".encode()
        ),
        fetch_runtimes.ffmpeg_url(target): ffmpeg_payload,
    }
    return blobs, target


def _fake_run(fetch_runtimes, calls: list[list[str]]):
    """Stand in for every child process the fetch runs, answering with the pinned versions."""

    pin = fetch_runtimes.read_manim_pin()

    def run(args, **_kwargs):
        calls.append(list(args))
        joined = " ".join(args)
        if "-m pip install" in joined:
            return f"Successfully installed manim-{pin}\n"
        if "-m manim --version" in joined:
            return f"Manim Community v{pin}\n"
        if "import fastapi" in joined:
            return ""
        if any(args[0].endswith(t.python_exe_name) for t in fetch_runtimes.TARGETS.values()):
            return f"Python {fetch_runtimes.PYTHON_VERSION}\n"
        return "ffmpeg version 9.1 Copyright (c) 2000-2026 the FFmpeg developers\n"

    return run


def test_fetch_all_places_both_runtimes_and_writes_a_manifest(
    fetch_runtimes, tmp_path, monkeypatch
) -> None:
    blobs, target = _fetch_fixtures(fetch_runtimes)
    opener = RecordingOpener(blobs)
    monkeypatch.setattr(fetch_runtimes, "run_checked", _fake_run(fetch_runtimes, []))
    dest = tmp_path / "resources"
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: target.name)

    manifest = fetch_runtimes.fetch_all(
        dest,
        target=target,
        cache_dir=tmp_path / "downloads",
        opener=opener,
        reporter=lambda _msg: None,
    )

    assert (dest / "python" / "python.exe").is_file()
    assert (dest / "ffmpeg" / "bin" / "ffmpeg.exe").is_file()
    assert manifest["python_exe"] == str(Path("python") / "python.exe")
    assert manifest["ffmpeg_exe"] == str(Path("ffmpeg") / "bin" / "ffmpeg.exe")
    assert manifest["manim_reported"] == f"Manim Community v{fetch_runtimes.read_manim_pin()}"
    assert manifest["python_reported"] == f"Python {fetch_runtimes.PYTHON_VERSION}"
    assert manifest["ffmpeg_reported"].startswith("ffmpeg version ")
    assert manifest["verified"] is True
    assert json.loads((dest / "manifest.json").read_text(encoding="utf-8"))["platform"] == "windows"
    assert len(opener.calls) == 3, "python archive, checksums list, ffmpeg archive"


def _mac_fixtures(fetch_runtimes, key: str):
    """Python archive plus a PyPI listing whose wheel holds one FFmpeg binary."""

    python_payload = _tar_gz(
        {"python/bin/python3": b"fake-interpreter", "python/Lib/os.py": b"# stdlib"}
    )
    wheel_payload = _zip(
        {
            "imageio_ffmpeg/binaries/README.md": b"notes",
            "imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-v9.0": b"fake-ffmpeg",
        }
    )
    target = replace(
        fetch_runtimes.TARGETS[key],
        python_sha256=hashlib.sha256(python_payload).hexdigest(),
    )
    wheel_url = "https://files.pythonhosted.org/packages/aa/bb/" + target.ffmpeg_wheel
    blobs = {
        fetch_runtimes.python_url(target): python_payload,
        fetch_runtimes.IMAGEIO_PYPI_URL: json.dumps(
            {
                "urls": [
                    {
                        "filename": target.ffmpeg_wheel,
                        "url": wheel_url,
                        "digests": {"sha256": hashlib.sha256(wheel_payload).hexdigest()},
                    }
                ]
            }
        ).encode(),
        wheel_url: wheel_payload,
    }
    return blobs, target, wheel_payload


def test_only_this_architecture_is_proven_by_running_it(fetch_runtimes, monkeypatch) -> None:
    """An Apple Silicon machine must not claim to have verified an x86_64 payload."""

    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "macos-arm64")
    monkeypatch.setattr(fetch_runtimes, "host_arch", lambda: "arm64")
    assert fetch_runtimes._runs_here(fetch_runtimes.TARGETS["macos-arm64"]) is True
    assert fetch_runtimes._runs_here(fetch_runtimes.TARGETS["macos-x64"]) is False


def test_fetch_all_of_a_mac_target_places_the_wheel_binary(
    fetch_runtimes, tmp_path, monkeypatch
) -> None:
    """The macOS case end to end: a wheel has no ``bin`` folder, so the script makes one."""

    calls: list[list[str]] = []
    blobs, target, wheel_payload = _mac_fixtures(fetch_runtimes, "macos-arm64")
    monkeypatch.setattr(fetch_runtimes, "run_checked", _fake_run(fetch_runtimes, calls))
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: target.name)
    monkeypatch.setattr(fetch_runtimes, "host_arch", lambda: target.arch)
    monkeypatch.setattr(fetch_runtimes, "linux_compiler", lambda: "clang")
    monkeypatch.setattr(fetch_runtimes, "pkg_config_exists", lambda _modules: True)
    opener = RecordingOpener(blobs)
    dest = tmp_path / "resources"

    manifest = fetch_runtimes.fetch_all(
        dest,
        target=target,
        cache_dir=tmp_path / "downloads",
        opener=opener,
        reporter=lambda _msg: None,
    )

    encoder = dest / "ffmpeg" / "bin" / "ffmpeg"
    assert encoder.is_file() and encoder.read_bytes() == b"fake-ffmpeg"
    assert (dest / "python" / "bin" / "python3").is_file()
    assert manifest["platform"] == "macos-arm64"
    assert manifest["arch"] == "arm64"
    assert manifest["ffmpeg_release"] == fetch_runtimes.IMAGEIO_VERSION
    assert manifest["ffmpeg_exe"] == str(Path("ffmpeg") / "bin" / "ffmpeg")
    assert manifest["ffmpeg_sha256"] == hashlib.sha256(wheel_payload).hexdigest()
    assert manifest["verified"] is True
    assert len(opener.calls) == 3, "python archive, PyPI metadata, ffmpeg wheel"
    assert fetch_runtimes.FFMPEG_CHECKSUMS_URL not in opener.calls, (
        "the archive host has no macOS build to list"
    )


def test_fetch_all_installs_the_backend_stack_into_the_bundled_python(
    fetch_runtimes, tmp_path, monkeypatch
) -> None:
    calls: list[list[str]] = []
    blobs, target = _fetch_fixtures(fetch_runtimes)
    monkeypatch.setattr(fetch_runtimes, "run_checked", _fake_run(fetch_runtimes, calls))
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: target.name)
    fetch_runtimes.fetch_all(
        tmp_path / "resources",
        target=target,
        cache_dir=tmp_path / "downloads",
        opener=RecordingOpener(blobs),
        reporter=lambda _msg: None,
    )

    install = [args for args in calls if "install" in args]
    assert len(install) == 1
    assert install[0][1:4] == ["-m", "pip", "install"]
    assert install[0][-2:] == ["-r", str(fetch_runtimes.REQUIREMENTS_FILE)]
    assert any("-m manim --version" in " ".join(args) for args in calls)
    assert any("import fastapi, pydantic, uvicorn" in " ".join(args) for args in calls)


def test_fetch_all_of_a_foreign_target_skips_the_run_checks(
    fetch_runtimes, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "linux")

    def explode(*_args, **_kwargs):  # pragma: no cover - proves nothing runs
        raise AssertionError("a windows interpreter cannot be executed on the host")

    monkeypatch.setattr(fetch_runtimes, "run_checked", explode)
    blobs, target = _fetch_fixtures(fetch_runtimes)
    manifest = fetch_runtimes.fetch_all(
        tmp_path / "resources",
        target=target,
        cache_dir=tmp_path / "downloads",
        opener=RecordingOpener(blobs),
        reporter=lambda _msg: None,
    )
    assert manifest["verified"] is False
    assert "python_reported" not in manifest


def test_a_complete_fetch_is_not_repeated(fetch_runtimes, tmp_path) -> None:
    target = fetch_runtimes.TARGETS["windows"]
    dest = tmp_path / "resources"
    (dest / "python").mkdir(parents=True)
    (dest / "ffmpeg" / "bin").mkdir(parents=True)
    (dest / "python" / "python.exe").write_bytes(b"x")
    (dest / "ffmpeg" / "bin" / "ffmpeg.exe").write_bytes(b"x")
    (dest / "manifest.json").write_text(
        json.dumps(
            {
                "manifest_schema": fetch_runtimes.MANIFEST_SCHEMA,
                "platform": target.name,
                "arch": target.arch,
                "pbs_tag": fetch_runtimes.PBS_TAG,
                "python_version": fetch_runtimes.PYTHON_VERSION,
                "ffmpeg_release": target.ffmpeg_release,
                "manim_requirement": f"manim=={fetch_runtimes.read_manim_pin()}",
                "python_exe": "python/python.exe",
                "ffmpeg_exe": "ffmpeg/bin/ffmpeg.exe",
            }
        ),
        encoding="utf-8",
    )

    def no_network(_url: str):  # pragma: no cover
        raise AssertionError("a finished fetch must not touch the network")

    manifest = fetch_runtimes.fetch_all(
        dest, target=target, opener=no_network, reporter=lambda _msg: None
    )
    assert manifest["platform"] == "windows"


def test_a_linux_build_without_a_compiler_names_the_packages(fetch_runtimes, monkeypatch) -> None:
    """The Meson traceback pip emits does not mention that PyPI has no Linux wheel (7.1)."""

    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "linux")
    monkeypatch.setattr(fetch_runtimes.shutil, "which", lambda _name: None)

    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.check_linux_build_tools()

    assert info.value.code == "build_tools_missing"
    assert fetch_runtimes.LINUX_BUILD_PACKAGES in info.value.message
    assert "manimpango" in info.value.message


def test_a_linux_build_without_the_cairo_pango_headers_is_the_same_code(
    fetch_runtimes, monkeypatch
) -> None:
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "linux")
    monkeypatch.setattr(fetch_runtimes.shutil, "which", lambda name: f"/usr/bin/{name}")

    def no_pc_files(_args, **_kwargs):
        raise fetch_runtimes.FetchError("runtime_check_failed", "")

    monkeypatch.setattr(fetch_runtimes, "run_checked", no_pc_files)
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.check_linux_build_tools()
    assert info.value.code == "build_tools_missing"
    assert "libpango1.0-dev" in info.value.message


def test_a_windows_fetch_needs_no_compiler_at_all(fetch_runtimes, monkeypatch) -> None:
    """Both source-only packages publish Windows wheels, so nothing is built and nothing probed."""

    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "windows")

    def explode(_name):  # pragma: no cover - proves the check is not reached
        raise AssertionError("a windows build must not look for a compiler")

    monkeypatch.setattr(fetch_runtimes.shutil, "which", explode)
    fetch_runtimes.check_linux_build_tools()


def test_the_compile_names_the_installed_compiler_on_linux_only(
    fetch_runtimes, monkeypatch
) -> None:
    """python-build-standalone records clang in sysconfig; CC overrides it with what exists."""

    seen: list[dict | None] = []

    def capture(_args, **kwargs):
        seen.append(kwargs.get("env"))
        return "Installing collected packages: manim\nSuccessfully installed manim-0.22.1\n"

    monkeypatch.setattr(fetch_runtimes, "linux_compiler", lambda: "gcc")
    monkeypatch.setattr(fetch_runtimes, "run_checked", capture)
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "windows")
    fetch_runtimes.install_requirements(Path("x/python.exe"))
    monkeypatch.setattr(fetch_runtimes, "_local_name", lambda: "linux")
    fetch_runtimes.install_requirements(Path("x/bin/python3"))

    assert seen[0] is None, "a windows install inherits the environment unchanged"
    assert seen[1] is not None and seen[1]["CC"] == "gcc"


def test_the_cairo_pango_requirement_is_checked_before_the_compile(
    fetch_runtimes, monkeypatch
) -> None:
    order: list[str] = []
    fake_run = _fake_run(fetch_runtimes, [])

    def run(args, **kwargs):
        order.append("pip" if "install" in args else "other")
        return fake_run(args, **kwargs)

    monkeypatch.setattr(fetch_runtimes, "run_checked", run)
    monkeypatch.setattr(fetch_runtimes, "check_linux_build_tools", lambda: order.append("tools"))
    fetch_runtimes._prove_runtimes(
        Path("x/python.exe"),
        Path("x/bin/ffmpeg.exe"),
        {},
        fetch_runtimes.read_manim_pin(),
        fetch_runtimes.REQUIREMENTS_FILE,
        lambda _message: None,
    )

    assert order.index("tools") < order.index("pip")


def test_read_manim_pin_needs_an_exact_pin(fetch_runtimes, tmp_path) -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", fetch_runtimes.read_manim_pin())
    unpinned = tmp_path / "requirements.txt"
    unpinned.write_text("manim>=0.22\n", encoding="utf-8")
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.read_manim_pin(unpinned)
    assert info.value.code == "pin_missing"


def test_run_checked_reads_a_real_process(fetch_runtimes) -> None:
    """The fakes cannot prove the subprocess plumbing, so one test spawns a real child."""

    marker = "fetch-runtimes-stdout"
    assert marker in fetch_runtimes.run_checked([sys.executable, "-c", f"print('{marker}')"])
    assert f"Python {sys.version_info.major}" in fetch_runtimes.check_python(
        Path(sys.executable), expected_version=str(sys.version_info.major)
    )


def test_run_checked_turns_a_bad_child_into_a_code(fetch_runtimes) -> None:
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.run_checked([sys.executable, "-c", "import sys; sys.exit(3)"])
    assert info.value.code == "runtime_check_failed"
    assert "exited with 3" in info.value.message

    with pytest.raises(fetch_runtimes.FetchError) as not_runnable:
        fetch_runtimes.run_checked(
            [str(Path(sys.executable).parent / "no-such-python-xyz"), "--version"]
        )
    assert not_runnable.value.code == "runtime_not_runnable"


def test_check_python_refuses_a_different_interpreter(fetch_runtimes) -> None:
    with pytest.raises(fetch_runtimes.FetchError) as info:
        fetch_runtimes.check_python(Path(sys.executable), expected_version="1.2.3")
    assert info.value.code == "python_version_mismatch"


def test_fetched_runtimes_stay_out_of_git(fetch_runtimes) -> None:
    """SPEC.md section 10: bundled binaries are fetched, never committed."""

    ignored = (fetch_runtimes.REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "resources/" in ignored
    assert "downloads/" in ignored
    assert fetch_runtimes.DEFAULT_DEST == fetch_runtimes.REPO_ROOT / "resources"
    assert fetch_runtimes.DOWNLOAD_DIR == fetch_runtimes.REPO_ROOT / "downloads"
