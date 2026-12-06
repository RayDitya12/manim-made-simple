"""Which font names this machine can actually render.

The curated families in ``models.FONTS`` ship inside the payload and are
registered with Pango before every render, so they always answer. Beyond them a
request may name any family installed on this machine: the same Pango that
lays out the text enumerates those, once per process, so ``/api/fonts`` and the
render check describe the machine the render will really run on.
"""

from __future__ import annotations

from backend.app.models import FONTS

_system_fonts: list[str] | None = None


def system_fonts() -> list[str]:
    """Installed font family names, sorted. Empty when Pango cannot answer."""
    global _system_fonts
    if _system_fonts is None:
        try:
            import manimpango
        except ImportError:
            _system_fonts = []
        else:
            _system_fonts = sorted(manimpango.list_fonts())
    return _system_fonts


def known_fonts() -> frozenset[str]:
    """Every name ``/api/render`` accepts: bundled plus installed."""
    return frozenset(FONTS) | frozenset(system_fonts())
