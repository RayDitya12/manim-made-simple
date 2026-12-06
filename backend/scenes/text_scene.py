"""The one fixed Manim template (by design).

Parameters reach this file only as a JSON document whose path is stored in the
``MTS_PARAMS`` environment variable. Nothing from that document is ever
interpolated into source code or a command string: it is parsed, re-validated
here, and only then handed to Manim.

Two schema fields are validated but not acted on here:

* ``resolution`` and ``fps`` -- the caller turns the pair into ``-r`` / ``--fps`` flags
  (``backend/app/render.py``).
* ``font`` -- a bundled whitelist id, registered with Pango by
  :func:`register_bundled_font` before the text is built. An omitted
  or ``null`` font still means the system default face, which only hand-written
  parameter files can ask for.

Changing what this file renders for identical parameters also means bumping
``TEMPLATE_VERSION`` in ``backend/app/render.py``: that version is part of the cache key,
so the clips cached under the old look stop being served (the design).

Run it by hand with a hand-written parameters file::

    MTS_PARAMS=params.json manim render -r 854,480 --fps 15 text_scene.py MmsTextScene

A ``{"type": "transparent"}`` background, and the ``{"type": "gradient"}`` background
before its FFmpeg composite, need the WebM alpha route,
which adds ``-t --format webm`` to that command::

    MTS_PARAMS=params.json manim render -t --format webm -r 854,480 --fps 15 \
        text_scene.py MmsTextScene
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

import manimpango
from manim import *
from manim.utils.rate_functions import ease_out_back

PARAMS_ENV_VAR = "MTS_PARAMS"
FONTS_DIR = Path(__file__).resolve().parents[1] / "fonts"
FONT_FILE_SUFFIX = ".ttf"

#: Filled from ``ANIMATION_BUILDERS`` further down, so the accepted ids and the
#: builders can never drift apart.
ANIMATIONS: tuple[str, ...] = ()
RESOLUTIONS: tuple[str, ...] = ("360p", "480p", "720p", "1080p", "1440p", "2160p")
FRAME_RATES: tuple[int, ...] = (15, 24, 30, 60, 120)
BUNDLED_FONTS: tuple[str, ...] = (
    "Inter",
    "Poppins",
    "Montserrat",
    "Roboto",
    "Playfair Display",
    "Bebas Neue",
    "Fira Code",
)
SOLID = "solid"
TRANSPARENT = "transparent"
GRADIENT = "gradient"
GRADIENT_COLORS = 2
BACKGROUND_TYPES: tuple[str, ...] = (SOLID, TRANSPARENT, GRADIENT)

#: Background types whose render leaves the frame see-through: transparent keeps it that
#: way, a gradient gets its colors back in the FFmpeg composite step, so
#: the template treats both as a transparent Manim render and paints nothing behind the
#: text itself.
ALPHA_TYPES: tuple[str, ...] = (TRANSPARENT, GRADIENT)

TEXT_MAX_CHARS = 100
TEXT_MAX_LINES = 3
FONT_NAME_MAX_CHARS = 64
ANIMATION_DURATION_RANGE: tuple[float, float] = (0.5, 10.0)
HOLD_DURATION_RANGE: tuple[float, float] = (0.0, 10.0)
TOTAL_DURATION_MAX = 20.0
FONT_SIZE_RANGE: tuple[int, int] = (24, 200)
OUTLINE_WIDTH_RANGE: tuple[float, float] = (0.0, 10.0)
HEX_COLOR_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULTS: dict[str, Any] = {
    "text": "Hello World",
    "animation": "write",
    "animation_duration": 2.0,
    "hold_duration": 1.0,
    "font": "",
    "font_size": 96,
    "text_color": "#FFFFFF",
    "outline_color": "#000000",
    "outline_width": 0.0,
    "background": {"type": SOLID, "color": "#000000"},
    "resolution": "480p",
    "fps": 15,
}


class ParamsError(ValueError):
    """A parameter is missing, malformed, or outside the design limits."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _validated_text(value: Any) -> str:
    if not isinstance(value, str):
        raise ParamsError("text_invalid", "text must be a string.")
    if not value.strip():
        raise ParamsError("text_empty", "text must contain at least one non-space character.")
    if len(value) > TEXT_MAX_CHARS:
        raise ParamsError(
            "text_too_long",
            f"text must be {TEXT_MAX_CHARS} characters or fewer, got {len(value)}.",
        )
    line_count = len(value.split("\n"))
    if line_count > TEXT_MAX_LINES:
        raise ParamsError(
            "too_many_lines",
            f"text must be {TEXT_MAX_LINES} lines or fewer, got {line_count}.",
        )
    for char in value:
        if char != "\n" and unicodedata.category(char) == "Cc":
            raise ParamsError("text_control_character", "text may not contain control characters.")
    return value


def _validated_choice(name: str, value: Any, choices: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ParamsError(
            f"{name}_invalid",
            f"{name} must be one of {', '.join(choices)}, got {value!r}.",
        )
    return value


def _validated_int_choice(name: str, value: Any, choices: tuple[int, ...]) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in choices:
        raise ParamsError(
            f"{name}_invalid",
            f"{name} must be one of {', '.join(str(rate) for rate in choices)}, got {value!r}.",
        )
    return value


def _validated_number(name: str, value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ParamsError(f"{name}_invalid", f"{name} must be a number.")
    if not low <= float(value) <= high:
        raise ParamsError(
            f"{name}_out_of_range",
            f"{name} must be between {low} and {high}, got {value}.",
        )
    return float(value)


def _validated_int(name: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ParamsError(f"{name}_invalid", f"{name} must be a whole number.")
    if not low <= value <= high:
        raise ParamsError(
            f"{name}_out_of_range",
            f"{name} must be between {low} and {high}, got {value}.",
        )
    return value


def _validated_color(name: str, value: Any) -> str:
    if not isinstance(value, str) or not HEX_COLOR_PATTERN.match(value):
        raise ParamsError(
            f"{name}_invalid",
            f"{name} must be a hex color like #1A2B3C, got {value!r}.",
        )
    return value


def _validated_font(value: Any) -> str:
    """Return the font name. ``""`` (the default) and ``null`` mean the system face."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not value.strip():
        raise ParamsError("font_invalid", "font must be a non-empty font name or null.")
    if len(value) > FONT_NAME_MAX_CHARS:
        raise ParamsError(
            "font_invalid",
            f"font must be {FONT_NAME_MAX_CHARS} characters or fewer.",
        )
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ParamsError("font_invalid", "font may not contain control characters.")
    return value


def _validated_background(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ParamsError(
            "background_invalid",
            'background must be an object like {"type": "solid", "color": "#000000"}, '
            '{"type": "transparent"}, or {"type": "gradient", '
            '"colors": ["#000000", "#FFFFFF"]}.',
        )
    kind = value.get("type", SOLID)
    if kind not in BACKGROUND_TYPES:
        raise ParamsError(
            "background_invalid",
            f"background type must be {', '.join(f'{t!r}' for t in BACKGROUND_TYPES)}, "
            f"got {kind!r}.",
        )
    if kind == TRANSPARENT:
        if "color" in value:
            raise ParamsError("background_invalid", "a transparent background has no color.")
        unknown = sorted(set(value) - {"type"})
        if unknown:
            raise ParamsError(
                "params_field_unknown",
                f"unknown background fields: {', '.join(unknown)}.",
            )
        return {"type": TRANSPARENT}
    if kind == GRADIENT:
        if "color" in value:
            raise ParamsError(
                "background_invalid",
                "a gradient background has colors, not a single color.",
            )
        unknown = sorted(set(value) - {"type", "colors"})
        if unknown:
            raise ParamsError(
                "params_field_unknown",
                f"unknown background fields: {', '.join(unknown)}.",
            )
        raw_colors = value.get("colors")
        if not isinstance(raw_colors, list) or len(raw_colors) != GRADIENT_COLORS:
            raise ParamsError(
                "background_invalid",
                f"a gradient background has exactly {GRADIENT_COLORS} colors.",
            )
        colors = [
            _validated_color(f"background_colors_{index}", color)
            for index, color in enumerate(raw_colors)
        ]
        return {"type": GRADIENT, "colors": colors}
    if "colors" in value:
        raise ParamsError("background_invalid", "only a gradient background has colors.")
    unknown = sorted(set(value) - {"type", "color"})
    if unknown:
        raise ParamsError(
            "params_field_unknown",
            f"unknown background fields: {', '.join(unknown)}.",
        )
    color = _validated_color("background_color", value.get("color", "#000000"))
    return {"type": SOLID, "color": color}


def _field(raw: dict[str, Any], name: str) -> Any:
    return raw[name] if name in raw else DEFAULTS[name]


def validate_params(raw: Any) -> dict[str, Any]:
    """Return a complete, in-range parameter set built from a parsed JSON object."""
    if not isinstance(raw, dict):
        raise ParamsError("params_not_object", "the parameters file must contain a JSON object.")
    unknown = sorted(set(raw) - set(DEFAULTS))
    if unknown:
        raise ParamsError("params_field_unknown", f"unknown parameters: {', '.join(unknown)}.")

    params: dict[str, Any] = dict(DEFAULTS)
    params["text"] = _validated_text(_field(raw, "text"))
    params["animation"] = _validated_choice("animation", _field(raw, "animation"), ANIMATIONS)
    params["animation_duration"] = _validated_number(
        "animation_duration",
        _field(raw, "animation_duration"),
        *ANIMATION_DURATION_RANGE,
    )
    params["hold_duration"] = _validated_number(
        "hold_duration",
        _field(raw, "hold_duration"),
        *HOLD_DURATION_RANGE,
    )
    total = params["animation_duration"] + params["hold_duration"]
    if total > TOTAL_DURATION_MAX:
        raise ParamsError(
            "total_duration_too_long",
            f"animation plus hold must be {TOTAL_DURATION_MAX} seconds or fewer, got {total}.",
        )
    params["font"] = _validated_font(_field(raw, "font"))
    params["font_size"] = _validated_int("font_size", _field(raw, "font_size"), *FONT_SIZE_RANGE)
    params["text_color"] = _validated_color("text_color", _field(raw, "text_color"))
    params["outline_color"] = _validated_color("outline_color", _field(raw, "outline_color"))
    params["outline_width"] = _validated_number(
        "outline_width",
        _field(raw, "outline_width"),
        *OUTLINE_WIDTH_RANGE,
    )
    params["background"] = _validated_background(_field(raw, "background"))
    params["resolution"] = _validated_choice("resolution", _field(raw, "resolution"), RESOLUTIONS)
    params["fps"] = _validated_int_choice("fps", _field(raw, "fps"), FRAME_RATES)
    return params


def params_file_from_env() -> Path:
    """Return the parameters path named by ``MTS_PARAMS``."""
    raw_path = os.environ.get(PARAMS_ENV_VAR, "").strip()
    if not raw_path:
        raise ParamsError("params_file_missing", f"{PARAMS_ENV_VAR} names no parameters file.")
    return Path(raw_path)


def load_params(path: Path) -> dict[str, Any]:
    """Read, parse, and re-validate the parameters document at ``path``."""
    try:
        contents = path.read_text(encoding="utf-8")
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise ParamsError(
            "params_file_unreadable",
            f"the parameters file could not be read: {reason}.",
        ) from exc
    try:
        raw = json.loads(contents)
    except json.JSONDecodeError as exc:
        raise ParamsError(
            "params_not_json",
            f"parameters file is not valid JSON on line {exc.lineno}.",
        ) from exc
    return validate_params(raw)


def font_file_for(font_id: str) -> Path:
    """Return the bundled file for a whitelist font id."""
    return FONTS_DIR / f"{font_id.replace(' ', '')}{FONT_FILE_SUFFIX}"


def register_bundled_font(font_id: str) -> None:
    """Make a bundled font visible to Pango (the design).

    A name outside the whitelist is left alone: only a hand-written parameters file
    can ask for one, and then it means a font already installed on the system.
    """
    if not font_id or font_id not in BUNDLED_FONTS:
        return
    path = font_file_for(font_id)
    if not path.is_file():
        raise ParamsError("font_file_missing", f"no bundled font file named {path.name}.")
    if not manimpango.register_font(str(path)):
        raise ParamsError("font_registration_failed", f"{path.name} could not be loaded.")


def build_text(params: dict[str, Any]) -> Text:
    """Build the text mobject, with the outline drawn behind the fill."""
    text = Text(
        text=params["text"],
        font_size=params["font_size"],
        color=ManimColor(params["text_color"]),
        font=params["font"],
        stroke_width=0,
    )
    if params["outline_width"] > 0:
        text.set_stroke(
            color=ManimColor(params["outline_color"]),
            width=params["outline_width"],
            background=True,
        )
    return text


class _DirectionalFadeIn(FadeIn):
    """A fade in that starts from an offset position, the way a slide in looks."""

    def __init__(self, mobject: Text, offset: Any, **kwargs: Any) -> None:
        super().__init__(mobject, **kwargs)
        self.offset = offset
        self.final_center = mobject.get_center().copy()

    def begin(self) -> None:
        super().begin()
        self.mobject.shift(self.offset)

    def interpolate_mobject(self, alpha: float) -> None:
        super().interpolate_mobject(alpha)
        self.mobject.move_to(interpolate(self.final_center + self.offset, self.final_center, alpha))


#: Offsets far enough outside the frame that the text starts fully off screen.
SLIDE_OFFSETS: dict[str, Any] = {
    "slide_in_from_left": LEFT * 9.0,
    "slide_in_from_right": RIGHT * 9.0,
    "slide_in_from_bottom": DOWN * 5.5,
    "slide_in_from_top": UP * 5.5,
}


def _text_cursor(text: Text) -> Line:
    """A vertical bar as tall as the text, for the typing animations."""
    half = text.height / 2
    return Line(
        UP * half + RIGHT * half * 0.35,
        DOWN * half + RIGHT * half * 0.35,
        stroke_width=max(4.0, text.height * 5),
    )


def _letters(text: Text) -> list[VGroup]:
    return [sub for sub in text.submobjects if sub.width > 0 or sub.height > 0]


def _letter_lag(count: int) -> float:
    """Spread letter starts over most of the run, even for one long word."""
    return 0.85 / max(count, 1)


def _build_word_by_word(text: Text, run_time: float) -> Animation:
    """Fit the word reveal into the requested duration.

    ``AddTextWordByWord`` ignores ``run_time`` and derives its length from
    ``time_per_char``, so the pace is what has to carry the duration.
    """
    words = list(text)
    if not words:
        return AddTextWordByWord(text, run_time=run_time)
    pauses = sum(0.005 * len(word) ** 1.5 for word in words)
    chars = sum(len(word) for word in words)
    time_per_char = max((run_time - pauses) / chars, 0.02)
    return AddTextWordByWord(text, time_per_char=time_per_char)


def _build_type_cursor(text: Text, run_time: float) -> Animation:
    return TypeWithCursor(
        text,
        cursor=_text_cursor(text),
        leave_cursor_on=False,
        run_time=run_time,
    )


def _build_slide(animation_id: str) -> Any:
    def build(text: Text, run_time: float) -> Animation:
        return _DirectionalFadeIn(text, SLIDE_OFFSETS[animation_id], run_time=run_time)

    return build


def _build_letters_pop(text: Text, run_time: float) -> Animation:
    letters = _letters(text)
    return LaggedStart(
        *[GrowFromCenter(letter) for letter in letters],
        lag_ratio=_letter_lag(len(letters)),
        run_time=run_time,
        introducer=True,
    )


def _build_letters_rise(text: Text, run_time: float) -> Animation:
    letters = _letters(text)
    return LaggedStart(
        *[_DirectionalFadeIn(letter, DOWN * 0.6) for letter in letters],
        lag_ratio=_letter_lag(len(letters)),
        run_time=run_time,
        introducer=True,
    )


def _build_fade_then_flash(text: Text, run_time: float) -> Animation:
    return LaggedStart(
        FadeIn(text, run_time=0.55 * run_time),
        Flash(
            point=text.get_center(),
            line_length=0.45,
            flash_radius=text.width * 0.55 + 0.6,
            run_time=0.5 * run_time,
        ),
        lag_ratio=0.7,
        run_time=run_time,
        introducer=True,
    )


def _build_fade_then_circumscribe(text: Text, run_time: float) -> Animation:
    return LaggedStart(
        FadeIn(text, run_time=0.5 * run_time),
        Circumscribe(text, run_time=0.55 * run_time),
        lag_ratio=0.6,
        run_time=run_time,
        introducer=True,
    )


def _build_wiggle_in(text: Text, run_time: float) -> Animation:
    return LaggedStart(
        FadeIn(text, run_time=0.45 * run_time),
        Wiggle(text, n_wiggles=2, run_time=0.6 * run_time),
        lag_ratio=0.65,
        run_time=run_time,
        introducer=True,
    )


def _build_bounce_in(text: Text, run_time: float) -> Animation:
    return GrowFromCenter(text, run_time=run_time, rate_func=ease_out_back)


def _build_grow_edge(edge: Any) -> Any:
    def build(text: Text, run_time: float) -> Animation:
        return GrowFromEdge(text, edge, run_time=run_time)

    return build


#: The one place that maps an animation id onto its Manim animation.
ANIMATION_BUILDERS: dict[str, Any] = {
    "write": lambda text, run_time: Write(text, run_time=run_time),
    "typewriter": lambda text, run_time: AddTextLetterByLetter(text, run_time=run_time),
    "word_by_word": _build_word_by_word,
    "type_cursor": _build_type_cursor,
    "draw_border": lambda text, run_time: DrawBorderThenFill(text, run_time=run_time),
    "fade_in": lambda text, run_time: FadeIn(text, run_time=run_time),
    **{name: _build_slide(name) for name in SLIDE_OFFSETS},
    "grow_from_center": lambda text, run_time: GrowFromCenter(text, run_time=run_time),
    "bounce_in": _build_bounce_in,
    "grow_from_bottom": _build_grow_edge(DOWN),
    "grow_from_top": _build_grow_edge(UP),
    "grow_from_left": _build_grow_edge(LEFT),
    "grow_from_right": _build_grow_edge(RIGHT),
    "spin_in": lambda text, run_time: SpinInFromNothing(text, run_time=run_time),
    "spiral_in": lambda text, run_time: SpiralIn(text, run_time=run_time),
    "letters_pop": _build_letters_pop,
    "letters_rise": _build_letters_rise,
    "fade_then_flash": _build_fade_then_flash,
    "fade_then_circumscribe": _build_fade_then_circumscribe,
    "wiggle_in": _build_wiggle_in,
}


ANIMATIONS = tuple(ANIMATION_BUILDERS)


def build_animation(text: Text, params: dict[str, Any]) -> Animation:
    """Map the design animation ids onto their Manim animations."""
    builder = ANIMATION_BUILDERS.get(params["animation"])
    if builder is None:
        raise ParamsError("animation_invalid", f"unsupported animation {params['animation']!r}.")
    return builder(text, params["animation_duration"])


class MmsTextScene(Scene):
    """Render one animated-text clip from the parameters file named by ``MTS_PARAMS``."""

    def setup(self) -> None:
        self.params: dict[str, Any] = load_params(params_file_from_env())
        register_bundled_font(self.params["font"])
        background = self.params["background"]
        if background["type"] in ALPHA_TYPES:
            # The alpha channel comes from ``-t`` / ``--transparent``, which must
            # already be on the command line: the camera sizes its pixel array
            # when the scene is built, so raising the flag here would be too late
            # and the video would come out opaque. A gradient arrives here the same
            # way; its colors are added back by the composite step.
            if not config.transparent:
                raise ParamsError(
                    "background_flag_missing",
                    "a transparent render needs the --transparent flag on the command line.",
                )
            return
        background_color = ManimColor(background["color"])
        self.camera.background_color = background_color
        config.background_color = background_color

    def construct(self) -> None:
        text = build_text(self.params)
        self.play(build_animation(text, self.params))
        hold_duration = self.params["hold_duration"]
        if hold_duration > 0:
            self.wait(hold_duration)
