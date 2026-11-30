// Checks the runtime layout rules, and optionally one real install against them
// (ROADMAP tasks 6.4 and 7.1). Run with `npm run runtime-check`, or, after installing
// the app:
//
//   node desktop/runtime-check.js --resources "C:\path\to\install\resources"
//
// or against a folder `scripts/fetch_runtimes.py` has just written, which is how a
// build machine proves the two files agree before anything is packaged:
//
//   node desktop/runtime-check.js --manifest resources/manifest.json
//
// Without `--resources` this proves the arithmetic in `runtime.js`: which interpreter a
// packaged app runs, which two environment variables it is handed, and that neither of
// them is a PATH lookup. With it, every file the installer was supposed to place is
// looked for where the shell will actually read it. Either way a failed check exits
// non-zero and names what failed; nothing here prints a table and calls it a pass.

const fs = require("node:fs");
const path = require("node:path");
const { developmentPython, exeName, runtimeLayout } = require("./runtime.js");

const repoRoot = path.join(__dirname, "..");
// A folder that does not exist, spelled the way this engine reads an absolute path: a Windows
// drive letter is not absolute to Node running on Linux, and the checks below ask exactly that.
const install = path.join(
  path.sep === "\\" ? "C:" : "/",
  "fake-install",
  "resources",
);
const problems = [];

function check(label, ok, detail) {
  console.log(`[${ok ? "ok" : "FAIL"}] ${label}${detail ? `: ${detail}` : ""}`);
  if (!ok) {
    problems.push(label);
  }
}

function packagedLayout(platform) {
  return runtimeLayout({
    isPackaged: true,
    resourcesPath: install,
    repoRoot,
    platform,
  });
}

const development = runtimeLayout({
  isPackaged: false,
  resourcesPath: install,
  repoRoot,
  platform: process.platform,
});
check(
  "development runs the repository's own tree, with no runtime variables of its own",
  development.backendRoot === repoRoot &&
    development.python === null &&
    Object.keys(development.env).length === 0,
  development.backendRoot,
);
check(
  "development still prefers the interpreter the developer names",
  developmentPython({
    repoRoot,
    platform: process.platform,
    env: { MTS_PYTHON: "the interpreter named by the developer" },
    exists: () => false,
  }) === "the interpreter named by the developer",
);
check(
  "development falls back to the repository's virtualenv before any PATH lookup",
  developmentPython({
    repoRoot,
    platform: "win32",
    env: {},
    exists: (p) => p === path.join(repoRoot, ".venv", "Scripts", "python.exe"),
  }) === path.join(repoRoot, ".venv", "Scripts", "python.exe"),
);

// Each entry is what the runtime archive of that platform really contains, which is what
// scripts/fetch_runtimes.py records as `python_exe` and `ffmpeg_exe` after unpacking it.
for (const [platform, suffix, pythonParts] of [
  ["win32", ".exe", ["python", "python.exe"]],
  ["linux", "", ["python", "bin", "python3"]],
  ["darwin", "", ["python", "bin", "python3"]],
]) {
  const layout = packagedLayout(platform);
  check(
    `a packaged ${platform} app runs the interpreter its own archive layout gives it`,
    layout.python === path.join(install, ...pythonParts),
    layout.python,
  );
  check(
    `a packaged ${platform} app's FFmpeg is a file inside its own folder, never a bare name`,
    layout.env.MTS_FFMPEG ===
      path.join(install, "ffmpeg", "bin", `ffmpeg${suffix}`) &&
      path.basename(layout.env.MTS_FFMPEG) === `ffmpeg${suffix}` &&
      path.isAbsolute(layout.env.MTS_FFMPEG),
    layout.env.MTS_FFMPEG,
  );
  check(
    `a packaged ${platform} app is told it is packaged`,
    layout.env.MTS_PACKAGED === "1",
    layout.env.MTS_PACKAGED,
  );
  check(
    `a packaged ${platform} app starts the backend beside its payload`,
    layout.backendRoot === install &&
      layout.appMetaFile === path.join(install, "app_meta.json"),
    layout.backendRoot,
  );
}

const resourcesArgument = process.argv.indexOf("--resources");
if (resourcesArgument !== -1) {
  const resources = process.argv[resourcesArgument + 1];
  console.log(`\nauditing the install payload in ${resources}`);
  // Where this platform's install keeps the two programs is asked of `runtime.js`, not
  // spelled out again here, so the audit looks at the paths the shell will really read.
  const layout = runtimeLayout({
    isPackaged: true,
    resourcesPath: resources,
    repoRoot,
    platform: process.platform,
  });
  const inside = (absolute) => path.relative(resources, absolute);
  const ffmpegDir = path.dirname(layout.env.MTS_FFMPEG);
  const present = [
    ["bundled interpreter", inside(layout.python)],
    ["bundled FFmpeg", inside(layout.env.MTS_FFMPEG)],
    ["backend package", path.join("backend", "app", "main.py")],
    ["fixed template", path.join("backend", "scenes", "text_scene.py")],
    ["bundled fonts", path.join("backend", "fonts", "Inter.ttf")],
    ["interface", path.join("ui", "index.html")],
    ["interface locale", path.join("ui", "locales", "id.json")],
    ["environment check", path.join("scripts", "check_env.py")],
    ["app name file", "app_meta.json"],
    ["runtime provenance", "manifest.json"],
  ];
  for (const [label, relative] of present) {
    const target = path.join(resources, relative);
    check(label, fs.existsSync(target), target);
  }
  const absent = [
    [
      `${exeName("ffplay", process.platform)} is not shipped`,
      path.join(ffmpegDir, exeName("ffplay", process.platform)),
    ],
    [
      `${exeName("ffprobe", process.platform)} is not shipped`,
      path.join(ffmpegDir, exeName("ffprobe", process.platform)),
    ],
    // The builder's filter leaves the test suite out of the payload. Bytecode caches cannot be
    // claimed here: Python writes its own beside the app's sources the first time it runs, so
    // an install that has been opened once always has them.
    [
      "the test suite does not travel with the app",
      path.join("backend", "tests"),
    ],
  ];
  for (const [label, relative] of absent) {
    const target = path.join(resources, relative);
    const found = fs.existsSync(target);
    // A path is named only when it is really there, so a passing line never reads as if the
    // thing it just declared absent exists.
    check(label, !found, found ? `found ${target}` : "");
  }
}

const manifestArgument = process.argv.indexOf("--manifest");
if (manifestArgument !== -1) {
  const manifestFile = process.argv[manifestArgument + 1];
  console.log(
    `\ncomparing the shell's paths with the fetch recorded in ${manifestFile}`,
  );
  let manifest = null;
  try {
    manifest = JSON.parse(fs.readFileSync(manifestFile, "utf8"));
  } catch (error) {
    // A check script that dies on a stack trace tells a build machine nothing, so an absent or
    // unreadable manifest is reported as the failed check that it is.
    check("the fetch wrote a readable manifest", false, error.message);
  }
  const payload = path.dirname(path.resolve(manifestFile));
  // The fetch script names a macOS folder by architecture, because the two Apple targets
  // differ only there; every other platform has one entry.
  const hostPlatform =
    process.platform === "win32"
      ? "windows"
      : process.platform === "darwin"
        ? `macos-${process.arch === "x64" ? "x64" : "arm64"}`
        : "linux";
  const named = ["python_exe", "ffmpeg_exe"].filter(
    (key) =>
      manifest && typeof manifest[key] === "string" && manifest[key] !== "",
  );
  if (manifest === null) {
    // reported above
  } else if (manifest.platform !== hostPlatform) {
    console.log(
      `skipped: the folder holds ${manifest.platform} runtimes and this is ${hostPlatform}`,
    );
  } else if (named.length !== 2) {
    check(
      "the manifest names both programs",
      false,
      `found ${named.join(", ") || "neither"} in ${manifestFile}`,
    );
  } else {
    const layout = runtimeLayout({
      isPackaged: true,
      resourcesPath: payload,
      repoRoot,
      platform: process.platform,
    });
    // `python_exe` and `ffmpeg_exe` are paths inside the folder the fetch script wrote, which
    // is the same folder electron-builder fills and the shell reads. Two programs, two files,
    // one layout: this fails on the day `runtime.js` and the archive stop agreeing.
    const sameFile = (absolute, relative) =>
      path.resolve(absolute) === path.resolve(payload, relative);
    check(
      "the shell runs the interpreter the fetch recorded",
      sameFile(layout.python, manifest.python_exe),
      `${layout.python} vs ${path.join(payload, manifest.python_exe)}`,
    );
    check(
      "the shell names the encoder the fetch recorded",
      sameFile(layout.env.MTS_FFMPEG, manifest.ffmpeg_exe),
      `${layout.env.MTS_FFMPEG} vs ${path.join(payload, manifest.ffmpeg_exe)}`,
    );
  }
}

if (problems.length > 0) {
  console.log(`\n${problems.length} check(s) failed: ${problems.join(", ")}`);
  process.exit(1);
}
console.log("\nall runtime layout checks hold");
