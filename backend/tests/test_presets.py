"""Tests for the style presets (ROADMAP task 4.3).

The documents live in ``ui/presets.json`` and the UI only copies their fields into the form, so
the contract that matters is the one the backend holds: every preset is a complete SPEC.md
section 5 document that passes ``parse_params`` exactly as a request from the interface would.
The first section checks that without rendering anything.

The last section renders each preset for real, through the same ASGI endpoints the browser
calls, because the ROADMAP acceptance asks for a valid video per preset rather than a valid
payload: a preset that validates but leaves Manim unable to draw it is still broken. It runs one
shared queue so the three clips render once, and the gradient preset is skipped when the machine
has no FFmpeg command line binary, the same rule ``test_jobs.py`` applies to its gradient case.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

import av
import pytest

from backend.app import jobs, render
from backend.app import main as api_main
from backend.app.models import RenderParams, parse_params

REPO_ROOT = Path(__file__).resolve().parents[2]
PRESETS_FILE = REPO_ROOT / "ui" / "presets.json"

#: The one field a preset entry carries besides its parameters.
ENTRY_KEYS = {"id", "params"}

#: The style names ROADMAP 4.3 asks for: an intro title, a lower third, a subtitle.
EXPECTED_IDS = {"intro_title", "lower_third", "subtitle"}

#: The fields of the SPEC.md section 5 schema, as the preset documents spell them.
PARAM_FIELDS = set(RenderParams.model_fields)


def presets_document() -> dict[str, Any]:
    return json.loads(PRESETS_FILE.read_text(encoding="utf-8"))


def preset_entries() -> list[dict[str, Any]]:
    entries = presets_document()["presets"]
    assert all(isinstance(entry, dict) for entry in entries)
    return entries


def preset_ids() -> list[str]:
    return [str(entry["id"]) for entry in preset_entries()]


def preset_params(preset_id: str) -> dict[str, Any]:
    (entry,) = [item for item in preset_entries() if item["id"] == preset_id]
    return dict(entry["params"])


# ------------------------------------------------------------------- the documents


def test_the_file_holds_the_three_roadmap_styles() -> None:
    assert set(preset_ids()) == EXPECTED_IDS
    assert len(preset_ids()) == len(set(preset_ids())), "two presets share an id"


@pytest.mark.parametrize("preset_id", preset_ids())
def test_a_preset_is_a_complete_valid_render_request(preset_id: str) -> None:
    """Everything but the id is the section 5 schema, and it validates untouched.

    ``parse_params`` forbids unknown fields, so a renamed or added key fails here rather than
    arriving as a 422 the first time a user presses Generate.
    """
    entries = [entry for entry in preset_entries() if entry["id"] == preset_id]
    assert len(entries) == 1, preset_id
    (entry,) = entries
    assert set(entry) == ENTRY_KEYS, sorted(set(entry) - ENTRY_KEYS)
    assert set(entry["params"]) <= PARAM_FIELDS, sorted(set(entry["params"]) - PARAM_FIELDS)
    params = parse_params(entry["params"])
    stored = params.model_dump()
    shown = {name: stored[name] for name in entry["params"]}
    assert shown == entry["params"], "a preset stores the schema as the API sees it"
    assert not {"resolution", "fps"} & set(entry["params"]), (
        "a preset sets style; the output selects in the form set size and frame rate"
    )


@pytest.mark.parametrize("preset_id", preset_ids())
def test_a_preset_names_the_style_it_stands_for(preset_id: str) -> None:
    """The id is the locale key's suffix, so it stays a lowercase snake-case word."""
    assert re.fullmatch(r"[a-z][a-z0-9_]*", preset_id), preset_id
    params = parse_params(preset_params(preset_id))
    assert params.text.strip(), preset_id


@pytest.mark.parametrize("preset_id", preset_ids())
def test_a_preset_stays_short_of_the_total_duration_limit(preset_id: str) -> None:
    """A preset sets style, not output quality: its animation plus hold stays inside the
    total the schema allows, so applying one never lands on `total_duration_too_long`."""
    params = parse_params(preset_params(preset_id))
    total = params.animation_duration + params.hold_duration
    assert total <= api_main.options_payload()["limits"]["total_duration_max"]


# ------------------------------------------------- one real render per preset


@pytest.fixture(scope="module")
def live_app(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The app on a real queue writing into a temporary cache, as ``test_jobs.py`` runs it."""
    queue = jobs.JobQueue(tmp_path_factory.mktemp("preset-videos"))
    application = api_main.create_app(job_queue=queue)
    try:
        yield application
    finally:
        queue.stop()


def asgi_request(app: Any, method: str, path: str, body: Any = None) -> tuple[int, dict[str, Any]]:
    """Send one request through the ASGI interface and return (status, decoded body)."""
    payload = b"" if body is None else json.dumps(body).encode("utf-8")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"host", b"127.0.0.1"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode()),
        ],
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 8000),
    }
    status: dict[str, int] = {}
    received = bytearray()

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": payload, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            status["code"] = int(message["status"])
        elif message["type"] == "http.response.body":
            received.extend(message.get("body", b""))

    asyncio.run(app(scope, receive, send))
    return status.get("code", 0), json.loads(bytes(received) or b"null")


def wait_for_render(app: Any, params: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
    """POST one render and poll it to a terminal state, as the interface would."""
    status, submit = asgi_request(app, "POST", "/api/render", params)
    assert status == 202, submit
    deadline = time.monotonic() + timeout
    poll: dict[str, Any] = {}
    while time.monotonic() < deadline:
        _, poll = asgi_request(app, "GET", f"/api/jobs/{submit['job_id']}")
        if poll.get("status") in {jobs.DONE, jobs.FAILED}:
            return poll
        time.sleep(0.05)
    raise AssertionError(f"job {submit['job_id']} never settled (last: {poll})")


def ffmpeg_cli_available() -> bool:
    """The same binary ``render._resolve_ffmpeg`` would find for a gradient composite."""
    return bool(os.environ.get(render.FFMPEG_ENV_VAR, "").strip() or shutil.which("ffmpeg"))


def expected_extension(params: dict[str, Any]) -> str:
    """The file type the options endpoint promises for one background type."""
    entry = next(
        item
        for item in api_main.options_payload()["background_types"]
        if item["id"] == params["background"]["type"]
    )
    return str(entry["extension"])


@pytest.mark.parametrize("preset_id", preset_ids())
def test_each_preset_really_renders_a_video(live_app: Any, preset_id: str) -> None:
    """ROADMAP 4.3 acceptance: the document a preset carries renders to a playable clip."""
    params = preset_params(preset_id)
    if params["background"]["type"] == "gradient" and not ffmpeg_cli_available():
        pytest.skip("the gradient composite needs the FFmpeg command line binary")

    poll = wait_for_render(live_app, params)
    assert poll["status"] == jobs.DONE, poll["error"]

    name = str(poll["video_url"]).rsplit("/", 1)[-1]
    assert name.endswith(f"-480p-15fps.{expected_extension(params)}")
    video = live_app.state.jobs.output_dir / name
    assert video.is_file()
    assert video.stat().st_size > 1000

    with av.open(str(video)) as container:
        stream = container.streams.video[0]
        assert (stream.width, stream.height) == (854, 480)
        assert float(stream.average_rate) == pytest.approx(15.0)
        frames = [frame.to_ndarray(format="rgb24") for frame in container.decode(stream)]

    seconds = params["animation_duration"] + params["hold_duration"]
    assert len(frames) >= int(seconds * 15 * 0.6), "the clip runs its announced length"
    assert int((frames[-1].min(axis=2) > 180).sum()) > 300, (
        f"{preset_id}: the text must be drawn by the end"
    )
