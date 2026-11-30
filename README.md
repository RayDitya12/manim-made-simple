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

On Linux the last command compiles `pycairo` and `manimpango`, because PyPI has no Linux wheel
for either, so the headers have to be there first:
`sudo apt install build-essential pkg-config libcairo2-dev libpango1.0-dev`.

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
python scripts/fetch_runtimes.py        # windows, linux or macos, this machine by default
resources\python\python.exe -m manim --version   # Manim Community 0.22.1
```

The two runtimes keep their own platform's layout inside `resources/`: the Windows archive puts
`python.exe` at the top of its tree, the Linux and macOS ones nest it as `bin/python3`, and a
macOS encoder arrives as one file, which the script places in `ffmpeg/bin/` itself.

The script downloads python-build-standalone (MPL-2.0) and an FFmpeg build
(FFmpeg-Builds, GPL-3.0; on macOS the same GPL build inside `imageio-ffmpeg`, a
BSD-2-Clause wrapper, because FFmpeg-Builds publishes no macOS file), checks each
archive against a SHA-256 — pinned for the
Python tag, read from the upstream `checksums.sha256` or from PyPI for FFmpeg — unpacks them
into `resources/python` and `resources/ffmpeg`, installs `requirements.txt` into
that Python, and records the result in `resources/manifest.json`. On Linux that install is a
compile of `pycairo` and `manimpango`, so `build-essential pkg-config libcairo2-dev
libpango1.0-dev` have to be installed first; the script answers `build_tools_missing` and names
them when they are not. Nothing in
`resources/` or `downloads/` is committed; a finished fetch is left alone by the next run,
and `--force` redoes the whole thing.

`resources/ffmpeg/bin/ffmpeg` is what `MTS_FFMPEG` points at in a packaged build,
and `resources/python` is what the Electron shell starts the backend with there.
That wiring is one rule, not a convention: when the
shell also sets `MTS_PACKAGED=1`, the backend refuses an `ffmpeg` found on `PATH`
entirely, so a broken bundle reports `ffmpeg_missing` instead of quietly borrowing a
program from the machine. Without `MTS_PACKAGED`, the terminal workflow above keeps its
`PATH` fallback. macOS has two entries, `--platform macos-arm64` and `--platform macos-x64`.
Its encoder cannot come from FFmpeg-Builds, which publishes no macOS file at all, so the
script takes the FFmpeg binary out of an `imageio-ffmpeg` wheel instead: the same GPL build
with `--enable-libx264`, which the gradient composite needs, pinned by version and checked
against the SHA-256 PyPI records for it.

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

### Linux AppImage

The same payload, built on Linux:

```bash
sudo apt install build-essential pkg-config libcairo2-dev libpango1.0-dev
python3 scripts/fetch_runtimes.py --platform linux
cd desktop
npm install
npm run build:linux    # desktop/dist/manim-made-simple-<version>-linux-x86_64.AppImage
```

Nothing about the payload changes except the names of its two programs, which is why they are
placed per platform:

| Path                                                       | What it is                                                                  |
| ---------------------------------------------------------- | --------------------------------------------------------------------------- |
| `python/bin/python3`                                       | python-build-standalone with Manim and the backend's dependencies           |
| `ffmpeg/bin/ffmpeg`                                        | the encoder; `ffplay` and `ffprobe` are left out because nothing reads them  |
| `backend/`, `ui/`, `scripts/check_env.py`, `app_meta.json` | the app itself, in the sibling layout the backend already resolves from     |
| `manifest.json`                                            | which build of each runtime was fetched, with its SHA-256                   |

**Cairo and Pango are not carried inside the AppImage.** `pycairo` and `manimpango` are compiled
against the distribution's own libraries, and `ldd` on the finished modules asks the loader for
`libcairo.so.2`, `libpango-1.0.so.0`, `libpangocairo-1.0.so.0` and `libpangoft2-1.0.so.0`, plus
GLib, HarfBuzz, fribidi, libthai, FreeType, Fontconfig and pixman behind them. No extra install
step covers those, because the shell needs the same files itself: the `manim-made-simple` binary
inside the AppImage is linked against `libgtk-3.so.0` and exactly those four `libcairo` and
`libpango` sonames. Anything that can start the window has what Manim asks for, and a
distribution with no GTK at all, such as a headless server, is not a supported target (SPEC.md
section 12, risk 1). The bundled interpreter is the self-contained half: `ldd` on it names only
the loader and glibc's own `libc`, `libm`, `libdl`, `libpthread`, `librt` and `libutil`.

Run it with `./manim-made-simple-<version>-linux-x86_64.AppImage`. On a system without the FUSE2
libraries, `--appimage-extract-and-run` runs the same payload without a mount. Rendered videos
land in `~/.config/manim-made-simple/videos`, and removing the AppImage leaves them there. The
build is not signed, and its icon is still Electron's default.

### macOS disk image (experimental)

macOS is not a supported platform yet. CI builds a disk image for both Apple silicon and
Intel, and renders one real video on each with the payload's own interpreter and encoder. That
is as far as it goes: no one working on this project has opened one of those images on a Mac,
so nothing below is a promise that the app window starts there. The build is marked
allowed-to-fail, which means a red macOS job never stops a Windows or Linux release.

The same payload, built on a Mac:

```bash
brew install cairo pkg-config           # pycairo has no macOS wheel, see the note below
python3 scripts/fetch_runtimes.py --platform macos-arm64   # or macos-x64
python3 scripts/smoke_render.py       # one clip rendered by the payload, media/smoke/
cd desktop
npm install
npm run build:mac:arm64      # desktop/dist/manim-made-simple-<version>-mac-arm64.dmg
```

| Path                                                       | What it is                                                                  |
| ---------------------------------------------------------- | --------------------------------------------------------------------------- |
| `python/bin/python3`                                       | python-build-standalone with Manim and the backend's dependencies           |
| `ffmpeg/bin/ffmpeg`                                        | the encoder, taken out of an `imageio-ffmpeg` wheel                          |
| `backend/`, `ui/`, `scripts/check_env.py`, `app_meta.json` | the app itself, in the sibling layout the backend already resolves from     |
| `manifest.json`                                            | which build of each runtime was fetched, with its SHA-256                   |

Two things make this build uncertain, and the CI log prints the evidence for both rather than
arguing about them:

- **Cairo.** `pycairo` is a dependency of Manim, and PyPI has never published a macOS wheel of
  it, so the bundled interpreter compiles it against the Cairo from Homebrew. The build log
  shows what the compiled module then asks for: `otool -L` on `cairo/_cairo.cpython-311-darwin.so`
  names `/opt/homebrew/opt/cairo/lib/libcairo.2.dylib`, an absolute path into Homebrew. A Mac
  that has no Homebrew in that location cannot load it, which is the first thing to look at if
  the app quits at startup. The render step of the job runs on that same machine, where
  Homebrew is installed, so it proves the payload can draw frames and nothing about a Mac that
  has no Homebrew. The encoder is not one of these risks: each job carries an FFmpeg configured
  with `--enable-gpl --enable-libx264` and writes a clip that FFmpeg reads back as
  `Video: h264 (High)`.
- **Signing.** There is no Apple certificate, so the app is unsigned and not notarised. macOS
  will not start it on first launch.

To open it anyway:

1. Double-click the `.dmg` and drag **Manim Made Simple** to Applications.
2. Try to open it once; macOS reports it is from an unidentified developer.
3. Open **System Settings**, then **Privacy & Security**, and scroll to the message about
   Manim Made Simple.
4. Press **Open Anyway**, then confirm. The app opens from then on.

Rendered videos go to `~/Library/Application Support/manim-made-simple/videos`, and removing
the app leaves them there.

## Releasing

One number, written in three files: `app_meta.json` (what the running app reports, and part of
the cache key), `desktop/package.json` (what electron-builder puts in the installer names) and
`pyproject.toml`. `.github/workflows/release.yml` runs on a tag shaped `v0.1.0` or
`v0.1.0-rc1` and reads that number from the tag:

1. Bump the three files in a pull request.
2. Merge it, then tag the commit that landed on `main`: `git tag v0.1.0 && git push origin v0.1.0`.
3. The workflow compares the tag with the files, builds the NSIS installer and the AppImage
   (plus the allowed-to-fail macOS images), renders one real video with each payload before it
   is assembled into a file, and attaches what came out to a GitHub Release named by the tag.

A tag that does not match the committed number, or that names the development placeholder
`0.0.0`, stops the run before an installer is built. Ask the same question locally:

```bash
python scripts/release_version.py v0.1.0-rc1   # exit 0 when the tree is ready for that tag
```

A suffix such as `-rc1` publishes the release marked as a prerelease. No installer is code-signed
or notarised, so the warnings in the sections above apply to everything a release carries.

## Repository layout

- `backend/` — FastAPI app, the fixed Manim scene template, bundled fonts, tests
- `ui/` — plain HTML/CSS/JS frontend with English and Indonesian locales
- `desktop/` — Electron shell (added in Phase 6)
- `scripts/` — runtime fetch and build helpers
- `.github/workflows/` — CI (Phase 5), the allowed-to-fail macOS build (Phase 8), the release (Phase 9)
