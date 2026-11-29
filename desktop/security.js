// The window's security surface, in one file (SPEC.md section 10, ROADMAP task 6.2).
//
// Nothing here requires Electron: the `webContents` and the function that opens a browser
// are handed in. That is what lets `security-check.js` run this same production code
// against a live window with a fake browser opener, so the rules are demonstrated rather
// than asserted, and what keeps the settings in one place a reviewer can read.

/**
 * The webPreferences every window of this app is built with.
 *
 * `preload` is the only value that varies, because the security check loads its own
 * probe preload into an otherwise identical window.
 */
function webPreferences(preloadPath) {
  return {
    // The page and the preload run in separate contexts: a page script cannot read
    // anything the preload reaches, and the preload exposes only what it names.
    contextIsolation: true,
    // No Node in the renderer at all: `require`, `process` and `module` are undefined
    // in the page.
    nodeIntegration: false,
    // The preload is limited to requiring "electron": a compromise of the page cannot
    // turn the preload into a filesystem or shell.
    sandbox: true,
    // Left on: a page may not read the local disk or ignore origin checks.
    webSecurity: true,
    preload: preloadPath,
  };
}

/**
 * Is this URL a page of the app's own, as opposed to content from somewhere else?
 *
 * Origins are compared, not prefixes: a `startsWith(ownOrigin)` test also accepts
 * `http://127.0.0.1.9.example/` and the port `80`1 of `8012`. Anything that fails to
 * parse, including `about:` and `data:`, is not the app's own page.
 */
function isOwnPage(url, ownOrigin) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  return parsed.origin === ownOrigin;
}

/**
 * Enforce "no remote content loaded, external links open in the system browser".
 *
 * `loadURL()` by the main process is not affected: these events only report navigations
 * the page itself asked for. A `file:` or custom-scheme URL is refused and *not* handed to
 * `openExternal`, because that function launches whatever the operating system thinks a
 * URL is.
 *
 * @param {{webContents: object, ownOrigin: string, openExternal: (url: string) => unknown}} options
 */
function attachWindowSecurity({ webContents, ownOrigin, openExternal }) {
  const openInBrowser = (url) => {
    if (/^https?:/i.test(url)) {
      openExternal(url);
    }
  };

  webContents.on("will-navigate", (event) => {
    if (isOwnPage(event.url, ownOrigin)) {
      return;
    }
    event.preventDefault();
    openInBrowser(event.url);
  });

  webContents.setWindowOpenHandler(({ url }) => {
    openInBrowser(url);
    return { action: "deny" };
  });
}

module.exports = { attachWindowSecurity, isOwnPage, webPreferences };
