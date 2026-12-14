"use strict";
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {createRequire} = require("node:module");
const {test} = require("node:test");
const vm = require("node:vm");

const web = createRequire(require.resolve("../../apps/web/package.json"));
const ts = web("typescript");
const transport = web("./app/assessment/requesterSignInTransport.ts");
const fileName = web.resolve("./app/assessment/RequesterRunPanel.tsx");
const panel = ts.transpileModule(readFileSync(fileName, "utf8"), {
  fileName,
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX},
}).outputText;

const runId = "comprun_" + "a".repeat(32);
const initial = {run_id: runId, status: "completed", completed_stages: 2, total_stages: 2, available_locales: ["en", "es-MX"]};

function button(node, label) {
  if (Array.isArray(node)) return node.map(child => button(child, label)).find(Boolean);
  if (!node?.props) return;
  if (node.type === "button" && node.props.children === label) return node;
  return button(node.props.children, label);
}

// Drive the actual buttons, listeners and timers captured from one render.
function mount(fetch) {
  const saved = [], effects = [];
  const document = new EventTarget();
  let timer;
  const scope = {
    exports: {}, AbortController, document, fetch,
    window: Object.assign(new EventTarget(), {
      clearTimeout() { timer = undefined; },
      setTimeout(fn) { timer = fn; },
    }),
    require(name) {
      if (name === "react") return {
        useState: value => [value, () => {}], useRef: current => ({current}), useEffect: fn => effects.push(fn),
      };
      if (name === "./downloadBlob") return {downloadBlob: (_, name) => saved.push(name)};
      if (name === "./requesterSignInTransport") return transport;
      return web(name);
    },
  };
  vm.runInNewContext(panel, scope);
  const tree = scope.exports.default({runId, locale: "en", initial});
  const cleanup = effects.map(effect => effect());
  return {
    tree, saved,
    refresh: () => document.dispatchEvent(new Event("visibilitychange")),
    poll: () => timer(),
    unmount: () => cleanup.forEach(dispose => dispose()),
  };
}

// A buffered download may still resolve even after its signal is aborted.
async function race(locale, available, status = 200, nextAvailable) {
  const buffered = Promise.withResolvers();
  const filename = `nico-${runId}-${locale}.pdf`;
  let signal, reads = 0;
  const mounted = mount((url, options) => {
    if (url === "/requester/self-serve/download") {
      signal = options.signal;
      return buffered.promise;
    }
    assert.equal(url, "/requester/self-serve/progress");
    reads++;
    return Response.json({...initial, available_locales: available}, {status});
  });
  const label = locale === "en" ? "Download English PDF" : "Download Mexican Spanish PDF";
  const pending = button(mounted.tree, label).props.onClick();
  mounted.refresh();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(reads, 1);
  if (nextAvailable) {
    assert.equal(signal.aborted, false);
    available = nextAvailable;
    await mounted.poll();
    assert.equal(reads, 2);
  }
  buffered.resolve(new Response("%PDF-fixture", {headers: {
    "Content-Type": "application/pdf", "Content-Language": locale,
    "Content-Disposition": `attachment; filename="${filename}"`,
  }}));
  await pending;
  const retained = status === 200 && available.includes(locale);
  assert.deepEqual(mounted.saved, retained ? [filename] : []);
  assert.equal(signal.aborted, !retained);
  mounted.unmount();
}

for (const locale of initial.available_locales) {
  test(`a successful refresh withdrawing ${locale} cancels its pending PDF`, () =>
    race(locale, initial.available_locales.filter(other => other !== locale)));
  test(`withdrawing the other edition preserves a pending ${locale} PDF`, () => race(locale, [locale]));
}
test("withholding both editions cancels the pending PDF", () => race("es-MX", []));
test("denied progress still cancels the pending PDF", () => race("en", [], 403));
test("a later poll can withdraw the remaining pending edition", () => race("en", ["en"], 200, []));
