const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const { Headers, Request, Response, URL } = globalThis;
// Exercise the same server entry, components and route modules the Next app uses.
function loadTypescript(module, filename) {
  const result = ts.transpileModule(fs.readFileSync(filename, "utf8"), {
    fileName: filename,
    compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX},
    reportDiagnostics: true,
  });
  assert.deepEqual(result.diagnostics, []);
  module._compile(result.outputText, filename);
}
require.extensions[".ts"] = loadTypescript;
require.extensions[".tsx"] = loadTypescript;
const {POST, GET} = require("../app/requester/self-serve/[step]/route.ts");
const {createElement} = require("react");
const {renderToStaticMarkup} = require("react-dom/server");
const entry = require("../app/requester/assessment/RequesterAssessmentEntry.tsx").default;
const panel = require("../app/assessment/RequesterRunPanel.tsx").default;
process.env.NICO_REQUESTER_ORIGIN="https://nico.front.test";
process.env.NICO_REQUESTER_BACKEND_ORIGIN="https://nico.back.test";
const root=process.env.NICO_REQUESTER_ORIGIN+"/requester/self-serve/";
const browser="__Host-nico_requester_completion";
const receipt="__Host-nico_requester_prefill";
const id="a".repeat(43);
let hits=[];
let response;
globalThis.fetch=async (url,options)=>{
  const destination = new URL(url);
  assert.equal(destination.origin, process.env.NICO_REQUESTER_BACKEND_ORIGIN);
  assert.match(destination.pathname, /^\/(?:requester|internal\/requester-pilot)\/self-serve\/direct-v1\/(?:sign-in|complete|prefill|accept|progress|download|recover)$/);
  assert.equal(destination.search, "");
  assert.equal(options.headers.get("X-Nico-Requester-Protocol"), "direct-return-v1");
  assert.equal(options.redirect, "manual");
  hits.push([String(url),options]);
  return response;
};
(async()=>{
  assert.equal((await GET(new Request(root+"prefill"))).status,404);
  process.env.NICO_REQUESTER_ENTRY_ENABLED="1";
  assert.equal((await GET(new Request(root+"prefill"))).status,503);
  process.env.NICO_REQUESTER_DIRECT_RETURN_ENABLED="1";
  assert.equal((await GET(new Request(root+"callback?code=fixture&state=fixture"))).status,404);
  assert.equal((await GET(new Request(root+"complete?state=fixture"))).status,400);
  assert.equal((await GET(new Request(root+"complete"))).status,403);
  process.env.NICO_REQUESTER_BACKEND_ORIGIN = "https://unreviewed.example";
  assert.equal((await POST(new Request(root+"sign-in", {method:"POST", body:"private"}))).status,503);
  process.env.NICO_REQUESTER_BACKEND_ORIGIN = "https://nico.back.test";
  assert.equal(hits.length, 0);
  assert.equal((await POST(new Request(root+"sign-in",{method:"POST",body:"x"}))).status,403);
  assert.equal((await GET(new Request(root+"other"))).status,404);
  assert.equal((await GET(new Request(root+"prefill?extra=1"))).status,400);
  assert.equal((await GET(new Request(root+"prefill",{headers:{"Sec-Fetch-Site":"cross-site"}}))).status,403);
  const formHeaders={Origin:process.env.NICO_REQUESTER_ORIGIN,"Content-Type":"application/json","Cookie":"nico-specialist-session=inert"};
  assert.equal((await POST(new Request(root+"sign-in",{method:"POST",headers:formHeaders,body:"x".repeat(4097)}))).status,413);
  assert.equal(hits.length,0);
  response=new Response(JSON.stringify({protocol:"direct-return-v1", launch:id}),{headers:{"Content-Type":"application/json","Set-Cookie":browser+"="+id+"; Max-Age=300; Path=/; Secure; HttpOnly; SameSite=Lax"}});
  let r=await POST(new Request(root+"sign-in",{method:"POST",headers:formHeaders,body:"{}"}));
  assert.equal(r.status,200);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),null);
  assert.equal(hits.at(-1)[1].redirect,"manual");
  assert.equal(r.headers.getSetCookie().length,1);
  assert.deepEqual(await r.json(), {protocol:"direct-return-v1", launch:id,
    action:process.env.NICO_REQUESTER_BACKEND_ORIGIN+"/requester/self-serve/railway-start"});
  response=Response.json({authorization_url:"https://github.com/login/oauth/authorize"}, {
    headers:{"Set-Cookie":browser+"="+id+"; Max-Age=300; Path=/; Secure; HttpOnly; SameSite=Lax"}});
  assert.equal((await POST(new Request(root+"sign-in",{method:"POST",headers:formHeaders,body:"{}"}))).status,502);
  let h=new Headers({Location:"/es/requester/assessment"});
  h.append("Set-Cookie",receipt+"="+id+"; HttpOnly; Max-Age=120; Path=/; SameSite=strict; Secure");
  h.append("Set-Cookie",browser+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax");
  response=new Response(null,{status:303,headers:h});
  r=await GET(new Request(root+"complete",{headers:{Cookie:"nico-specialist-session=inert; "+browser+"="+id}}));
  assert.equal(r.status,303);
  assert.equal(r.headers.get("location"),"/es/requester/assessment");
  assert.equal(r.headers.getSetCookie().length,2);
  assert.equal(hits.at(-1)[0],"https://nico.back.test/requester/self-serve/direct-v1/complete");
  assert.equal(hits.at(-1)[1].headers.get("cookie"),browser+"="+id);
  response=new Response(null,{status:303,headers:{Location:"https://another.example.test/"}});
  assert.equal((await GET(new Request(root+"complete", {headers:{Cookie: browser+"="+id}}))).status,502);
  response=new Response(null,{status:204});
  r=await GET(new Request(root+"prefill",{headers:{Cookie:receipt+"="+id+"; nico-specialist-session=inert"}}));
  assert.equal(r.status,204);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),receipt+"="+id);
  assert.match(r.headers.get("cache-control"),/no-store/);
  response=new Response(JSON.stringify({ignored:true}),{headers:{"Content-Type":"application/json","Set-Cookie":receipt+"="+id+"; Path=/; Domain=example.test"}});
  assert.equal((await GET(new Request(root+"prefill"))).status,502);
  const session = "__Host-nico_requester_session";
  function accept(cookie, extra = {}) {
    return POST(new Request(root+"accept", {
      method: "POST", body: "{}", headers: {...formHeaders, Cookie:cookie, ...extra},
    }));
  }
  const validSession = session+"="+id;
  assert.equal((await accept(validSession)).status,404);
  process.env.NICO_REQUESTER_HANDOFF_ENABLED="1";
  const priorHits = hits.length;
  assert.equal((await accept(receipt+"="+id)).status,403);
  assert.equal((await accept("nico-specialist-session=inert")).status,403);
  assert.equal((await accept(validSession+"; "+validSession)).status,403);
  assert.equal((await accept(validSession, {"Sec-Fetch-Site":"cross-site"})).status,403);
  assert.equal(hits.length,priorHits);
  response=Response.json({run_id:"comprun_"+"a".repeat(32)});
  r=await accept(validSession+"; "+receipt+"="+id+"; nico-specialist-session=inert");
  assert.equal(r.status,200);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),validSession);
  assert.equal(hits.at(-1)[1].redirect,"manual");
  assert.match(r.headers.get("cache-control"),/no-store/);
  h = new Headers({Location:"/requester/assessment"});
  h.append("Set-Cookie",session+"="+id+"; HttpOnly; Max-Age=120; Path=/; SameSite=strict; Secure");
  h.append("Set-Cookie",browser+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax");
  response = new Response(null,{status:303,headers:h});
  r=await GET(new Request(root+"complete", {headers:{Cookie:browser+"="+id+"; "+validSession+"; nico-specialist-session=inert"}}));
  assert.equal(r.status,303);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),browser+"="+id+"; "+validSession);
  response = Response.json({protocol:"direct-return-v1", launch:id}, {
    headers:{"Set-Cookie":browser+"="+id+"; Max-Age=300; Path=/; Secure; HttpOnly; SameSite=Lax"},
  });
  r=await POST(new Request(root+"sign-in",{method:"POST",body:"{}",headers:{...formHeaders,Cookie:validSession+"; nico-specialist-session=inert"}}));
  assert.equal(r.status,200);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),validSession);
  const run = "comprun_5251" + "f".repeat(28);
  const pdfHeaders = {"Content-Type": "application/pdf", "Content-Language": "es-MX",
    "Content-Disposition": `attachment; filename="nico-${run}-es-MX.pdf"`};
  const bytes = new Uint8Array([37,80,68,70,45,0,255]);
  function privatePost(path, body, cookie = validSession, headers = {}) {
    return POST(new Request(root + path, {
      method:"POST", headers:{...formHeaders,Cookie:cookie,...headers}, body:JSON.stringify(body),
    }));
  }
  const edition = {run_id:run,locale:"es-MX"};
  assert.equal((await privatePost("download",edition,"nico-specialist-session=inert")).status,401);
  assert.equal((await privatePost("progress",{run_id:run},validSession,{"Sec-Fetch-Site":"cross-site"})).status,403);
  assert.equal((await privatePost("download",{run_id:run,locale:"es"})).status,400);
  response = new Response(bytes, {headers:pdfHeaders});
  r = await privatePost("download",edition);
  assert.equal(r.status,200);
  assert.equal(r.headers.get("content-disposition"),pdfHeaders["Content-Disposition"]);
  assert.equal(r.headers.get("content-language"),"es-MX");
  assert.equal(r.headers.get("x-content-type-options"),"nosniff");
  assert.match(r.headers.get("cache-control"),/no-store/);
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()),bytes);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),validSession);
  for (const altered of [{"Content-Language":"en"}, {"Content-Disposition":pdfHeaders["Content-Disposition"].replace(run,run.replace("f","a"))},
    {"Content-Type":"text/html"}, {"Set-Cookie":"unexpected=1"}]) {
    response = new Response(bytes,{headers:{...pdfHeaders,...altered}});
    assert.equal((await privatePost("download",edition)).status,502);
  }
  response = new Response(bytes,{headers:{...pdfHeaders,"Set-Cookie":browser+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax"}});
  r = await GET(new Request(root+"complete",{headers:{Cookie:browser+"="+id}}));
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()),bytes);
  assert.equal(r.headers.getSetCookie().length,1);
  response = new Response(bytes,{headers:pdfHeaders});
  assert.equal((await GET(new Request(root+"complete", {headers:{Cookie: browser+"="+id}}))).status,502);
  response = Response.json({protocol:"direct-return-v1", launch:id}, {
    headers:{"Set-Cookie":browser+"="+id+"; Max-Age=300; Path=/; Secure; HttpOnly; SameSite=Lax"},
  });
  r=await privatePost("recover",{...edition,action:"download"},"nico-specialist-session=inert");
  assert.equal(r.status,200);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),null);
  const projection = {run_id:run, status:"completed", completed_stages:2, total_stages:2,
    available_locales:["en","es-MX"], debug:"sensitive-fixture-field"};
  const recoveredHeaders = new Headers({"Content-Language":"es-MX"});
  recoveredHeaders.append("Set-Cookie",session+"="+id+"; Max-Age=120; Path=/; Secure; HttpOnly; SameSite=Strict");
  recoveredHeaders.append("Set-Cookie",browser+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax");
  response = Response.json(projection, {headers:recoveredHeaders});
  r=await GET(new Request(root+"complete",{headers:{Cookie:browser+"="+id}}));
  assert.equal(r.status,200);
  assert.match(r.headers.get("Content-Security-Policy"),/script-src 'nonce-/);
  assert.match(r.headers.get("Cache-Control"),/no-store/);
  const bridge = await r.text();
  assert.doesNotMatch(bridge,/sensitive-fixture-field|state=fixture|code=fixture/);
  assert.match(bridge,/location.replace\("\/es\/requester\/assessment"\)/);
  response=Response.json({...projection, run_id:"</script>"},{headers:recoveredHeaders});
  assert.equal((await GET(new Request(root+"complete", {headers:{Cookie: browser+"="+id}}))).status,502);
  response=Response.json(projection);
  const publicProjection=await (await privatePost("progress",{run_id:run})).json();
  assert.equal(publicProjection.run_id,run);
  assert.equal(publicProjection.debug,undefined);
  response=Response.json(projection);
  assert.equal((await privatePost("progress",{run_id:run.replace("f","a")})).status,502);
  response = Response.json({reason:"fixture private record detail"}, {status:404,headers:{
    "Set-Cookie":browser+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax",
  }});
  r = await GET(new Request(root+"complete", {headers:{Cookie: browser+"="+id}}));
  assert.equal(r.status,404);
  const recoveredPage = await r.text();
  assert.match(recoveredPage,/href="\/es\/requester\/assessment"/);
  assert.doesNotMatch(recoveredPage,/private record detail/);
  assert.equal(r.headers.getSetCookie().length,1);
  process.env.NICO_REQUESTER_TERMS_REVISION = "fixture-1";
  const completed = {runId: run, initial: projection};
  function markup(component, props) {
    return renderToStaticMarkup(createElement(component, props));
  }
  const withheld = {...projection, available_locales: [], delivery_notice: "native_ubsan_replay_unverified"};
  response = Response.json(withheld);
  const safeWithheld = await (await privatePost("progress", {run_id: run})).json();
  assert.equal(safeWithheld.delivery_notice, withheld.delivery_notice);
  assert.equal(safeWithheld.debug, undefined);
  assert.match(markup(panel, {runId: run, initial: safeWithheld, locale: "en"}), /isolated UBSan test replay/);
  const esWithheld = markup(panel, {runId: run, initial: safeWithheld, locale: "es-MX"});
  assert.match(esWithheld, /repetición aislada de las pruebas con UBSan/);
  assert.doesNotMatch(esWithheld, /Descargar PDF|Buscando los PDF/);
  for (const invalid of [{delivery_notice: "fixture private evidence"}, {status: "running"}, {available_locales: ["en"]}]) {
    response = Response.json({...withheld, ...invalid});
    assert.equal((await privatePost("progress", {run_id: run})).status, 502);
  }
  assert.match(markup(entry, {locale: "en"}), /Self-serve assessment/);
  assert.match(markup(panel, {...completed, locale: "es-MX"}), /Descargar PDF en inglés/);
  process.env.NICO_REQUESTER_PILOT_ONLY = "1";
  process.env.NICO_REQUESTER_PILOT_BUILD = "1";
  const pilotPage = markup(entry, {locale: "en"});
  assert.match(pilotPage, /NICO runs no assessment during this test/);
  assert.match(pilotPage, /href="\/assessment\?tier=comprehensive#assessment"/);
  assert.match(pilotPage, /href="\/es\/requester\/assessment"/);
  assert.match(markup(entry, {locale: "es-MX"}), /NICO no realiza ninguna evaluación/);
  const englishPanel = markup(panel, {...completed, locale: "en", pilotOnly: true});
  assert.match(englishPanel, /Download English test PDF/);
  assert.match(englishPanel, /Download Mexican Spanish test PDF/);
  assert.match(englishPanel, /Human reviewed: No/);
  assert.doesNotMatch(englishPanel, /Stages completed/);
  const spanishPanel = markup(panel, {...completed, locale: "es-MX", pilotOnly: true});
  assert.match(spanishPanel, /Descargar PDF de prueba en inglés/);
  assert.match(spanishPanel, /Descargar PDF de prueba en español de México/);
  assert.match(spanishPanel, /Revisión humana: No/);

  const pilotUpstream = "https://nico.back.test/internal/requester-pilot/self-serve/direct-v1/";
  response = Response.json({reason: "private revision"}, {status: 503});
  r = await privatePost("progress", {run_id: run});
  assert.equal(r.status, 503);
  assert.doesNotMatch(await r.text(), /private revision/);
  assert.equal((await privatePost("download", edition)).status, 502);
  response = Response.json({reason: "denied"}, {status: 403});
  r = await GET(new Request(root+"complete", {headers:{Cookie: browser+"="+id}}));
  assert.equal(r.status, 403);
  assert.match(await r.text(), /Return to download test/);
  assert.equal(hits.at(-1)[0], pilotUpstream + "complete");
  response = new Response(bytes, {headers: pdfHeaders});
  r = await privatePost("download", edition);
  assert.equal(r.status, 200);
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()), bytes);
  assert.equal(hits.at(-1)[0], pilotUpstream + "download");

  const beforeInvalid = hits.length;
  for (const [serving, build, handoff] of [["typo", "0", "1"], ["", "0", "1"], ["1", "0", "1"],
    ["0", "1", "1"], ["invalid", "invalid", "1"], ["1", "1", "0"]]) {
    process.env.NICO_REQUESTER_PILOT_ONLY = serving;
    process.env.NICO_REQUESTER_PILOT_BUILD = build;
    process.env.NICO_REQUESTER_HANDOFF_ENABLED = handoff;
    assert.throws(() => markup(entry, {locale: "en"}), /404/);
    assert.equal((await GET(new Request(root+"complete", {headers:{Cookie: browser+"="+id}}))).status, 503);
  }
  assert.equal(hits.length, beforeInvalid);
  const configPath = require.resolve("../next.config.js");
  for (const [serving, built, prefix] of [["1", "1", "/requester/pilot-assets"], ["0", "0", ""], ["typo", "invalid", ""]]) {
    process.env.NICO_REQUESTER_PILOT_ONLY = serving;
    delete require.cache[configPath];
    const config = require(configPath);
    assert.equal(config.env.NICO_REQUESTER_PILOT_BUILD, built);
    assert.equal(config.assetPrefix, prefix);
  }
  delete process.env.NICO_REQUESTER_PILOT_ONLY;
  delete process.env.NICO_REQUESTER_PILOT_BUILD;
  delete process.env.NICO_REQUESTER_HANDOFF_ENABLED;
  assert.equal((await privatePost("download",edition)).status,404);
  assert.equal((await privatePost("recover",{...edition,action:"progress"})).status,404);
  console.log("requester transport public HTTP contract passed");
})().catch(e=>{console.error(e);process.exitCode=1});
