"""Tests for the served interface (by design).

Two halves. The first is the file endpoint: which URLs answer, what headers they carry, and
that nothing outside ``ui/`` can be read through them. Requests go through the ASGI interface
directly, as in ``test_videos.py``, because an HTTP client normalises ``..`` out of a URL
before sending it and that is exactly the behaviour under test.

The second half is the copy contract, which no browser is needed for: the markup must hold no
hard-coded text, every key the markup and the scripts name must exist in both locale files,
the locale files must hold the same keys, and every address the UI asks for must be one the
backend actually serves. These are the rules the design states, enforced where they can
be enforced cheaply rather than remembered by the next person to edit a string.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from backend.app import app_meta, webui
from backend.app import main as api_main
from backend.app.models import (
    ANIMATIONS,
    FONTS,
    FRAME_RATES,
    NUMERIC_RANGES,
    RESOLUTIONS,
    RenderParams,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
UI_FILES = ("index.html", "app.js", "i18n.js", "styles.css")

#: Something only a file outside ``ui/`` could supply, to prove a rejected read stayed unread.
SECRET = "not-a-ui-file"


@pytest.fixture(scope="module")
def app() -> Any:
    return api_main.create_app()


@pytest.fixture(scope="module")
def html() -> str:
    return (REPO_ROOT / "ui" / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def scripts() -> str:
    return "\n".join(
        (REPO_ROOT / "ui" / name).read_text(encoding="utf-8") for name in ("app.js", "i18n.js")
    )


@pytest.fixture(scope="module")
def locales() -> dict[str, dict[str, str]]:
    return {
        name: json.loads((REPO_ROOT / "ui" / "locales" / f"{name}.json").read_text("utf-8"))
        for name in ("en", "id")
    }


class Receive:
    """A stub ``receive`` that behaves like uvicorn's around a ``FileResponse``.

    Answering instantly with ``http.disconnect`` would look like a client that hung up and
    cancel the body, so the stub reports the request once and then waits for the response.
    """

    def __init__(self, body: bytes = b"") -> None:
        self._body = body
        self._reported = False
        self._finished = threading.Event()

    def response_finished(self) -> None:
        self._finished.set()

    async def __call__(self) -> dict[str, Any]:
        if not self._reported:
            self._reported = True
            return {"type": "http.request", "body": self._body, "more_body": False}
        deadline = time.monotonic() + 10.0
        while not self._finished.is_set():
            if time.monotonic() > deadline:
                break
            await asyncio.sleep(0.005)
        return {"type": "http.disconnect"}


def asgi_request(
    app: Any,
    path: str,
    *,
    method: str = "GET",
    headers: tuple[tuple[bytes, bytes], ...] = (),
) -> tuple[int, dict[str, str], bytes]:
    """Send one request through the app and return (status, response headers, body)."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"127.0.0.1"), *headers],
        "client": ("127.0.0.1", 54321),
        "server": ("127.0.0.1", 8000),
    }
    start: dict[str, Any] = {}
    body = bytearray()
    receive = Receive()

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            start["status"] = int(message["status"])
            start["headers"] = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            body.extend(message.get("body", b""))
            if not message.get("more_body"):
                receive.response_finished()

    asyncio.run(app(scope, receive, send))
    return int(start.get("status", 0)), start.get("headers", {}), bytes(body)


# ------------------------------------------------------------------------ routing


def test_the_root_url_serves_the_interface(app: Any) -> None:
    status, headers, body = asgi_request(app, "/")
    assert status == 200
    assert headers["content-type"] == "text/html; charset=utf-8"
    assert body.decode("utf-8").lstrip().lower().startswith("<!doctype html>")


@pytest.mark.parametrize("url_path", sorted(webui.RESOURCES))
def test_every_advertised_url_serves_its_file(app: Any, url_path: str) -> None:
    status, headers, body = asgi_request(app, url_path)
    assert status == 200
    assert headers["content-type"] == webui.RESOURCES[url_path][1]
    assert body, url_path


@pytest.mark.parametrize("url_path", sorted(webui.RESOURCES))
def test_the_interface_files_are_all_present(url_path: str) -> None:
    file_path, _ = webui.path_for(url_path)
    assert file_path is not None and file_path.is_file()


def test_the_route_list_and_the_resource_table_are_the_same(app: Any) -> None:
    """A file added to the table is served, and nothing else is routed at the root."""
    served = {route.path for route in app.routes if getattr(route, "path", "") in webui.RESOURCES}
    assert served == set(webui.RESOURCES)


def test_post_is_not_a_way_to_read_the_interface(app: Any) -> None:
    assert asgi_request(app, "/app.js", method="POST")[0] == 405


def test_the_api_routes_are_untouched_by_the_interface(app: Any) -> None:
    """/health and /api/nope stay "no such endpoint" instead of falling back to the page."""
    assert asgi_request(app, "/health")[0] == 404
    assert asgi_request(app, "/api/nope")[0] == 404
    assert asgi_request(app, "/")[0] == 200


# ------------------------------------------------------------------------ traversal


@pytest.mark.parametrize(
    "path",
    [
        "/../requirements.txt",
        "/../../requirements.txt",
        "/%2e%2e/requirements.txt",
        "/..%2f..%2frequirements.txt",
        "/ui/app.js",
        "/ui/locales/en.json",
        "//app.js",
        "/app.js/..",
        "/locales/../app.js",
        "/locales/%2e%2e/app.js",
        f"/locales/{SECRET}.json",
        "/STYLES.CSS",
        "/requirements.txt",
        "/the design",
        "/app_meta.json",
        "/favicon.ico",
        "/index.html%00.css",
        "\\app.js",
    ],
)
def test_a_path_that_is_not_in_the_table_is_refused(app: Any, path: str) -> None:
    """Nothing outside the table is resolved, so nothing outside ``ui/`` is ever opened."""
    status, _, body = asgi_request(app, path)
    assert status == 404, path
    assert SECRET not in body.decode("utf-8", "replace")


@pytest.mark.parametrize("path", ["/app.js/", "/index.html/", "/locales/en.json/", "/styles.css//"])
def test_a_trailing_slash_redirects_onto_a_table_url(app: Any, path: str) -> None:
    """Starlette's slash redirect is kept honest: it may only point at a served URL."""
    status, headers, _ = asgi_request(app, path)
    assert status == 307, path
    target = "/" + headers["location"].split("//", 1)[1].split("/", 1)[1]
    assert target in webui.RESOURCES


def test_a_stray_newline_never_changes_which_file_is_read(app: Any) -> None:
    """A route's regex ends with ``$``, which also matches before a trailing newline.

    That is a Starlette detail, not something this module controls, and it is harmless here
    because the file a route serves comes from its table entry: the extra character cannot
    select a different file.
    """
    status, _, body = asgi_request(app, "/styles.css\n")
    assert status == 200
    assert body == (REPO_ROOT / "ui" / "styles.css").read_bytes()


def test_a_served_path_is_matched_exactly(app: Any) -> None:
    assert webui.path_for("/app.js") is not None
    assert webui.path_for("/App.js") is None
    assert webui.path_for(" /app.js") is None
    assert webui.path_for("/app.js ") is None


def test_a_missing_interface_file_blames_the_install_not_the_request(tmp_path: Path) -> None:
    """The table says a file exists; the disk disagrees. That is a broken install."""
    original = webui.UI_DIR
    webui.UI_DIR = tmp_path
    try:
        response = webui.response_for("/app.js")
    finally:
        webui.UI_DIR = original
    assert response.status_code == 500
    assert json.loads(response.body)["error"]["code"] == "ui_file_missing"


# -------------------------------------------------------------------------- headers


@pytest.mark.parametrize("url_path", sorted(webui.RESOURCES))
def test_the_content_policy_accompanies_every_interface_file(url_path: str) -> None:
    response = webui.response_for(url_path)
    policy = response.headers["content-security-policy"]
    # Everything, including the video the player loads, comes from this origin only.
    for directive in ("default-src 'self'", "script-src 'self'", "media-src 'self'"):
        assert directive in policy
    # The UI is modules and a linked stylesheet, so nothing needs either escape hatch.
    assert "unsafe-inline" not in policy
    assert "unsafe-eval" not in policy
    assert "cdn" not in policy and "http://" not in policy
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-cache"


def test_a_non_loopback_host_cannot_load_the_interface(app: Any) -> None:
    """The host guard wraps the page as well as the API (the design)."""
    status, _, body = asgi_request(app, "/", headers=((b"host", b"evil.example"),))
    assert status == 400
    assert json.loads(body)["error"]["code"] == "host_not_allowed"


def test_an_unexpected_origin_still_builds_the_page(app: Any) -> None:
    """The page and its API calls are same-origin, so CORS never enters the picture."""
    status, headers, _ = asgi_request(
        app, "/api/options", headers=((b"origin", b"http://localhost:8000"),)
    )
    assert status == 200
    assert headers["access-control-allow-origin"] == "http://localhost:8000"


# --------------------------------------------------------------------- html hygiene


def test_the_markup_holds_no_copy_of_its_own(html: str) -> None:
    """Every visible string arrives through i18n.js, so the body starts out text-free."""
    body = html.split("<body>", 1)[1].split("</body>", 1)[0]
    without_comments = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    assert re.sub(r"<[^>]+>", "", without_comments).strip() == ""


def test_the_tab_title_falls_back_to_the_name_from_app_meta(html: str) -> None:
    """The design keeps the name in one place; the pre-JS title may not invent one."""
    title = re.search(r"<title>(.*?)</title>", html, flags=re.S)
    assert title is not None
    assert title.group(1).strip() == app_meta.app_name()


@pytest.mark.parametrize("attribute", ["onclick", "onload", "oninput", "onchange", "style="])
def test_the_markup_has_no_inline_handlers_or_styles(html: str, attribute: str) -> None:
    assert attribute not in html


def test_the_page_only_loads_what_this_app_serves(html: str) -> None:
    """No remote content, and no asset that would 404 under the content policy."""
    references = re.findall(r'(?:src|href)="([^"]+)"', html)
    assert references
    assert set(references) <= set(webui.RESOURCES)


def test_the_page_declares_its_language_and_viewport(html: str) -> None:
    assert 'lang="en"' in html
    assert 'name="viewport"' in html
    assert 'charset="utf-8"' in html


def test_the_ui_never_shows_the_developer_short_form(scripts: str, html: str) -> None:
    """ "MMS" is for developer docs only, never user-facing text (the design)."""
    assert "MMS" not in html
    assert "MMS" not in scripts


def test_the_scripts_never_write_markup(scripts: str) -> None:
    """Text goes in through ``textContent``, so a translation cannot be an injection sink."""
    for sink in ("innerHTML", "outerHTML", "document.write", "insertAdjacentHTML", "eval("):
        assert sink not in scripts


def test_the_scripts_only_name_endpoints_the_backend_serves(app: Any) -> None:
    """A typo in a URL shows up here instead of as a page that silently never renders."""
    source = "".join(
        (REPO_ROOT / "ui" / name).read_text(encoding="utf-8") for name in ("app.js", "i18n.js")
    )
    literals = set(re.findall(r'"/api/[a-z_/]*"', source))
    assert {
        '"/api/options"',
        '"/api/health"',
        '"/api/render"',
        '"/api/jobs/"',
        '"/api/videos/"',
        '"/api/cache/clear"',
        '"/api/settings"',
        '"/api/fonts"',
    } == literals
    routes = {getattr(route, "path", "") for route in app.routes}
    assert "/api/options" in routes
    assert "/api/fonts" in routes
    assert "/api/health" in routes
    assert "/api/render" in routes
    assert "/api/cache/clear" in routes
    assert "/api/settings" in routes
    assert any(path.startswith("/api/jobs/") for path in routes)
    assert any(path.startswith("/api/videos/") for path in routes)


def test_the_scripts_only_fetch_files_the_backend_serves(app: Any) -> None:
    source = "".join(
        (REPO_ROOT / "ui" / name).read_text(encoding="utf-8") for name in ("app.js", "i18n.js")
    )
    literals = set(re.findall(r'"(/(?!api/)[a-z0-9_./-]+)"', source))
    assert {"/locales/en.json", "/locales/id.json"} <= literals
    for literal in literals:
        assert literal in webui.RESOURCES, literal


# -------------------------------------------------------------------------- locale


def test_the_two_locale_files_hold_the_same_keys(locales: dict[str, dict[str, str]]) -> None:
    """By design: both files always carry both sets of strings."""
    assert set(locales["en"]) == set(locales["id"])


def test_no_locale_value_is_left_empty(locales: dict[str, dict[str, str]]) -> None:
    for name, messages in locales.items():
        for key, value in messages.items():
            assert isinstance(value, str) and value.strip(), f"{name}:{key}"


def test_the_markup_keys_exist_in_both_locales(html: str, locales: Any) -> None:
    keys = set(re.findall(r'data-i18n(?:-title)?="([^"]+)"', html))
    assert keys
    for name, messages in locales.items():
        for key in keys:
            assert key in messages, f"{name} is missing {key}"


def test_the_script_keys_exist_in_both_locales(scripts: str, locales: Any) -> None:
    keys = set(re.findall(r'\bt\("([a-z_.]+)"', scripts))
    keys |= set(re.findall(r"\bt\(`([a-z_.]+)\.\$\{", scripts))
    assert keys
    for name, messages in locales.items():
        for key in keys:
            prefix = key.rstrip(".")
            matches = [k for k in messages if k.startswith(prefix)]
            assert matches, f"{name} is missing {prefix}*"


@pytest.mark.parametrize("animation", ANIMATIONS)
def test_every_advertised_animation_has_a_label(animation: str, locales: Any) -> None:
    for name, messages in locales.items():
        assert f"option.animation.{animation}" in messages, name


def test_resolution_and_frame_rate_are_figures_not_copy(locales: Any) -> None:
    """The two output selects say what they are with numbers, like fonts, so no locale key
    repeats them and none survives from the old quality list."""
    source = app_source()
    assert "options.resolutions.map" in source
    assert "options.frame_rates.map" in source
    for name, messages in locales.items():
        assert not any(key.startswith("option.quality.") for key in messages), name


def test_every_background_type_has_a_label(locales: Any) -> None:
    payload = api_main.options_payload()
    assert len(payload["background_types"]) == 3
    for entry in payload["background_types"]:
        for name, messages in locales.items():
            assert f"option.background.{entry['id']}" in messages, name


def test_the_ui_has_one_control_per_spec_field() -> None:
    """The form is built from the API schema, field for field."""
    source = (REPO_ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    block = source.split("const CONTROLS = {", 1)[1].split("\n};", 1)[0]
    fields = set(re.findall(r"^  ([a-z_]+): \{", block, flags=re.M))
    expected = set(RenderParams.model_fields) | {"background_type", "background_color"}
    expected.discard("background")
    assert fields == expected


def test_every_control_has_a_label_in_both_locales(locales: Any) -> None:
    source = (REPO_ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    block = source.split("const CONTROLS = {", 1)[1].split("\n};", 1)[0]
    for name in re.findall(r"^  ([a-z_]+): \{", block, flags=re.M):
        for locale_name, messages in locales.items():
            assert f"field.{name}.label" in messages, f"{locale_name}:{name}"


def test_every_error_the_ui_can_show_has_a_translation() -> None:
    """By design: the UI shows the translation of a code and falls back to its message.

    that guard closed the set: the list lives in the test below, which reads the codes out of
    the backend itself rather than remembering them here.
    """
    locales = load_locales()
    for name, messages in locales.items():
        assert {f"error.{code}" for code in backend_error_codes()} <= set(messages), name


def test_the_indonesian_copy_uses_indonesian_words(locales: Any) -> None:
    """A guard against shipping an untranslated English file under the ``id`` name."""
    indonesian = locales["id"]
    assert indonesian["settings.heading"] == "Pengaturan"
    assert indonesian["action.generate"] != locales["en"]["action.generate"]
    assert any("Anda" in value for value in indonesian.values())


# --------------------------------------------------------------- full controls (3.2)


#: The fields the design asks for as a slider with a numeric input beside it.
SLIDER_FIELDS = ("animation_duration", "hold_duration", "outline_width")

#: Every number box, including the one that stays a plain field.
NUMBER_FIELDS = ("font_size", *SLIDER_FIELDS)

#: The status line can say any of these, and all of them are copy (the design).
STATUS_KEYS = (
    "status.ready",
    "status.queued",
    "status.running",
    "status.cached",
    "status.done",
    "status.saving",
    "status.press_play",
    "status.cancelled",
    "status.failed",
    "status.check_ok",
    "status.check_missing",
    "status.check_unreachable",
    "status.cache_cleared",
    "status.clear_failed",
)

#: Any touch of browser storage. The interface memory lives in the data directory behind
#: /api/settings instead: the desktop shell serves this page from a fresh random port every
#: launch, and localStorage is keyed by origin including the port, so it was empty on every
#: restart of the installed app.
STORAGE_TOUCH = re.compile(r"localStorage|sessionStorage|indexedDB")


def app_source() -> str:
    return (REPO_ROOT / "ui" / "app.js").read_text(encoding="utf-8")


def controls_block() -> str:
    """The :data:`CONTROLS` table, whose entries stay one object literal per field."""
    return app_source().split("const CONTROLS = {", 1)[1].split("\n};", 1)[0]


def control_body(name: str) -> str:
    match = re.search(rf"^  {name}: \{{([^}}]*)\}}", controls_block(), flags=re.M)
    assert match is not None, name
    return match.group(1)


def test_the_timing_and_outline_fields_are_the_sliders() -> None:
    sliders = {
        name
        for name, body in re.findall(r"^  ([a-z_]+): \{([^}]*)\}", controls_block(), flags=re.M)
        if 'kind: "slider"' in body
    }
    assert sliders == set(SLIDER_FIELDS)


@pytest.mark.parametrize("field", SLIDER_FIELDS)
def test_a_slider_is_a_native_range_boxed_by_the_same_number_field(field: str) -> None:
    """The native range keeps keyboard, touch and screen-reader behavior for free; the number
    box beside it holds the value the form submits and validates."""
    body = control_body(field)
    source = app_source()
    assert 'kind: "slider"' in body
    assert 'slider.type = "range"' in source
    assert 'control.type = "number"' in source
    assert "pair.append(slider, control)" in source


@pytest.mark.parametrize("field", NUMBER_FIELDS)
def test_a_numeric_step_reaches_the_top_of_the_advertised_range(field: str) -> None:
    """A step that does not divide the range leaves the maximum unreachable by dragging or by
    the spinner, and the backend would then reject a value the control allowed."""
    step_match = re.search(r"step: ([0-9.]+)", control_body(field))
    assert step_match is not None, field
    step = float(step_match.group(1))
    limits = api_main.options_payload()["limits"][field]
    span = float(limits["max"]) - float(limits["min"])
    ticks = span / step
    assert abs(ticks - round(ticks)) < 1e-9, f"{field}: step {step} does not divide {span}"


def test_the_slider_takes_its_name_from_the_visible_label() -> None:
    """Two controls, one label: the range points at the text already on screen rather than
    carrying an invented `aria-label` (modern-web-guidance `forms`)."""
    source = app_source()
    assert "label.id = labelId(name);" in source
    assert 'slider.setAttribute("aria-labelledby", labelId(name))' in source
    assert '"aria-label"' not in source


def test_a_slider_with_a_unit_is_spoken_through_intl() -> None:
    """`aria-valuetext` is the range's own slot for a formatted value. The words come from
    `Intl`, which is what says "1 second" and "2,5 detik" without a locale key per plural
    (the design); a field with no unit to name announces its plain number instead."""
    source = app_source()
    assert '"aria-valuetext"' in source
    assert "const UNIT_FORMATTERS = { seconds };" in source
    assert 'unit: "seconds"' in controls_block()
    assert "unit: null" in controls_block()


def test_durations_are_said_with_the_locale_unit(scripts: str) -> None:
    assert 'unit: "second"' in scripts
    assert "export function seconds(value)" in scripts


@pytest.mark.parametrize("action", ["generate", "download"])
def test_both_render_buttons_validate_before_requesting(action: str) -> None:
    assert f'requestRender("{action}")' in app_source()


def test_the_download_button_saves_the_render_the_form_asked_for() -> None:
    """No second quality tier: the button sends the same parameters and saves the file
    that answers, rather than queuing a different render behind the word Download."""
    source = app_source()
    assert 'action === "download"' in source
    assert "saveVideoFile(job.video_url)" in source
    assert "body: JSON.stringify(currentParams())," in source
    assert 'const DOWNLOAD_QUERY = "?download=1";' in source
    assert "link.href = source + DOWNLOAD_QUERY;" in source


def test_only_the_apps_own_video_path_becomes_a_source_or_a_link() -> None:
    """Both the player and the download get their URL from a response, so neither accepts
    anything that does not start at the endpoint that serves cached videos."""
    source = app_source()
    assert "url.startsWith(ENDPOINTS.video)" in source
    assert "view.player.src = source;" in source
    assert "link.href = source + DOWNLOAD_QUERY;" in source


def test_the_running_state_disables_both_actions_and_offers_cancel() -> None:
    source = app_source()
    assert "view.generate.disabled = busy;" in source
    assert "view.download.disabled = busy;" in source
    assert "view.cancel.hidden = !busy;" in source
    assert "view.busy.hidden = !busy;" in source


def test_cancel_retires_the_wait_instead_of_submitting_the_form(html: str) -> None:
    """The button is a `type="button"`, and the wait checks the token it was started with, so a
    cancelled render cannot write over what the user did next."""
    cancel = re.search(r'<button[^>]*id="cancel"[^>]*>', html)
    assert cancel is not None
    assert 'type="button"' in cancel.group(0)
    assert "hidden" in cancel.group(0)
    source = app_source()
    assert "view.cancel.addEventListener(" in source
    assert "runToken += 1;" in source
    assert "if (token !== runToken) {" in source


@pytest.mark.parametrize(
    "tag", ["generate", "download", "cancel", "retry", "env-recheck", "clear-cache"]
)
def test_every_button_is_empty_and_named_by_a_locale_key(html: str, tag: str) -> None:
    """No copy in the markup, and no button that defaults to submitting the form.

    The download button is the one that carries an inner node: a decorative icon beside its
    label. The icon is aria-hidden and the only text-bearing node stays the data-i18n span,
    so applyText replacing that span's contents can never eat the icon."""
    button = re.search(rf'<button[^>]*id="{tag}"[^>]*>(.*?)</button>', html, re.DOTALL)
    assert button is not None, tag
    markup = button.group(0)
    inner = button.group(1)
    assert 'data-i18n="action.' in markup
    if tag == "download":
        assert 'aria-hidden="true"' in inner
        assert not re.sub(r"<svg.*?</svg>|<span[^>]*></span>|\s", "", inner, flags=re.DOTALL)
    else:
        assert not inner.strip(), tag
    if 'type="submit"' not in markup:
        assert 'type="button"' in markup


def test_the_settings_are_remembered_through_the_backend() -> None:
    """The design asks for the last settings; they travel to /api/settings so the
    memory lives in the data directory instead of a per-port browser storage."""
    source = app_source()
    assert 'settings: "/api/settings",' in source
    assert 'method: "PUT"' in source
    assert "saveSettings();" in source
    assert "restoreSettings();" in source


def test_the_font_dropdown_offers_bundled_and_installed_families() -> None:
    """/api/fonts is a bonus: a failure leaves the flat bundled list, a success groups
    the two kinds of family under translated <optgroup> labels."""
    source = app_source()
    assert 'fonts: "/api/fonts",' in source
    assert "fontLists = await requestJson(ENDPOINTS.fonts);" in source
    assert "fontLists = null;" in source
    assert 'document.createElement("optgroup")' in source
    assert 'group: t("option.font.group.bundled")' in source
    assert 'group: t("option.font.group.system")' in source


def test_no_browser_storage_is_touched_anywhere_in_the_interface() -> None:
    for name in ("app.js", "i18n.js"):
        source = (REPO_ROOT / "ui" / name).read_text(encoding="utf-8")
        assert not STORAGE_TOUCH.search(source), name


def test_a_remembered_value_is_used_only_if_the_options_still_allow_it() -> None:
    """The stored document is not trusted: an older version, an edited file, or a limit
    that has since moved must not push an unusable value into a render request."""
    source = app_source()
    assert "allowedValue(name, value)" in source
    assert "stored.background ?? {}" in source
    assert "background.type === GRADIENT_BACKGROUND" in source
    assert "options.hex_color_pattern" in source
    assert 'value.split("\\n").length <= limits.max_lines' in source


def test_every_hint_key_in_the_controls_is_translated(locales: Any) -> None:
    keys = set(re.findall(r'hint: "([a-z_.]+)"', controls_block()))
    assert {"hint.text", "hint.seconds", "hint.points", "hint.number"} == keys
    for name, messages in locales.items():
        for key in keys:
            assert key in messages, f"{name} is missing {key}"


@pytest.mark.parametrize("key", STATUS_KEYS)
def test_every_status_the_interface_can_show_has_a_translation(key: str, locales: Any) -> None:
    for name, messages in locales.items():
        assert key in messages, name


@pytest.mark.parametrize("key", ["action.download", "action.cancel", "action.retry"])
def test_the_new_actions_are_worded_differently_in_indonesian(key: str, locales: Any) -> None:
    """A guard against shipping English copy under the Indonesian key for a new button."""
    assert locales["id"][key] != locales["en"][key]


# --------------------------------------------------------------- accessibility (3.3)


#: Foreground and background that carry text the user has to read, in either scheme.
#: `accent-ink` on `accent` and on `accent-hover` is Generate, at rest and under the pointer;
#: `ink` on `raise` is the field label when the control it names is hovered; `danger` on
#: `danger-bg` is the icon beside an error; `danger` on `canvas` is the word for a program the
#: self-check could not find, sitting on the card it is written in.
TEXT_PAIRS = (
    ("ink", "canvas"),
    ("ink", "panel"),
    ("ink", "raise"),
    ("ink-muted", "canvas"),
    ("ink-muted", "panel"),
    ("accent", "canvas"),
    ("accent", "panel"),
    ("accent-ink", "accent"),
    ("accent-ink", "accent-hover"),
    ("ink", "danger-bg"),
    ("danger", "danger-bg"),
    ("danger", "canvas"),
)


def style_source() -> str:
    return (REPO_ROOT / "ui" / "styles.css").read_text(encoding="utf-8")


def scheme_tokens(*, dark: bool) -> dict[str, str]:
    """The color custom properties of one scheme, read from the stylesheet itself.

    Enforcing the ratio against the file rather than a list copied into the test is what makes
    this useful after the design pass: a token changed in ``styles.css`` is measured again.
    Each color token is one ``light-dark(a, b)`` pair, so both schemes come from the same
    block and can never drift apart into two edits.
    """
    block = style_source().split(":root {", 1)[1].split("\n}", 1)[0]
    pairs = re.findall(
        r"--([\w-]+):\s*light-dark\((#[0-9a-fA-F]{6}),\s*(#[0-9a-fA-F]{6})\)",
        block,
    )
    return {name: (shadow if dark else base) for name, base, shadow in pairs}


def _channel(hex_pair: str) -> float:
    value = int(hex_pair, 16) / 255
    return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def contrast(first: str, second: str) -> float:
    """The WCAG 2.x contrast ratio of two ``#RRGGBB`` colors."""
    luminances = []
    for color in (first, second):
        red, green, blue = (_channel(color[start : start + 2]) for start in (1, 3, 5))
        luminances.append(0.2126 * red + 0.7152 * green + 0.0722 * blue)
    lighter, darker = max(luminances), min(luminances)
    return (lighter + 0.05) / (darker + 0.05)


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("front,back", TEXT_PAIRS)
def test_every_text_color_pair_passes_wcag_aa(front: str, back: str, dark: bool) -> None:
    """1.4.3 asks 4.5:1 for text this small, and every pair below carries real words."""
    tokens = scheme_tokens(dark=dark)
    ratio = contrast(tokens[front], tokens[back])
    assert ratio >= 4.5, f"{front} on {back} is {ratio:.2f}:1"


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_focus_ring_is_visible_against_both_backgrounds(dark: bool) -> None:
    """The outline is the only thing that says where the keyboard is, so it is a non-text
    indicator and needs 3:1 against what it sits on (WCAG 1.4.11)."""
    tokens = scheme_tokens(dark=dark)
    for background in ("canvas", "panel"):
        ratio = contrast(tokens["accent"], tokens[background])
        assert ratio >= 3.0, f"against {background}: {ratio:.2f}:1"


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_the_edge_of_an_operable_control_is_visible(dark: bool) -> None:
    """`--boundary` draws the edge of every field, button and the player. WCAG 1.4.11 asks 3:1
    for the boundary of a user interface component, so the token is measured rather than
    eyeballed, and `--line` is left for the card edges that hold no control. `raise` counts too:
    a hovered field keeps its edge, and the dark scheme needed a lighter boundary for that."""
    tokens = scheme_tokens(dark=dark)
    for background in ("canvas", "panel", "raise"):
        ratio = contrast(tokens["boundary"], tokens[background])
        assert ratio >= 3.0, f"against {background}: {ratio:.2f}:1"


def test_the_keyboard_position_is_always_shown() -> None:
    """`:focus-visible` draws the ring only for keyboard interaction, and nothing in the
    stylesheet is allowed to take it away again."""
    css = style_source()
    rule = re.search(r":focus-visible \{([^}]*)\}", css)
    assert rule is not None
    width = re.search(r"outline: (\d+)px solid var\(--accent\)", rule.group(1))
    assert width is not None and int(width.group(1)) >= 2
    assert "outline-offset:" in rule.group(1)
    assert not re.search(r"outline:\s*(?:none|0)\s*[;!]", css)


def test_reduced_motion_stops_the_movement_the_page_adds() -> None:
    """Not only the durations: a repeating animation has to stop repeating, and scrolling has
    to stop sliding (modern-web-guidance `prefers-reduced-motion`)."""
    css = style_source()
    block = re.search(r"@media \(prefers-reduced-motion: reduce\) \{(.*?)\n\}", css, flags=re.S)
    assert block is not None
    for declaration in (
        "transition-duration",
        "animation-duration",
        "animation-iteration-count",
        "scroll-behavior",
    ):
        assert declaration in block.group(1), declaration


def test_a_finished_video_does_not_start_moving_by_itself_when_motion_is_reduced() -> None:
    """The stylesheet cannot reach the player, and a clip filling the pane is the largest
    movement on the screen, so the same query decides whether it autoplays (the design)."""
    source = app_source()
    assert 'const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";' in source
    shown = source.split("async function showVideo(url) {", 1)[1].split("\n}", 1)[0]
    assert "window.matchMedia(REDUCED_MOTION).matches" in shown
    assert 'setStatus("status.press_play");' in shown
    assert "await view.player.play();" in shown  # the ordinary path still plays inline


def test_focus_stays_in_the_actions_row_while_a_job_runs() -> None:
    """The design disables Generate during a render, and a disabled button drops focus to
    the top of the page. The row hands the caret to the control that replaced it and takes it
    back when it is idle, but never from somewhere the user has already moved to."""
    source = app_source()
    busy = source.split("function setBusy(busy) {", 1)[1].split("\n}", 1)[0]
    assert "const next = busy ? view.cancel : view.generate;" in busy
    assert "next.focus();" in busy
    assert "view.settings.contains(active)" in busy


def test_the_page_follows_the_system_color_scheme() -> None:
    """By design: respect `prefers-color-scheme`, and pin it only by attribute.

    Both schemes are the two halves of one `light-dark()` pair, so they define the same
    tokens by construction; the manual overrides switch the single `color-scheme` property
    instead of restating any color."""
    css = style_source()
    assert "color-scheme: light dark;" in css
    assert len(scheme_tokens(dark=False)) == len(scheme_tokens(dark=True)) >= len(TEXT_PAIRS)
    assert ':root[data-theme="light"] {\n  color-scheme: only light;' in css
    assert ':root[data-theme="dark"] {\n  color-scheme: only dark;' in css
    assert "@media (prefers-color-scheme: dark)" not in css, (
        "with light-dark() and the data-theme pins, a dark media block could only drift"
    )


def test_the_theme_control_offers_system_light_and_dark(html: str) -> None:
    """The header's theme select: three fixed options, each translated, labelled, and no
    option carries hard-coded copy."""
    markup = re.search(r'<div class="theme">.*?</div>', html, flags=re.S)
    assert markup is not None, "the theme control is missing from the header"
    block = markup.group(0)
    assert 'for="theme"' in block
    assert 'data-i18n="theme.label"' in block
    for value, key in (("auto", "theme.auto"), ("light", "theme.light"), ("dark", "theme.dark")):
        assert f'<option value="{value}" data-i18n="{key}"></option>' in block, value
    assert re.search(r'<div class="pickers">.*<div class="theme">', html, flags=re.S), (
        "the theme picker belongs beside the language picker"
    )
    css = style_source()
    assert ".pickers" in css
    source = app_source()
    assert 'const THEMES = ["auto", "light", "dark"];' in source
    assert "view.theme.addEventListener" in source


def test_the_choice_lands_on_the_root_element_and_is_remembered() -> None:
    """`auto` removes the attribute -- the stylesheet then follows the system -- and every
    change writes the choice into the remembered document like the other settings."""
    source = app_source()
    assert "delete document.documentElement.dataset.theme;" in source
    assert "document.documentElement.dataset.theme = choice;" in source
    assert "remember({ theme: view.theme.value });" in source
    assert "view.theme.value = openingTheme();" in source
    assert "applyTheme(view.theme.value);" in source


@pytest.mark.parametrize(("element", "live"), [("job-status", "status"), ("job-error", "alert")])
def test_the_line_that_changes_says_that_it_changes(element: str, live: str, html: str) -> None:
    """The status and the error are the only feedback for a job a user cannot see running."""
    tag = re.search(rf"<[a-z]+[^>]*id=\"{element}\"[^>]*>", html, flags=re.S)
    assert tag is not None, element
    assert f'role="{live}"' in tag.group(0)


@pytest.mark.parametrize(
    ("element", "heading"), [("player", "output-heading"), ("busy", "job-status")]
)
def test_a_control_with_no_text_of_its_own_is_named_by_one_that_has(
    element: str, heading: str, html: str
) -> None:
    """A video and a progress bar hold no words, so their accessible name comes from the text
    already on the screen beside them."""
    tag = re.search(rf"<(?:video|progress)[^>]*id=\"{element}\"[^>]*>", html, flags=re.S)
    assert tag is not None, element
    assert f'aria-labelledby="{heading}"' in tag.group(0)


def test_every_built_control_is_labelled_by_a_real_label_element() -> None:
    """`<label for>` rather than an invented `aria-label`, so the name a screen reader says is
    the name the user can see and click (WCAG 1.3.1, 3.3.2)."""
    source = app_source()
    assert "label.htmlFor = fieldId(name);" in source
    assert "wrap.append(label)" in source


# ------------------------------------------------------------------ design pass (3.4)


#: The properties whose values are rhythm rather than type: these are the ones that have to sit
#: on the 4px scale (unslop pass 1).
SPACING_PROPERTIES = (
    "margin",
    "margin-block-end",
    "padding",
    "gap",
    "block-size",
    "inline-size",
    "min-block-size",
)


def _spacing_values(css: str) -> list[tuple[str, str]]:
    """Every ``(property, value)`` pair in the file that decides spacing."""
    found = []
    for name, value in re.findall(
        rf"^\s*({'|'.join(SPACING_PROPERTIES)}):\s*([^;]+);", css, flags=re.M
    ):
        found.append((name, value.strip()))
    return found


def test_the_rhythm_is_on_one_scale() -> None:
    """4px steps, so equal things have equal sizes and nothing is nudged by a stray 4.8px. The
    three gap tokens are checked too, because most declarations read their value from them."""
    css = style_source()
    checked = 0
    for name, value in _spacing_values(css):
        for rem in re.findall(r"([\d.]+)rem", value):
            steps = float(rem) * 16 / 4
            assert steps == int(steps), f"{name}: {value} is not on the 4px scale"
            checked += 1
        for pixels in re.findall(r"([\d.]+)px", value):
            assert float(pixels) % 4 == 0, f"{name}: {value} is not on the 4px scale"
            checked += 1
    for name, rem in re.findall(r"--gap-(\w+):\s*([\d.]+)rem;", css):
        steps = float(rem) * 16 / 4
        assert steps == int(steps), f"--gap-{name} is not on the 4px scale"
        checked += 1
    assert checked > 20, f"only {checked} spacing values were measured"


def test_the_section_labels_are_words_and_not_shouting() -> None:
    """Sentence case, normal tracking: the words are already short and a screen reader still has
    to read them out (unslop pass 5, WCAG 3.3.2 aside)."""
    css = style_source()
    assert "text-transform" not in css
    assert "letter-spacing" not in css


def test_the_hierarchy_does_not_come_from_bold() -> None:
    """Three weights would be a decision; 550, 650 and 700 were three accidents."""
    weights = {int(value) for value in re.findall(r"font-weight:\s*(\d+)", style_source())}
    assert weights and all(400 <= weight <= 600 for weight in weights), weights


def test_the_error_mark_is_an_icon_and_not_a_letter(html: str) -> None:
    """The "!" the stylesheet used to write is decoration no assistive technology can name, and
    CSS text is not a translation (the design)."""
    css = style_source()
    assert 'content: "' not in css
    assert "content:'" not in css
    icon = re.search(r"<svg[^>]*class=.icon.[^>]*>", html, flags=re.S)
    assert icon is not None
    assert 'aria-hidden="true"' in icon.group(0)
    assert 'stroke-width="1.5"' in icon.group(0)


def test_the_pointer_gets_an_answer_and_the_keyboard_keeps_its_own() -> None:
    """A hover and a press state exist, and the only motion the page adds is a color or surface
    step: no `transition: all`, no animated layout property."""
    css = style_source()
    assert re.search(r":hover \{|,?\s*:hover", css)
    assert ":active" in css
    for declaration in re.findall(r"transition:\s*([^;]+);", css):
        assert "all" not in declaration, declaration


def test_one_accent_marks_one_action() -> None:
    """Generate is the only filled button on the screen, so the second action of the form has to
    live in the neutral ramp (unslop pass 2)."""
    css = style_source()
    secondary = css.split("button.secondary {", 1)[1].split("}", 1)[0]
    assert "var(--accent)" not in secondary


def test_the_frame_shows_the_values_the_render_will_get(html: str) -> None:
    """The preview pane is the video's own canvas: the two colors and the shape that go into the
    request, not a picture of an idea of them, and not a sentence about a place."""
    source = app_source()
    css = style_source()
    for hook in ('"--preview-background"', '"--preview-color"', '"--preview-ratio"'):
        assert hook in source, hook
    assert 'view.frameText.textContent = valueOf("text");' in source
    for use in (
        "background: var(--preview-background)",
        "color: var(--preview-color)",
        "aspect-ratio: var(--preview-ratio)",
    ):
        assert use in css, use
    frame = re.search(r'<div class="frame"[^>]*>', html)
    assert frame is not None and 'aria-hidden="true"' in frame.group(0)
    # The text inside it is written by the script, so the markup still carries no copy.
    assert 'id="preview-frame-text"></p>' in html


def test_the_frame_text_scales_with_the_frame_and_stays_clamped() -> None:
    """The line grows the way the render grows it, and the clamp keeps three lines of the
    longest text the form allows inside the box (WCAG 1.4.10, 1.4.4)."""
    css = style_source()
    block = css.split(".frame-text {", 1)[1].split("}", 1)[0]
    clamp = re.search(r"font-size: clamp\(([^)]*)\)", block)
    assert clamp is not None
    low, high = (
        float(re.findall(r"[\d.]+(?=rem)", clamp.group(1))[0]),
        float(re.findall(r"[\d.]+(?=rem)", clamp.group(1))[-1]),
    )
    assert high / low <= 2.5, "the zoom ceiling in the modern-web-guidance typography guide"
    assert "container-type: inline-size" in css
    assert "-webkit-line-clamp: 3" in block
    # The line breaks the renderer receives are the breaks the slate shows.
    assert "white-space: pre-line" in block


def test_a_short_string_does_not_end_in_a_period(locales: Any) -> None:
    """Labels, buttons and captions lose the full stop; a string that is two sentences keeps them,
    because then it is a paragraph and not a label (unslop pass 4)."""
    for name, messages in locales.items():
        for key, value in messages.items():
            if value.endswith(".") and ". " not in value.removesuffix("."):
                raise AssertionError(f"{name}:{key} = {value!r}")
            assert "!" not in value, f"{name}:{key}"


def test_the_empty_state_holds_no_sentence_about_the_place(locales: Any) -> None:
    """The frame replaced `Your video appears here once it has rendered.`: the slate says it, and
    the line under it carries the real numbers instead."""
    for name, messages in locales.items():
        assert "player.empty" not in messages, name
    source = app_source()
    assert "playerEmpty" not in source
    assert "view.frame.hidden = true;" in source


# ------------------------------------------------------------------ served contract


def test_the_served_page_is_the_one_the_scripts_and_styles_are_written_for(app: Any) -> None:
    """The bytes the browser receives are the bytes in the repository, not a stale copy."""
    for url_path, (relative, _) in webui.RESOURCES.items():
        status, _, body = asgi_request(app, url_path)
        assert status == 200, url_path
        assert body == (REPO_ROOT / "ui" / relative).read_bytes()


def test_the_form_posts_to_the_render_endpoint(app: Any, html: str) -> None:
    """Without JavaScript the page still asks the endpoint that exists, not a made-up one."""
    action = re.search(r'<form[^>]*action="([^"]+)"', html)
    method = re.search(r'<form[^>]*method="([^"]+)"', html)
    assert action is not None and method is not None
    assert action.group(1) == "/api/render"
    assert method.group(1).lower() == "post"
    status, _, _ = asgi_request(app, "/api/render", method="POST")
    assert status == 422  # an empty POST body is not JSON, and says so with a stable code


def test_font_names_are_never_treated_as_copy(locales: Any) -> None:
    """By design: the font list is data from the API, so no locale file repeats it."""
    for name, messages in locales.items():
        assert not any(font in key for key in messages for font in FONTS), name
        assert not any(value in FONTS for value in messages.values()), name


def test_the_player_is_sized_from_the_chosen_resolution() -> None:
    """The renderer's sizes, not a literal in the markup, decide the player's size, and the
    options payload is the only source the selects can read them from."""
    source = (REPO_ROOT / "ui" / "app.js").read_text(encoding="utf-8")
    assert "view.player.width = shape.width;" in source
    assert "view.player.height = shape.height;" in source
    payload = api_main.options_payload()
    sizes = {entry["id"]: (entry["width"], entry["height"]) for entry in payload["resolutions"]}
    assert sizes["480p"] == (854, 480)
    assert sizes["2160p"] == (3840, 2160)
    assert payload["frame_rates"] == list(FRAME_RATES)
    assert set(sizes) == set(RESOLUTIONS)


# ------------------------------------------------------------------ presets (4.3)


def presets_source() -> str:
    return (REPO_ROOT / "ui" / "presets.json").read_text(encoding="utf-8")


def preset_ids() -> list[str]:
    entries = json.loads(presets_source())["presets"]
    return [str(entry["id"]) for entry in entries]


def test_the_backend_serves_the_preset_documents(app: Any) -> None:
    """The picker reads a plain repo file, so the table has to carry it."""
    assert "/presets.json" in webui.RESOURCES
    status, headers, _ = asgi_request(app, "/presets.json")
    assert status == 200
    assert headers["content-type"] == "application/json; charset=utf-8"


@pytest.mark.parametrize("preset_id", preset_ids())
def test_every_preset_has_a_label_in_both_locales(preset_id: str, locales: Any) -> None:
    for name, messages in locales.items():
        key = f"option.preset.{preset_id}"
        assert key in messages, f"{name}:{preset_id}"
        assert messages[key].strip(), f"{name}:{preset_id}"


def test_the_preset_picker_offers_custom_first() -> None:
    """An empty value the form rests on when the fields no longer match any style."""
    english = json.loads((REPO_ROOT / "ui" / "locales" / "en.json").read_text("utf-8"))
    assert "option.preset.none" in english
    source = app_source()
    assert 'custom.value = "";' in source
    assert 't("option.preset.none")' in source


def test_the_preset_picker_is_built_and_the_values_land_through_the_validator() -> None:
    """A preset is applied field by field under the same `/api/options` rules a remembered
    setting passes, so the picker cannot push an unusable value into a render request."""
    source = app_source()
    assert "return row.build();" in source
    assert '{ fields: ["preset"], build: buildPresetField }' in source
    apply_body = source.split("function applyPresetParams(params) {", 1)[1].split("\n}", 1)[0]
    assert "allowedValue(name, value)" in apply_body
    assert "presetFormValues(preset.params)" in source
    assert "PRESETS_ENDPOINT" in source


def test_the_preset_picker_applies_on_the_first_input_event() -> None:
    """A native selection commits with ``input`` before ``change``. Listening only to
    ``change`` let the form-level refresh reset the picker back to "Custom" before the
    preset ever applied, so the picker must take the earlier event."""
    source = app_source()
    body = source.split("function buildPresetField()", 1)[1].split("\n}", 1)[0]
    assert 'select.addEventListener("input"' in body
    assert 'addEventListener("change"' not in body


def test_the_picker_returns_to_custom_after_a_manual_edit() -> None:
    source = app_source()
    assert 'view.fields.addEventListener("input", refreshPresetSelection);' in source
    assert 'select.addEventListener("input", () => {' in source
    assert "applyPresetParams(preset.params);" in source


def test_a_preset_still_matches_after_the_color_box_lowercases_its_hex() -> None:
    """A native color input reports `#ffffff` for a preset's `#FFFFFF`, and the two are one
    color: an exact comparison would drop the picker to "Custom" the instant it was used."""
    body = app_source().split("function matchesPreset(preset) {", 1)[1].split("\n}", 1)[0]
    assert "valueOf(name).toLowerCase() === String(allowed).toLowerCase()" in body


# ------------------------------------------------------------------ localization (3.5)


#: Backend files that put a code into a the documented error object. The set is read out of
#: these sources rather than copied into a test, so a new code arrives in the locale files
#: because the suite noticed, not because the next person remembered.
ERROR_SOURCES = (
    Path("backend/app/models.py"),
    Path("backend/app/main.py"),
    Path("backend/app/cache.py"),
    Path("backend/app/videos.py"),
    Path("backend/app/render.py"),
    Path("backend/app/jobs.py"),
    Path("backend/app/security.py"),
    Path("backend/app/webui.py"),
    Path("backend/app/settings.py"),
)

#: The codes `app.js` invents for a failure that never reached the backend, and the fallback key
#: `errorText` reads when no translation exists; neither is a code the backend can raise.
UI_ONLY_CODES = frozenset({"unreachable", "unexpected", "http"})

#: The fields of the API schema, spelled as the UI names them: the two background
#: controls the form shows for the one `background` object.
TRANSLATED_FIELDS = (
    "text",
    "animation",
    "animation_duration",
    "hold_duration",
    "font",
    "font_size",
    "text_color",
    "outline_color",
    "outline_width",
    "background",
    "background_type",
    "resolution",
    "fps",
)

#: The fields whose value must land inside a range, so only these can answer `_out_of_range`.
NUMERIC_RANGE_FIELDS = tuple(NUMERIC_RANGES)

#: Codes :func:`backend.app.models._derived_error` builds from a field name plus a suffix, so no
#: source file holds them as literals. They are spelled out here instead, and
#: `test_the_translated_field_names_are_the_schema` proves each name is still a real field: rename
#: one and the stale code surfaces there rather than as an untranslated sentence on screen. Only a
#: range-checked field can arrive with `_out_of_range`; `_invalid` is derived from any field the
#: input gets wrong.
DERIVED_CODES = frozenset(
    f"{field}{suffix}"
    for field in TRANSLATED_FIELDS
    for suffix in (
        ("_invalid", "_out_of_range") if field in NUMERIC_RANGE_FIELDS else ("_invalid",)
    )
)


def load_locales() -> dict[str, dict[str, str]]:
    return {
        name: json.loads((REPO_ROOT / "ui" / "locales" / f"{name}.json").read_text("utf-8"))
        for name in ("en", "id")
    }


def backend_error_codes() -> set[str]:
    """Every code literal the backend can answer with."""
    custom = re.search(
        r"_CUSTOM_CODES = frozenset\(\s*\n?\s*\{(.*?)\}\s*\)",
        (REPO_ROOT / "backend" / "app" / "models.py").read_text("utf-8"),
        flags=re.S,
    )
    assert custom is not None, "the custom code list moved in models.py"
    codes = set(re.findall(r'"([a-z_]+)"', custom.group(1)))
    patterns = (
        r'\bcode="([a-z_]+)"',
        r'"code": "([a-z_]+)"',
        r"error_object\(\s*\"([a-z_]+)\"",
        r"_error_response\(\s*\d+,\s*\"([a-z_]+)\"",
        r"_error\(\s*\d+,\s*\"([a-z_]+)\"",
        r"CacheError\(\s*\"([a-z_]+)\"",
        r"VideoError\(\s*\"([a-z_]+)\"",
        r"RenderError\(\s*\"([a-z_]+)\"",
        r"RenderParamsError\(\s*\"([a-z_]+)\"",
        r"SettingsError\(\s*\"([a-z_]+)\"",
        r"_fail\(\s*job,\s*\"([a-z_]+)\"",
        r"_failure\(\s*destination_dir,\s*stem,\s*outcome\.output,\s*\"([a-z_]+)\"",
    )
    for relative in ERROR_SOURCES:
        source = (REPO_ROOT / relative).read_text("utf-8")
        for pattern in patterns:
            codes |= set(re.findall(pattern, source, flags=re.S))
    return codes


def run_i18n_in_node(tmp_path: Path, body: str) -> str:
    """Run a snippet against the real `ui/i18n.js` in the engine the page's module system runs in.

    The bytes are the shipped file's, copied verbatim under a `.mjs` name: that is how Node is
    told it is a module, the same job the page does with `<script type="module">`. Without the
    extension Node reads any `package.json` above the file, and a repository root that happens to
    carry one would silently turn the check into a CommonJS load. The snippet imports its own
    names, so nothing collides.
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed, so the language rules cannot be executed here")
    shipped = REPO_ROOT / "ui" / "i18n.js"
    copy = tmp_path / "i18n.mjs"
    copy.write_bytes(shipped.read_bytes())
    module = "file:///" + copy.as_posix()
    names = (
        "DEFAULT_LOCALE, LOCALE_FILES, NATIVE_NAMES, errorText, loadLocale, locale, "
        "lookup, pickLocale, systemLanguages, t"
    )
    imports = (
        "import assert from 'node:assert';\n" + f"const {{ {names} }} = await import({module!r});\n"
    )
    script = tmp_path / "check.mjs"
    script.write_text(imports + body, encoding="utf-8")
    environment = {**os.environ, "MTS_UI_DIR": (REPO_ROOT / "ui").as_posix()}
    result = subprocess.run(
        [node, str(script)],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )
    assert result.returncode == 0, f"node said: {result.stderr}"
    return result.stdout


#: Node 21 and later ship a read-only `navigator` of their own, so the stubs are defined over it
#: rather than assigned; a browser has no such property and the module only reads what is there.
#: The fetch stub is the file:// stand-in for the origin FastAPI serves the page and the locale
#: files from, so a snippet loads the same bytes the browser would.
I18N_STUB = """
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
const UI = process.env.MTS_UI_DIR;
const slot = (value) => ({ value, writable: true, configurable: true });
const stub = (values) => Object.defineProperties(
  globalThis,
  Object.fromEntries(Object.entries(values).map(([name, value]) => [name, slot(value)]))
);
const send = (path) => ({ ok: true, json: async () => JSON.parse(readFileSync(path, 'utf8')) });
stub({
  window: {},
  document: { documentElement: {} },
  navigator: { languages: ["en-US"] },
  fetch: async (url) => {
    const file = url.replace('/locales/', '');
    const path = `${UI}/locales/${file}`;
    if (!['en.json', 'id.json'].includes(file)) {
      throw new TypeError(`not served: ${url}`);
    }
    return send(path);
  },
});
"""

#: The language rules of the design, executed rather than asserted about.
I18N_LANGUAGE_CHECKS = (
    I18N_STUB
    + """
const idTags = ["id-ID", "id", "id-ID-u-ca-gregory-nu-latn", "in-ID", "zh-CN", "en-US"];
assert.deepEqual(
  idTags.map((tag) => pickLocale([tag])),
  ["id", "id", "id", "id", "en", "en"],
  "the language subtag decides, not the whole tag"
);
assert.deepEqual(pickLocale(["zh-CN", "id-ID"]), "id", "any tag in the list may carry it");
const nothing = "a machine that reports nothing is not Indonesian";
assert.equal(pickLocale([]), DEFAULT_LOCALE, nothing);
const letters = "a tag must be the language, not start with its letters";
assert.equal(pickLocale(["idiomatic"]), "en", letters);
const cased = "the check does not depend on the browser's lowercasing";
assert.equal(pickLocale(["EN"]), "en", cased);
stub({ window: { mtsSystemLanguages: ["id-ID"] } });
stub({ navigator: { languages: ["en-US"], language: "en-US" } });
assert.deepEqual(systemLanguages(), ["id-ID"], "the Electron bridge wins when it is there");
stub({ window: {} });
assert.deepEqual(systemLanguages(), ["en-US"], "navigator.languages is the browser path");
stub({ navigator: { languages: [], language: "de-DE" } });
assert.deepEqual(systemLanguages(), ["de-DE"], "navigator.language is the older fallback");
stub({ navigator: {} });
assert.deepEqual(systemLanguages(), [], "a host that reports nothing is handled");
assert.equal(LOCALE_FILES.id, "/locales/id.json");
assert.deepEqual(Object.keys(NATIVE_NAMES), ["en", "id"]);
stub({ navigator: { languages: ["en-US"] } });
await loadLocale("en");
assert.equal(pickLocale(systemLanguages()), "en");
assert.equal(document.documentElement.lang, "en");
await loadLocale("id");
assert.equal(locale(), "id", "the Indonesian file loads through the same path the page uses");
assert.equal(document.documentElement.lang, "id");
assert.equal(t("settings.heading"), "Pengaturan");
assert.equal(lookup("settings.heading"), "Pengaturan");
await loadLocale("en");
assert.equal(lookup("settings.heading"), "Settings", "a switch back reloads the other file");
console.log("language rules ok");
"""
)


def test_the_language_rules_run_in_the_browsers_own_engine(tmp_path: Path) -> None:
    """Node executes the same ES module the page imports, over stubbed `navigator` objects."""
    out = run_i18n_in_node(tmp_path, I18N_LANGUAGE_CHECKS)
    assert out.strip().endswith("language rules ok")


#: The three rungs of the design: the code's translation, its numbers, then the English
#: message the backend sent.
I18N_ERROR_CHECKS = (
    I18N_STUB
    + """
await loadLocale("en");
const cases = [
  [errorText({ code: "text_too_long", params: { max: 100, got: 137 } }), "137 characters"],
  [errorText({ code: "http_418", params: { status: 418 } }), "HTTP 418"],
  [errorText({ code: "never_seen_in_any_locale", params: {}, message: "the raw fallback" }),
   "the raw fallback"],
];
const failed = cases.filter(([text, expected]) => !text.includes(expected));
assert.deepEqual(failed, [], JSON.stringify(cases));
const indonesian = JSON.parse(readFileSync(`${UI}/locales/id.json`, 'utf8'));
await loadLocale("id");
assert.equal(locale(), "id");
assert.equal(errorText({ code: "job_not_found", params: {} }), indonesian["error.job_not_found"]);
const english = "instead of a result";
const status = errorText({ code: "http_503", params: { status: 503 } });
assert.ok(!status.includes(english), status);
assert.ok(status.includes("Kodanya HTTP 503"), status);
const grouped = errorText({ code: "text_too_long", params: { max: 100, got: 1234 } });
assert.ok(grouped.includes("1.234"), grouped);
console.log("error copy ok");
"""
)


def test_the_error_copy_prefers_the_code_and_keeps_the_fallback(tmp_path: Path) -> None:
    """The translation of a `code` wins; an unknown code falls back to the English `message`."""
    out = run_i18n_in_node(tmp_path, I18N_ERROR_CHECKS)
    assert out.strip().endswith("error copy ok")


def test_every_backend_error_code_is_translated_in_both_locales(
    locales: dict[str, dict[str, str]],
) -> None:
    """the error codes are translated, all of them, in both languages."""
    codes = backend_error_codes() | DERIVED_CODES
    assert len(codes) >= 30, f"only {len(codes)} codes were found; the extraction has rotted"
    for name, messages in locales.items():
        missing = sorted(code for code in codes if f"error.{code}" not in messages)
        assert not missing, f"{name} is missing {missing}"


def test_the_translated_field_names_are_the_schema() -> None:
    """A derived code is only worth translating while the field it names exists.

    The UI's two background controls edit the one `background` object, so `background_type` is the
    exception the schema does not carry; every other name has to be a real field.
    """
    fields = set(RenderParams.model_fields) | {"background_type"}
    assert set(TRANSLATED_FIELDS) <= fields, sorted(set(TRANSLATED_FIELDS) - fields)


def test_no_locale_translates_a_code_that_no_longer_exists(
    locales: dict[str, dict[str, str]],
) -> None:
    """The other direction: retired copy reads as live wording and hides a removed code."""
    for name, messages in locales.items():
        error_keys = {
            key.removeprefix("error.")
            for key in messages
            if key.startswith("error.") and key != "error.unexpected"
        }
        stray = sorted(error_keys - backend_error_codes() - DERIVED_CODES - UI_ONLY_CODES)
        assert not stray, f"{name} translates codes nothing raises: {stray}"


def test_the_parity_rule_fails_for_a_key_present_in_only_one_file() -> None:
    """The i18n acceptance rule, demonstrated: one key in one file, and the rule is red.

    `test_the_two_locale_files_hold_the_same_keys` is the rule; this shows the rule bites, by
    re-running its assertion on a copy with one key removed.
    """
    messages = load_locales()
    for dropped in ("error.text_too_long", "language.label"):
        assert dropped in messages["en"], dropped
        short = {key: value for key, value in messages["en"].items() if key != dropped}
        with pytest.raises(AssertionError):
            assert set(short) == set(messages["id"])


def test_both_locale_files_use_the_same_placeholders(locales: dict[str, dict[str, str]]) -> None:
    """A `{max}` in one file only shows a literal brace to the other language."""
    holder = re.compile(r"\{(\w+)\}")
    for key, english in locales["en"].items():
        assert key in locales["id"], key
        assert set(holder.findall(english)) == set(holder.findall(locales["id"][key])), key


@pytest.mark.parametrize(
    "key",
    ["language.label", "error.text_too_long", "error.params_not_json", "error.http"],
)
def test_the_new_copy_is_actually_indonesian(key: str, locales: dict[str, dict[str, str]]) -> None:
    """A guard for the strings this task adds, so `id` is not the English file under a new name."""
    assert locales["id"][key] != locales["en"][key], key


def test_the_indonesian_file_keeps_indonesian_spelling(locales: dict[str, dict[str, str]]) -> None:
    """Everyday words are translated; "render" stays the borrowed verb of the trade."""
    english_words = ("color", "favorite", "your video", "settings", "cancel", "language")
    for key, value in locales["id"].items():
        for word in english_words:
            assert word.lower() not in value.lower(), f"id:{key} = {value!r}"


#: Shapes found in the Indonesian file during the owner review of the copy. Each one is
#: grammatical and wrong: it is the English sentence's skeleton wearing Indonesian words, so the
#: reader hears the translation instead of the instruction.
INDONESIAN_CALQUES = (
    "tiba sebagai",
    "tidak lagi ada",
    "disajikan",
    "Permintaan itu meminta",
    "Ambil salah satu",
    "Memutar salinan",
    "Antrean render sedang",
    "Teks memiliki",
    "karakter kontrol",
)


def test_the_indonesian_copy_avoids_those_calques(
    locales: dict[str, dict[str, str]],
) -> None:
    """The wording pass stays a rule, not a memory: a retranslated line in the same shape is red."""
    for key, value in locales["id"].items():
        for shape in INDONESIAN_CALQUES:
            assert shape not in value, f"id:{key} = {value!r}"


def test_the_language_picker_is_an_option_list_with_a_label(html: str) -> None:
    """By design: a switcher the keyboard reaches and a screen reader can name."""
    select = re.search(r'<select[^>]*id="language"[^>]*></select>', html)
    assert select is not None
    assert 'data-i18n-title="language.title"' in select.group(0)
    label = re.search(r'<label[^>]*for="language"[^>]*data-i18n="language\.label"', html)
    assert label is not None


def test_the_picker_carries_a_flag_of_the_language_on_screen(html: str) -> None:
    """emoji flags do not render on Windows, so the two drawings are inline SVG
    marked decorative, and `app.js` shows only the one matching the locale on screen."""
    wrapper = re.search(r'<span[^>]*id="language-flag"[^>]*aria-hidden="true">', html)
    assert wrapper is not None
    for code in ("en", "id"):
        assert re.search(rf'<svg[^>]*data-locale="{code}"[^>]*hidden', html), code
    source = app_source()
    assert "function paintLanguageFlag()" in source
    assert "flag.dataset.locale !== locale()" in source


def test_the_picker_names_each_language_in_its_own_words(
    locales: dict[str, dict[str, str]],
) -> None:
    """A picker whose options are translated cannot be read by the person switching to read it, so
    the names live in `i18n.js` and no locale file carries them (the design)."""
    source = (REPO_ROOT / "ui" / "i18n.js").read_text("utf-8")
    assert "export const NATIVE_NAMES = {" in source
    assert 'id: "Bahasa Indonesia"' in source
    for name, messages in locales.items():
        for key, value in messages.items():
            assert "Bahasa Indonesia" not in value, f"{name}:{key}"
            assert value.strip() != "English", f"{name}:{key}"


def test_the_chosen_language_is_remembered_and_shown_as_the_truth() -> None:
    """The override survives a reload, and the select reports the locale on screen, which may have
    been decided by the system rather than by the user."""
    source = app_source()
    assert "remember({ locale: requested });" in source
    assert 'typeof remembered?.locale === "string"' in source
    assert "await loadRemembered();" in source
    assert "select.value = locale();" in source


def test_switching_language_rebuilds_the_form_and_keeps_the_values() -> None:
    """A label, an option and an `Intl` hint are all made when the form is built, so the switch
    rebuilds the form and carries the user's values across it."""
    body = app_source().split("async function switchLocale(requested) {", 1)[1].split("\n}", 1)[0]
    for step in (
        "await loadLocale(requested);",
        "applyText(document);",
        "applyDocumentTitle(options.app.name);",
        "buildForm();",
        "applyFormValues(values);",
        "syncSliders();",
        "paintPreview();",
        "sizePlayer();",
    ):
        assert step in body, step
    assert "const values = currentFormValues();" in body


def test_the_lines_that_are_already_visible_get_said_again() -> None:
    """The status under a running render and an error on screen must not stay in the old
    language, and a new error replaces the remembered one.

    A failed render shows both lines at once, so the screenshot pass found the first version of
    this wrong: re-saying the status only when there was no error left the status in Indonesian
    under an English interface.
    """
    source = app_source()
    assert "lastStatusKey = key;" in source
    assert "lastStatusParams = params ?? null;" in source
    assert "lastError = api;" in source
    hide = source.split("function hideError() {", 1)[1].split("\n}", 1)[0]
    assert "lastError = null;" in hide
    switch = source.split("async function switchLocale(requested) {", 1)[1].split("\n}", 1)[0]
    respeak = "if (lastStatusKey !== null) {\n    setStatus(lastStatusKey, lastStatusParams);\n  }"
    assert respeak in switch
    assert (
        "if (lastError !== null) {\n    view.errorText.textContent = errorText(lastError);\n  }"
        in switch
    )
    assert "else if" not in switch


def test_an_http_status_without_an_error_object_shares_one_line() -> None:
    """A response with no JSON error body has no stable code, so one translated line carries the
    status number instead of inventing a key per code."""
    source = (REPO_ROOT / "ui" / "i18n.js").read_text("utf-8")
    assert 'startsWith("http")' in source
    assert 'lookup("error.http")' in source
    assert "code: `http_${response.status}`" in app_source()


def test_the_language_row_cannot_clip_indonesian() -> None:
    """Section 8 of the design asks the layout to tolerate the longer language. The picker is a
    shrinkable flex item and nothing in its row fixes a width or hides what overflows, so
    "Basa Inggris" and the Indonesian label both fit the way the English copy does."""
    css = style_source()
    header = css.split(".masthead {", 1)[1].split("}", 1)[0]
    pickers = css.split(".pickers {", 1)[1].split("}", 1)[0]
    row = css.split(".language,\n.theme {", 1)[1].split("}", 1)[0]
    select = css.split(".language select,\n.theme select {", 1)[1].split("}", 1)[0]
    assert "flex-wrap: wrap" in header
    assert "flex-wrap: wrap" in pickers, "the theme picker must wrap, not push the row out"
    for block, name in ((row, ".language/.theme"), (select, "the picker selects")):
        for forbidden in ("max-inline-size", "overflow: hidden", "text-overflow"):
            assert forbidden not in block, f"{name}: {forbidden}"


def test_the_boot_decides_the_language_before_the_first_paint() -> None:
    """No English flash: the locale is chosen and loaded before any text reaches the screen, and
    the override is read after the options arrive, since it lives under the app's own slug."""
    body = app_source().split("async function boot() {", 1)[1].split("\nboot();", 1)[0]
    assert body.count("openingLocale()") == 1
    assert body.index("await requestJson(ENDPOINTS.options);") < body.index("openingLocale()")
    assert body.index("openingLocale()") < body.rindex("applyText(document);")
    # The failure path still needs a locale before it can say anything, and it says it in English,
    # since the only thing that answers in that path is the code of the failed request itself.
    assert body.index("await tryLocale(DEFAULT_LOCALE);") < body.index("showError(failure);")


# ----------------------------------------------------------- start-up self-check (6.4)


def test_the_self_check_panel_is_closed_until_the_app_answers(html: str) -> None:
    """The markup claims no status of its own: the section starts `hidden`, is named by its own
    heading, and only the script opens it, from an answer it actually received."""
    panel = re.search(r"<section[^>]*id=\"env-check\"[^>]*>", html, flags=re.S)
    assert panel is not None, "env-check"
    markup = panel.group(0)
    assert "hidden" in markup
    assert 'aria-labelledby="env-check-heading"' in markup
    heading = re.search(r"<h3[^>]*id=\"env-check-heading\"[^>]*>", html, flags=re.S)
    assert heading is not None
    assert 'data-i18n="check.heading"' in heading.group(0)


def test_the_error_callout_sits_outside_the_form(html: str) -> None:
    """The form is hidden until `/api/options` answers, so a callout inside it cannot show the one
    sentence a start-up failure has: that path ends with the error and never opens the form. The
    self-check panel sits there too, for the same reason."""
    form = html.index('<form id="settings"')
    assert html.index('id="job-error"') < form
    assert html.index('id="env-check"') < form


def test_the_page_keeps_one_polite_line_and_one_alert(html: str) -> None:
    """A recheck announces through the status line the render already uses. A third live region
    would have a screen reader talk over the rows the user is reading, and a panel that changes on
    a timer is exactly the interstitial state the guidance says not to announce."""
    assert html.count('role="status"') == 1
    assert html.count('role="alert"') == 1
    assert "aria-live" not in html


def test_the_check_rows_are_the_fields_the_health_endpoint_answers_with(
    app: Any, locales: dict[str, dict[str, str]]
) -> None:
    """One row is one version field of the status payload, spelled as the backend spells
    it. Rename `ffmpeg_version` there and this is red, instead of the panel quietly reading a
    missing key as "Not found" on a machine that has FFmpeg installed."""
    source = app_source()
    table = source.split("const CHECK_COMPONENTS = [", 1)[1].split("\n];", 1)[0]
    fields = set(re.findall(r'version: "(\w+)"', table))
    labels = set(re.findall(r'label: "([\w.]+)"', table))
    assert fields == {"python_version", "manim_version", "ffmpeg_version"}
    assert labels == {f"check.component.{name}" for name in ("python", "manim", "ffmpeg")}
    status, _, body = asgi_request(app, "/api/health")
    assert status == 200
    payload = json.loads(body)
    assert fields <= set(payload), sorted(fields - set(payload))
    for name, messages in locales.items():
        for label in labels:
            assert label in messages, f"{name}:{label}"


def test_a_component_that_was_not_found_is_named_and_not_guessed_around() -> None:
    """The row a degraded payload leaves empty shows the word for missing, in red, rather than a
    version the script invented or the name of a path: that word is the whole point of saying a
    missing component clearly, and only the payload decides it."""
    row = app_source().split("function checkRow(component) {", 1)[1].split("\n}", 1)[0]
    assert "health?.[component.version] ?? null" in row
    assert 'found === null ? t("check.missing") : String(found)' in row
    assert 'value.className = found === null ? "check-value is-missing" : "check-value";' in row
    assert "name.textContent = t(component.label);" in row


def test_the_row_names_the_program_and_the_note_only_states_the_consequence(
    locales: dict[str, dict[str, str]],
) -> None:
    """The row is the thing that says which program is missing, and the sentence under the list is
    the translation of the code the backend answered with -- which already names that program in
    both languages. Prefixing it with the name again would have the panel read itself out twice,
    so nothing here maps a code onto a second label (by design)."""
    source = app_source()
    assert "CHECK_PROBLEM" not in source
    body = source.split("function renderCheck() {", 1)[1].split("\n}", 1)[0]
    assert "errorText(problem)" in body
    assert "view.checkNote.hidden = problem === null || problem === undefined;" in body
    assert {"manim_missing", "ffmpeg_missing"} <= backend_error_codes()
    for name, messages in locales.items():
        for code, program in (("manim_missing", "Manim"), ("ffmpeg_missing", "FFmpeg")):
            assert program in messages[f"error.{code}"], f"{name}:{code}"


def test_the_self_check_never_delays_the_first_paint() -> None:
    """The panel is a report, not a gate: the form is revealed on the options the user already
    waited for, and nothing awaits the health answer, so a slow probe cannot hold up the page and
    an absent one cannot leave it blank."""
    body = app_source().split("async function boot() {", 1)[1].split("\nboot();", 1)[0]
    assert body.count("loadEnvironment();") == 1
    assert "await loadEnvironment();" not in body
    assert body.index("view.settings.hidden = false;") < body.index("loadEnvironment();")


def test_the_recheck_asks_the_backend_again_and_says_the_answer_out_loud() -> None:
    """`/api/health` probes the machine per request, so a program installed after start-up really
    can be found without reopening the app. The outcome lands on the polite line, and the button is
    held down while the request is in flight so a double press cannot overlap two answers."""
    source = app_source()
    body = source.split("function recheckEnvironment() {", 1)[1].split("\n}", 1)[0]
    assert "view.checkButton.disabled = true;" in body
    assert "loadEnvironment().finally(() => {" in body
    assert "view.checkButton.disabled = false;" in body
    assert 'setStatus("status.check_unreachable");' in body
    assert 'setStatus(health.error ? "status.check_missing" : "status.check_ok");' in body
    assert 'view.checkButton.addEventListener("click", recheckEnvironment);' in source


def test_switching_language_says_the_rows_again_in_the_new_one() -> None:
    """The list is built by the script, so `applyText` cannot reach it: the switch re-renders the
    panel from the payload it holds, the same way it rebuilds the form."""
    switch = app_source().split("async function switchLocale(requested) {", 1)[1].split("\n}", 1)[0]
    assert "if (health !== null) {\n    renderCheck();\n  }" in switch
    assert "else if" not in switch


@pytest.mark.parametrize("key", ["check.heading", "check.explainer", "check.missing"])
def test_the_new_self_check_copy_is_actually_indonesian(
    key: str, locales: dict[str, dict[str, str]]
) -> None:
    """The i18n guard for new strings, applied to the ones this change adds."""
    assert locales["id"][key] != locales["en"][key], key


def test_the_program_names_are_not_translated(locales: dict[str, dict[str, str]]) -> None:
    """Python, Manim and FFmpeg are the names of the programs, not copy. A reader who has to
    install one looks for that spelling in the terminal, so neither file renames it (the design
    section 8 keeps the surrounding sentences translated, which the test above holds)."""
    for name, messages in locales.items():
        assert messages["check.component.python"] == "Python", name
        assert messages["check.component.manim"] == "Manim", name
        assert messages["check.component.ffmpeg"] == "FFmpeg", name


def test_the_check_card_is_a_sunken_report_and_not_another_field_group() -> None:
    """The panel holds facts the app measured, so it sits inside one rule on the canvas surface
    and takes no accent: Generate stays the only filled control on the screen, and the only red in
    the card is the program that is missing (unslop pass 2, WCAG 1.4.1 aside)."""
    css = style_source()
    card = css.split(".check {", 1)[1].split("}", 1)[0]
    assert "var(--canvas)" in card
    assert "border: 1px solid var(--line)" in card
    assert "var(--accent)" not in card
    missing = css.split(".check-value.is-missing {", 1)[1].split("}", 1)[0]
    assert "var(--danger)" in missing
    row = css.split(".check-row {", 1)[1].split("}", 1)[0]
    assert "color:" not in row, "the rows take the ink of the page, not a color of their own"
    for block in (card, missing, css.split(".check-note {", 1)[1].split("}", 1)[0]):
        assert "box-shadow" not in block


# ---------------------------------------------------------------- the storage card (6.5)


def test_the_storage_card_holds_one_action_under_its_own_heading(html: str) -> None:
    """The privacy rule asks the interface to state what it keeps and offer one way
    to stop keeping it.

        One heading, one sentence, one button: the card is a statement about this machine, not a
        second form, so it stays closed until the app is up the way the self-check above it does."""
    card = re.search(r'<section[^>]*id="storage"[^>]*>', html, flags=re.S)
    assert card is not None, "storage"
    markup = card.group(0)
    assert "hidden" in markup, "the card opens when the app does, not before"
    assert 'class="storage"' in markup
    assert 'aria-labelledby="storage-heading"' in markup
    heading = re.search(r'<h3[^>]*id="storage-heading"[^>]*>', html, flags=re.S)
    assert heading is not None
    assert 'data-i18n="storage.heading"' in heading.group(0)
    explainer = re.search(r'<p[^>]*class="storage-explainer"[^>]*>', html, flags=re.S)
    assert explainer is not None
    assert 'data-i18n="storage.explainer"' in explainer.group(0)
    body = html[card.end() : html.index("</section>", card.end())]
    assert body.count("<button") == 1, "the card offers one action, not a settings panel"


# ------------------------------------------------------------- the output column (10.5)


def test_the_output_column_holds_the_preview_the_quality_and_the_storage(html: str) -> None:
    """everything about the video itself lives in the right column -- the preview,
    the quality it renders at, and the saved-videos card -- so the form column stops being the
    only tall one and the space under the preview is filled with the things that belong there."""
    output = html.index('class="pane pane--output"')
    for marker in (
        'id="preview-frame"',
        'id="player"',
        'id="output-fields"',
        'id="storage"',
    ):
        assert html.index(marker) > output, marker
    assert html.index('id="output-fields"') < html.index('id="storage"')


def test_the_output_row_holds_the_two_output_selects() -> None:
    """One card, two buttons: resolution and frame rate sit side by side beside the preview
    they size, and neither name leaks back into the form rows."""
    source = app_source()
    assert 'const ROWS_OUTPUT = [{ fields: ["resolution", "fps"] }];' in source
    assert "view.outputFields.replaceChildren(...ROWS_OUTPUT.map(buildRow));" in source
    assert 'outputFields: "output-fields",' in source
    form_rows = source.split("const ROWS = [", 1)[1].split("];", 1)[0]
    assert '"resolution"' not in form_rows
    assert '"fps"' not in form_rows


def test_the_output_column_follows_the_scroll() -> None:
    """the complaint was the long scroll leaving the clip behind, so the whole
    output column is sticky on wide screens, and the narrow single-column layout keeps the
    plain flow."""
    css = style_source()
    wide = re.search(
        r"@media \(min-width: 60rem\) \{.*?\.pane--output \{([^}]*)\}", css, flags=re.S
    )
    assert wide is not None
    assert "position: sticky" in wide.group(1)
    assert "top:" in wide.group(1)
    assert not re.search(r"\.preview \{[^}]*position: sticky", css)


def test_the_self_check_opens_only_when_something_is_missing() -> None:
    """a healthy machine has nothing to report, and the panel was the tallest
    permanent guest in the form. It stays closed until `/api/health` answers with a problem;
    a recheck that finds everything says so on the polite status line, which the recheck
    already does."""
    source = app_source()
    body = source.split("function renderCheck() {", 1)[1].split("\n}", 1)[0]
    assert "view.check.hidden = problem === null || problem === undefined;" in body
    assert "view.check.hidden = false;" not in body


def test_the_clear_action_reports_the_number_it_was_given() -> None:
    """The count the user reads is the backend's, not a list the page counted for itself, and the
    player releases the file being deleted instead of stalling on it."""
    source = app_source()
    clear = source.split("async function clearCache() {", 1)[1].split("\n}", 1)[0]
    assert 'requestJson(ENDPOINTS.clearCache, { method: "POST" })' in clear
    assert 'setStatus("status.cache_cleared", { count: number(answer.removed) })' in clear
    assert "resetOutput();" in clear
    assert "view.clearButton.disabled = true;" in clear.split("try {", 1)[0]
    assert "view.clearButton.disabled = false;" in clear.split("} finally {", 1)[1]
    reset = source.split("function resetOutput() {", 1)[1].split("\n}", 1)[0]
    assert 'view.player.removeAttribute("src");' in reset
    assert "view.player.load();" in reset
    assert "paintPreview();" in reset


def test_a_failed_clear_says_which_action_failed() -> None:
    """The callout already carries the code's own sentence; the line above it must not claim a
    render failed when the user pressed a clear. The render paths keep the sentence they had."""
    source = app_source()
    clear = source.split("async function clearCache() {", 1)[1].split("\n}", 1)[0]
    call = clear.split("showError(", 1)[1].split(");", 1)[0]
    assert 'failure.api ?? { code: "unexpected", params: {} },' in call
    assert '"status.clear_failed"' in call
    assert 'function showError(api, action = null, failedStatus = "status.failed") {' in source
    assert "setStatus(failedStatus);" in source


def test_the_storage_card_is_reached_from_the_page_and_wired_at_boot(html: str) -> None:
    """No inline handler (the repo rules), and the card appears with the form."""
    source = app_source()
    assert 'view.clearButton.addEventListener("click", clearCache);' in source
    assert 'clearButton: "clear-cache"' in source
    assert "view.storage.hidden = false;" in source
    shown = source.index("view.settings.hidden = false;") < source.index(
        "view.storage.hidden = false;"
    )
    assert shown, "the card opens with the form it sits under"
    assert 'id="storage"' in html
    assert "onclick" not in html


def test_the_storage_card_is_a_sunken_report_that_wears_no_accent() -> None:
    """The same shape as the self-check above it, because it is the same kind of statement: one
    rule, the canvas surface, the neutral ramp for its button. Generate stays the only filled
    control on the screen, and nothing in the card is red: it reports a choice, not a failure."""
    css = style_source()
    card = css.split(".storage {", 1)[1].split("}", 1)[0]
    assert "var(--canvas)" in card
    assert "border: 1px solid var(--line)" in card
    assert "var(--accent)" not in card
    assert "var(--danger)" not in card
    button = css.split(".storage button {", 1)[1].split("}", 1)[0]
    assert "var(--accent)" not in button
    assert "background: var(--panel)" in button
    for block in (card, css.split(".storage h3 {", 1)[1].split("}", 1)[0], button):
        assert "box-shadow" not in block


@pytest.mark.parametrize(
    "key",
    [
        "storage.heading",
        "storage.explainer",
        "action.clear_cache",
        "status.cache_cleared",
        "status.clear_failed",
    ],
)
def test_the_saved_video_copy_is_actually_indonesian(
    key: str, locales: dict[str, dict[str, str]]
) -> None:
    """The i18n guard again, applied to the strings the settings feature adds."""
    assert locales["id"][key] != locales["en"][key], key


# ------------------------------------------------------------- the loading skeleton (10.7)


def test_the_settings_column_opens_with_a_skeleton(html: str) -> None:
    """the pane that will hold the form shows its shape first, so the wait
    for `/api/options` is a page taking form rather than an empty column. It is decoration
    (`aria-hidden`), it carries no text because the language is not chosen yet, and it is
    in the document without the `hidden` attribute -- visible from the first paint."""
    assert 'class="skeleton" id="skeleton" aria-hidden="true"' in html
    assert html.index('id="skeleton"') < html.index('id="settings"')
    opener = html.split('<div class="skeleton"', 1)[1].split(">", 1)[0]
    assert not re.search(r"(?<!aria-)\shidden", opener), opener
    assert "<p" not in html.split('<div class="skeleton"', 1)[1].split("</div>", 1)[0]


def test_the_skeleton_steps_aside_when_the_form_opens_or_fails() -> None:
    """Two exits, both in `boot()`: the real one hides it as the form appears, and the
    failure one hides it before the error sentence -- a skeleton pulsing above a dead
    backend is the exact lie it exists to avoid."""
    source = app_source()
    assert 'skeleton: "skeleton",' in source
    boot = source.split("async function boot()", 1)[1]
    assert boot.index("view.skeleton.hidden = true;") < boot.index("view.settings.hidden = false;")
    failure = boot.split("if (failure !== null) {", 1)[1].split("\n  }", 1)[0]
    assert "view.skeleton.hidden = true;" in failure


def test_the_skeleton_mirrors_the_geometry_it_announces() -> None:
    """A skeleton that measures differently from the real form is a jump, not a promise:
    the two-up row repeats the `.row` grid, a control block takes the 2.75rem a control
    really has, and the pulse is the only animation, so the global reduced-motion rule
    leaves it as calm static shapes."""
    css = style_source()
    row = css.split(".skeleton-row {", 1)[1].split("}", 1)[0]
    assert "repeat(auto-fit, minmax(9rem, 1fr))" in row
    blocks = re.findall(r"\n\.skeleton-block \{([^}]*)\}", css)
    assert any("2.75rem" in body for body in blocks)
    assert "@keyframes skeleton-pulse" in css
    assert "animation: skeleton-pulse" in css.split(".skeleton-line,\n.skeleton-block {", 1)[1]
