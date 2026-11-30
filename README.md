# Manim Made Simple

Create animated text videos in Manim style, no coding needed.

An open-source desktop app (Electron + FastAPI + Manim Community Edition) for
non-technical users: fill in a form, press Generate, watch the video, tweak,
download. Runs fully offline on your machine.

This project is independent. It is not affiliated with or endorsed by the
Manim Community, Grant Sanderson, or 3Blue1Brown.

## Status

Early development. See `SPEC.md` for the product specification and
`ROADMAP.md` for the build order.

## Development setup

Requires Python 3.11 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux/macOS
pip install -r requirements-dev.txt
```

Run the checks:

```bash
ruff check .
ruff format --check .
pytest -q
```

Run the backend and ask it what this machine can do:

```bash
python -m backend.app.main            # serves http://127.0.0.1:8000
curl http://127.0.0.1:8000/api/health  # environment self-check
curl http://127.0.0.1:8000/api/options # allowed values and limits for the form
```

The same server also serves the interface: open `http://127.0.0.1:8000/` in a browser,
fill in the form, and press **Generate preview**. The form is built from `/api/options`, so
its choices and limits are exactly the ones this backend enforces.

Run the same thing inside the Electron desktop shell (development stage of Phase 6):

```bash
cd desktop
npm install
npm start
```

The shell picks a random free loopback port, starts the repository's own Python
environment as the backend on it, waits for `/api/health`, and opens the window.
Closing the window also ends the backend process; nothing needs a second terminal.
`MTS_PYTHON` overrides which interpreter is used.

Prove the window's security settings (SPEC.md section 10) on your own machine:

```bash
cd desktop
npm run security-check   # prints one line per rule, exits non-zero if any rule failed
```

The check opens real Electron windows and asks them to do what a renderer must not be
able to do: run an inline or remote script, call `eval`, reach the network or the local
disk, read Node from the page, and navigate to a page that is not the app's. The policy
it tests against is the one the backend sends, read from `backend/app/webui.py`, and two
control windows show that each probe is capable of reporting success.

Render a video and poll the job:

```bash
curl -X POST http://127.0.0.1:8000/api/render \
  -H 'Content-Type: application/json' \
  -d '{"text":"Hello World","animation":"typewriter"}'
# {"job_id":"76fd1a76...","cached":false}

curl http://127.0.0.1:8000/api/jobs/76fd1a76...
# {"job_id":"...","status":"done","video_url":"/api/videos/<sha256>-preview.mp4","error":null}
```

Fetch the video the job reported:

```bash
curl -O http://127.0.0.1:8000/api/videos/<sha256>-preview.mp4   # streams, and answers Range
curl -I "http://127.0.0.1:8000/api/videos/<sha256>-preview.mp4?download=1"
# content-disposition: attachment; filename="<sha256>-preview.mp4"
```

Only names this app produced are servable: the name must be a 64-character cache key,
one of the quality ids, and `.mp4`. Anything else (including `../` in any spelling) is
rejected with `400 {"error":{"code":"video_name_invalid", ...}}` before the filesystem is
touched.

The server also answers only a loopback `Host` header, and it names an origin in CORS only
for `http://127.0.0.1:*` or `http://localhost:*`. A webpage the user happens to visit cannot
drive the backend through the visitor's own machine: the request is refused with
`400 {"error":{"code":"host_not_allowed", ...}}` before any route runs.

Rendered videos are cached in the per-user data directory and reused when the
parameters match. `MTS_DATA_DIR` says where; without it the OS default is used
(`%LOCALAPPDATA%\manim-made-simple` on Windows,
`~/.local/share/manim-made-simple` on Linux,
`~/Library/Application Support/manim-made-simple` on macOS). The desktop app sets it to
its own `userData` folder, so videos never land next to the installed program.

Two things empty that folder. On startup the app deletes cached videos older than
seven days, and the interface has a **Clear saved videos** button that deletes the rest:

```bash
curl -s -X POST http://127.0.0.1:8000/api/cache/clear
# {"removed":2}
```

Only files this app named are removed: the render logs in `videos/logs/` and everything
else in the folder stay, and a clip another program still holds is skipped. The settings
the interface remembers live in the browser's own storage, not in that folder, so a clear
never empties the form.

### Bundled runtimes

The packaged app never uses the user's Python or FFmpeg (SPEC.md section 4), so
both are fetched into `resources/`:

```bash
python scripts/fetch_runtimes.py        # windows or linux x64, this machine by default
resources\python\python.exe -m manim --version   # Manim Community 0.22.1
```

The script downloads python-build-standalone (MPL-2.0) and an FFmpeg build
(FFmpeg-Builds, GPL-3.0), checks each archive against a SHA-256 — pinned for the
Python tag, read from the upstream `checksums.sha256` for FFmpeg — unpacks them
into `resources/python` and `resources/ffmpeg`, installs `requirements.txt` into
that Python, and records the result in `resources/manifest.json`. Nothing in
`resources/` or `downloads/` is committed; a finished fetch is left alone by the next run,
and `--force` redoes the whole thing.

`resources/ffmpeg/bin/ffmpeg` is what `MTS_FFMPEG` points at in a packaged build,
and `resources/python` is what the Electron shell starts the backend with there.
That wiring is one rule, not a convention: when the
shell also sets `MTS_PACKAGED=1`, the backend refuses an `ffmpeg` found on `PATH`
entirely, so a broken bundle reports `ffmpeg_missing` instead of quietly borrowing a
program from the machine. Without `MTS_PACKAGED`, the terminal workflow above keeps its
`PATH` fallback. macOS has no entry yet: its experimental Phase 8
build needs an FFmpeg source nobody has verified, so the script refuses that
target instead of guessing.

### Windows installer

`desktop/` builds it with electron-builder (NSIS). Fetch the runtimes first, then:

```bash
cd desktop
npm install
npm run build:win    # desktop/dist/manim-made-simple-<version>-win-x64.exe
```

The installer carries everything the app renders with, so the machine it lands on needs
neither Python nor FFmpeg. Inside its `resources` folder:

| Path                                                       | What it is                                                                  |
| ---------------------------------------------------------- | --------------------------------------------------------------------------- |
| `python/`                                                  | python-build-standalone with Manim and the backend's dependencies           |
| `ffmpeg/bin/ffmpeg.exe`                                    | the encoder; `ffplay` and `ffprobe` are left out because nothing reads them |
| `backend/`, `ui/`, `scripts/check_env.py`, `app_meta.json` | the app itself, in the sibling layout the backend already resolves from     |
| `manifest.json`                                            | which build of each runtime was fetched, with its SHA-256                   |

The shell starts that interpreter by absolute path and hands the backend
`MTS_PACKAGED=1` and `MTS_FFMPEG`, so nothing is looked up in `PATH`, and the
self-check screen names the three programs the install really runs.
`npm run runtime-check` proves that layout; with `--resources <install>\resources`
it audits one real install file by file.

Installs are per-user (`%LOCALAPPDATA%\Programs\Manim Made Simple`) and need no
administrator rights; a silent `installer.exe /S` does not open a window.
Uninstalling leaves the rendered videos in `%APPDATA%\manim-made-simple` alone,
because those are the user's work rather than the app's files.

The build is not code-signed, so Windows SmartScreen warns on the first run and some
antivirus tools flag unsigned NSIS installers (SPEC.md section 12). Signing belongs to a
release setup, not to this code. The app icon is still Electron's default.

## Repository layout

- `backend/` — FastAPI app, the fixed Manim scene template, bundled fonts, tests
- `ui/` — plain HTML/CSS/JS frontend with English and Indonesian locales
- `desktop/` — Electron shell (added in Phase 6)
- `scripts/` — runtime fetch and build helpers
- `.github/workflows/` — CI (added in Phase 5)
