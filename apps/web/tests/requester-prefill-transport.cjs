const assert = require("node:assert/strict");
const fs = require("node:fs");
const ts = require("typescript");
const { Headers, Request, Response } = globalThis;
const path = require("node:path").join(__dirname, "../app/requester/self-serve/[step]/route.ts");
const js = ts.transpileModule(fs.readFileSync(path,"utf8"), {compilerOptions:{module: ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022}, reportDiagnostics:true});
assert.deepEqual(js.diagnostics, []);
const mod = {exports:{}};
const contractPath = require("node:path").resolve(__dirname, "../app/assessment/requesterSignInTransport.ts");
const contract = {exports:{}};
new Function("exports","module",ts.transpileModule(fs.readFileSync(contractPath,"utf8"),
  {compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText)(contract.exports,contract);
new Function("exports","module","require",js.outputText)(mod.exports,mod,(name) => {
  assert.equal(name, "../../../assessment/requesterSignInTransport");
  return contract.exports;
});
const {POST,GET}=mod.exports;
process.env.NICO_REQUESTER_ORIGIN="https://app.example.test";
process.env.NICO_REQUESTER_BACKEND_ORIGIN="https://backend.example.test";
const root=process.env.NICO_REQUESTER_ORIGIN+"/requester/self-serve/";
const browser="__Host-nico_requester_oauth";
const receipt="__Host-nico_requester_prefill";
const id="a".repeat(43);
let hits=[];
let response;
globalThis.fetch=async (url,options)=>{hits.push([String(url),options]); return response};
(async()=>{
  assert.equal((await GET(new Request(root+"prefill"))).status,404);
  process.env.NICO_REQUESTER_ENTRY_ENABLED="1";
  assert.equal((await POST(new Request(root+"sign-in",{method:"POST",body:"x"}))).status,403);
  assert.equal((await GET(new Request(root+"other"))).status,404);
  assert.equal((await GET(new Request(root+"prefill?extra=1"))).status,400);
  assert.equal((await GET(new Request(root+"prefill",{headers:{"Sec-Fetch-Site":"cross-site"}}))).status,403);
  const formHeaders={Origin:process.env.NICO_REQUESTER_ORIGIN,"Content-Type":"application/json","Cookie":"nico-specialist-session=inert"};
  assert.equal((await POST(new Request(root+"sign-in",{method:"POST",headers:formHeaders,body:"x".repeat(4097)}))).status,413);
  assert.equal(hits.length,0);
  response=new Response(JSON.stringify({authorization_url:"https://github.com/login/oauth/authorize"}),{headers:{"Content-Type":"application/json","Set-Cookie":browser+"="+id+"; Max-Age=300; Path=/; Secure; HttpOnly; SameSite=Lax"}});
  let r=await POST(new Request(root+"sign-in",{method:"POST",headers:formHeaders,body:"{}"}));
  assert.equal(r.status,200);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),null);
  assert.equal(hits.at(-1)[1].redirect,"manual");
  assert.equal(r.headers.getSetCookie().length,1);
  let h=new Headers({Location:"/es/requester/assessment"});
  h.append("Set-Cookie",receipt+"="+id+"; HttpOnly; Max-Age=120; Path=/; SameSite=strict; Secure");
  h.append("Set-Cookie",browser+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax");
  response=new Response(null,{status:303,headers:h});
  r=await GET(new Request(root+"callback?code=fixture&state=fixture",{headers:{Cookie:"nico-specialist-session=inert; "+browser+"="+id}}));
  assert.equal(r.status,303);
  assert.equal(r.headers.get("location"),"/es/requester/assessment");
  assert.equal(r.headers.getSetCookie().length,2);
  assert.equal(hits.at(-1)[0],"https://backend.example.test/requester/self-serve/callback?code=fixture&state=fixture");
  assert.equal(hits.at(-1)[1].headers.get("cookie"),browser+"="+id);
  response=new Response(null,{status:303,headers:{Location:"https://another.example.test/"}});
  assert.equal((await GET(new Request(root+"callback"))).status,502);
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
  r=await GET(new Request(root+"callback", {headers:{Cookie:browser+"="+id+"; "+validSession+"; nico-specialist-session=inert"}}));
  assert.equal(r.status,303);
  assert.equal(hits.at(-1)[1].headers.get("cookie"),browser+"="+id+"; "+validSession);
  response = Response.json({authorization_url:"https://github.com/login/oauth/authorize"}, {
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
  r = await GET(new Request(root+"callback?state=fixture&code=fixture",{headers:{Cookie:browser+"="+id}}));
  assert.deepEqual(new Uint8Array(await r.arrayBuffer()),bytes);
  assert.equal(r.headers.getSetCookie().length,1);
  response = new Response(bytes,{headers:pdfHeaders});
  assert.equal((await GET(new Request(root+"callback?state=fixture&code=fixture"))).status,502);
  response = Response.json({authorization_url:"https://github.com/login/oauth/authorize"}, {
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
  r=await GET(new Request(root+"callback?state=fixture&code=fixture",{headers:{Cookie:browser+"="+id}}));
  assert.equal(r.status,200);
  assert.match(r.headers.get("Content-Security-Policy"),/script-src 'nonce-/);
  assert.match(r.headers.get("Cache-Control"),/no-store/);
  const bridge = await r.text();
  assert.doesNotMatch(bridge,/sensitive-fixture-field|state=fixture|code=fixture/);
  assert.match(bridge,/location.replace\("\/es\/requester\/assessment"\)/);
  response=Response.json({...projection, run_id:"</script>"},{headers:recoveredHeaders});
  assert.equal((await GET(new Request(root+"callback?state=fixture"))).status,502);
  response=Response.json(projection);
  const publicProjection=await (await privatePost("progress",{run_id:run})).json();
  assert.equal(publicProjection.run_id,run);
  assert.equal(publicProjection.debug,undefined);
  response=Response.json(projection);
  assert.equal((await privatePost("progress",{run_id:run.replace("f","a")})).status,502);
  response = Response.json({reason:"fixture private record detail"}, {status:404,headers:{
    "Set-Cookie":browser+"=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=Lax",
  }});
  r = await GET(new Request(root+"callback?code=fixture&state=fixture"));
  assert.equal(r.status,404);
  const recoveredPage = await r.text();
  assert.match(recoveredPage,/href="\/es\/requester\/assessment"/);
  assert.doesNotMatch(recoveredPage,/private record detail/);
  assert.equal(r.headers.getSetCookie().length,1);
  delete process.env.NICO_REQUESTER_HANDOFF_ENABLED;
  assert.equal((await privatePost("download",edition)).status,404);
  assert.equal((await privatePost("recover",{...edition,action:"progress"})).status,404);
  console.log("requester transport public HTTP contract passed");
})().catch(e=>{console.error(e);process.exitCode=1});
