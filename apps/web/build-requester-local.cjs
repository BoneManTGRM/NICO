"use strict";
// Offline only. Use the frozen web lockfile. Never add this output to Next public/.
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");

function umd(pkg) {
  const manifest = require.resolve(pkg + "/package.json");
  if (require(manifest).version !== "18.3.1") throw Error("unexpected React version");
  return fs.readFileSync(path.join(path.dirname(manifest), "umd", pkg + ".production.min.js"), "utf8");
}

if (ts.version !== "6.0.3") throw Error("unexpected TypeScript version");
const parts = [umd("react"), umd("react-dom"), `
(function() {
"use strict";
const {origin, terms} = document.documentElement.dataset;
if (!origin || origin !== location.origin || location.protocol !== "https:" ||
    location.search || location.hash || !terms || window.top !== window) return;
const modules = Object.create(null);
modules.react = window.React;
modules["../requester/requesterOrigins.cjs"] = Object.freeze({
  requesterBackendFor: front => front === origin ? origin : undefined
});
function load(id) {
  if (!Object.hasOwn(modules, id)) throw Error("unknown requester dependency");
  return modules[id];
}`];
for (const file of ["downloadBlob.ts", "requesterSignInTransport.ts", "RequesterRunPanel.tsx", "RequesterSignInForm.tsx"]) {
  const source = fs.readFileSync(path.join(__dirname, "app", "assessment", file), "utf8");
  const result = ts.transpileModule(source, {
    fileName: file, reportDiagnostics: true,
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
      jsx: ts.JsxEmit.React, esModuleInterop: true, ignoreDeprecations: "6.0"}
  });
  if (result.diagnostics?.length) throw Error("requester client compilation failed");
  parts.push(`(function(exports,require){\n${result.outputText}\n})(modules["./${path.parse(file).name}"]={}, load);`);
}
parts.push(`
const locale = document.documentElement.lang;
if (locale !== "en" && locale !== "es-MX") return;
const path = locale === "en" ? "/requester/assessment" : "/es/requester/assessment";
const root = document.getElementById("requester");
if (root.dataset.progress) {
  if (location.pathname !== "/requester/self-serve/complete") return;
  const transport = load("./requesterSignInTransport");
  const value = JSON.parse(root.dataset.progress);
  const progress = transport.checkedProgress(value, value.run_id);
  try {
    sessionStorage.setItem(transport.callbackProgressKey, JSON.stringify({progress, locale, received: Date.now()}));
  } catch { /* The authenticated page can still request fresh progress. */ }
  location.replace(path);
  return;
}
if (location.pathname !== path) return;
ReactDOM.createRoot(root).render(React.createElement(load("./RequesterSignInForm").default,
  {locale, terms, handoffEnabled: true, pilotOnly: false, automaticEnabled: false}));
})();`);
process.stdout.write(parts.join("\n;\n"));
