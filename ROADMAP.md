# ROADMAP.md

Build in this order. Each task is one pull request unless noted. Tick the checkbox in the same PR that completes the task. Follow AGENTS.md for the Git workflow.

"Acceptance" lists what must be demonstrated with real command output.

## Phase 0: Repository

- [x] **0.1 Bootstrap repo `manim-made-simple` and protect `main`** (AGENTS.md section 3.1)
  Acceptance: repo exists on GitHub; direct push to `main` is rejected (show the error); squash-only merges enabled.
- [x] **0.2 Project scaffolding**: folder layout from SPEC.md section 4, `.gitignore`, `pyproject.toml` (ruff, pytest), `requirements.txt`, README with dev setup.
  Acceptance: `ruff check .` and `pytest -q` run (even with one trivial test).

## Phase 1: Render engine (no web yet)

- [x] **1.1 Environment check**: `scripts/check_env.py` verifies Python version, Manim CE, FFmpeg, and prints their versions.
  Acceptance: script prints versions on the dev machine and exits non-zero with a clear message when something is missing.
- [x] **1.2 Fixed Manim template** `backend/scenes/text_scene.py`: reads params from the JSON file at `MTS_PARAMS`, supports all three animations, text color, outline, solid background.
  Acceptance: hand-written params JSON produces a 480p MP4 for each animation; outline visibly sits behind the fill.
- [x] **1.3 Pydantic models and validation** (`models.py`) exactly per SPEC.md section 5.
  Acceptance: tests cover valid input, every boundary, bad hex colors, too-long text, unknown animation/font.
- [x] **1.4 Render function** (`render.py`): validate, write params JSON, run Manim via `subprocess` (arg list, timeout), return the output path.
  Acceptance: test renders a 1-second preview clip; timeout test kills the process; no `shell=True` anywhere (grep shows none).
- [x] **1.5 Fonts**: add whitelisted OFL fonts with license texts; verify each really renders.
  Acceptance: a test renders one frame per font and shows the font actually differs. Note any OS-specific registration findings in the PR.

## Phase 2: Backend API

- [x] **2.1 FastAPI app** with `GET /api/health` and `GET /api/options`.
  Acceptance: `curl` outputs shown; options match SPEC limits.
- [x] **2.2 Cache** (`cache.py`): canonical-JSON SHA-256 key, file naming, cleanup of files older than 7 days.
  Acceptance: tests prove same params give the same key, any changed field gives a different key.
- [x] **2.3 Job queue** (`jobs.py`): single worker, `POST /api/render`, `GET /api/jobs/{id}`.
  Acceptance: render a sample via `curl`, poll to `done`, second identical request returns `cached: true` instantly; invalid payload returns 422 with a stable error `code` and a short English message.
- [x] **2.4 Video endpoint** with strict name validation and `?download=1`.
  Acceptance: path traversal attempts (`../`, encoded variants) are rejected in tests; valid file streams and plays.
- [x] **2.5 Host and CORS hardening**: bind `127.0.0.1`, reject unexpected `Host` headers.
  Acceptance: tests show a bad `Host` is rejected.

## Phase 3: User interface

- [x] **3.1 UI skeleton** served by FastAPI: form built from `/api/options`, Generate button, loading state, video player. (Use the `modern-web-guidance` skill first.) Set up i18n from the start: `ui/i18n.js` plus `locales/en.json` and `locales/id.json`, no hard-coded visible strings.
  Acceptance: from a browser, change text and color, press Generate, see the video play. Screenshot attached.
- [x] **3.2 Full controls**: duration sliders, font dropdown, three color pickers, outline width, Download HD, cancel, friendly errors, settings remembered in `localStorage`.
  Acceptance: manual walkthrough of every control with screenshots; error state shown by stopping the backend.
- [x] **3.3 Accessibility pass**: keyboard use, focus, labels, contrast, reduced motion.
  Acceptance: checklist in the PR; keyboard-only run-through described.
- [x] **3.4 Design pass** with the `heydamir/unslop` skill (UI only, SPEC.md section 8 still fully satisfied). Owner approves the direction first.
  Acceptance: before/after screenshots; all controls still work.
- [x] **3.5 Localization complete**: automatic language from the system locale (Electron `app.getLocale()` via preload, browser `navigator.languages`), language switcher with remembered override, error codes translated, parity test for both locale files.
  Acceptance: screenshots of the full UI in English and Indonesian; a test fails when a key exists in only one file; forcing a system locale of `id-ID` and `en-US` selects the right language; no layout clipping in Indonesian. The owner reviews the Indonesian copy.

## Phase 4: Extra features

- [x] **4.1 Transparent background** (WebM and/or MOV), checkerboard preview, download.
  Acceptance: output file has an alpha channel (show the `ffprobe` pixel format); verified over a colored background in a video editor or browser.
- [x] **4.2 Gradient background** (optional): composite with FFmpeg.
  Acceptance: render with a two-color gradient; screenshot attached.
- [x] **4.3 Presets**: a few ready-made style presets in the UI (intro title, lower third, subtitle) as plain JSON in the repo.
  Acceptance: selecting a preset fills the form; rendering each produces a valid video.

## Phase 5: CI

- [x] **5.1 CI workflow** `.github/workflows/ci.yml`: ruff, pytest (including one real short render), on Linux and Windows. *(Owner review required.)*
  Acceptance: green run link in the PR.
- [x] **5.2 Require the CI check on `main`** using the real job name (AGENTS.md section 3.1). *(Owner review required.)*
  Acceptance: a PR with failing CI cannot be merged (show it).

## Phase 6: Desktop app, Windows first

- [x] **6.1 Electron shell**: spawn the backend on a random free port (127.0.0.1), wait for `/api/health`, open the window, kill the child on quit and on crash.
  Acceptance: `npm start` runs the full app against the development Python; closing the window leaves no stray process (show the process list).
- [x] **6.2 Electron security settings** per SPEC.md section 10. *(Owner review required.)*
  Acceptance: test or screenshot shows `contextIsolation` on, `nodeIntegration` off, CSP active, external links open in the system browser.
- [x] **6.3 Runtime fetch scripts**: `scripts/` downloads python-build-standalone and FFmpeg for the target OS, installs Manim into that Python.
  Acceptance: on a clean folder, the script produces `resources/python` and `resources/ffmpeg`; `resources/python -m manim --version` works; nothing is committed to git.
- [x] **6.4 Packaged Windows installer** with electron-builder (NSIS). Backend uses only the bundled Python and FFmpeg via env vars, never PATH. Startup self-check screen reports a missing component clearly.
  Acceptance: installed on a machine or VM **without** Python or FFmpeg, launch, render a sample, play, uninstall cleanly. Record the installer size.
- [x] **6.5 Data directory**: `MTS_DATA_DIR` set to Electron's `userData`; "Clear cache" action works.
  Acceptance: videos appear in `userData`, never next to the executable.

## Phase 7: Linux

- [x] **7.1 AppImage build** on a Linux runner/VM.
  Acceptance: runs on a clean Linux install; Cairo/Pango handling documented (bundled or required packages listed in README).

## Phase 8: macOS (experimental)

- [x] **8.1 macOS builds in CI** (arm64 and x64), marked allowed-to-fail, labeled experimental in the README with the "Open Anyway" steps. *(Owner review required.)*
  Acceptance: CI produces `.dmg` artifacts; README caveat present. No claim that it works unless someone has tested it.
- [x] **8.2 Smoke render on the macOS runners**: CI renders one real video with the payload's own interpreter and encoder, through `backend/app/render.py`.
  Acceptance: the macOS job prints the clip's size and an H.264 stream summary read back with `ffmpeg -i`, uploads the clip as an artifact, and exits non-zero when either is missing. Still no claim that the app window opens. *(Owner review required.)*

## Phase 9: Release

- [x] **9.1 Release workflow**: on a version tag, CI builds all platforms and attaches installers to a GitHub Release. *(Owner review required.)*
  Acceptance: a test tag (`v0.1.0-rc1`) produces a release with Windows and Linux installers.
- [x] **9.2 README and docs**: install steps per OS, screenshots, known issues (antivirus warning, unsigned macOS), a clear non-affiliation notice (not associated with Manim Community or 3Blue1Brown), contribution guide, license (after the owner decides). README in English, plus `README.id.md` in Indonesian.
- [ ] **9.3 Decide open items** with the owner (SPEC.md section 13) and finalize the LICENSE.

## Phase 10: Known-issue cleanup (owner-directed, 2026-12-05)

- [x] **10.1 App icon**: `scripts/make_icon.py` renders the "Mms" mid-Write icon with the app's own Text pipeline (Manim CE, Pango, bundled Inter); `desktop/build/icon.png` (1024 px) is picked up by electron-builder for every platform without configuration.
  Acceptance: the committed PNG is reproducible by running the script; a pytest test renders it and checks the result; the "default app icon" caveat is gone from both READMEs.
- [x] **10.2 Repository banner**: `scripts/make_banner.py` composes the same "Mms" mark with the project name and tagline into `docs/banner.png` (1200x600), shown at the top of both READMEs and uploaded once to GitHub as the social preview (a settings-page step, done by the owner).
  Acceptance: the committed PNG is reproducible by running the script; a pytest test renders it and checks the result.
- [x] **10.3 Browser mode documented for users**: both READMEs gained a "Run it in your browser" section telling anyone to clone the repo, install `requirements.txt`, run `python -m backend.app.main`, and open `http://127.0.0.1:8000/` — the same interface as the desktop app, still fully local.
  Acceptance: the section exists in English and Indonesian, and the commands in it were run for real.
- [x] **10.4 Language flag in the switcher**: the header shows a small inline-SVG flag (Union Jack / red-white) marking the language actually on screen, toggled by `paintLanguageFlag()` in `app.js`. Emoji flags were rejected because Windows does not render them.
  Acceptance: the flag changes with the locale, is `aria-hidden` decoration beside the labelled select, and a markup-contract test pins it.
- [x] **10.5 Output column, sticky**: the quality row and the saved-videos card moved from the form column into the output pane under the preview, and on wide screens the whole output column is sticky so the clip follows the scroll instead of being left behind. The "Ready to render?" self-check now opens only when `/api/health` reports a problem; a healthy machine shows nothing, and a recheck says the good news on the status line.
  Acceptance: contract tests pin the new column contents, the sticky rule, and the conditional self-check; the order was verified in a real browser.
- [x] **10.6 Startup splash (desktop only)**: the Electron window opens immediately on a shipped splash page (`desktop/splash.html`) while the backend boots, so the seconds `import manim` takes are a face, not an absent window. The page plays one pre-rendered "Mms" Write animation — `scripts/make_splash.py` produces it through the app's own `render_video` path and reads the last frame back as the `prefers-reduced-motion` still — and carries no script of its own. When `/api/health` answers the window is handed to the served UI; the failure dialog and process cleanup are unchanged. The web mode does not get the animation: its backend starts in the user's own terminal and the page loads as fast as the browser can.
  Acceptance: a real `npm start` shows the window before the backend is healthy, with the timing in the PR; packaging contract tests pin the payload, the inert splash page, and the open-before-boot order; SPEC.md section 10 and the AGENTS.md Electron paragraph describe the new startup.
- [x] **10.7 Loading skeleton (both modes)**: while the first `/api/health` and options answers are pending, the interface shows the shape of the controls it will hold instead of an empty pane — the same skeleton in the desktop window and in browser mode, because both wait on the same two requests.
  Acceptance: the skeleton is pure CSS beside the real controls it mirrors, a contract test pins that it is hidden once the data is in, and a screenshot shows both states.

## Later ideas (not scheduled)

- More animations (Transform between two texts, letter-by-letter color change)
- Export presets for common sizes (square, vertical)
- Apple code signing if funding appears
