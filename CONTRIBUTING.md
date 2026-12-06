# Contributing to Manim Made Simple

Thanks for your interest. This project is a small offline desktop app, and the way
work gets done here has a few firm rules. Read this file, and open an issue if
anything about the intended behavior is unclear — the maintained behavior is what
the tests and the code describe.

## Before you write code

- Check the open issues first, or open one before writing code for a new idea.
  Features that have not been discussed need a conversation before any code exists.
- One pull request, one concern. Aim for under about 400 changed lines (lockfiles and
  generated files don't count).
- Do not reformat or refactor files you are not changing.

## Setting up the development environment

The full steps are in [README.md](README.md#development-setup). Short version:

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/macOS
pip install -r requirements-dev.txt
```

On Linux, install the build headers first:
`sudo apt install build-essential pkg-config libcairo2-dev libpango1.0-dev`.

The app renders with Manim Community Edition (`from manim import *`). Never use
ManimGL / `manimlib`.

## The loop for every change

```bash
git switch main && git pull --ff-only
git switch -c feat/<short-slug>      # or fix/, chore/, docs/, test/, ci/
# ...work in small commits...
ruff check . && ruff format --check .
pytest -q
npx prettier --check ui desktop      # if you touched those folders
git push -u origin HEAD
# open a pull request, wait for CI, squash-merge when it is green
```

Commit messages and PR titles use Conventional Commits (`feat: add typewriter
animation`). Never push directly to `main`, never force-push, never merge red CI.

## Code standards

- **Python**: type hints everywhere; Pydantic v2 models for all external input;
  `subprocess` only with argument lists, explicit timeouts, and never `shell=True`;
  paths via `pathlib`, never built from raw user input; `logging` to a file in the
  data directory.
- **UI (`ui/`)**: plain HTML/CSS/ES-module JavaScript. No framework, no bundler, no
  build step. Every visible string goes through `ui/i18n.js` and must be added to
  **both** `ui/locales/en.json` and `ui/locales/id.json` in the same PR — a CI test
  fails when the key sets diverge. No `innerHTML` with untrusted data, no inline
  event handlers, labels on every control.
- **Electron (`desktop/`)**: `contextIsolation: true`, `nodeIntegration: false`,
  strict CSP, no remote content. The main process only spawns the backend, waits for
  `/api/health`, opens the window, and kills the child on quit and crash paths.

## Security rules that never bend

1. User input is never executed or interpolated into code, shell commands, or paths.
   Only the fields validated by the Pydantic models in `backend/app/models.py` reach
   the Manim template, through a params JSON file (`MTS_PARAMS`).
2. The backend binds `127.0.0.1` only and rejects unexpected `Host` headers.
3. Video serving validates file names with a strict regex and resolves inside the
   output directory only.
4. Only fonts under the SIL OFL (or similarly permissive licenses) may be bundled,
   with their license texts in `backend/fonts/LICENSES/`.
5. No secrets in the repo, no bundled binaries committed, no network calls at
   runtime, no telemetry.

## Testing expectations

- Backend changes: pytest tests for the new behavior, good and bad input included.
  There is a real end-to-end render test; keep it real, do not mock the renderer.
- Anything that affects rendering: also run one real preview render and confirm the
  MP4 plays.
- UI changes: run the app and attach a screenshot to the PR.
- Put the actual commands and their real output in the PR description under
  "How I tested it". "It should work" is not evidence.

## What needs the owner

Open the PR, but do not expect a fast squash-merge if it touches
`.github/workflows/**`, the LICENSE, or adds a new runtime dependency. Say so in
the PR and wait. New dependencies need
their license listed in the PR description; the standard library always wins a
tie.

## Translations

The UI ships in English and Indonesian. If you improve `id.json` copy, keep the
meaning of the English source string; do not add features to one language only.
Text the user types for their video is never translated.

## Report format

When you finish a task, say what changed (with the PR link), what you ran and its
real output, anything that failed or was skipped, and what you think is next.
