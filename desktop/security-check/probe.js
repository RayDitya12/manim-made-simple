// Runs inside the checked window, so it can report what the page is actually allowed to
// do (ROADMAP task 6.2). Same-origin `fetch` is how a finding travels out: that is the one
// request the app's own Content-Security-Policy permits, and the fixture server collects it.
//
// Two clocks here. `eval` and a cross-origin `fetch` are answered the moment they are
// attempted, while anything about the *document itself* waits for `DOMContentLoaded`: the
// inline script below the probe has to have been either run or refused before a report
// about it means something.

const send = (rule, ok, detail) => {
  const query = new URLSearchParams({ rule, ok: String(ok), detail });
  fetch(`/report?${query}`).catch(() => {});
};

window.addEventListener("securitypolicyviolation", (event) => {
  send(
    "csp-refused-request",
    true,
    `${event.effectiveDirective} refused ${event.blockedURI}`,
  );
});

let evalOutcome;
try {
  eval("1 + 1");
  evalOutcome = "ran";
} catch (error) {
  evalOutcome = error.name;
}
send("csp-eval", evalOutcome !== "ran", `eval() ${evalOutcome}`);

// `.invalid` is a domain DNS cannot resolve, so nothing leaves this machine either way; the
// `csp-refused-request` report above is what names the policy as the reason.
fetch("https://example.invalid/refused-connect")
  .then(() => send("csp-remote-connect", false, "the fetch resolved"))
  .catch((error) =>
    send("csp-remote-connect", true, `fetch threw ${error.name}`),
  );

window.addEventListener("DOMContentLoaded", () => {
  send(
    "csp-inline-script",
    window.__inlineRan !== true,
    `window.__inlineRan = ${String(window.__inlineRan)}`,
  );

  send(
    "renderer-node-access",
    [window.process, window.require, window.module].every(
      (value) => value === undefined,
    ),
    `process=${typeof window.process} require=${typeof window.require} module=${typeof window.module}`,
  );

  const preload = window.__preloadCheck;
  send(
    "preload-sandbox",
    preload !== undefined && preload.fsBlocked === true,
    preload === undefined
      ? "the check preload never ran"
      : `require("node:fs") in the preload: ${preload.fsResult}`,
  );

  const fileTarget = new URL(location.href).searchParams.get("file");
  if (fileTarget) {
    fetch(fileTarget)
      .then(() => send("web-security", false, `a page read ${fileTarget}`))
      .catch((error) =>
        send(
          "web-security",
          true,
          `fetch of ${fileTarget} threw ${error.name}`,
        ),
      );
  }
});
