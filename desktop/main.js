// The Electron shell (ROADMAP 6.1, SPEC.md section 4 stage 2).
//
// This process owns exactly one job: show the window on the shipped splash page at once,
// run the FastAPI backend as a child process on a random free loopback port, and hand the
// window to the served UI as soon as /api/health answers -- making sure the child is dead
// when this app is gone, on every path that ends the app (window close, quit, a crashed
// renderer, a failed startup).
//
// The backend is always `python -m backend.app.main`, run from whichever folder holds its
// siblings: the repository in development, the install's own payload once the app is
// packaged. `runtime.js` decides that layout and the two environment variables a packaged
// app carries its bundled Python and FFmpeg through (ROADMAP 6.4, SPEC.md section 7).
//
// The security settings SPEC.md section 10 asks for live in `security.js`, which this file
// only wires up. `npm run security-check` proves them against a live window.

const {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  session,
  shell,
} = require("electron");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { attachWindowSecurity, webPreferences } = require("./security.js");
const { developmentPython, runtimeLayout } = require("./runtime.js");

/** Repository root: one level above desktop/. The backend module path needs it as cwd. */
const repoRoot = path.join(__dirname, "..");

/**
 * Which tree this shell runs from, and therefore which interpreter, which working
 * directory and which two runtime variables the backend gets. Decided once, here, from
 * what Electron knows about its own install (ROADMAP 6.4).
 */
const runtime = runtimeLayout({
  isPackaged: app.isPackaged,
  resourcesPath: process.resourcesPath,
  repoRoot,
  platform: process.platform,
});

/** The one place the product name lives (SPEC.md). */
const appMeta = JSON.parse(fs.readFileSync(runtime.appMetaFile, "utf8"));

// Name the app before userData is touched, otherwise Electron names the folder
// "electron-app" and SPEC.md section 6's per-user data directory drifts from the slug.
// The executable name is separate: "Manim Made Simple.exe" with its spaces.
app.setName(appMeta.slug);
if (process.platform === "win32") {
  app.setAppUserModelId(`com.manim-made-simple.${appMeta.slug}`);
}

/** Seconds the shell waits for the backend to answer /api/health before giving up. */
const HEALTH_TIMEOUT_MS = 30_000;

/** How long a SIGTERM gets on POSIX before the process group is SIGKILLed. */
const GRACEFUL_STOP_MS = 2_000;

/** The child backend process, or null once it is reaped or never started. */
let backend = null;

/** Last lines of backend stderr, kept for the one dialog the user may ever see. */
let backendLog = "";

/** @type {BrowserWindow | null} */
let mainWindow = null;

function log(message) {
  // Timestamped: the whole point of the splash is what the user sees *when*, and a
  // startup log without clocks cannot show it.
  console.log(`${new Date().toISOString()} [${appMeta.slug}] ${message}`);
}

/**
 * The interpreter the backend runs on.
 *
 * A packaged app runs the interpreter that travelled inside it, named by an absolute path
 * and never looked up (SPEC.md section 4). Development uses the repository's own `.venv`,
 * with `MTS_PYTHON` as the developer's override.
 */
function pythonBinary() {
  if (runtime.python !== null) {
    return runtime.python;
  }
  return developmentPython({
    repoRoot,
    platform: process.platform,
    env: process.env,
    exists: fs.existsSync,
  });
}

/** Ask the OS for a port this process can bind right now. */
function freePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.unref();
    probe.on("error", reject);
    probe.listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => resolve(port));
    });
  });
}

/**
 * Remove the file lock Electron keeps on userData, if one is stale.
 *
 * A previous crash can leave `SingletonLock` behind; on Linux that blocks `app.whenReady`
 * forever. When no live Electron owns the userData folder, a leftover lock is junk, and a
 * second live instance is already handled by the single-instance guard below.
 */
function clearStaleSingletonLock() {
  if (process.platform === "win32") {
    return; // Windows uses named pipes, not a lock file.
  }
  const lock = path.join(app.getPath("userData"), "SingletonLock");
  if (!fs.existsSync(lock)) {
    return;
  }
  try {
    const pid = Number.parseInt(fs.readlinkSync(lock).split(":")[0], 10);
    if (Number.isInteger(pid) && pid > 0) {
      process.kill(pid, 0); // Throws when the owner is gone.
      return; // A live Electron holds it; the second-instance guard will handle us.
    }
  } catch {
    // Unreadable or dead owner: fall through to removal.
  }
  try {
    fs.rmSync(lock);
    log(`removed stale singleton lock ${lock}`);
  } catch (error) {
    log(`could not remove singleton lock: ${error.message}`);
  }
}

/**
 * Kill the backend child and everything it spawned.
 *
 * POSIX: the child is spawned detached, so it is its own process-group leader and the
 * minus-pid signals reach uvicorn and any manim/ffmpeg grandchild with it. Windows has no
 * process groups; `taskkill /f /t` is the documented tree kill, and it runs synchronously
 * so the shell's last act before exiting really is the child being gone.
 */
function stopBackend() {
  const child = backend;
  backend = null;
  if (!child || child.exitCode !== null) {
    return; // Never started, or already reaped by the OS.
  }
  if (process.platform === "win32") {
    const result = spawnSync(
      "taskkill",
      ["/pid", String(child.pid), "/f", "/t"],
      {
        stdio: "ignore",
        windowsHide: true,
      },
    );
    log(
      result.status === 0
        ? `backend (pid ${child.pid}) terminated with its process tree`
        : `taskkill for pid ${child.pid} exited ${result.status}; the process may already be gone`,
    );
    return;
  }
  try {
    process.kill(-child.pid, "SIGTERM");
    setTimeout(() => {
      try {
        process.kill(-child.pid, "SIGKILL");
      } catch {
        // Already reaped: exactly the outcome we wanted.
      }
    }, GRACEFUL_STOP_MS).unref();
    log(`backend (pid ${child.pid}) sent SIGTERM as a process group`);
  } catch {
    log(`backend (pid ${child.pid}) was already gone`);
  }
}

/** One line of the /api/health body, for the log and the failure dialog. */
async function healthOnce(url) {
  const response = await fetch(url, { signal: AbortSignal.timeout(2_000) });
  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`);
  }
  return response.json();
}

/**
 * Start the backend and resolve with its base URL once /api/health answers.
 *
 * A child that dies during startup resolves nothing: the error message carries its
 * captured stderr, because "uvicorn crashed" without the traceback helps nobody.
 */
async function startBackend(port) {
  const env = {
    ...process.env,
    // A packaged app: the bundled interpreter and the bundled encoder, both named by
    // absolute path, and the flag that stops the backend from looking either up in PATH.
    ...runtime.env,
    MTS_PORT: String(port),
    // SPEC.md section 6: the backend's data directory. Electron's userData is the app's,
    // so videos land where the product promises and never next to the executable.
    MTS_DATA_DIR: app.getPath("userData"),
    // Never inherit "development": uvicorn would start a reloader, which spawns a
    // grandchild this shell's process-tree kill would still remove, pointlessly.
    NODE_ENV: "production",
  };
  const args = ["-m", "backend.app.main"];
  log(
    `starting backend (${runtime.mode}): ${pythonBinary()} ${args.join(" ")} (port ${port})`,
  );

  const child = spawn(pythonBinary(), args, {
    cwd: runtime.backendRoot,
    env,
    stdio: ["ignore", "pipe", "pipe"],
    detached: process.platform !== "win32",
    windowsHide: true,
  });
  backend = child;
  // Set when spawn() itself fails (ENOENT and friends): the child exists only as a
  // failed handle then, with no exit event to end the poll on, so the loop waits for
  // either of the two and reports whichever happened.
  let spawnError = null;
  if (child.pid === undefined) {
    log("backend spawn failed; waiting for the error event");
  } else {
    log(`backend pid ${child.pid}`);
  }
  child.stdout.on("data", (chunk) =>
    (backendLog += String(chunk)).slice(-4000),
  );
  child.stderr.on("data", (chunk) =>
    (backendLog += String(chunk)).slice(-4000),
  );
  child.on("error", (error) => {
    log(`backend could not start: ${error.message}`);
    backendLog += `\nspawn error: ${error.message}`;
    spawnError = error;
  });
  child.on("exit", (code, signal) => {
    log(`backend exited (code ${code}, signal ${signal})`);
  });

  const healthUrl = `http://127.0.0.1:${port}/api/health`;
  const deadline = Date.now() + HEALTH_TIMEOUT_MS;
  let lastError = "the backend never answered";
  while (Date.now() < deadline) {
    if (spawnError) {
      throw new Error(
        `the backend could not be started: ${spawnError.message}\n` +
          `Interpreter: ${pythonBinary()}`,
      );
    }
    if (child.exitCode !== null) {
      throw new Error(
        `the backend process exited (code ${child.exitCode}) before it was ready.\n` +
          `Last output:\n${backendLog.slice(-1500)}`,
      );
    }
    try {
      const health = await healthOnce(healthUrl);
      log(`backend healthy on port ${port}: ${JSON.stringify(health)}`);
      return `http://127.0.0.1:${port}`;
    } catch (error) {
      lastError = error.message;
      await new Promise((done) => setTimeout(done, 250));
    }
  }
  throw new Error(
    `the backend did not become healthy within ${HEALTH_TIMEOUT_MS / 1000} s (${lastError}).`,
  );
}

/**
 * The desktop half of SPEC.md section 8's automatic language.
 *
 * A sandboxed preload cannot call the locale APIs itself and Electron 45 no longer
 * forwards path suffixes to it, so the preload asks for this list over one synchronous
 * IPC call that the main process answers.
 */
function systemLanguagesForPreload() {
  try {
    return app.getPreferredSystemLanguages();
  } catch (error) {
    log(`system languages unavailable: ${error.message}`);
    return [];
  }
}

/**
 * Open the window on the splash page, before the backend has answered.
 *
 * `ownOrigin` is the origin the backend is about to get: the port is already chosen, so
 * the navigation guard can be complete from the first frame. The splash is a file shipped
 * inside the app, not remote content (SPEC.md section 10), and the main process's own
 * `loadFile` and `loadURL` are not page-requested navigations, so the guard never gets in
 * the way of exactly the two loads this function performs.
 */
function createWindow(ownOrigin) {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 880,
    minHeight: 620,
    show: false,
    title: appMeta.name,
    // The splash clip is black, so the first paint is too, whatever the OS theme.
    backgroundColor: "#000000",
    webPreferences: webPreferences(path.join(__dirname, "preload.js")),
  });
  mainWindow.setMenuBarVisibility(false);
  mainWindow.once("ready-to-show", () => mainWindow.show());
  // SPEC.md section 10: the only pages this window ever shows are the shipped splash file
  // and its own backend, and a link to anywhere else is opened by the operating system
  // instead of inside the app.
  attachWindowSecurity({
    webContents: mainWindow.webContents,
    ownOrigin,
    openExternal: (url) => shell.openExternal(url),
  });
  mainWindow.webContents.on("render-process-gone", (_event, details) => {
    log(
      `renderer gone (${details.reason}); quitting so the backend goes with it`,
    );
    app.quit();
  });
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
  void mainWindow.loadFile(path.join(__dirname, "splash.html"));
  log("window opened on the splash page");
}

/**
 * The one sentence that fits how this app was obtained.
 *
 * A development checkout can be repaired by setting up its environment; an installed app
 * carries its own interpreter, so telling someone to build a virtualenv would send them
 * after something their install does not have.
 */
function startupAdvice() {
  if (runtime.mode === "packaged") {
    return (
      `The programs that travel inside this app are missing or damaged. ` +
      `Reinstall ${appMeta.name}.`
    );
  }
  return (
    `If the Python environment is missing, run the development setup ` +
    `from README.md first:\n  python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt`
  );
}

async function launch() {
  const port = await freePort();
  // The window opens on the splash before the backend is asked to start: booting takes
  // seconds (importing Manim dominates it), and those seconds now show the user a face
  // instead of an absent window. The origin handed to the guard is the one the backend
  // will have.
  createWindow(`http://127.0.0.1:${port}`);
  let baseUrl;
  try {
    baseUrl = await startBackend(port);
  } catch (error) {
    // Kill first, then speak: showErrorBox blocks this process until the user closes
    // the dialog, and a dead backend must not sit orphaned while it waits.
    stopBackend();
    dialog.showErrorBox(
      `${appMeta.name} could not start`,
      `${error.message}\n\n${startupAdvice()}`,
    );
    // quit(), not exit(): exit would skip will-quit and cut the dialog off unread.
    app.quit();
    return;
  }
  // The splash stays up only while the window exists: closing it during the boot quits
  // the app through window-all-closed, and this must not reach for a destroyed window.
  if (mainWindow) {
    void mainWindow.loadURL(`${baseUrl}/`);
    log("splash handed over to the served UI");
  }
}

// One shell at a time: two of them would fight over userData and each would spawn its own
// backend that the other cannot see or kill.
if (!app.requestSingleInstanceLock()) {
  log("another instance already runs; exiting without touching its backend");
  app.exit(0);
} else {
  app.on("second-instance", () => {
    if (mainWindow) {
      mainWindow.show();
      mainWindow.focus();
    }
  });

  app
    .whenReady()
    .then(() => {
      clearStaleSingletonLock();
      // Anything the window is told to navigate to off-loopback goes to the real browser.
      session.defaultSession.setPermissionRequestHandler(
        (_webContents, _permission, callback) => callback(false),
      );
      // Synchronous because the preload answers page scripts as they load; the value is
      // a handful of locale strings, so the blocked render frame is negligible.
      ipcMain.on("mts:system-languages", (event) => {
        event.returnValue = systemLanguagesForPreload();
      });
      return launch();
    })
    .catch((error) => {
      log(`fatal during startup: ${error.stack ?? error.message}`);
      dialog.showErrorBox(appMeta.name, String(error.message ?? error));
      app.exit(1);
    });

  app.on("window-all-closed", () => app.quit());
  app.on("before-quit", () => stopBackend());
  // will-quit still has the event loop, so the synchronous Windows tree kill completes
  // before the process exits; before-quit alone can race app.exit.
  app.on("will-quit", () => stopBackend());
}
