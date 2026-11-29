// Checks the runtime layout rules, and optionally one real install against them
// (ROADMAP 6.4). Run with `npm run runtime-check`, or, after installing the app:
//
//   node desktop/runtime-check.js --resources "C:\path\to\install\resources"
//
// Without `--resources` this proves the arithmetic in `runtime.js`: which interpreter a
// packaged app runs, which two environment variables it is handed, and that neither of
// them is a PATH lookup. With it, every file the installer was supposed to place is
// looked for where the shell will actually read it. Either way a failed check exits
// non-zero and names what failed; nothing here prints a table and calls it a pass.

const fs = require("node:fs");
const path = require("node:path");
const { developmentPython, runtimeLayout } = require("./runtime.js");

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

for (const [platform, suffix] of [
  ["win32", ".exe"],
  ["linux", ""],
]) {
  const layout = packagedLayout(platform);
  check(
    `a packaged ${platform} app runs the interpreter it ships`,
    layout.python === path.join(install, "python", `python${suffix}`),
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
  const present = [
    ["bundled interpreter", path.join("python", "python.exe")],
    ["bundled FFmpeg", path.join("ffmpeg", "bin", "ffmpeg.exe")],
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
    ["ffplay.exe is not shipped", path.join("ffmpeg", "bin", "ffplay.exe")],
    ["ffprobe.exe is not shipped", path.join("ffmpeg", "bin", "ffprobe.exe")],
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

if (problems.length > 0) {
  console.log(`\n${problems.length} check(s) failed: ${problems.join(", ")}`);
  process.exit(1);
}
console.log("\nall runtime layout checks hold");
