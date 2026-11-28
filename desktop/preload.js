// The only bridge between the shell and the page (SPEC.md section 10: contextIsolation
// is on and the preload runs sandboxed, so the renderer itself has no Node access and
// this file can only require "electron").
//
// Roadmap 6.1 adds one value: the system language list the main process read with
// app.getPreferredSystemLanguages(), which ui/i18n.js `systemLanguages()` already looks
// for before falling back to navigator.languages. It arrives through one synchronous
// IPC message, the only channel a sandboxed preload has at page-load time.
//
// Later phases extend this bridge (6.2 gives it its security proof); nothing in the page
// can reach Node through it.

const { contextBridge, ipcRenderer } = require("electron");

let systemLanguages = [];
try {
  const value = ipcRenderer.sendSync("mts:system-languages");
  if (Array.isArray(value)) {
    systemLanguages = value.filter((tag) => typeof tag === "string");
  }
} catch {
  // No handler registered: leave the list empty and let i18n.js fall back to
  // navigator.languages, which is the browser path it already implements.
}

// i18n.js reads window.mtsSystemLanguages.
contextBridge.exposeInMainWorld("mtsSystemLanguages", systemLanguages);
