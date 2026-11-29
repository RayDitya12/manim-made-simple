// Proof for ROADMAP task 6.2: SPEC.md section 10 as observed from the outside.
//
//     cd desktop && npm install && npm run security-check
//
// A window is built from `security.js` -- the object the app hands `BrowserWindow` -- shown
// under the app's own Content-Security-Policy, and then asked to do the things a renderer
// must not be able to do. Every line of the report is an outcome rather than an intention,
// and the run exits 0 only when each rule was refused for the reason that rule gives.
//
// Why a live window and not a reading of the source: Electron 45 has no
// `webContents.getWebPreferences()`, so a window's settings cannot be read back off it.
// What is observable instead is behaviour, which is the thing that has to be correct.
//
// Two of the three windows it opens are controls. A refusal only means something next to a
// run where the same probe succeeds: without them, a probe that always reports "blocked"
// would look like a passing check.
//
// This is a development tool. It runs on a developer's machine, not in CI: CI would need an
// Electron download on both runners plus a display server on Linux, and `.github/` is
// owner-review territory (AGENTS.md section 3.4).
//
// The page it loads is a fixture served here, not the app's UI: the check needs a page that
// attempts what policy forbids, and it needs the same page served without a policy header.

const { app, BrowserWindow } = require("electron");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { attachWindowSecurity, webPreferences } = require("./security.js");

const repoRoot = path.join(__dirname, "..");
const fixtureDir = path.join(__dirname, "security-check");

/** How long a page's reports and a navigation attempt are given to arrive. */
const SETTLE_MS = 1_500;

/** Ends the run if a page never reports back at all. */
const WATCHDOG_MS = 120_000;

/** The URL of the local file no web page may read, plus the page it is attempted from. */
const OWNED_PAGE = "/";
const UNPROTECTED_PAGE = "/insecure.html";

/** Rules this run must show as proven; a missing report counts as a failure, not a pass. */
const REQUIRED = [
  "csp-inline-script",
  "csp-eval",
  "csp-remote-connect",
  "csp-refused-request",
  "renderer-node-access",
  "preload-sandbox",
  "no-remote-navigation",
  "external-popup-denied",
  "web-security",
  "control-probes-can-succeed",
];

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

/** One file on this machine that a web page has no business reading. */
function localFileUrl() {
  return process.platform === "win32"
    ? "file:///C:/Windows/win.ini"
    : "file:///etc/hostname";
}

/**
 * The policy the app really sends, read from the backend module that sends it.
 *
 * Not copied into this file: a copy could pass against a policy the app stopped using. It
 * needs the repository's Python environment, the same one `npm start` needs.
 */
function appCspHeader() {
  const exe = process.platform === "win32" ? "python.exe" : "python";
  const python =
    process.env.MTS_PYTHON ??
    path.join(
      repoRoot,
      ".venv",
      process.platform === "win32" ? "Scripts" : "bin",
      exe,
    );
  const result = spawnSync(
    python,
    ["-c", "from backend.app.webui import CSP_HEADER; print(CSP_HEADER)"],
    { cwd: repoRoot, encoding: "utf8", windowsHide: true },
  );
  if (result.status !== 0) {
    const reason = (
      result.stderr ||
      result.error?.message ||
      "no output"
    ).trim();
    throw new Error(
      `cannot read backend.app.webui.CSP_HEADER with ${python}: ${reason}\n` +
        "Run the development setup in README.md, or point MTS_PYTHON at an interpreter.",
    );
  }
  return result.stdout.trim();
}

/**
 * The fixture: the check page under the app's policy, the same page with no policy at all,
 * and the probe script both load. `GET /report` collects what a page found out about itself.
 */
function startFixture(cspHeader) {
  const reports = [];
  const reply = (response, status, contentType, body, extra = {}) => {
    response.writeHead(status, { "content-type": contentType, ...extra });
    response.end(body);
  };

  const server = http.createServer((request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    if (url.pathname === "/report") {
      reports.push({
        rule: url.searchParams.get("rule"),
        ok: url.searchParams.get("ok") === "true",
        detail: url.searchParams.get("detail"),
      });
      reply(response, 204, "text/plain; charset=utf-8", "");
      return;
    }
    if (url.pathname === "/probe.js") {
      reply(
        response,
        200,
        "text/javascript; charset=utf-8",
        fs.readFileSync(path.join(fixtureDir, "probe.js")),
      );
      return;
    }
    if (url.pathname === OWNED_PAGE || url.pathname === UNPROTECTED_PAGE) {
      // The policy header belongs to the first page only. The second exists so a rule that
      // is not about the policy can be measured with no policy in the way.
      const headers =
        url.pathname === OWNED_PAGE
          ? { "content-security-policy": cspHeader }
          : {};
      reply(
        response,
        200,
        "text/html; charset=utf-8",
        fs.readFileSync(path.join(fixtureDir, "index.html")),
        headers,
      );
      return;
    }
    reply(response, 404, "text/plain; charset=utf-8", "not found\n");
  });

  return new Promise((done) => {
    server.listen(0, "127.0.0.1", () =>
      done({
        server,
        origin: `http://127.0.0.1:${server.address().port}`,
        reports,
      }),
    );
  });
}

/**
 * Open a window with the app's security settings and the app's navigation guards, load one
 * fixture page in it, and hand back what that page reported while it settled.
 *
 * `openExternal` is the injected stand-in for the operating system's browser: recording the
 * URLs it is handed is how the external-link rule is seen without a browser starting.
 * `unsafeWebSecurity` is used by one control run and by nothing else.
 *
 * The window stays open: the caller destroys it, because Electron treats the last window
 * closing as the app ending, and three windows run one after another here.
 */
async function runWindow({
  origin,
  page,
  fileUrl,
  reports,
  openExternal = () => {},
  unsafeWebSecurity = false,
}) {
  const preferences = webPreferences(path.join(fixtureDir, "preload.js"));
  if (unsafeWebSecurity) {
    preferences.webSecurity = false;
  }
  const window = new BrowserWindow({
    show: false,
    width: 800,
    height: 600,
    webPreferences: preferences,
  });
  attachWindowSecurity({
    webContents: window.webContents,
    ownOrigin: origin,
    openExternal,
  });
  const before = reports.length;
  await window.webContents.loadURL(
    `${origin}${page}?file=${encodeURIComponent(fileUrl)}`,
  );
  await sleep(SETTLE_MS);
  return { window, found: reports.slice(before) };
}

/** Did this batch of page reports say the local file was readable? */
function fileReadIn(found) {
  const report = found.find((entry) => entry.rule === "web-security");
  return report === undefined ? undefined : !report.ok;
}

async function main() {
  const results = [];
  const record = (rule, ok, detail) => results.push({ rule, ok, detail });
  const openedExternally = [];

  record(
    "runtime",
    true,
    `Electron ${process.versions.electron}, Chromium ${process.versions.chrome}, Node ${process.versions.node}`,
  );
  const cspHeader = appCspHeader();
  record("csp-under-test", true, cspHeader);

  const { server, origin, reports } = await startFixture(cspHeader);
  const fileUrl = localFileUrl();

  let liveContents = 0;
  app.on("web-contents-created", () => {
    liveContents += 1;
  });

  // 1. The app's own settings, on the page the app's own policy covers.
  const own = await runWindow({
    origin,
    page: OWNED_PAGE,
    fileUrl,
    reports,
    openExternal: (url) => openedExternally.push(url),
  });
  const reportsWithOwnPage = reports.length;
  for (const report of own.found) {
    record(report.rule, report.ok, report.detail);
  }

  // 2. A link to another origin, asked for by the page itself.
  await own.window.webContents.executeJavaScript(
    "document.getElementById('external-link').click()",
  );
  await sleep(SETTLE_MS);
  // Anything the first page said late, so a refusal after the settle window is still on the
  // report instead of silently dropped.
  for (const report of reports.slice(reportsWithOwnPage)) {
    record(report.rule, report.ok, report.detail);
  }
  record(
    "no-remote-navigation",
    own.window.webContents.getURL().startsWith(origin) &&
      openedExternally.includes("https://example.invalid/refused-page"),
    `window still on ${own.window.webContents.getURL()}; browser handed ${JSON.stringify(openedExternally)}`,
  );

  // 3. The same attempt through window.open(): no new window, and the browser gets the URL.
  const popupRefused = await own.window.webContents.executeJavaScript(
    "window.open('https://example.invalid/refused-popup') === null",
  );
  await sleep(SETTLE_MS);
  record(
    "external-popup-denied",
    popupRefused &&
      liveContents === 1 &&
      openedExternally.includes("https://example.invalid/refused-popup"),
    `window.open gave ${popupRefused ? "null" : "a Window"}; live webContents: ${liveContents}; browser handed ${JSON.stringify(openedExternally)}`,
  );

  // 4. Control one: the app's settings, a page with no policy header. A file read refused
  //    here is refused by `webSecurity`, with nothing else in the way to take the credit.
  const guard = await runWindow({
    origin,
    page: UNPROTECTED_PAGE,
    fileUrl,
    reports,
  });

  // 5. Control two: identical except `webSecurity: false`. This is the run that has to read
  //    the file, otherwise "refused" above would only prove the probe never succeeds.
  const permissive = await runWindow({
    origin,
    page: UNPROTECTED_PAGE,
    fileUrl,
    reports,
    unsafeWebSecurity: true,
  });

  const ownFileRead = fileReadIn(own.found);
  const guardFileRead = fileReadIn(guard.found);
  const permissiveFileRead = fileReadIn(permissive.found);
  record(
    "web-security",
    ownFileRead === false &&
      guardFileRead === false &&
      permissiveFileRead === true,
    `file ${fileUrl}: app settings "${detailOf(own.found)}"; same settings, no policy header "${detailOf(guard.found)}"; webSecurity off "${detailOf(permissive.found)}"`,
  );

  // The probes must be capable of reporting success, or every PROVEN above is an artifact.
  const succeeded = ["csp-inline-script", "csp-eval"].filter((rule) =>
    permissive.found.some((report) => report.rule === rule && !report.ok),
  );
  record(
    "control-probes-can-succeed",
    succeeded.length === 2,
    `with no policy and webSecurity off, these probes reported the permissive outcome: ${succeeded.join(", ") || "none"}`,
  );

  own.window.destroy();
  guard.window.destroy();
  permissive.window.destroy();
  server.close();

  printAndExit(results, record);
}

/** The page's own words about the file, for the summary line. */
function detailOf(found) {
  const report = found.find((entry) => entry.rule === "web-security");
  return report === undefined ? "never reported" : report.detail;
}

function printAndExit(results) {
  console.log("\nManim Made Simple: Electron security check (ROADMAP 6.2)\n");
  for (const result of results) {
    console.log(
      `${result.ok ? "PROVEN " : "FAILED "} ${result.rule.padEnd(26)} ${result.detail}`,
    );
  }

  const failed = results
    .filter((result) => !result.ok)
    .map((rule) => rule.rule);
  const missing = REQUIRED.filter(
    (rule) => !results.some((result) => result.rule === rule && result.ok),
  );
  console.log(
    `\nfailures: ${failed.join(", ") || "none"}` +
      ` | rules with no successful report: ${missing.join(", ") || "none"}`,
  );
  const passed = failed.length === 0 && missing.length === 0;
  console.log(passed ? "\nRESULT: pass\n" : "\nRESULT: fail\n");
  app.exit(passed ? 0 : 1);
}

app.setName("manim-made-simple-security-check");
setTimeout(() => {
  console.error("security check timed out");
  app.exit(1);
}, WATCHDOG_MS).unref();

app
  .whenReady()
  .then(main)
  .catch((error) => {
    console.error(`security check crashed: ${error.stack ?? error.message}`);
    app.exit(1);
  });
