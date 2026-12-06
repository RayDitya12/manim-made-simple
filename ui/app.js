/**
 * The interface: options in, controls built, presets applied, render requested, video played or
 * saved, saved videos cleared, and the language chosen and switched (tasks 3.1 to 3.5,
 * 4.3 and 6.5, the design).
 *
 * Four rules shape this file:
 *
 * 1. The form is built from `GET /api/options`, never from numbers written here, so a limit
 *    changed in `backend/app/models.py` is the only change needed (the design).
 * 2. Nothing reaches the DOM as markup. Elements are constructed and filled with
 *    `textContent`, so neither a translation nor the user's own text is ever parsed as HTML.
 * 3. Every string the user reads comes from `i18n.js`. The literals below that look like copy
 *    are the English fallbacks the design defines for an error object, and the locale's
 *    `error.*` key wins over each of them whenever it exists.
 * 4. Every request owns a token, so Cancel retires the loop that is waiting instead of racing
 *    it. The job itself is left running: the design says a render in progress is not
 *    interrupted by the queue, and its file still reaches the cache.
 */

import {
  DEFAULT_LOCALE,
  NATIVE_NAMES,
  applyDocumentTitle,
  applyText,
  errorText,
  loadLocale,
  locale,
  number,
  pickLocale,
  seconds,
  systemLanguages,
  t,
} from "/i18n.js";

const ENDPOINTS = {
  options: "/api/options",
  fonts: "/api/fonts",
  health: "/api/health",
  render: "/api/render",
  job: "/api/jobs/",
  video: "/api/videos/",
  clearCache: "/api/cache/clear",
  settings: "/api/settings",
};

/** The background type that renders a WebM alpha clip shown over a checkerboard.
 *  The id and extension arrive from `/api/options`; these are the values the pane reacts to. */
const TRANSPARENT_BACKGROUND = "transparent";
const TRANSPARENT_VIDEO_SUFFIX = ".webm";

/** The two-color background composited with FFmpeg into a plain MP4. The
 *  pane paints the picked ramp behind the preview slate while this type is chosen. */
const GRADIENT_BACKGROUND = "gradient";

/** The query the design defines for a video served as an attachment. */
const DOWNLOAD_QUERY = "?download=1";

/** The ready-made style documents the picker offers. A static file, like the
 *  locale files, because a preset is copy-adjacent data the UI reads and never the backend. */
const PRESETS_ENDPOINT = "/presets.json";

/** How often a running job is polled. Render progress is not reliably known, so the UI shows
 *  a status sentence rather than a percentage (the design). */
const POLL_MS = 400;

/** The statuses after which polling stops. */
const FINAL_STATUSES = new Set(["done", "failed"]);

/** The theme choices the header offers. `auto` paints no attribute at all, which leaves the
 *  stylesheet's `color-scheme: light dark` -- and with it the system -- in charge. */
const THEMES = ["auto", "light", "dark"];

/**
 * The media query the stylesheet already obeys. The same answer decides whether a finished
 * video starts by itself: a person who asked the system to reduce motion is not asking for a
 * clip to start moving in front of them, and `status.press_play` already tells them to press
 * play (the design).
 */
const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";

/**
 * How a slider's value is spoken. A range announces a bare number, which is no answer for a
 * duration, so a field that has a unit names one through `aria-valuetext`. The words come from
 * `Intl`, which owns the plural and the decimal separator with it (the design), so they
 * are not copy in the locale files. An outline width is a plain number with no unit to name.
 */
const UNIT_FORMATTERS = { seconds };

/**
 * One entry per the design field: the control that edits it and the hint under it.
 * `limit` names the entry in `/api/options` that supplies min and max.
 *
 * `kind: "slider"` is the pair the design asks for: a range the user can drag and a
 * number they can type. The number box holds the submitted value, so browser validation and
 * `currentParams` work exactly as they do for a plain number field.
 */
const CONTROLS = {
  text: { kind: "textarea", hint: "hint.text" },
  animation: { kind: "select", hint: null },
  font: { kind: "select", hint: null },
  font_size: {
    kind: "number",
    limit: "font_size",
    step: 1,
    integer: true,
    hint: "hint.points",
  },
  animation_duration: {
    kind: "slider",
    limit: "animation_duration",
    step: 0.1,
    unit: "seconds",
    hint: "hint.seconds",
  },
  hold_duration: {
    kind: "slider",
    limit: "hold_duration",
    step: 0.1,
    unit: "seconds",
    hint: "hint.seconds",
  },
  text_color: { kind: "color", hint: null },
  outline_color: { kind: "color", hint: null },
  outline_width: {
    kind: "slider",
    limit: "outline_width",
    step: 0.1,
    unit: null,
    hint: "hint.number",
  },
  background_type: { kind: "select", hint: null },
  background_color: { kind: "color", hint: null },
  background_color2: { kind: "color", hint: null },
  resolution: { kind: "select", hint: null },
  fps: { kind: "select", hint: null },
};

/** Field order and grouping on screen; a row with a `legend` becomes a `<fieldset>`. */
const ROWS = [
  { fields: ["preset"], build: buildPresetField },
  { fields: ["text"] },
  { fields: ["animation"] },
  { fields: ["font"] },
  { fields: ["font_size"] },
  {
    fields: ["animation_duration", "hold_duration"],
    legend: "group.duration",
    hint: "hint.total",
  },
  { fields: ["text_color", "outline_color", "outline_width"] },
  { fields: ["background_type", "background_color", "background_color2"] },
];

// the output settings belong beside the preview they size, in the output pane.
// owner decision: resolution and frame rate are two choices, so they are two
// controls in one row -- Generate and Download both render exactly what they say.
const ROWS_OUTPUT = [{ fields: ["resolution", "fps"] }];

/** The ids in the markup this script drives, mapped to the name used below. */
const ELEMENT_IDS = {
  appName: "app-name",
  language: "language",
  languageFlag: "language-flag",
  languageLabel: "language-label",
  theme: "theme",
  status: "job-status",
  skeleton: "skeleton",
  settings: "settings",
  fields: "fields",
  outputFields: "output-fields",
  generate: "generate",
  download: "download",
  cancel: "cancel",
  retry: "retry",
  busy: "busy",
  error: "job-error",
  errorText: "job-error-text",
  player: "player",
  frame: "preview-frame",
  frameText: "preview-frame-text",
  frameMeta: "preview-meta",
  check: "env-check",
  checkList: "env-check-list",
  checkNote: "env-check-note",
  checkButton: "env-recheck",
  storage: "storage",
  clearButton: "clear-cache",
};

let options = null;

/** The font families answered by `/api/fonts`, kept as `{ bundled, system }`.
 *  `null` when the request failed; the form then offers the bundled ids from
 *  `/api/options`, which is what the interface did before this endpoint existed. */
let fontLists = null;

/** The last document read from or written to `ENDPOINTS.settings`; `null` when the backend
 *  has nothing remembered. Kept in sync locally on every write so a second change in the
 *  same visit does not lose the first while the request is in flight. */
let remembered = null;

/** The style documents loaded from `PRESETS_ENDPOINT`; empty when the file
 *  cannot be read, which leaves the form exactly as it was before presets existed. */
let presets = [];

/** The preset the form currently matches, or `""`. A manual edit that carries the fields away
 *  from it returns the picker to "Custom". */
let selectedPreset = "";

const view = {};

/** Raised by every new request and by Cancel. A wait whose token is no longer the current one
 *  has been superseded, so it returns without touching the screen. */
let runToken = 0;

/** Which button `Try again` presses. The form is read again when it is, so the user can fix
 *  what the error complained about and press it without a second step (the design). */
let lastAction = null;

/** The last sentence the status line showed, with the numbers it was said with, and the last
 *  error object the callout showed. A language switch re-says both in the new locale, so the line
 *  under a running render never goes silent or keeps an English sentence after the user asks for
 *  Indonesian. */
let lastStatusKey = null;
let lastStatusParams = null;
let lastError = null;

/** The `GET /api/health` body: which interpreter, which Manim and which FFmpeg this backend
 *  found on this machine when it answered. `null` until it does, so the self-check
 *  panel can stay off the screen instead of stating a status nobody measured. */
let health = null;

/** A failure that already has the documented shape the error line shows. */
class ApiFailure extends Error {
  constructor(api) {
    super(api.code);
    this.api = api;
  }
}

function fieldId(name) {
  return `f-${name}`;
}

function sliderId(name) {
  return `f-${name}-slider`;
}

function labelId(name) {
  return `l-${name}`;
}

function hintId(name) {
  return `f-${name}-hint`;
}

/** Ask for JSON. Any failure, including a backend that is not listening, becomes an
 *  :class:`ApiFailure` with a code the locale files can translate. */
async function requestJson(url, init) {
  let response;
  try {
    response = await fetch(url, init);
  } catch {
    throw new ApiFailure({
      code: "unreachable",
      message: "the app could not be reached.",
      params: {},
    });
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiFailure(
      body?.error ?? { code: `http_${response.status}`, params: {} },
    );
  }
  return body;
}

/** The `/api/options` entry for one background type, or `undefined`. */
function backgroundEntry(kind) {
  return options.background_types.find((entry) => entry.id === kind);
}

/** The value `/api/options` proposes for one field. */
function valueFor(name) {
  if (name === "background_type") {
    return options.defaults.background.type;
  }
  if (name === "background_color") {
    return options.defaults.background.color;
  }
  if (name === "background_color2") {
    // The gradient's lower color, from the same options entry that declares the
    // type needs two colors at all.
    return (
      backgroundEntry(GRADIENT_BACKGROUND)?.default_colors?.[1] ?? "#FFFFFF"
    );
  }
  return options.defaults[name];
}

function valueOf(name) {
  const node = document.getElementById(fieldId(name));
  return node ? node.value : valueFor(name);
}

/** The min and max `/api/options` advertises for one numeric field. */
function limitsOf(config) {
  return options.limits[config.limit];
}

/** The `<option>` list one select shows, every entry from the options response. */
function choicesFor(name) {
  if (name === "animation") {
    return options.animations.map((id) => ({
      value: id,
      label: t(`option.animation.${id}`),
    }));
  }
  if (name === "font") {
    // Font names are product names, not copy: never translated (the design).
    if (fontLists === null) {
      return options.fonts.map((id) => ({ value: id, label: id }));
    }
    const bundled = fontLists.bundled.map((id) => ({
      value: id,
      label: id,
      group: t("option.font.group.bundled"),
    }));
    const installed = fontLists.system
      .filter((id) => !fontLists.bundled.includes(id))
      .map((id) => ({
        value: id,
        label: id,
        group: t("option.font.group.system"),
      }));
    return [...bundled, ...installed];
  }
  if (name === "background_type") {
    return options.background_types.map((entry) => ({
      value: entry.id,
      label: t(`option.background.${entry.id}`),
      available: entry.available,
    }));
  }
  if (name === "resolution") {
    // Resolution and frame rate names are figures, not copy: never translated, the same
    // rule as font names (the design).
    return options.resolutions.map((entry) => ({
      value: entry.id,
      label: `${entry.id} · ${number(entry.width)} \u00d7 ${number(entry.height)}`,
    }));
  }
  return options.frame_rates.map((rate) => ({
    value: String(rate),
    label: `${number(rate)} fps`,
  }));
}

function hintNode(key, params, id) {
  const hint = document.createElement("span");
  hint.className = "hint";
  hint.id = id;
  hint.textContent = t(key, params);
  return hint;
}

/** The numbers a hint interpolates, straight from the advertised limits. */
function hintParams(name) {
  if (name === "text") {
    const limits = options.limits.text;
    return { chars: number(limits.max_chars), lines: number(limits.max_lines) };
  }
  const range = options.limits[CONTROLS[name].limit];
  return { min: number(range.min), max: number(range.max) };
}

function buildControl(name) {
  const config = CONTROLS[name];
  let control;
  if (config.kind === "textarea") {
    control = document.createElement("textarea");
    control.rows = options.limits.text.max_lines;
    control.maxLength = options.limits.text.max_chars;
  } else if (config.kind === "select") {
    control = document.createElement("select");
    for (const choice of choicesFor(name)) {
      const entry = document.createElement("option");
      entry.value = choice.value;
      entry.textContent = choice.label;
      entry.disabled = choice.available === false;
      if (choice.group === undefined) {
        control.append(entry);
        continue;
      }
      let section = control.querySelector(`optgroup[label="${choice.group}"]`);
      if (section === null) {
        section = document.createElement("optgroup");
        section.label = choice.group;
        control.append(section);
      }
      section.append(entry);
    }
  } else {
    control = document.createElement("input");
    if (config.kind === "color") {
      control.type = "color";
    } else {
      control.type = "number";
      control.min = limitsOf(config).min;
      control.max = limitsOf(config).max;
      control.step = config.step;
    }
  }
  control.id = fieldId(name);
  control.name = name;
  control.value = valueFor(name);
  return control;
}

/**
 * The range beside a `kind: "slider"` field. It is named by the field's own visible label and
 * can only land on a value inside the advertised limits, so it never needs to report an error;
 * the number box next to it carries the submitted value and the browser's validation.
 */
function buildSlider(name, config) {
  const slider = document.createElement("input");
  slider.type = "range";
  slider.id = sliderId(name);
  slider.min = limitsOf(config).min;
  slider.max = limitsOf(config).max;
  slider.step = config.step;
  slider.value = valueFor(name);
  slider.setAttribute("aria-labelledby", labelId(name));
  return slider;
}

/** Write the value, in the field's own unit, where a screen reader can find it. */
function paintSlider(slider, config) {
  const say = config.unit ? UNIT_FORMATTERS[config.unit] : null;
  if (say) {
    slider.setAttribute("aria-valuetext", say(slider.valueAsNumber));
  }
}

/** Bring every slider back to the number box beside it, after a build or a restore. */
function syncSliders() {
  for (const [name, config] of Object.entries(CONTROLS)) {
    if (config.kind !== "slider") {
      continue;
    }
    const box = document.getElementById(fieldId(name));
    const slider = document.getElementById(sliderId(name));
    if (!Number.isNaN(box.valueAsNumber)) {
      slider.value = box.value;
    }
    paintSlider(slider, config);
  }
}

/**
 * One labelled control: `<label>`, the control (or the slider and number pair), and the
 * persistent helper text that states the limit (modern-web-guidance `forms`: keep constraints
 * visible, not placeholder-only). `groupHintId` adds a row-level hint without replacing the
 * field's own.
 */
function buildField(name, groupHintId) {
  const config = CONTROLS[name];
  const wrap = document.createElement("div");
  wrap.className = "field";

  const label = document.createElement("label");
  label.id = labelId(name);
  label.htmlFor = fieldId(name);
  label.textContent = t(`field.${name}.label`);

  const control = buildControl(name);
  const ownHint = config.hint
    ? hintNode(config.hint, hintParams(name), hintId(name))
    : null;
  const describedBy = [ownHint?.id, groupHintId].filter(Boolean).join(" ");
  if (describedBy) {
    control.setAttribute("aria-describedby", describedBy);
  }

  wrap.append(label);
  if (config.kind === "slider") {
    const slider = buildSlider(name, config);
    if (describedBy) {
      slider.setAttribute("aria-describedby", describedBy);
    }
    slider.addEventListener("input", () => {
      control.value = slider.value;
      paintSlider(slider, config);
    });
    control.addEventListener("input", () => {
      if (!Number.isNaN(control.valueAsNumber)) {
        slider.value = control.value;
      }
      paintSlider(slider, config);
    });
    paintSlider(slider, config);
    const pair = document.createElement("div");
    pair.className = "pair";
    pair.append(slider, control);
    wrap.append(pair);
  } else {
    wrap.append(control);
  }
  if (ownHint) {
    wrap.append(ownHint);
  }
  return wrap;
}

function buildRow(row) {
  if (row.build) {
    return row.build();
  }
  if (!row.legend) {
    const fields = row.fields.map((name) => buildField(name));
    if (fields.length === 1) {
      return fields[0];
    }
    const wrap = document.createElement("div");
    wrap.className = "row";
    wrap.replaceChildren(...fields);
    return wrap;
  }

  const hint = hintNode(
    row.hint,
    { max: number(options.limits.total_duration_max) },
    "f-total-hint",
  );
  const box = document.createElement("fieldset");
  box.className = "group";
  const legend = document.createElement("legend");
  legend.textContent = t(row.legend);
  box.append(
    legend,
    ...row.fields.map((name) => buildField(name, hint.id)),
    hint,
  );
  return box;
}

function buildForm() {
  view.fields.replaceChildren(...ROWS.map(buildRow));
  view.outputFields.replaceChildren(...ROWS_OUTPUT.map(buildRow));
  for (const name of [
    "text",
    "text_color",
    "outline_color",
    "background_color",
    "background_color2",
  ]) {
    document
      .getElementById(fieldId(name))
      .addEventListener("input", paintPreview);
  }
  document
    .getElementById(fieldId("background_type"))
    .addEventListener("change", paintPreview);
  for (const name of ["resolution", "fps"]) {
    document
      .getElementById(fieldId(name))
      .addEventListener("change", sizePlayer);
  }
  // A manual edit that carries the fields away from the chosen preset returns the picker to
  // "Custom"; `refreshPresetSelection` ignores the event once nothing matches anyway.
  view.fields.addEventListener("input", refreshPresetSelection);
  view.fields.addEventListener("change", refreshPresetSelection);
}

/**
 * The language picker in the header (the design).
 *
 * Its options name each language in that language itself, from `NATIVE_NAMES` in `i18n.js`,
 * never from the locale files: the list is a way of asking "which of these can you read", so
 * translating it would defeat it. The selected entry is the locale already on screen, whatever
 * decided it, so the switcher shows the truth rather than only an override.
 */
function buildLanguage() {
  const select = view.language;
  select.replaceChildren();
  for (const id of Object.keys(NATIVE_NAMES)) {
    const entry = document.createElement("option");
    entry.value = id;
    entry.textContent = NATIVE_NAMES[id];
    select.append(entry);
  }
  select.value = locale();
  paintLanguageFlag();
  select.addEventListener("change", () => switchLocale(select.value));
}

/**
 * Show the flag of the language on screen. The two drawings live in
 * `index.html` hidden; this only flips which one is visible, so the markup never
 * carries language-dependent copy and the flag cannot disagree with the select.
 */
function paintLanguageFlag() {
  for (const flag of view.languageFlag.children) {
    flag.toggleAttribute("hidden", flag.dataset.locale !== locale());
  }
}

/**
 * The style presets.
 *
 * A preset is a full the design document sitting in `ui/presets.json`, and this function
 * is the only place its fields are read. It copies through `allowedValue`, so a value the
 * backend no longer accepts is left at the form's default rather than typed into a control,
 * and a preset that renames a field simply never reaches it. The values land exactly where a
 * typed edit would, so Generate, Download and the remembered settings all work off the same
 * form with no preset-specific path.
 */
function applyPresetParams(params) {
  for (const [name, value] of presetFormValues(params)) {
    const usable = allowedValue(name, value);
    if (usable !== null) {
      document.getElementById(fieldId(name)).value = usable;
    }
  }
}

/**
 * The (control, value) pairs a preset document stands for. The one `background` object arrives
 * split into the controls that edit it, and an absent `colors` entry is held back rather than
 * cleared, so a preset never parks a broken value in the gradient pickers.
 */
function presetFormValues(params) {
  const entries = [];
  for (const [name, value] of Object.entries(params)) {
    if (name !== "background") {
      entries.push([name, value]);
    }
  }
  const background = params.background ?? {};
  const gradient = background.type === GRADIENT_BACKGROUND;
  entries.push(["background_type", background.type]);
  entries.push([
    "background_color",
    gradient ? background.colors?.[0] : background.color,
  ]);
  if (gradient && background.colors?.[1] !== undefined) {
    entries.push(["background_color2", background.colors[1]]);
  }
  return entries;
}

/** Whether the form right now holds one preset's values, field by field. The comparison ignores
 *  letter case because a native color box hands back the hex the user picked in lowercase, while
 *  a preset spells it as written: `#FFFFFF` and `#ffffff` are the same color. */
function matchesPreset(preset) {
  return presetFormValues(preset.params).every(([name, value]) => {
    const allowed = allowedValue(name, value);
    return (
      allowed === null ||
      valueOf(name).toLowerCase() === String(allowed).toLowerCase()
    );
  });
}

/** Return the picker to "Custom" unless the form still holds the selected preset's values. */
function refreshPresetSelection() {
  const select = document.getElementById(fieldId("preset"));
  if (!select) {
    return;
  }
  const preset = presets.find((entry) => entry.id === selectedPreset);
  if (selectedPreset !== "" && !(preset && matchesPreset(preset))) {
    selectedPreset = "";
  }
  select.value = selectedPreset;
}

/**
 * The picker itself: a label and a select, built the way `buildField` builds a parameter row,
 * but named `preset` because it is not one of the design fields. Its first option,
 * "Custom", is the empty value the form rests on whenever the fields say something the chosen
 * preset no longer says.
 */
function buildPresetField() {
  const wrap = document.createElement("div");
  wrap.className = "field field--preset";
  wrap.hidden = presets.length === 0;

  const label = document.createElement("label");
  label.id = labelId("preset");
  label.htmlFor = fieldId("preset");
  label.textContent = t("field.preset.label");

  const select = document.createElement("select");
  select.id = fieldId("preset");
  select.setAttribute("aria-labelledby", label.id);
  const custom = document.createElement("option");
  custom.value = "";
  custom.textContent = t("option.preset.none");
  select.append(custom);
  for (const preset of presets) {
    const entry = document.createElement("option");
    entry.value = preset.id;
    entry.textContent = t(`option.preset.${preset.id}`);
    select.append(entry);
  }
  select.value = selectedPreset;

  // ``input``, not ``change``: a native commit fires ``input`` first, and the form-level
  // ``input`` listener below would otherwise reset this select back to "Custom" before the
  // preset ever applies. The first user event is the one that has to set ``selectedPreset``.
  select.addEventListener("input", () => {
    const preset = presets.find((entry) => entry.id === select.value);
    if (!preset) {
      selectedPreset = "";
      return;
    }
    selectedPreset = preset.id;
    applyPresetParams(preset.params);
    syncSliders();
    paintPreview();
    sizePlayer();
  });

  wrap.append(label, select);
  return wrap;
}

/**
 * The preset documents. A missing or malformed file costs the picker and nothing
 * else: the row stays hidden and every control works as it did before presets existed, so this
 * convenience can never be the reason the page fails to open.
 */
async function loadPresets() {
  try {
    const payload = await requestJson(PRESETS_ENDPOINT);
    return Array.isArray(payload?.presets) ? payload.presets : [];
  } catch {
    return [];
  }
}

/** The three programs `/api/health` reports, in the order a person reading a problem wants them:
 *  the interpreter, then Manim, then FFmpeg. Each entry names the version field of
 *  the payload and the locale key that spells the program out, so a row never claims a number for
 *  a program the backend did not find. */
const CHECK_COMPONENTS = [
  { version: "python_version", label: "check.component.python" },
  { version: "manim_version", label: "check.component.manim" },
  { version: "ffmpeg_version", label: "check.component.ffmpeg" },
];

/** One row of the list: the program, and its version or the word for not finding it. */
function checkRow(component) {
  const row = document.createElement("li");
  row.className = "check-row";
  const name = document.createElement("span");
  name.className = "check-name";
  name.textContent = t(component.label);
  const value = document.createElement("span");
  const found = health?.[component.version] ?? null;
  value.className = found === null ? "check-value is-missing" : "check-value";
  value.textContent = found === null ? t("check.missing") : String(found);
  row.append(name, value);
  return row;
}

/** Draw the panel from the payload the backend last read off this machine. The row is what names
 *  the program that is missing, so the sentence under the list is only the code's own translation
 *  -- the same path a failed render takes, which is why one problem is worded one way wherever it
 *  surfaces and never twice in one line. */
function renderCheck() {
  if (health === null) {
    return;
  }
  view.checkList.replaceChildren(...CHECK_COMPONENTS.map(checkRow));
  const problem = health.error;
  view.checkNote.hidden = problem === null || problem === undefined;
  view.checkNote.textContent = view.checkNote.hidden ? "" : errorText(problem);
  // a healthy machine has nothing to report, and the panel was the tallest
  // permanent guest in the form. It opens only when something is missing; a recheck that
  // finds everything says so on the polite status line instead.
  view.check.hidden = problem === null || problem === undefined;
}

/** Ask this backend what it can run here. Called without waiting: the panel is a report, not a
 *  gate, and a backend that never answers has nothing measured to say. The render request reports
 *  that failure on its own, in the callout, so nothing here invents a status to cover for it. */
async function loadEnvironment() {
  try {
    health = await requestJson(ENDPOINTS.health);
    renderCheck();
  } catch {
    health = null;
    view.check.hidden = true;
  }
}

/** Ask again, for the person who has just installed what was missing. `/api/health` reads the
 *  machine per request, so this does pick up a change made after the app started. The answer is
 *  announced through the polite line the page already has, because a third live region would talk
 *  over the two that carry a render. */
function recheckEnvironment() {
  view.checkButton.disabled = true;
  loadEnvironment().finally(() => {
    view.checkButton.disabled = false;
    if (health === null) {
      setStatus("status.check_unreachable");
      return;
    }
    setStatus(health.error ? "status.check_missing" : "status.check_ok");
  });
}

/**
 * Forget the videos this app saved (the design). Nothing else moves: the
 * settings are in local storage, the render logs stay beside the videos, and asking for the same
 * text again only takes longer. The player is closed first, because its file is the one being
 * deleted and a clip left on screen would run out of buffer with no sentence to say why. The
 * button is held down while the request is in flight, the way the self-check holds its own, and
 * nothing is offered as a retry: pressing it again is the retry, and the callout says so.
 */
async function clearCache() {
  view.clearButton.disabled = true;
  try {
    const answer = await requestJson(ENDPOINTS.clearCache, { method: "POST" });
    resetOutput();
    setStatus("status.cache_cleared", { count: number(answer.removed) });
  } catch (failure) {
    showError(
      failure.api ?? { code: "unexpected", params: {} },
      null,
      "status.clear_failed",
    );
  } finally {
    view.clearButton.disabled = false;
  }
}

/** The values every control holds right now, in the shape :func:`applyFormValues` writes back.
 *  The background object is split into its controls, so a language switch keeps the choice
 *  of transparent, the gradient pair, the values a preset put
 *  there, and the colors the user had parked beside them. */
function currentFormValues() {
  const values = currentParams();
  delete values.background;
  values.background_type = valueOf("background_type");
  values.background_color = valueOf("background_color");
  values.background_color2 = valueOf("background_color2");
  return values;
}

/** Put a set of values back into the controls, used when a language switch rebuilds the form. */
function applyFormValues(values) {
  for (const [name, value] of Object.entries(values)) {
    const node = document.getElementById(fieldId(name));
    if (node) {
      node.value = value;
    }
  }
}

/**
 * Switch the whole interface to one locale and remember the choice (the design).
 *
 * The form is rebuilt rather than patched, because a translated string sits in three different
 * kinds of place: `data-i18n` text, an option label chosen when the control was built, and an
 * `aria-valuetext` or hint whose numbers `Intl` formatted for the old locale. Rebuilding is the
 * one path that refreshes all three, and the values are put back around it so the user's work is
 * untouched. What the user typed for the video is never translated (the design).
 */
async function switchLocale(requested) {
  if (!Object.hasOwn(NATIVE_NAMES, requested) || requested === locale()) {
    view.language.value = locale();
    return;
  }
  remember({ locale: requested });
  const values = currentFormValues();
  const wasFormVisible = !view.settings.hidden;
  await loadLocale(requested);
  applyText(document);
  applyDocumentTitle(options.app.name);
  if (wasFormVisible) {
    buildForm();
    applyFormValues(values);
    syncSliders();
    paintPreview();
    sizePlayer();
  }
  // A failed render shows both lines at once, so each is re-said from what it remembers instead
  // of the error hiding the status behind an else.
  if (lastStatusKey !== null) {
    setStatus(lastStatusKey, lastStatusParams);
  }
  if (lastError !== null) {
    view.errorText.textContent = errorText(lastError);
  }
  if (health !== null) {
    renderCheck();
  }
  view.language.value = requested;
  paintLanguageFlag();
}

/**
 * The locale this visit opens in: the remembered override when the document holds one this
 * app offers, otherwise the language the system reports (the design).
 */
function openingLocale() {
  const storedLocale =
    typeof remembered?.locale === "string" ? remembered.locale : null;
  if (storedLocale !== null && Object.hasOwn(NATIVE_NAMES, storedLocale)) {
    return storedLocale;
  }
  return pickLocale(systemLanguages());
}

/** The theme this visit opens in: the remembered override when the document holds one,
 *  otherwise the system (the design). A value the control does not offer falls back
 *  to `auto` rather than painting an attribute no stylesheet rule answers to. */
function openingTheme() {
  const stored =
    typeof remembered?.theme === "string" ? remembered.theme : null;
  return stored !== null && THEMES.includes(stored) ? stored : "auto";
}

/** Pin or release the scheme. `auto` removes the attribute, which is the whole mechanism:
 *  with no `data-theme` the stylesheet's `color-scheme: light dark` follows the system. */
function applyTheme(choice) {
  if (choice === "auto") {
    delete document.documentElement.dataset.theme;
  } else {
    document.documentElement.dataset.theme = choice;
  }
}

/**
 * Paint the interface in one locale, giving up quietly if its file cannot be read. Used twice:
 * before the options arrive, so an app that cannot be reached can still answer in the user's
 * language, and again as the real load once they have.
 */
async function tryLocale(id) {
  try {
    await loadLocale(id);
    return true;
  } catch {
    return false;
  }
}

/**
 * Paint the frame the video will be drawn on: the background and text color that were picked,
 * and the line of text as it was typed. This is the same three values the render receives, so
 * the slate is the real output at the real shape rather than a picture of an idea of it. A
 * transparent background turns the frame into the checkerboard (the design)
 * and parks the color picker, which has nothing to set there. A gradient background (the plan,
 * 4.2) paints the picked ramp on the frame and shows the second color picker. The
 * font is not mirrored, because the interface cannot show the fonts the renderer registers,
 * and the size here follows the frame, not the `font_size` field, which counts in the video's
 * own units. A custom property is the only thing this file writes to a style: the rules stay
 * in `styles.css`.
 */
function paintPreview() {
  const kind = valueOf("background_type");
  view.output.dataset.background = kind;
  const colorControl = document.getElementById(fieldId("background_color"));
  if (colorControl) {
    // A transparent background has no color to pick (the design), but the box
    // keeps its value so switching back restores what the user had.
    colorControl.disabled = kind === TRANSPARENT_BACKGROUND;
  }
  const secondControl = document.getElementById(fieldId("background_color2"));
  if (secondControl) {
    // Only a gradient has a second color to name; the entry is hidden, not disabled,
    // so a keyboard user never lands on a picker with nothing to set.
    secondControl.closest(".field").hidden = kind !== GRADIENT_BACKGROUND;
  }
  view.output.style.setProperty(
    "--preview-background",
    kind === GRADIENT_BACKGROUND
      ? `linear-gradient(to bottom, ${valueOf("background_color")}, ${valueOf("background_color2")})`
      : valueOf("background_color"),
  );
  view.output.style.setProperty("--preview-color", valueOf("text_color"));
  view.frameText.textContent = valueOf("text");
}

/** Keep the player at the size the chosen resolution produces, so the pane does not jump,
 *  and say under the frame what the two selects add up to: shape and frame rate. */
function sizePlayer() {
  const shape = options.resolutions.find(
    (entry) => entry.id === valueOf("resolution"),
  );
  if (!shape) {
    return;
  }
  view.player.width = shape.width;
  view.player.height = shape.height;
  view.output.style.setProperty(
    "--preview-ratio",
    `${shape.width} / ${shape.height}`,
  );
  view.frameMeta.textContent = [
    `${number(shape.width)} \u00d7 ${number(shape.height)}`,
    `${number(Number(valueOf("fps")))} fps`,
  ].join(" \u00b7 ");
}

/** The render parameters for the current form, in the documented shape. */
function currentParams() {
  const params = {};
  for (const name of Object.keys(CONTROLS)) {
    if (name.startsWith("background_")) {
      continue;
    }
    const node = document.getElementById(fieldId(name));
    params[name] = node.type === "number" ? Number(node.value) : node.value;
  }
  // The frame rate arrives from a select, whose value is always a string; the design
  // section 5 asks for a JSON number, and the backend refuses a string with `fps_invalid`.
  params.fps = Number(params.fps);
  const kind = valueOf("background_type");
  if (kind === TRANSPARENT_BACKGROUND) {
    params.background = { type: TRANSPARENT_BACKGROUND };
  } else if (kind === GRADIENT_BACKGROUND) {
    params.background = {
      type: GRADIENT_BACKGROUND,
      colors: [valueOf("background_color"), valueOf("background_color2")],
    };
  } else {
    params.background = {
      type: "solid",
      color: valueOf("background_color"),
    };
  }
  return params;
}

/** Read the remembered document, once, at boot. A backend that cannot answer, or answers
 *  with nothing usable, leaves `remembered` at `null`: the visit simply starts on the
 *  defaults, which is the same outcome as a first install. */
async function loadRemembered() {
  try {
    const answer = await requestJson(ENDPOINTS.settings);
    const doc = answer?.settings;
    remembered = doc && typeof doc === "object" ? doc : null;
  } catch {
    remembered = null;
  }
}

/** Merge one part into the remembered document and hand the whole thing to the backend
 *  (the design). The merge is applied to the local copy first so a language switch
 *  and a saved render in the same visit cannot overwrite each other mid-flight; the write
 *  itself is fire-and-forget -- a memory the machine refuses costs the user nothing they
 *  can see, and the next accepted render asks again. */
function remember(update) {
  remembered = { ...(remembered ?? {}), ...update };
  void requestJson(ENDPOINTS.settings, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(remembered),
  }).catch(() => {});
}

/** Remember the settings that were just accepted (the design). Saving happens after the
 *  backend has validated the request, so only a set of values that can render is ever sent. */
function saveSettings() {
  remember({ params: currentParams() });
}

/** The stored parameters document, or `null`. The backend already passed them through the
 *  render schema; `allowedValue` still checks each one against the live options. */
function storedParams() {
  return remembered?.params ?? null;
}

/** The value one control may hold, or `null` to leave the default in place. Every rule is the
 *  one `/api/options` advertises, so the limits still live in `models.py` alone. */
function allowedValue(name, value) {
  const config = CONTROLS[name];
  if (config.kind === "select") {
    const known = choicesFor(name).some(
      (choice) => choice.value === value && choice.available !== false,
    );
    return known ? value : null;
  }
  if (config.kind === "textarea") {
    const limits = options.limits.text;
    const usable =
      typeof value === "string" &&
      value.trim() !== "" &&
      value.length <= limits.max_chars &&
      value.split("\n").length <= limits.max_lines &&
      !/[\x00-\x09\x0b-\x1f\x7f]/.test(value);
    return usable ? value : null;
  }
  if (config.kind === "color") {
    const pattern = new RegExp(options.hex_color_pattern);
    return typeof value === "string" && pattern.test(value) ? value : null;
  }
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return null;
  }
  const range = limitsOf(config);
  if (value < range.min || value > range.max) {
    return null;
  }
  if (config.integer && !Number.isInteger(value)) {
    return null;
  }
  return String(value);
}

/** Put the remembered settings back into the form, field by field, keeping the advertised
 *  default wherever the stored value no longer fits. */
function restoreSettings() {
  const stored = storedParams();
  if (stored === null) {
    return;
  }
  const background = stored.background ?? {};
  const backgroundIsGradient = background.type === GRADIENT_BACKGROUND;
  for (const name of Object.keys(CONTROLS)) {
    const value =
      name === "background_type"
        ? background.type
        : name === "background_color"
          ? backgroundIsGradient
            ? background.colors?.[0]
            : background.color
          : name === "background_color2"
            ? backgroundIsGradient
              ? background.colors?.[1]
              : null
            : stored[name];
    const usable = allowedValue(name, value);
    if (usable !== null) {
      document.getElementById(fieldId(name)).value = usable;
    }
  }
  refreshPresetSelection();
}

/** Show one status sentence by its locale key, and remember the key with the numbers it was
 *  filled with: the line is translated again when the language changes, so a sentence about a
 *  count keeps its count in either language (the design). */
function setStatus(key, params) {
  lastStatusKey = key;
  lastStatusParams = params ?? null;
  view.status.textContent = t(key, params);
}

/**
 * Both render buttons are disabled while a job runs (the design), and a disabled button
 * takes focus out of the page, so the keyboard user's next Tab starts again at the heading.
 * Hand the caret to the control that replaced them and take it back when the row is idle,
 * without ever pulling it away from somewhere the user has already moved to.
 */
function setBusy(busy) {
  view.generate.disabled = busy;
  view.download.disabled = busy;
  // A line that counts files speaks for the clear action alone. Once a render owns the status
  // line again its own sentences replace it, so a language switch must not revive the count.
  lastStatusParams = null;
  view.cancel.hidden = !busy;
  view.busy.hidden = !busy;
  const next = busy ? view.cancel : view.generate;
  const active = document.activeElement;
  if (active === document.body || view.settings.contains(active)) {
    next.focus();
  }
}

/** Stop waiting for the render in flight and let the user work again. The job is not touched:
 *  its video still lands in the cache, so asking for the same settings again is served from
 *  there (by design). */
function cancelRender() {
  runToken += 1;
  setBusy(false);
  hideError();
  setStatus("status.cancelled");
}

/** The status sentence for one job. Both buttons render the same quality now, so one
 *  set of sentences fits either; how long it takes is the chosen settings' business. */
function statusKey(jobStatus) {
  return `status.${jobStatus}`;
}

/**
 * Show the sentence for a documented error object. `action` names the button `Try
 * again` presses; an error nothing can retry, such as a backend that never answered at
 * start-up, hides that button rather than promising a retry it cannot make. `statusKey` is the
 * line above the callout: an error that is not a render's says which action failed rather than
 * borrowing the render sentence.
 */
function showError(api, action = null, failedStatus = "status.failed") {
  setStatus(failedStatus);
  lastError = api;
  view.errorText.textContent = errorText(api);
  lastAction = action;
  view.retry.hidden = action === null;
  view.error.hidden = false;
}

function hideError() {
  view.error.hidden = true;
  view.errorText.textContent = "";
  lastAction = null;
  lastError = null;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Poll one job until it is final, or until the token is retired by Cancel, which answers
 *  `null`. A request that passed validation always has a job id, so this is the only path from
 *  either button to a video (the design). */
async function waitForJob(jobId, token) {
  for (;;) {
    if (token !== runToken) {
      return null;
    }
    const job = await requestJson(ENDPOINTS.job + encodeURIComponent(jobId));
    if (token !== runToken) {
      return null;
    }
    if (FINAL_STATUSES.has(job.status)) {
      return job;
    }
    setStatus(statusKey(job.status));
    await sleep(POLL_MS);
  }
}

/** Only the path this app's own video endpoint serves may become a player source or the
 *  target of a download link, so a URL from anywhere else is never used as one. */
function videoSource(url) {
  return typeof url === "string" && url.startsWith(ENDPOINTS.video)
    ? url
    : null;
}

/** Put the output pane back the way it was before a render: the player releases the file it was
 *  given, and the slate is painted from the form again (once the cache is cleared). */
function resetOutput() {
  view.player.removeAttribute("src");
  view.player.load();
  view.player.hidden = true;
  view.frame.hidden = false;
  paintPreview();
}

async function showVideo(url) {
  const source = videoSource(url);
  if (source === null) {
    return false;
  }
  view.frame.hidden = true;
  view.player.hidden = false;
  // The file being played decides the slate: a WebM from a transparent render has no
  // background of its own, so it goes on the checkerboard whatever the form says now.
  view.output.dataset.background = source.endsWith(TRANSPARENT_VIDEO_SUFFIX)
    ? TRANSPARENT_BACKGROUND
    : "solid";
  view.player.src = source;
  setStatus("status.done");
  if (window.matchMedia(REDUCED_MOTION).matches) {
    setStatus("status.press_play");
    return true;
  }
  try {
    await view.player.play();
  } catch {
    // A browser that will not start a video by itself still leaves the player ready to use.
    setStatus("status.press_play");
  }
  return true;
}

/**
 * Ask the browser to save the finished video, at the settings it was rendered with.
 * The endpoint already answers `?download=1`
 * with `Content-Disposition: attachment` (the design); the link repeats that name so
 * the save still happens if the header is lost, and a clicked link keeps the page, the form
 * and whatever the player holds exactly where they are.
 */
function saveVideoFile(url) {
  const source = videoSource(url);
  if (source === null) {
    return false;
  }
  setStatus("status.saving");
  const link = document.createElement("a");
  link.href = source + DOWNLOAD_QUERY;
  link.download = source.slice(ENDPOINTS.video.length);
  document.body.append(link);
  link.click();
  link.remove();
  return true;
}

/**
 * One render request, start to finish. Both buttons send exactly the form's settings;
 * `generate` plays the result in the page, `download` saves it to the user's machine.
 * One path through a render for the user and for the tests (the design).
 */
async function startRender(action) {
  const token = ++runToken;
  hideError();
  setBusy(true);
  setStatus(statusKey("queued"));
  try {
    const accepted = await requestJson(ENDPOINTS.render, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(currentParams()),
    });
    if (token !== runToken) {
      return;
    }
    saveSettings();
    if (accepted.cached) {
      setStatus("status.cached");
    }
    const job = await waitForJob(accepted.job_id, token);
    if (job === null) {
      return;
    }
    if (job.status !== "done") {
      showError(job.error, action);
      return;
    }
    const shown =
      action === "download"
        ? saveVideoFile(job.video_url)
        : await showVideo(job.video_url);
    if (!shown) {
      showError({ code: "video_not_found", params: {} }, action);
    }
  } catch (failure) {
    if (token !== runToken) {
      return;
    }
    showError(failure.api ?? { code: "unexpected", params: {} }, action);
  } finally {
    if (token === runToken) {
      setBusy(false);
    }
  }
}

/** Press whichever button runs a render, but only after the browser has checked the form. */
function requestRender(action) {
  if (view.settings.reportValidity()) {
    startRender(action);
  }
}

function cacheElements() {
  for (const [name, id] of Object.entries(ELEMENT_IDS)) {
    view[name] = document.getElementById(id);
  }
  view.output = document.querySelector(".pane--output");
}

async function boot() {
  cacheElements();

  let failure = null;
  try {
    options = await requestJson(ENDPOINTS.options);
  } catch (caught) {
    failure = caught.api ?? { code: "unexpected", params: {} };
  }

  // The remembered document is read here, between the options and the first paint, because
  // the language on screen has to come from it (the design). Nothing is visible yet,
  // so the extra round trip on loopback shows no half-translated frame, and a backend with
  // nothing remembered leaves the visit on the system language exactly as a first install.
  if (failure === null) {
    await loadRemembered();
  }

  // The theme is pinned before the first paint: a forced scheme must never show the system
  // colors first, and `auto` leaving the attribute off is a no-op either way.
  view.theme.value = openingTheme();
  applyTheme(view.theme.value);

  if (failure !== null) {
    await tryLocale(DEFAULT_LOCALE);
    applyText(document);
    // The skeleton waits for the options; there are none coming, so it steps aside for
    // the error sentence rather than pulsing above it forever.
    view.skeleton.hidden = true;
    showError(failure);
    return;
  }

  await tryLocale(openingLocale());
  applyText(document);
  // The preset documents arrive beside the options request rather than in front of the first
  // paint: the picker is the only thing that waits for them.
  presets = await loadPresets();
  // The installed font families are a bonus list: a backend without /api/fonts leaves the
  // dropdown on the bundled families rather than failing the whole page.
  try {
    fontLists = await requestJson(ENDPOINTS.fonts);
  } catch {
    fontLists = null;
  }
  buildLanguage();
  view.appName.textContent = options.app.name;
  applyDocumentTitle(options.app.name);
  buildForm();
  restoreSettings();
  syncSliders();
  paintPreview();
  sizePlayer();
  setStatus("status.ready");
  view.skeleton.hidden = true;
  view.settings.hidden = false;
  view.storage.hidden = false;

  // After the form is on screen, and not awaited: which programs this machine has is a report the
  // user reads when they want it, never a gate between them and the first field.
  loadEnvironment();

  // The browser enforces the min, max and maxlength this form was built with, and
  // `reportValidity` shows the complaint and moves focus to the first bad field.
  view.settings.addEventListener("submit", (event) => {
    event.preventDefault();
    requestRender("generate");
  });
  view.download.addEventListener("click", () => requestRender("download"));
  view.cancel.addEventListener("click", cancelRender);
  view.retry.addEventListener("click", () => requestRender(lastAction));
  view.checkButton.addEventListener("click", recheckEnvironment);
  view.clearButton.addEventListener("click", clearCache);
  view.theme.addEventListener("change", () => {
    applyTheme(view.theme.value);
    remember({ theme: view.theme.value });
  });
}

boot();
