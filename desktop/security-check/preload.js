// The preload the security check puts in the window (ROADMAP task 6.2). The app's own
// `desktop/preload.js` is not used here: this file has one job, which is to say out loud
// what a preload under `sandbox: true` can still reach. It is not production code, and the
// window's webPreferences still come from `desktop/security.js`, which is.

const { contextBridge } = require("electron");

let fsResult = "required node:fs successfully";
let fsBlocked = false;
try {
  require("node:fs");
  fsResult = "require succeeded";
} catch (error) {
  fsBlocked = true;
  fsResult = error.message;
}

contextBridge.exposeInMainWorld("__preloadCheck", { fsBlocked, fsResult });
