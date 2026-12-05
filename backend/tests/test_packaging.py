"""Tests for the packaged installers (ROADMAP tasks 6.4 and 7.1).

The installer cannot be produced or installed inside CI, so what these tests pin is the
contract between the three files that have to agree about the install folder:
``desktop/electron-builder.json`` (what is placed where), ``desktop/runtime.js`` (what the
shell reads back) and ``scripts/check_env.py`` (what the backend honors). A drift between
them is the bug that only ever shows up in an installed app, on somebody else's machine,
which is why each pair is checked here rather than by hand.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from scripts import check_env, fetch_runtimes

REPO_ROOT = Path(__file__).resolve().parents[2]
DESKTOP = REPO_ROOT / "desktop"
CONFIG_FILE = DESKTOP / "electron-builder.json"


@pytest.fixture(scope="module")
def config() -> dict[str, Any]:
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def runtime_source() -> str:
    return (DESKTOP / "runtime.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def main_source() -> str:
    return (DESKTOP / "main.js").read_text(encoding="utf-8")


#: The platforms of SPEC.md section 3 this repository builds installers for. macOS is the
#: experimental one (ROADMAP Phase 8) but its payload contract has to hold all the same.
PLATFORM_KEYS = ("win", "linux", "mac")


def _extra_resources(config: dict[str, Any], platform: str | None = None) -> dict[str, Any]:
    """The payload map of one platform: what lands where inside the install's ``resources``.

    The platform block does not replace the shared list -- electron-builder reads the root
    entries and then appends the platform's own (``addPatterns(config[name])`` followed by
    ``addPatterns(customBuildOptions[name])`` in app-builder-lib's ``getFileMatchers``), so a
    build's payload is the two lists together.
    """
    entries = list(config["extraResources"])
    if platform is not None:
        entries += list(config[platform].get("extraResources", []))
    return {entry["to"]: entry for entry in entries if "to" in entry}


def _platform() -> str:
    """The config key of the machine running the tests."""
    if sys.platform.startswith("win"):
        return "win"
    return "mac" if sys.platform == "darwin" else "linux"


def test_the_builder_makes_the_nsis_installer_the_roadmap_asks_for(
    config: dict[str, Any],
) -> None:
    assert config["directories"]["output"] == "dist"
    targets = config["win"]["target"]
    assert [entry["target"] for entry in targets] == ["nsis"]
    assert targets[0]["arch"] == ["x64"]
    nsis = config["nsis"]
    assert nsis["oneClick"] is False, "a one-click installer hides where the app went"
    assert nsis["allowToChangeInstallationDirectory"] is False
    assert nsis["runAfterFinish"] is False, "a silent install must not open a window"
    assert nsis["artifactName"].endswith("${ext}"), "the name keeps the real extension"
    assert "-win-" in nsis["artifactName"], "the file says which platform it is"


def test_the_builder_makes_the_appimage_the_roadmap_asks_for(
    config: dict[str, Any],
) -> None:
    """SPEC.md section 3 ships Linux as an AppImage, and nothing else.

    ``executableName`` is set because electron-builder would otherwise take it from
    ``desktop/package.json``'s name, which is the repository's folder name rather than the
    app's slug: that name becomes the binary inside the AppImage and the ``Icon`` key of its
    desktop entry.
    """
    targets = config["linux"]["target"]
    assert [entry["target"] for entry in targets] == ["AppImage"]
    assert targets[0]["arch"] == ["x64"]
    app_meta = json.loads((REPO_ROOT / "app_meta.json").read_text(encoding="utf-8"))
    assert config["linux"]["executableName"] == app_meta["slug"]
    assert config["linux"]["category"] == "AudioVideo", "the menu category of a video tool"
    appimage = config["appImage"]
    assert appimage["artifactName"].endswith("${ext}"), "the name keeps the real extension"
    assert "-linux-" in appimage["artifactName"], "the file says which platform it is"


def test_the_builder_makes_the_mac_disk_images_the_roadmap_asks_for(
    config: dict[str, Any],
) -> None:
    """SPEC.md section 3 ships macOS as an unsigned ``.dmg`` for arm64 and x64.

    ``identity: null`` is what keeps the build honest about having no certificate: left unset,
    electron-builder searches the keychain, and a runner without one fails over something that
    has nothing to do with the app.
    """
    targets = config["mac"]["target"]
    assert [entry["target"] for entry in targets] == ["dmg"], (
        "SPEC ships a disk image, nothing else"
    )
    assert targets[0]["arch"] == ["arm64", "x64"]
    assert config["mac"]["identity"] is None, "v1 is unsigned, so the README can say so"
    assert config["mac"]["category"] == "public.app-category.video"
    dmg = config["dmg"]
    assert "-mac-" in dmg["artifactName"], "the file says which platform it is"
    assert "${arch}" in dmg["artifactName"], "two architectures must not overwrite one another"
    assert dmg["artifactName"].endswith("${ext}"), "the name keeps the real extension"


def test_each_mac_architecture_is_built_by_a_command_of_its_own() -> None:
    """One machine holds one fetched payload, so a build command has to name one architecture.

    The config lists both architectures because either is the host's own, but a command that
    built both in one run would put this machine's interpreter into the other image as well.
    """
    scripts = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))["scripts"]
    for arch in ("arm64", "x64"):
        command = scripts[f"build:mac:{arch}"]
        assert f"--mac dmg --{arch}" in command, (
            f"{command} does not select the dmg target of {arch}"
        )
        other = "x64" if arch == "arm64" else "arm64"
        assert f"--{other}" not in command, f"{command} would build {other} from this payload too"


def test_the_shared_payload_names_no_file_only_one_platform_has(
    config: dict[str, Any],
) -> None:
    """electron-builder only warns about a ``from`` it cannot find and then builds without it.

    So a Windows-named file in the shared list would produce a Linux AppImage with no encoder
    at all, and nothing would fail loudly: the per-platform blocks carry those entries instead.
    """
    for entry in config["extraResources"]:
        assert not entry["to"].endswith(".exe"), f"{entry['to']} belongs in the win block"
        assert not Path(entry["from"]).name.endswith(".exe"), (
            f"{entry['from']} is a Windows file in the payload every build shares"
        )


def test_the_app_installs_for_this_user_and_leaves_their_videos_alone(
    config: dict[str, Any],
) -> None:
    """SPEC.md section 6 puts rendered videos in a per-user folder, outside the install.

    An installer that wiped the app data on uninstall would delete work the user still has,
    and one that needed elevation would put the app where their videos are not.
    """
    nsis = config["nsis"]
    assert nsis["perMachine"] is False
    assert nsis["allowElevation"] is False
    assert nsis["deleteAppDataOnUninstall"] is False


def test_every_payload_the_shell_reads_is_placed_by_the_builder(
    config: dict[str, Any], runtime_source: str
) -> None:
    """The shell builds four paths out of ``process.resourcesPath``; each needs a file there.

    Reading the module rather than restating it is the point: the layout is decided once, in
    ``runtime.js``, and this test only asks whether the builder agrees.
    """
    placed = _extra_resources(config)
    for destination in (
        "python",
        "app_meta.json",
        "backend",
        "ui",
        "scripts/check_env.py",
        "manifest.json",
    ):
        assert destination in placed, f"nothing places {destination} in the install"
    for platform, encoder in (
        ("win", "ffmpeg/bin/ffmpeg.exe"),
        ("linux", "ffmpeg/bin/ffmpeg"),
        ("mac", "ffmpeg/bin/ffmpeg"),
    ):
        assert encoder in _extra_resources(config, platform), (
            f"the {platform} build has no encoder destination"
        )
    for name in ("python", "ffmpeg", "backend", "ui", "scripts", "app_meta.json"):
        assert name in runtime_source, f"runtime.js never mentions {name}"


def test_the_shell_and_the_builder_agree_on_the_runtime_variable_names(
    runtime_source: str,
) -> None:
    """``MTS_PACKAGED`` and ``MTS_FFMPEG`` are the backend's own names (SPEC.md section 7).

    The packaged app is only honest about its bundled FFmpeg if the variable the shell sets
    is the one ``check_env`` reads, so the strings are compared to the constants instead of
    being written twice.
    """
    assert check_env.PACKAGED_ENV_VAR in runtime_source
    assert check_env.FFMPEG_ENV_VAR in runtime_source
    development = runtime_source.split('mode: "development"', 1)[1]
    development = development.split('mode: "packaged"', 1)[0]
    assert "env: {}," in development, "development sets a runtime variable of its own"
    packaged = runtime_source.split('mode: "packaged"', 1)[1]
    assert f"{check_env.PACKAGED_ENV_VAR}:" in packaged
    assert f"{check_env.FFMPEG_ENV_VAR}:" in packaged


def test_only_the_encoder_the_app_runs_travels_with_it(
    config: dict[str, Any],
) -> None:
    """The FFmpeg download carries ``ffmpeg``, ``ffprobe`` and ``ffplay`` at ~170 MB each.

    The app runs the first and neither the backend nor the interface reads the other two, so
    shipping them would triple the runtime's weight for files nobody opens.
    """
    text = CONFIG_FILE.read_text(encoding="utf-8")
    assert "ffplay" not in text
    assert "ffprobe" not in text
    for platform, target_name in (
        ("win", "windows"),
        ("linux", "linux"),
        ("mac", "macos-arm64"),
    ):
        exe_name = fetch_runtimes.TARGETS[target_name].ffmpeg_exe_name
        entry = _extra_resources(config, platform)[f"ffmpeg/bin/{exe_name}"]
        assert Path(entry["from"]).name == exe_name, (
            f"the {platform} build copies something other than the encoder it fetched"
        )


def test_the_payload_leaves_the_suite_and_the_development_bytecode_out(
    config: dict[str, Any],
) -> None:
    """What the app does not carry matters as much as what it does.

    The test suite is dead weight in an install, and the bytecode cache this machine's
    interpreter wrote beside the sources would travel as if it belonged to the bundled one.
    """
    backend_filter = _extra_resources(config)["backend"]["filter"]
    assert "!tests/**" in backend_filter
    assert "!**/__pycache__/**" in backend_filter


def test_the_builder_ships_every_module_the_shell_requires(
    config: dict[str, Any], main_source: str
) -> None:
    """A local ``require`` the ``files`` list omits is invisible until the app is installed.

    In development the whole folder is on disk, so nothing complains.
    """
    local_requires: set[str] = set()
    for name in ("main.js", "preload.js", "security.js", "runtime.js"):
        source = (DESKTOP / name).read_text(encoding="utf-8")
        local_requires.update(re.findall(r'require\("\./([^"]+)"\)', source))
    assert local_requires, "the shell stopped requiring its own files"
    shipped = set(config["files"])
    assert local_requires <= shipped, f"not packed: {sorted(local_requires - shipped)}"
    assert "package.json" in shipped
    assert "main.js" in json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))["main"]


def test_the_installer_is_named_after_the_app_the_window_shows(
    config: dict[str, Any],
) -> None:
    app_meta = json.loads((REPO_ROOT / "app_meta.json").read_text(encoding="utf-8"))
    assert config["productName"] == app_meta["name"]
    assert config["nsis"]["shortcutName"] == app_meta["name"]
    assert config["appId"].endswith(app_meta["slug"])


def test_the_installer_output_is_never_committed(config: dict[str, Any]) -> None:
    ignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert f"desktop/{config['directories']['output']}/" in ignore


def test_the_sources_the_builder_copies_are_in_the_repository(
    config: dict[str, Any],
) -> None:
    """Everything except the fetched runtimes must be here, because CI has no ``resources/``.

    The ``resources/`` entries are what ``scripts/fetch_runtimes.py`` writes (task 6.3) and are
    gitignored, so they are only checked on a machine that fetched them -- and only for its own
    platform, since one machine never holds both encoders.
    """
    host = _platform()
    for platform, entries in (
        (None, list(config["extraResources"])),
        *((name, list(config[name].get("extraResources", []))) for name in PLATFORM_KEYS),
    ):
        for entry in entries:
            source = (DESKTOP / entry["from"]).resolve()
            if source.is_relative_to(REPO_ROOT / "resources") and (
                platform not in (None, host) or not source.exists()
            ):
                continue  # task 6.3 has not been run for this platform on this machine
            assert source.exists(), f"{entry['from']} is not in the repository"


def test_the_layout_rules_hold_in_the_engine_the_shell_runs_in() -> None:
    """Run the shell's own layout check in Node, the interpreter Electron embeds.

    ``runtime.js`` is pure, so this exercises the real module rather than a translation of it:
    both platforms, both modes, and the two variables a packaged app is handed.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed, so the shell's layout check cannot be run here")
    result = subprocess.run(
        [node, str(DESKTOP / "runtime-check.js")],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, f"runtime-check said: {result.stdout}\n{result.stderr}"
    assert "all runtime layout checks hold" in result.stdout
    assert "FAIL" not in result.stdout


def test_the_shell_runs_the_interpreter_this_machine_fetched() -> None:
    """Compare the shell's path arithmetic with the tree the fetch script really produced.

    ``resources/`` is laid out the way the install's ``resources`` folder is (that is what the
    ``to`` names say), so the recorded ``python_exe`` and ``ffmpeg_exe`` are the same relative
    paths ``runtime.js`` builds. The Windows archive puts the interpreter at the root of its
    folder and the Linux one under ``bin``, which is the difference this catches.
    """
    manifest = REPO_ROOT / "resources" / "manifest.json"
    node = shutil.which("node")
    if node is None or not manifest.is_file():
        pytest.skip("needs node and a folder scripts/fetch_runtimes.py has written")
    result = subprocess.run(
        [node, str(DESKTOP / "runtime-check.js"), "--manifest", str(manifest)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert result.returncode == 0, f"runtime-check said: {result.stdout}\n{result.stderr}"
    assert "FAIL" not in result.stdout


def test_the_packaged_backend_is_started_from_its_payload_folder(
    main_source: str, config: dict[str, Any]
) -> None:
    """The backend finds ``ui/`` and ``scripts/`` as siblings of its own package, so the
    working directory the shell gives it is part of the layout contract, not a detail.
    """
    assert "cwd: runtime.backendRoot" in main_source
    assert "...runtime.env" in main_source
    assert "MTS_PORT" in main_source
    assert 'MTS_DATA_DIR: app.getPath("userData"),' in main_source
    assert main_source.count("MTS_DATA_DIR:") == 1, "a second assignment could override the first"
    assert "isPackaged: app.isPackaged" in main_source
    assert _extra_resources(config)["backend"]["to"] == "backend"


def test_the_data_directory_is_never_derived_from_the_install_folder(main_source: str) -> None:
    """The other half of the ROADMAP 6.5 acceptance rule, read off the shell that sets it."""
    for launch_location in ("process.cwd()", "app.getAppPath()", 'app.getPath("app")'):
        assert f"MTS_DATA_DIR: {launch_location}" not in main_source


def test_the_splash_page_and_its_render_travel_inside_the_shell(
    config: dict[str, Any], main_source: str
) -> None:
    """The window's first page (ROADMAP 10.6) ships in the asar, next to the shell code.

    A missing entry here is the same silent breakage as a missing ``require``: development
    reads the folder from disk and never notices. The clip and its still are committed
    product assets, reproducible with ``scripts/make_splash.py``.
    """
    for name in ("splash.html", "splash.css", "assets/**"):
        assert name in config["files"], f"{name} would be missing from the install"
    for name in ("splash.html", "splash.css", "assets/splash.mp4", "assets/splash-still.png"):
        assert (DESKTOP / name).is_file(), f"{name} is not in the repository"
    assert 'mainWindow.loadFile(path.join(__dirname, "splash.html"))' in main_source
    assert "mainWindow.loadURL" in main_source


def test_the_window_opens_on_the_splash_before_the_backend_is_asked(main_source: str) -> None:
    """The point of 10.6 is the order: a face during the boot, not after it.

    The guard is attached with the origin the port the shell just chose will have, so the
    window is never a moment without its navigation rules.
    """
    window_call = main_source.index("createWindow(`http://127.0.0.1:${port}`)")
    backend_call = main_source.index("await startBackend(port)")
    assert window_call < backend_call, "the window must not wait for the backend again"


def test_the_splash_page_holds_nothing_that_can_act(config: dict[str, Any]) -> None:
    """A page shown while the backend does not exist yet must be inert (ROADMAP 10.6).

    No script element and ``script-src 'none'``: the splash is a poster with a clip on it,
    and every file it may load is one shipped next to it.
    """
    page = (DESKTOP / "splash.html").read_text(encoding="utf-8")
    assert "<script" not in page
    assert "script-src 'none'" in page
    assert "default-src 'self'" in page
    assert "media-src 'self'" in page
