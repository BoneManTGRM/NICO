import {test} from "node:test";
import assert from "node:assert/strict";
import {acceptRequesterAssessment, callbackProgressKey, checkedProgress, consumeCallbackProgress, readRequesterPrefill, readRequesterProgress, readRequesterPdf,
  RequesterAuthenticationRequired, requesterAuthorizationLaunch, requesterRecoveryLaunch} from "./requesterSignInTransport.ts";

const launch = "a".repeat(43);
const action = "https://nico.back.test/requester/self-serve/railway-start";
const prepared = {protocol: "direct-return-v1", action, launch};
const form = {repository: "Owner/Project", full_name: "María Núñez", permission_attested: true};

test("posts the three inputs and presentation metadata only to the same-origin endpoint", async () => {
  const target = await requesterAuthorizationLaunch(async (path, init) => {
    assert.equal(path, "/requester/self-serve/sign-in");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.redirect, "error");
    assert.deepEqual(JSON.parse(init.body), {...form, locale: "es-MX", terms_shown: "v1"});
    return globalThis.Response.json(prepared);
  }, form, "es-MX", "v1");
  assert.deepEqual(target, {action, launch});
});

test("rejects legacy OAuth redirects, unexpected paths and query-bearing launch actions", async () => {
  for (const url of ["https://example.com", "https://github.com/other", "https://github.com/login/oauth/authorize#other"]) {
    await assert.rejects(requesterAuthorizationLaunch(async () => globalThis.Response.json({...prepared, action: url}),
      form, "en", "v1"), /requester_sign_in_unavailable/);
  }
});

test("Spanish prefill keeps the form but clears assent for changed terms", async () => {
  const restored = await readRequesterPrefill(async (path, init) => {
    assert.equal(path, "/requester/self-serve/prefill");
    assert.equal(init.cache, "no-store");
    return globalThis.Response.json({...form, locale: "es-MX", terms_shown: "v1"});
  }, "es-MX", "v2");
  assert.deepEqual(restored, {...form, permission_attested: false});
});

test("missing and mismatched private prefills fail closed", async () => {
  assert.equal(await readRequesterPrefill(async () => new globalThis.Response(null, {status: 204}), "en", "v1"), null);
  await assert.rejects(readRequesterPrefill(async () => globalThis.Response.json({...form, locale: "en", terms_shown: "v1"}),
    "es-MX", "v1"), /requester_prefill_unavailable/);
});

test("only current attested intake can display a requester handoff or accepted receipt", async () => {
  const handoff_id = "h".repeat(43);
  const run_id = "comprun_" + "a".repeat(32);
  const data = {...form, locale: "en", terms_shown: "v1", handoff_id, run_id};
  const read = (payload, terms = "v1") =>
    readRequesterPrefill(async () => globalThis.Response.json(payload), "en", terms);
  assert.deepEqual(await read(data), {...form, handoff_id, run_id});
  assert.deepEqual(await read(data, "v2"), {...form, permission_attested: false});
  await assert.rejects(read({...data, handoff_id: undefined}));
  await assert.rejects(read({...data, run_id: "wrong"}));
});

test("accept retries send the same intent and never send an actor, commit or run ID", async () => {
  const handoff_id = "h".repeat(43);
  const run_id = "comprun_" + "a".repeat(32);
  const bodies = [];
  const accept = (status) => acceptRequesterAssessment(async (url, init) => {
    assert.equal(url, "/requester/self-serve/accept");
    assert.equal(init.method, "POST");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.equal(init.redirect, "error");
    bodies.push(JSON.parse(init.body));
    return globalThis.Response.json({run_id}, {status});
  }, handoff_id, "es-MX", "v1");
  await assert.rejects(accept(502));
  assert.equal(await accept(200), run_id);
  assert.deepEqual(bodies[0], {handoff_id, locale: "es-MX", terms_shown: "v1"});
  assert.deepEqual(bodies[1], bodies[0]);
  assert.equal(await accept(403), null);
});

const run = "comprun_" + "5251" + "f".repeat(28);
const report = {run_id: run, status: "completed", completed_stages: 5, total_stages: 5, available_locales: ["en", "es-MX"]};
test("recovered progress accepts only the selected run, presentation locale and bounded stage counts", async () => {
  const restored = {recovered: true, run_id: run, locale: "en", progress: report};
  const read = data => readRequesterPrefill(async () => globalThis.Response.json(data), "en", "v1");
  assert.deepEqual(await read(restored), {recovered: true, run_id: run});
  for (const update of [{run_id:"other"}, {total_stages:3}, {completed_stages:-1},
    {status:"not-granted"}, {available_locales:["es"]}, {available_locales:["en","en"]}]) {
    assert.throws(() => checkedProgress({...report, ...update}, run));
  }
  await assert.rejects(read({...restored, locale:"es-MX"}));
});

test("private reads and recovery send exact selectors in the body, and no reusable authority", async () => {
  const request = (endpoint, body, response) => async (url, init) => {
    assert.equal(url, "/requester/self-serve/" + endpoint);
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.equal(init.redirect, "error");
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body), body);
    return response;
  };
  assert.deepEqual(await readRequesterProgress(request("progress", {run_id:run}, globalThis.Response.json(report)), run), report);
  const recovery = {action:"progress", locale:"es-MX", run_id:run};
  assert.deepEqual(await requesterRecoveryLaunch(request("recover", recovery, globalThis.Response.json(prepared)), recovery), {action, launch});
  await assert.rejects(readRequesterProgress(async () => new globalThis.Response(null, {status:401}), run), RequesterAuthenticationRequired);
  await assert.rejects(acceptRequesterAssessment(async () => new globalThis.Response(null,{status:401}), "h".repeat(43), "en", "v1"), RequesterAuthenticationRequired);
});

test("downloads preserve approved bytes and reject a different run, wrong language and non-PDF responses", async () => {
  const bytes = Uint8Array.from([37, 80, 68, 70, 45, 0, 255]);
  const filename = `nico-${run}-es-MX.pdf`;
  const disposition = `attachment; filename="${filename}"`;
  const headers = {"Content-Type":"application/pdf", "Content-Disposition":disposition, "Content-Language":"es-MX"};
  const read = (patch = {}, body = bytes) => readRequesterPdf(async (url, init) => {
    assert.equal(url, "/requester/self-serve/download");
    assert.deepEqual(JSON.parse(init.body), {run_id:run, locale:"es-MX"});
    return new globalThis.Response(body, {headers:{...headers, ...patch}});
  }, run, "es-MX");
  const answer = await read();
  assert.equal(answer.filename, filename);
  assert.deepEqual(new Uint8Array(await answer.blob.arrayBuffer()), bytes);
  await assert.rejects(read({"Content-Disposition": disposition.replace(run, run.replace("f", "a"))}));
  await assert.rejects(read({"Content-Language":"en"}));
  await assert.rejects(read({"Content-Type":"text/html"}));
  await assert.rejects(read({}, "not a PDF"));
});

test("callback progress can be consumed once in its tab for the freshly restored run and page locale", () => {
  const entries = new Map();
  const storage = {getItem: key => entries.get(key), removeItem: key => entries.delete(key)};
  const save = (received = Date.now()) => entries.set(callbackProgressKey, JSON.stringify({locale:"en", progress:report, received}));
  save();
  assert.deepEqual(consumeCallbackProgress(storage, run, "en"), report);
  assert.equal(consumeCallbackProgress(storage, run, "en"), undefined);
  save(Date.now()-11_000);
  assert.equal(consumeCallbackProgress(storage, run, "en"), undefined);
  save();
  assert.equal(consumeCallbackProgress(storage, run, "es-MX"), undefined);
  save();
  assert.equal(consumeCallbackProgress(storage, "comprun_" + "b".repeat(32), "en"), undefined);
});

test("progress retries only transient 503 reads of the same run, at most twice", async () => {
  async function scenario(statuses, permittedAttempts) {
    let hits = 0;
    const result = readRequesterProgress(async (url, init) => {
      assert.equal(url, "/requester/self-serve/progress");
      assert.deepEqual(JSON.parse(init.body), {run_id: run});
      return globalThis.Response.json(report, {status: statuses[hits++]});
    }, run);
    if (statuses[permittedAttempts - 1] === 200) assert.deepEqual(await result, report);
    else await assert.rejects(result);
    assert.equal(hits, permittedAttempts);
  }
  await Promise.all([
    scenario([503, 503, 200], 3), scenario([503, 503, 503, 200], 3),
    ...[401, 403, 404, 500, 502].map(status => scenario([status, 200], 1)),
  ]);
});

test("hiding the page cancels a pending progress retry and a download 503 is single-attempt", async () => {
  const controller = new globalThis.AbortController();
  let calls = 0;
  const transient = async () => {
    calls++;
    return new globalThis.Response(null, {status: 503});
  };
  const reading = readRequesterProgress(transient, run, controller.signal);
  await new Promise(resolve => globalThis.setImmediate(resolve));
  controller.abort();
  await assert.rejects(reading, {name: "AbortError"});
  assert.equal(calls, 1);
  await assert.rejects(readRequesterPdf(transient, run, "en"), /requester_read_unavailable/);
  assert.equal(calls, 2);
});

test("automatic return restores the same intent only with unchanged permission and terms", async () => {
  const id = "comprun_5251" + "1".repeat(28);
  const pending = {...form, full_name: "", launch_id: "d".repeat(32), handoff_id: launch,
    request_run_id: id, locale: "en", terms_shown: "v1"};
  const read = (fields, terms) => readRequesterPrefill(async () => globalThis.Response.json(fields), "en", terms);
  assert.equal((await read(pending, "v1")).launch_id, pending.launch_id);
  assert.equal((await read(pending, "v2")).launch_id, undefined);
  assert.equal((await read({...pending, permission_attested: false}, "v1")).handoff_id, undefined);
  await assert.rejects(read({...pending, launch_id: "invalid"}, "v1"), /prefill_unavailable/);
  await assert.rejects(read({...pending, request_run_id: undefined}, "v1"), /prefill_unavailable/);
  await assert.rejects(read({...pending, request_run_id: "comprun_" + "0".repeat(32)}, "v1"), /prefill_unavailable/);
  const draft = {...pending, automatic_draft: true, permission_attested: false,
    launch_id: undefined, request_run_id: undefined, handoff_id: undefined};
  assert.deepEqual(await read(draft, "v2"), {repository: form.repository, full_name: "", permission_attested: false});
  await assert.rejects(read({...draft, handoff_id: launch}, "v2"), /prefill_unavailable/);
});
