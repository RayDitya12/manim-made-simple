"""Tests for the render cache (ROADMAP task 2.2).

The two claims SPEC.md section 6 makes about the key are the two this file exists to
prove: equal parameters produce one key, and any field that changes the video changes it.
The rest covers the file name, the path guard, and the startup cleanup.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend.app import app_meta, cache
from backend.app.models import RenderParams, RenderParamsError
from backend.app.render import OUTPUT_EXTENSIONS, TEMPLATE_VERSION

# Versions are pinned in most tests so the expected key below stays meaningful when the
# app is versioned up or Manim is upgraded.
PINNED = {"app_version": "0.0.0", "manim_version": "0.22.1", "template_version": "1"}
DEFAULTS = {"text": "Hello World"}


def key_for(**overrides: object) -> str:
    return cache.cache_key({**DEFAULTS, **overrides}, **PINNED)


# --------------------------------------------------------- the key is stable and correct


def test_key_is_lowercase_sha256_hex() -> None:
    key = key_for()
    assert len(key) == cache.KEY_HEX_LENGTH
    assert cache.KEY_PATTERN.fullmatch(key)


def test_same_params_give_the_same_key() -> None:
    """The acceptance rule for ROADMAP 2.2, stated three ways."""
    assert key_for() == key_for()
    assert cache.cache_key({"text": "Hi", "font_size": 96}, **PINNED) == cache.cache_key(
        {"font_size": 96, "text": "Hi"},
        **PINNED,
    )


def test_omitted_defaults_share_the_key_of_explicit_ones() -> None:
    """A request that leaves fields out is the same render as one that spells them out."""
    spelled_out = RenderParams().model_dump()
    assert cache.cache_key(DEFAULTS, **PINNED) == cache.cache_key(spelled_out, **PINNED)


def test_a_validated_model_and_its_dump_give_the_same_key() -> None:
    params = RenderParams(text="Sample")
    assert cache.cache_key(params, **PINNED) == cache.cache_key(
        params.model_dump(),
        **PINNED,
    )


def test_key_does_not_depend_on_background_key_order() -> None:
    first = {"text": "Hi", "background": {"color": "#123456", "type": "solid"}}
    second = {"text": "Hi", "background": {"type": "solid", "color": "#123456"}}
    assert cache.cache_key(first, **PINNED) == cache.cache_key(second, **PINNED)


def test_known_key_does_not_change_silently() -> None:
    """A digest lock: changing the hashed document invalidates every user's cache.

    That is sometimes correct (a real template change), so it is allowed -- but only on
    purpose, next to a reason in the PR.
    """
    assert key_for() == "32d246efc8f20479ae498b55d33cfbbf17429eacd185fa291cce42b9a5482045"


def test_non_ascii_text_keys_stably_and_differently() -> None:
    """Indonesian input is ordinary here, and must not collide with or lose its own key."""
    assert key_for(text="Terima Kasih") == key_for(text="Terima Kasih")
    assert key_for(text="Terima Kasih") != key_for(text="Terima Kasih ")


def test_newlines_are_part_of_the_key() -> None:
    assert key_for(text="Two\nLines") != key_for(text="Two Lines")


def test_invalid_params_are_rejected_before_any_key_is_made() -> None:
    with pytest.raises(RenderParamsError) as excinfo:
        key_for(text="")
    assert excinfo.value.code == "text_empty"
    with pytest.raises(RenderParamsError):
        key_for(font_size=999)


def test_leaving_versions_out_uses_this_machine_values() -> None:
    """The defaults are reproducible: they are exactly what this build and renderer report."""
    assert cache.cache_key(DEFAULTS) == cache.cache_key(
        DEFAULTS,
        app_version=app_meta.app_version(),
        manim_version=cache.installed_manim_version(),
        template_version=TEMPLATE_VERSION,
    )


def test_unknown_manim_version_is_an_error_not_a_blank(monkeypatch) -> None:
    empty = cache.check_env.CheckResult(name="Manim CE", ok=False, detail="missing")
    monkeypatch.setattr(cache.check_env, "check_manim", lambda: empty)
    with pytest.raises(cache.CacheError) as excinfo:
        cache.cache_key(DEFAULTS, app_version="0.0.0", template_version="1")
    assert excinfo.value.code == "manim_missing"


# ------------------------------------------------------- every field changes the key


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("text", "Goodbye World"),
        ("animation", "fade_in"),
        ("animation_duration", 3.0),
        ("hold_duration", 2.0),
        ("font", "Roboto"),
        ("font_size", 97),
        ("text_color", "#FFFFFE"),
        ("outline_color", "#010101"),
        ("outline_width", 1.0),
        ("background", {"type": "solid", "color": "#101010"}),
        ("background", {"type": "transparent"}),
        ("resolution", "1080p"),
        ("fps", 60),
    ],
)
def test_each_parameter_change_gives_a_new_key(field: str, value: object) -> None:
    """The other half of the ROADMAP 2.2 acceptance rule."""
    assert key_for(**{field: value}) != key_for()


@pytest.mark.parametrize("field", ["app_version", "manim_version", "template_version"])
def test_each_version_change_gives_a_new_key(field: str) -> None:
    """SPEC.md section 6: versions are in the key, so an upgrade cannot serve old output."""
    changed = dict(PINNED)
    changed[field] = f"{changed[field]}-next"
    assert cache.cache_key(DEFAULTS, **changed) != key_for()  # type: ignore[arg-type]


def test_a_real_template_bump_invalidates_the_old_key() -> None:
    assert cache.cache_key(DEFAULTS, **PINNED) != cache.cache_key(
        DEFAULTS,
        **{**PINNED, "template_version": "2"},
    )


def test_cache_and_render_share_one_template_version() -> None:
    assert cache.TEMPLATE_VERSION == TEMPLATE_VERSION
    assert isinstance(TEMPLATE_VERSION, str) and TEMPLATE_VERSION


# ------------------------------------------------------------------ the file name


def test_file_name_is_key_dash_quality_id_dash_extension() -> None:
    key = key_for()
    assert cache.video_file_name(key, "480p-15fps") == f"{key}-480p-15fps.mp4"
    assert cache.video_file_name(key, "1080p-60fps") == f"{key}-1080p-60fps.mp4"
    assert cache.VIDEO_NAME_PATTERN.fullmatch(cache.video_file_name(key, "1080p-60fps"))


def test_a_transparent_render_is_named_webm() -> None:
    """ROADMAP 4.1: the alpha video is WebM, and the cache names it like any other file."""
    key = key_for(background={"type": "transparent"})
    assert cache.video_file_name(key, "480p-15fps", "webm") == f"{key}-480p-15fps.webm"
    assert cache.VIDEO_NAME_PATTERN.fullmatch(cache.video_file_name(key, "1080p-60fps", "webm"))


def test_the_pattern_only_accepts_the_two_real_extensions() -> None:
    assert set(OUTPUT_EXTENSIONS) == {"mp4", "webm"}
    assert cache.VIDEO_NAME_PATTERN.fullmatch(f"{key_for()}-480p-15fps.mov") is None


@pytest.mark.parametrize("bad_extension", ["", "mov", "MP4", "mkv", "webm "])
def test_an_extension_outside_the_outputs_is_refused(bad_extension: str) -> None:
    with pytest.raises(cache.CacheError) as excinfo:
        cache.video_file_name(key_for(), "480p-15fps", bad_extension)
    assert excinfo.value.code == "extension_invalid"


def test_the_name_pattern_reads_a_file_name_back_apart() -> None:
    """The video endpoint (ROADMAP 2.4) needs the groups, not only the yes or no."""
    key = key_for()
    parts = cache.VIDEO_NAME_PATTERN.fullmatch(cache.video_file_name(key, "1080p-60fps"))
    assert parts is not None
    assert parts.groups() == (key, "1080p-60fps", "mp4")
    webm_parts = cache.VIDEO_NAME_PATTERN.fullmatch(
        cache.video_file_name(key, "1080p-60fps", "webm")
    )
    assert webm_parts is not None
    assert webm_parts.groups() == (key, "1080p-60fps", "webm")


def test_the_stem_is_the_file_name_without_the_extension() -> None:
    """render_video is handed a stem, so the queue needs the two to agree."""
    key = key_for()
    assert cache.video_stem(key, "1080p-60fps") == f"{key}-1080p-60fps"
    assert cache.video_file_name(key, "1080p-60fps") == (
        f"{cache.video_stem(key, '1080p-60fps')}.mp4"
    )


def test_is_cached_wants_a_real_non_empty_file(tmp_path) -> None:
    missing = tmp_path / f"{key_for()}-480p-15fps.mp4"
    assert cache.is_cached(missing) is False
    missing.touch()
    assert cache.is_cached(missing) is False, "an empty leftover is not a video"
    missing.write_bytes(b"video")
    assert cache.is_cached(missing) is True
    assert cache.is_cached(tmp_path) is False, "a directory is not a video either"


def test_one_file_per_quality_id_so_a_480p_never_answers_a_1080p_request() -> None:
    key = key_for()
    assert cache.video_file_name(key, "480p-15fps") != cache.video_file_name(key, "1080p-60fps")


@pytest.mark.parametrize(
    "bad_key",
    ["", "g" * 64, "A" * 64, key_for()[:-1], f"../{key_for()}", f"{key_for()}/480p-15fps"],
)
def test_a_key_that_is_not_plain_hex_is_refused(bad_key: str) -> None:
    with pytest.raises(cache.CacheError) as excinfo:
        cache.video_file_name(bad_key, "480p-15fps")
    assert excinfo.value.code == "cache_key_invalid"


@pytest.mark.parametrize("bad_quality", ["", "4k", "480P-15fps", "../480p-15fps", "480p-15fps.mp4"])
def test_a_quality_id_outside_the_combinations_is_refused(bad_quality: str) -> None:
    with pytest.raises(cache.CacheError) as excinfo:
        cache.video_file_name(key_for(), bad_quality)
    assert excinfo.value.code == "quality_invalid"


def test_video_path_stays_inside_the_output_directory(tmp_path) -> None:
    key = key_for()
    directory = tmp_path / "videos"
    directory.mkdir()
    path = cache.video_path(directory, key, "480p-15fps")
    assert path.parent == directory.resolve()
    assert path.name == f"{key}-480p-15fps.mp4"
    assert path.is_relative_to(directory.resolve())


# -------------------------------------------------------------- lookup with find_cached


def test_no_hit_before_the_file_exists(tmp_path) -> None:
    assert cache.find_cached(tmp_path, DEFAULTS, **PINNED) is None


def test_hit_once_the_file_exists(tmp_path) -> None:
    key = key_for()
    stored = tmp_path / f"{key}-480p-15fps.mp4"
    stored.write_bytes(b"video")
    assert cache.find_cached(tmp_path, DEFAULTS, **PINNED) == stored.resolve()


def test_an_empty_leftover_is_not_a_hit(tmp_path) -> None:
    """A killed render can leave a zero-byte file; the user should get a real render."""
    key = key_for()
    (tmp_path / f"{key}-480p-15fps.mp4").touch()
    assert cache.find_cached(tmp_path, DEFAULTS, **PINNED) is None


def test_find_cached_uses_the_quality_inside_the_params(tmp_path) -> None:
    key = key_for(resolution="1080p", fps=60)
    stored = tmp_path / f"{key}-1080p-60fps.mp4"
    stored.write_bytes(b"video")
    found = cache.find_cached(tmp_path, {**DEFAULTS, "resolution": "1080p", "fps": 60}, **PINNED)
    assert found == stored.resolve()


def test_find_cached_looks_for_the_webm_of_a_transparent_render(tmp_path) -> None:
    """ROADMAP 4.1: the extension follows the background, so the .mp4 of the solid
    render of the same text is not offered back as the transparent one."""
    params = {**DEFAULTS, "background": {"type": "transparent"}}
    solid = tmp_path / f"{key_for()}-480p-15fps.mp4"
    solid.write_bytes(b"opaque video")
    assert cache.find_cached(tmp_path, params, **PINNED) is None
    transparent = tmp_path / f"{key_for(background={'type': 'transparent'})}-480p-15fps.webm"
    transparent.write_bytes(b"alpha video")
    assert cache.find_cached(tmp_path, params, **PINNED) == transparent.resolve()


# ------------------------------------------------------------------------ cleanup


def test_seven_days_is_the_documented_window() -> None:
    assert cache.MAX_AGE_SECONDS == 7 * 24 * 60 * 60


def test_cleanup_removes_only_files_past_the_window(tmp_path) -> None:
    """Roadmap 2.2: delete files older than 7 days, keep everything younger."""
    now = 1_700_000_000.0
    old = tmp_path / f"{key_for()}-480p-15fps.mp4"
    old.write_bytes(b"stale")
    os.utime(old, (now - 8 * 24 * 3600, now - 8 * 24 * 3600))
    recent = tmp_path / f"{key_for(text='Newer')}-480p-15fps.mp4"
    recent.write_bytes(b"fresh")
    os.utime(recent, (now - 6 * 24 * 3600, now - 6 * 24 * 3600))

    removed = cache.cleanup_stale_videos(tmp_path, now=now)

    assert removed == [old]
    assert not old.exists()
    assert recent.is_file()


def test_cleanup_keeps_a_file_exactly_at_the_boundary(tmp_path) -> None:
    """ "Older than 7 days" means past the window, not at it."""
    now = 1_700_000_000.0
    boundary = tmp_path / f"{key_for()}-1080p-60fps.mp4"
    boundary.write_bytes(b"video")
    os.utime(boundary, (now - cache.MAX_AGE_SECONDS, now - cache.MAX_AGE_SECONDS))
    assert cache.cleanup_stale_videos(tmp_path, now=now) == []
    assert boundary.is_file()


def test_cleanup_leaves_other_files_alone(tmp_path) -> None:
    """Render logs and unrelated files live in the same tree and are not the cache."""
    now = 1_700_000_000.0
    stale = now - 40 * 24 * 3600
    log_file = tmp_path / "logs" / "render.log"
    log_file.parent.mkdir()
    log_file.write_text("log", encoding="utf-8")
    os.utime(log_file, (stale, stale))
    neighbours = [
        tmp_path / "clear-me-not.txt",
        tmp_path / "not-a-key.mp4",
        tmp_path / f"{key_for().upper()}-480p-15fps.mp4",
        tmp_path / f"{key_for()}-480p-15fps.mp4.bak",
        tmp_path / f"{key_for()}-480p-15fps.mov",
    ]
    for path in neighbours:
        path.write_bytes(b"x")
        os.utime(path, (stale, stale))

    assert cache.cleanup_stale_videos(tmp_path, now=now) == []
    assert log_file.is_file()
    assert all(path.exists() for path in neighbours)


def test_cleanup_handles_a_missing_directory(tmp_path) -> None:
    assert cache.cleanup_stale_videos(tmp_path / "never-created") == []


def test_cleanup_survives_a_file_it_cannot_delete(tmp_path, monkeypatch) -> None:
    """A locked file is a reason to log, not a reason to refuse to start."""
    now = 1_700_000_000.0
    stuck = tmp_path / f"{key_for()}-480p-15fps.mp4"
    stuck.write_bytes(b"stale")
    os.utime(stuck, (now - 9 * 24 * 3600, now - 9 * 24 * 3600))
    real_unlink = Path.unlink

    def refuse(self: Path, *args: object, **kwargs: object) -> None:
        if self == stuck:
            raise PermissionError("in use by the player")
        real_unlink(self)

    monkeypatch.setattr(Path, "unlink", refuse)
    try:
        assert cache.cleanup_stale_videos(tmp_path, now=now) == []
    finally:
        monkeypatch.setattr(Path, "unlink", real_unlink)
    assert stuck.is_file()


def test_cleanup_removes_every_stale_video(tmp_path) -> None:
    now = 1_700_000_000.0
    stale_day = now - 10 * 24 * 3600
    keys = [key_for(text=f"Line {index}") for index in range(4)]
    for key in keys:
        path = tmp_path / f"{key}-480p-15fps.mp4"
        path.write_bytes(b"video")
        os.utime(path, (stale_day, stale_day))
    removed = cache.cleanup_stale_videos(tmp_path, now=now)
    assert len(removed) == 4
    assert not any((tmp_path / f"{key}-480p-15fps.mp4").exists() for key in keys)


# ------------------------------------------------------ the clear-cache action (6.5)

# The two functions share the file-name filter on purpose: the action clears exactly the
# files the lookup would serve back, which is why the neighbour tests below repeat.


def test_clear_videos_removes_every_cached_video(tmp_path) -> None:
    """SPEC.md section 6: after the action, the folder holds no render of any quality."""
    preview = tmp_path / f"{key_for()}-480p-15fps.mp4"
    hd = tmp_path / f"{key_for(resolution='1080p', fps=60)}-1080p-60fps.mp4"
    webm = tmp_path / f"{key_for(background={'type': 'transparent'})}-480p-15fps.webm"
    for path in (preview, hd, webm):
        path.write_bytes(b"video")

    removed = cache.clear_videos(tmp_path)

    assert sorted(path.name for path in removed) == sorted(
        path.name for path in (preview, hd, webm)
    )
    assert not any(path.exists() for path in (preview, hd, webm))


def test_clear_videos_removes_a_zero_byte_leftover(tmp_path) -> None:
    """A killed render leaves an empty file the lookup refuses; the action still clears it."""
    leftover = tmp_path / f"{key_for()}-1080p-60fps.mp4"
    leftover.touch()
    assert cache.clear_videos(tmp_path) == [leftover]
    assert not leftover.exists()


def test_clear_videos_leaves_logs_and_neighbours(tmp_path) -> None:
    """Age is not the filter and a video-shaped name is not enough: only cache files go.

    The two real videos differ by age alone, and both are removed: this is the action the user
    asked for, not the seven-day sweep. Everything else in the folder is not a cached video.
    """
    old = 1_700_000_000.0 - 400 * 24 * 3600
    log_file = tmp_path / "logs" / "render.log"
    log_file.parent.mkdir()
    log_file.write_text("log", encoding="utf-8")
    os.utime(log_file, (old, old))
    folder = tmp_path / f"{key_for(text='A folder')}-480p-15fps.mp4"
    folder.mkdir()
    neighbours = [
        tmp_path / "clear-me-not.txt",
        tmp_path / "not-a-key.mp4",
        tmp_path / f"{key_for().upper()}-480p-15fps.mp4",
        tmp_path / f"{key_for()}-480p-15fps.mp4.bak",
        tmp_path / f"{key_for()}-480p-15fps.mov",
    ]
    for path in neighbours:
        path.write_bytes(b"x")
    videos = [tmp_path / f"{key_for(text=f'Line {index}')}-480p-15fps.mp4" for index in range(2)]
    videos[0].write_bytes(b"video")
    videos[1].write_bytes(b"video")
    os.utime(videos[1], (old, old))

    removed = cache.clear_videos(tmp_path)

    assert sorted(removed) == sorted(videos)
    assert not any(path.exists() for path in videos)
    assert log_file.is_file()
    assert folder.is_dir()
    assert all(path.exists() for path in neighbours)


def test_clear_videos_answers_nothing_for_a_folder_that_is_not_there(tmp_path) -> None:
    assert cache.clear_videos(tmp_path / "never-created") == []


def test_clear_videos_keeps_a_file_it_cannot_delete(tmp_path, monkeypatch) -> None:
    """A clip still open in the player is a reason to log, not to fail the whole action."""
    stuck = tmp_path / f"{key_for()}-480p-15fps.mp4"
    stuck.write_bytes(b"video")
    free = tmp_path / f"{key_for(resolution='1080p', fps=60)}-1080p-60fps.mp4"
    free.write_bytes(b"video")
    real_unlink = Path.unlink

    def refuse(self: Path, *args: object, **kwargs: object) -> None:
        if self == stuck:
            raise PermissionError("in use by the player")
        real_unlink(self)

    monkeypatch.setattr(Path, "unlink", refuse)
    try:
        assert cache.clear_videos(tmp_path) == [free]
    finally:
        monkeypatch.setattr(Path, "unlink", real_unlink)
    assert stuck.is_file()


def test_clear_videos_reports_a_folder_it_cannot_read(tmp_path, monkeypatch) -> None:
    """Unlike startup cleanup, this one has a user waiting, so it answers with a code."""

    def refuse(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError("locked by another program")

    monkeypatch.setattr(Path, "iterdir", refuse)
    with pytest.raises(cache.CacheError) as excinfo:
        cache.clear_videos(tmp_path)
    assert excinfo.value.code == "cache_clear_failed"


def test_startup_cleanup_survives_a_folder_it_cannot_read(tmp_path, monkeypatch) -> None:
    """The same unreadable folder must never stop the app from starting."""

    def refuse(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError("locked by another program")

    monkeypatch.setattr(Path, "iterdir", refuse)
    assert cache.cleanup_stale_videos(tmp_path) == []
