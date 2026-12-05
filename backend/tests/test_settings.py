"""Tests for the remembered settings document (SPEC.md sections 6 and 8).

The interface memory lives in ``settings.json`` inside the data directory, not in the
browser: the desktop shell serves the UI from a fresh random port every launch, and a
browser keys localStorage by origin, so storage was empty on every restart of the
packaged app. These tests cover the two endpoints, the strict write path (hostile
documents are refused, never half-stored) and the tolerant read path (a corrupt or
outdated file means "no memory", not a crash).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from backend.app import main as api_main
from backend.app import settings

REPO_ROOT = Path(__file__).resolve().parents[2]


def asgi_request(
    app: Any,
    method: str,
    path: str,
    body: Any = None,
    raw_body: bytes | None = None,
) -> tuple[int, Any]:
    """Send one request through the ASGI interface and return (status, decoded body)."""
    if raw_body is not None:
        payload = raw_body
    elif body is None:
        payload = b""
    else:
        payload = json.dumps(body).encode("utf-8")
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


@pytest.fixture
def app(tmp_path, monkeypatch) -> Any:
    """A fresh app whose data directory is an empty temporary folder."""
    monkeypatch.setenv("MTS_DATA_DIR", str(tmp_path / "data"))
    return api_main.create_app()


DOC = {"locale": "id", "params": {"text": "Halo", "animation": "fade_in"}}


# ------------------------------------------------------------------ endpoints


def test_an_unwritten_document_reads_as_no_memory(app: Any) -> None:
    status, body = asgi_request(app, "GET", "/api/settings")
    assert status == 200
    assert body == {"settings": None}


def test_a_written_document_comes_back_on_the_next_read(app: Any) -> None:
    put_status, put_body = asgi_request(app, "PUT", "/api/settings", DOC)
    assert put_status == 200
    get_status, get_body = asgi_request(app, "GET", "/api/settings")
    assert get_status == 200
    assert get_body["settings"]["locale"] == "id"
    assert get_body["settings"]["params"]["text"] == "Halo"
    assert put_body["settings"] == get_body["settings"]


def test_the_file_lands_in_the_data_directory(app: Any, tmp_path: Path) -> None:
    asgi_request(app, "PUT", "/api/settings", DOC)
    stored = tmp_path / "data" / settings.SETTINGS_FILE_NAME
    assert stored.is_file(), "the document must live where the app keeps its durable files"
    on_disk = json.loads(stored.read_text("utf-8"))
    assert on_disk["locale"] == "id"


def test_params_are_stored_canonically(app: Any) -> None:
    """A partial document comes back as a full validated one, defaults and all."""
    _, put_body = asgi_request(app, "PUT", "/api/settings", {"params": {"text": "Hi"}})
    params = put_body["settings"]["params"]
    assert params["text"] == "Hi"
    assert params["resolution"] == "480p"
    assert params["fps"] == 15
    assert params["background"] == {"type": "solid", "color": "#000000"}


def test_a_put_replaces_the_document_rather_than_merging_it(app: Any) -> None:
    """The UI merges client-side; the server stores exactly what it is told, no ghost keys."""
    asgi_request(app, "PUT", "/api/settings", DOC)
    _, second = asgi_request(app, "PUT", "/api/settings", {"params": {"text": "Only this"}})
    assert "locale" not in second["settings"]
    _, fetched = asgi_request(app, "GET", "/api/settings")
    assert "locale" not in fetched["settings"]


# ------------------------------------------------------------------- refusal


def test_a_body_that_is_not_json_is_refused(app: Any) -> None:
    status, body = asgi_request(app, "PUT", "/api/settings", raw_body=b"{locale: nope")
    assert status == 422
    assert body["error"]["code"] == "settings_not_json"


@pytest.mark.parametrize("value", ['"just a string"', "[1, 2]", "null", "5"])
def test_a_json_document_must_be_an_object(app: Any, value: str) -> None:
    status, body = asgi_request(app, "PUT", "/api/settings", raw_body=value.encode())
    assert status == 422
    assert body["error"]["code"] == "settings_invalid"


def test_an_unknown_key_is_refused(app: Any) -> None:
    """One allowlist for what may be remembered; anything else is a bug or an attack."""
    status, body = asgi_request(app, "PUT", "/api/settings", {"locale": "en", "shell": "rm -rf"})
    assert status == 422
    assert body["error"]["code"] == "settings_invalid"
    _, fetched = asgi_request(app, "GET", "/api/settings")
    assert fetched == {"settings": None}, "a refused write must store nothing"


def test_an_unknown_locale_is_refused(app: Any) -> None:
    status, body = asgi_request(app, "PUT", "/api/settings", {"locale": "xx"})
    assert status == 422
    assert body["error"]["code"] == "settings_invalid"


def test_the_chosen_theme_survives_a_round_trip(app: Any) -> None:
    """The theme picker's value is part of the memory like the language is."""
    _, put_body = asgi_request(app, "PUT", "/api/settings", {"locale": "en", "theme": "dark"})
    assert put_body["settings"]["theme"] == "dark"
    _, fetched = asgi_request(app, "GET", "/api/settings")
    assert fetched["settings"]["theme"] == "dark"


def test_an_unknown_theme_is_refused(app: Any) -> None:
    status, body = asgi_request(app, "PUT", "/api/settings", {"theme": "hot-pink"})
    assert status == 422
    assert body["error"]["code"] == "settings_invalid"


def test_params_that_cannot_render_are_refused(app: Any) -> None:
    """The remembered document faces the same schema as a render request."""
    status, body = asgi_request(app, "PUT", "/api/settings", {"params": {"text": ""}})
    assert status == 422
    assert body["error"]["code"] == "settings_invalid"


def test_an_oversized_body_is_refused_before_it_is_parsed(app: Any) -> None:
    junk = json.dumps({"params": {"text": "a" * (settings.MAX_DOCUMENT_BYTES + 10)}}).encode()
    assert len(junk) > settings.MAX_DOCUMENT_BYTES
    status, body = asgi_request(app, "PUT", "/api/settings", raw_body=junk)
    assert status == 422
    assert body["error"]["code"] == "settings_invalid"


def test_an_empty_document_is_refused(app: Any) -> None:
    status, body = asgi_request(app, "PUT", "/api/settings", {})
    assert status == 422
    assert body["error"]["code"] == "settings_invalid"


def test_a_get_never_writes_anything(app: Any, tmp_path: Path) -> None:
    asgi_request(app, "GET", "/api/settings")
    assert not (tmp_path / "data").exists(), "reading must not create the data directory"


# ------------------------------------------------------------------ read path


def test_a_corrupt_file_on_disk_reads_as_no_memory(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    directory.mkdir()
    (directory / settings.SETTINGS_FILE_NAME).write_bytes(b"\xff\x00not json at all")
    assert settings.load(directory) is None


def test_a_file_holding_a_list_reads_as_no_memory(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    directory.mkdir()
    (directory / settings.SETTINGS_FILE_NAME).write_text("[1, 2, 3]", "utf-8")
    assert settings.load(directory) is None


def test_params_stored_by_another_version_are_dropped(tmp_path: Path) -> None:
    """A schema that moved on means the memory is gone, not that the app breaks."""
    directory = tmp_path / "data"
    directory.mkdir()
    (directory / settings.SETTINGS_FILE_NAME).write_text(
        json.dumps({"locale": "en", "params": {"font": "Nonexistent Font"}}), "utf-8"
    )
    loaded = settings.load(directory)
    assert loaded == {"locale": "en"}


def test_an_oversized_file_on_disk_is_ignored(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    directory.mkdir()
    (directory / settings.SETTINGS_FILE_NAME).write_text(
        json.dumps({"params": {"text": "x" * settings.MAX_DOCUMENT_BYTES}}), "utf-8"
    )
    assert settings.load(directory) is None


def test_save_writes_atomically_and_leaves_no_temp_file(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    saved = settings.save({"locale": "en", "params": {"text": "Safe"}}, directory)
    assert saved["params"]["text"] == "Safe"
    names = [p.name for p in directory.iterdir()]
    assert names == [settings.SETTINGS_FILE_NAME], names
