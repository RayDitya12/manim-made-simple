"""The remembered interface settings, kept on disk (SPEC.md sections 6 and 8).

The UI once remembered its settings in localStorage. That memory is keyed per origin,
and the desktop shell serves the interface from a fresh random loopback port on every
launch (ROADMAP 6.1), so in the packaged app the storage was empty on every restart:
the chosen language and the last settings fell back to their defaults each time. The one
directory this app already treats as durable is the data directory (SPEC.md section 6),
so the settings document lives there, and both the terminal workflow and the desktop app
reach it through the ``/api/settings`` endpoints of :mod:`backend.app.main`.

Nothing here trusts the stored file. It is the app's own memory, not input: a document
that cannot be parsed, is not an object, is oversized, or holds a field this version no
longer accepts is treated as no memory at all, never as data to repair.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from backend.app import data_dir
from backend.app.models import RenderParamsError, parse_params

logger = logging.getLogger("mms.settings")

#: The one file inside the data directory that holds the remembered document.
SETTINGS_FILE_NAME = "settings.json"

#: What the whole document may grow to, in bytes. A settings dump is a few hundred bytes;
#: the cap is what keeps a hand-edited or bloated file from being read forever.
MAX_DOCUMENT_BYTES = 16_384

#: The locales this app ships (``ui/i18n.js``). Any other string is junk, not a memory.
LOCALES = frozenset({"en", "id"})

#: The theme choices the header offers; ``auto`` pins nothing and lets the system decide.
THEMES = frozenset({"auto", "light", "dark"})

#: The keys a stored document may hold. A key is admitted here only when the interface
#: has a control for it, so a file written by a newer version is ignored, not half-read.
KNOWN_KEYS = frozenset({"locale", "theme", "params"})


class SettingsError(Exception):
    """A document the API refuses to store, carrying a stable code (SPEC.md section 6)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def settings_file(directory: Path | None = None) -> Path:
    """The absolute path of the document.

    ``directory`` is the data directory to use; production passes nothing and gets the
    machine's own (``MTS_DATA_DIR``, see :mod:`backend.app.data_dir`), while a test points
    it at a temporary folder.
    """
    root = data_dir.data_dir() if directory is None else directory
    return root / SETTINGS_FILE_NAME


def _clean(document: dict[str, Any]) -> dict[str, Any]:
    """The stored shape of a document: only keys this app knows, only values it accepts.

    ``params`` is put through the same validation a render request faces, so the memory
    holds a canonical document; fields that no longer pass are dropped rather than kept.
    """
    clean: dict[str, Any] = {}
    locale = document.get("locale")
    if isinstance(locale, str) and locale in LOCALES:
        clean["locale"] = locale
    theme = document.get("theme")
    if isinstance(theme, str) and theme in THEMES:
        clean["theme"] = theme
    params = document.get("params")
    if params is not None:
        try:
            clean["params"] = parse_params(params).model_dump()
        except RenderParamsError:
            logger.info("dropping remembered params that no longer validate")
    return clean


def load(directory: Path | None = None) -> dict[str, Any] | None:
    """The remembered document, or ``None`` when there is no usable one.

    Every unreadable or malformed case lands on the same answer: no memory. The file is
    left alone -- a half-repaired document is worse than a default screen, and the next
    accepted render overwrites it either way.
    """
    path = settings_file(directory)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("settings file could not be read: %s", exc)
        return None
    if len(raw) > MAX_DOCUMENT_BYTES:
        logger.warning("settings file is larger than %d bytes; ignoring it", MAX_DOCUMENT_BYTES)
        return None
    try:
        document = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("settings file is not JSON; ignoring it")
        return None
    if not isinstance(document, dict):
        logger.warning("settings file holds no object; ignoring it")
        return None
    return _clean(document) or None


def save(candidate: Any, directory: Path | None = None) -> dict[str, Any]:
    """Validate one document strictly and write it atomically.

    Unlike :func:`load`, which forgets junk silently, a write refuses it: the UI sends its
    real state, so anything unknown is a bug or an attack, and either way it is not
    something to store quietly. Raises :class:`SettingsError` with ``settings_invalid``.
    """
    if not isinstance(candidate, dict):
        raise SettingsError("settings_invalid", "the settings document must be a JSON object.")
    unknown = sorted(str(key) for key in set(candidate) - KNOWN_KEYS)
    if unknown:
        raise SettingsError("settings_invalid", f"unknown settings keys: {', '.join(unknown)}.")
    locale = candidate.get("locale")
    if locale is not None and (not isinstance(locale, str) or locale not in LOCALES):
        raise SettingsError("settings_invalid", "the remembered locale is not one this app offers.")
    theme = candidate.get("theme")
    if theme is not None and (not isinstance(theme, str) or theme not in THEMES):
        raise SettingsError("settings_invalid", "the remembered theme is not one this app offers.")
    params = candidate.get("params")
    if params is not None:
        try:
            parse_params(params)
        except RenderParamsError as exc:
            raise SettingsError(
                "settings_invalid", "the remembered settings do not pass validation."
            ) from exc
    clean = _clean({key: value for key, value in candidate.items() if value is not None})
    if not clean:
        raise SettingsError("settings_invalid", "the document holds nothing this app can remember.")
    path = settings_file(directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.tmp")
    text = json.dumps(clean, sort_keys=True, indent=2) + "\n"
    if len(text.encode("utf-8")) > MAX_DOCUMENT_BYTES:
        raise SettingsError("settings_invalid", "the settings document is too large.")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)
    return clean


__all__ = [
    "KNOWN_KEYS",
    "LOCALES",
    "MAX_DOCUMENT_BYTES",
    "SETTINGS_FILE_NAME",
    "SettingsError",
    "load",
    "save",
    "settings_file",
]
