// Where the app's runtimes come from (ROADMAP 6.4, SPEC.md section 4 stage 2).
//
// A packaged build carries its own Python and FFmpeg inside the install folder, next to
// Electron's own `resources`, and the backend may only reach them through environment
// variables: PATH is never consulted, so a broken bundle fails as itself instead of
// quietly borrowing whatever the machine happens to have (SPEC.md section 7). A
// development checkout keeps using the repository's own tree and its own `.venv`.
//
// This file holds no Electron or process state: `main.js` hands it what it knows and gets
// a layout back, which is what makes every case here checkable by `runtime-check.js`.

const path = require("node:path");

/** The name the interpreter and the encoder answer to on this platform. */
function exeName(base, platform) {
  return platform === "win32" ? `${base}.exe` : base;
}

/**
 * The folder layout the shell starts from.
 *
 * `resourcesPath` is the directory electron-builder fills with the app's payload: the
 * backend package, the interface, the fixed template, the bundled interpreter and the one
 * FFmpeg binary the app ships. `backendRoot` is what the interpreter is given as its
 * working directory, because the backend finds its own `ui/`, `scripts/` and
 * `app_meta.json` as siblings of the package it is run from.
 *
 * In development `python` is null: the repository's `.venv` rule below decides it, and a
 * developer's own interpreter is exactly what that rule is for.
 */
function runtimeLayout({ isPackaged, resourcesPath, repoRoot, platform }) {
  if (!isPackaged) {
    return {
      mode: "development",
      backendRoot: repoRoot,
      appMetaFile: path.join(repoRoot, "app_meta.json"),
      python: null,
      env: {},
    };
  }
  return {
    mode: "packaged",
    backendRoot: resourcesPath,
    appMetaFile: path.join(resourcesPath, "app_meta.json"),
    python: path.join(resourcesPath, "python", exeName("python", platform)),
    env: {
      MTS_PACKAGED: "1",
      MTS_FFMPEG: path.join(
        resourcesPath,
        "ffmpeg",
        "bin",
        exeName("ffmpeg", platform),
      ),
    },
  };
}

/**
 * The interpreter a development shell runs: `MTS_PYTHON` wins, then the repository's own
 * virtualenv, then whatever `python` the shell already resolves. Only the last of those
 * touches PATH, and only in development.
 */
function developmentPython({ repoRoot, platform, env, exists }) {
  const fromEnv = env && env.MTS_PYTHON;
  if (fromEnv) {
    return fromEnv;
  }
  const venv = path.join(
    repoRoot,
    ".venv",
    platform === "win32" ? "Scripts" : "bin",
    exeName("python", platform),
  );
  return exists(venv) ? venv : exeName("python", platform);
}

module.exports = { developmentPython, exeName, runtimeLayout };
