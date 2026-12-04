/* Boots the real Python engine in the browser (Pyodide) and points the app's fetch at it.
 *
 * The page is the shipped client (app.js) with no changes: it calls /api/v1/... as it always
 * does, and this file answers those calls by handing the request to shopping_agent.api.bridge,
 * which routes it through the same dispatch table the server uses. Nothing is re-implemented in
 * JavaScript — if the engine here disagrees with the server, the parity test fails.
 */
(function () {
  const note = document.getElementById("boot-note");
  const self = document.currentScript;
  const base = self ? new URL(".", self.src) : new URL("./", window.location.href);
  let resolveReady;
  const ready = new Promise((resolve) => { resolveReady = resolve; });

  function fail(message) {
    if (note) {
      note.className = "boot-note boot-failed";
      note.textContent = message;
    }
    console.error(message);
  }

  let engine = null;

  async function request(method, path, query, body) {
    const json = JSON.stringify({ method, path, query: query || {}, body: body || {} });
    const answer = engine.demoAnswer(json);
    return JSON.parse(answer);
  }

  /* Resolve the bundle against this script's own URL, so the demo works at /<repo>/ and from a
   * deep link served through 404.html — "./" would otherwise resolve against the wrong directory. */
  const SELF = document.currentScript;
  const BASE = SELF && SELF.src ? new URL(".", SELF.src) : new URL("./", window.location.href);

  const originalFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    const options = init || {};
    const raw = typeof input === "string" ? input : input.url;
    const url = new URL(raw, window.location.href);
    if (url.origin !== window.location.origin) return originalFetch(input, init);
    const isApi = url.pathname.indexOf("/api/v1/") !== -1 || /\/healthz$/.test(url.pathname);
    if (!isApi) {
      if (url.pathname.indexOf("/api/") !== -1) {
        return new Response("{}", { status: 404, headers: { "content-type": "application/json" } });
      }
      return originalFetch(input, init);
    }
    try {
      await ready;
      const at = url.pathname.indexOf("/api/v1/");
      const path = at === -1 ? url.pathname : url.pathname.slice(at);
      const query = {};
      url.searchParams.forEach((value, key) => { query[key] = value; });
      let body = {};
      if (typeof options.body === "string" && options.body) {
        try { body = JSON.parse(options.body); } catch { body = {}; }
      }
      const result = await request((options.method || "GET").toUpperCase(), path, query, body);
      return new Response(JSON.stringify(result.body), {
        status: result.status,
        headers: { "content-type": "application/json" },
      });
    } catch (error) {
      return new Response(
        JSON.stringify({ error: { code: "engine", message: "The engine stopped answering.", hint: String(error) } }),
        { status: 500, headers: { "content-type": "application/json" } },
      );
    }
  };

  async function boot() {
    if (note) note.textContent = "Starting the shopping engine in your browser…";
    const pyodide = await loadPyodide({ indexURL: "https://cdn.jsdelivr.net/pyodide/v0.28.0/full/" });
    if (note) note.textContent = "Loading the shared libraries…";
    try {
      await pyodide.loadPackage("pydantic");
    } catch (error) {
      await pyodide.loadPackage("micropip");
      const micropip = pyodide.pyimport("micropip");
      await micropip.install("pydantic");
    }
    if (note) note.textContent = "Unpacking the engine…";
    const zipped = await originalFetch(new URL("py.zip", base).href);
    if (!zipped.ok) throw new Error("The engine bundle is missing (" + zipped.status + ").");
    const buffer = await zipped.arrayBuffer();
    pyodide.unpackArchive(new Uint8Array(buffer), "zip", { extractDir: "/engine" });
    pyodide.runPython(`
import sys
sys.path.insert(0, "/engine")
from shopping_agent.api.bridge import answer as _answer

def demo_answer(request_json):
    return _answer(request_json)
`);
    engine = { demoAnswer: pyodide.globals.get("demo_answer") };
    if (note) note.remove();
    resolveReady();
  }

  boot().catch((error) => {
    fail("The browser engine did not start: " + (error && error.message ? error.message : error));
  });
})();
