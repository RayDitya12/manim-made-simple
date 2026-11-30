"""Check a release tag against the versions the repository already carries (ROADMAP task 9.1).

The version is typed by hand once, in the git tag the owner pushes, and it has to match three
committed files that three different readers depend on:

* ``app_meta.json`` -- ``backend/app/cache.py`` puts this version in the cache key of SPEC.md
  section 6 and the backend's own app metadata reports it, so it is what the running app
  believes it is;
* ``desktop/package.json`` -- electron-builder takes ``${version}`` from it, so it decides the
  installer file names the release carries;
* ``pyproject.toml`` -- the project block ruff and pytest read.

So this script only reads and compares: it refuses a tag whose number is not already committed
in all three. It never rewrites a file. A build whose artifacts say something other than the
commit they were produced from cannot be reproduced, and the point of a tag is that it names
the commit that shipped. The release workflow of ``.github/workflows/release.yml`` calls this
before it spends an hour building installers, and uses its output as the release title.

Usage::

    python scripts/release_version.py v0.1.0-rc1
    python scripts/release_version.py "$RELEASE_TAG" >> "$GITHUB_OUTPUT"

The machine-readable ``key=value`` lines go to stdout so a CI step can redirect them into
``$GITHUB_OUTPUT``, and the sentence meant for the person reading the log goes to stderr.
Exit codes: 0 when the tag matches the tree, 1 when the tree disagrees with a tag that could
name a release, and 2 when the tag itself cannot (wrong shape, or the placeholder version).

Standard library only, no new dependency.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: A release tag: a lowercase ``v``, a semantic version, and an optional prerelease suffix.
#: Build metadata (``+b3``) is refused because two artifacts of the same number would then
#: differ in ways neither the file name nor the app says anything about.
TAG_PATTERN = re.compile(r"^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?$")

#: Every committed file that carries the version, in the order the error message names them.
VERSIONED_FILES = ("app_meta.json", "desktop/package.json", "pyproject.toml")

#: What ``app_meta.py`` falls back to between releases. Tagging it would publish an installer
#: that claims to be version 0.0.0, so a release has to name a number somebody chose.
PLACEHOLDER_VERSION = "0.0.0"


class TagError(ValueError):
    """The ref pushed is not shaped like a release version."""


class VersionMismatch(ValueError):
    """A committed file carries a version other than the tag's."""


def version_from_tag(tag: str) -> str:
    """The version a release tag names, without its ``v``."""
    match = TAG_PATTERN.match(tag)
    if match is None:
        raise TagError(
            f"'{tag}' is not a release tag: expected v<major>.<minor>.<patch>, "
            "optionally with a -prerelease suffix"
        )
    return tag[1:]


def is_prerelease(version: str) -> bool:
    """Whether a version is a release candidate rather than a final release."""
    return "-" in version


def version_in(path: Path) -> str:
    """The version one file carries, read the way that file's own format asks."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        return str(json.loads(text)["version"])
    match = re.search(r'(?m)^version = "([^"]+)"$', text)
    if match is None:
        raise VersionMismatch(f'{path} has no top-level version = "..." line')
    return match.group(1)


def app_name(root: Path) -> str:
    """The display name the app shows, which SPEC.md section 1 keeps in ``app_meta.json``."""
    return str(json.loads((root / "app_meta.json").read_text(encoding="utf-8"))["name"])


def check(root: Path, tag: str) -> str:
    """The tag's version, after confirming the tag can release and every file agrees with it."""
    version = version_from_tag(tag)
    if version == PLACEHOLDER_VERSION:
        raise TagError(f"{tag} is the development placeholder version, not one anyone chose")
    for relative in VERSIONED_FILES:
        found = version_in(root / relative)
        if found != version:
            raise VersionMismatch(f"{relative} says {found}, the tag says {version}")
    return version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tag", help="the release tag being built, e.g. v0.1.0-rc1")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="the tree to check")
    args = parser.parse_args(argv)
    try:
        version = check(args.root, args.tag)
    except TagError as error:
        print(f"tag_not_releasable: {error}", file=sys.stderr)
        return 2
    except VersionMismatch as error:
        print(
            f"version_mismatch: {error}. Commit the bump first, then tag that commit: "
            "the tag, the files and the installers have to say one number.",
            file=sys.stderr,
        )
        return 1
    prerelease = is_prerelease(version)
    print(f"release_name={app_name(args.root)}")
    print(f"release_version={version}")
    print(f"release_prerelease={'true' if prerelease else 'false'}")
    listed = ", ".join(VERSIONED_FILES)
    kind = "prerelease" if prerelease else "release"
    print(f"{args.tag} -> {version} ({kind}), matching {listed}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
