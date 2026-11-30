"""Tests for ``scripts/release_version.py`` (ROADMAP task 9.1).

The release workflow trusts this script to be the gate between a hand-written tag and an
hour of installer building, so the interesting cases are the shapes a tag can have and the
drift a committed file can be in. The tree under test is a copy this module writes, except in
the test that reads the repository itself: that one is the guard against the real files
disagreeing with each other, which is the mistake the script exists to catch.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import release_version

REPO_ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER = release_version.PLACEHOLDER_VERSION


def write_tree(
    root: Path,
    version: str,
    *,
    differs_in: str | None = None,
    other: str = "0.9.9",
) -> Path:
    """A minimal release tree whose files all carry ``version``, except the one named."""
    values = {relative: version for relative in release_version.VERSIONED_FILES}
    if differs_in is not None:
        values[differs_in] = other
    for relative, carried in values.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if relative == "app_meta.json":
            payload = {"name": "Manim Made Simple", "slug": "manim-made-simple", "version": carried}
        elif relative.endswith(".json"):
            payload = {"name": "manim-made-simple-desktop", "version": carried}
        else:
            # The decoy line is what an unanchored reader would find first: a real pyproject.toml
            # has target-version, and the version of the project is the one that matters.
            body = (
                f'[project]\nname = "manim-made-simple"\nversion = "{carried}"\n'
                '\n[tool.ruff]\ntarget-version = "py311"\n'
            )
            target.write_text(body, encoding="utf-8")
            continue
        target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return root


def test_the_repository_itself_is_ready_to_tag() -> None:
    """The three committed files carry one number, so any tag that matches them can build."""
    versions = {
        relative: release_version.version_in(REPO_ROOT / relative)
        for relative in release_version.VERSIONED_FILES
    }
    assert len(set(versions.values())) == 1, f"committed versions disagree: {versions}"


@pytest.mark.parametrize(
    "tag",
    ["v0.1.0", "v0.1.0-rc1", "v1.22.33", "v1.0.0-alpha.1", "v1.0.0-build-7"],
)
def test_a_release_tag_names_its_version(tag: str) -> None:
    assert release_version.version_from_tag(tag) == tag[1:]


@pytest.mark.parametrize(
    "tag",
    ["", "0.1.0", "V0.1.0", "v0.1", "v0.1.0.0", "v0.1.0+b3", "v0.1.0-", "v0.1.0-rc 1", "release-1"],
)
def test_a_tag_that_is_not_a_version_is_refused(tag: str) -> None:
    with pytest.raises(release_version.TagError):
        release_version.version_from_tag(tag)


@pytest.mark.parametrize(
    ("tag", "prerelease"),
    [("v0.1.0-rc1", True), ("v0.1.0-alpha.1", True), ("v0.1.0", False), ("v1.0.0", False)],
)
def test_a_suffix_marks_the_release_as_a_prerelease(tag: str, prerelease: bool) -> None:
    assert release_version.is_prerelease(release_version.version_from_tag(tag)) is prerelease


def test_the_tag_is_checked_against_every_file_that_carries_a_version(tmp_path: Path) -> None:
    tree = write_tree(tmp_path, "0.1.0")
    assert release_version.check(tree, "v0.1.0") == "0.1.0"


@pytest.mark.parametrize("offender", release_version.VERSIONED_FILES)
def test_one_file_out_of_step_names_itself_and_both_numbers(tmp_path: Path, offender: str) -> None:
    tree = write_tree(tmp_path, "0.1.0", differs_in=offender, other="0.0.9")
    with pytest.raises(release_version.VersionMismatch) as caught:
        release_version.check(tree, "v0.1.0")
    message = str(caught.value)
    assert offender in message
    assert "0.0.9" in message and "0.1.0" in message, "the fix has to be readable from the error"


def test_a_toml_without_a_top_level_version_is_not_read_as_agreeing(tmp_path: Path) -> None:
    tree = write_tree(tmp_path, "0.1.0")
    (tree / "pyproject.toml").write_text(
        '[project]\nname = "manim-made-simple"\n', encoding="utf-8"
    )
    with pytest.raises(release_version.VersionMismatch, match="pyproject.toml"):
        release_version.check(tree, "v0.1.0")


def test_main_stamps_the_outputs_the_release_job_builds_its_title_from(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tree = write_tree(tmp_path, "0.1.0-rc1")
    assert release_version.main(["v0.1.0-rc1", "--root", str(tree)]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "release_name=Manim Made Simple",
        "release_version=0.1.0-rc1",
        "release_prerelease=true",
    ]
    assert "prerelease" in captured.err


@pytest.mark.parametrize(
    ("tag", "code", "label"),
    [("v0.1.0", 1, "version_mismatch"), ("not-a-tag", 2, "tag_not_releasable")],
)
def test_main_reports_which_kind_of_refusal_happened(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    tag: str,
    code: int,
    label: str,
) -> None:
    tree = write_tree(tmp_path, "0.2.0")
    assert release_version.main([tag, "--root", str(tree)]) == code
    captured = capsys.readouterr()
    assert captured.out == "", "a refused tag gives the release job nothing to build a title from"
    assert captured.err.startswith(label)


def test_main_refuses_the_placeholder_before_the_tree_is_ever_compared(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tree = write_tree(tmp_path, PLACEHOLDER)
    assert release_version.main([f"v{PLACEHOLDER}", "--root", str(tree)]) == 2
    assert "placeholder" in capsys.readouterr().err
