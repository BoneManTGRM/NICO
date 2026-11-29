import {test} from "node:test";
import assert from "node:assert/strict";
import {acceptRequesterAssessment, readRequesterPrefill, requesterAuthorizationURL} from "./requesterSignInTransport.ts";

const form = {repository: "Owner/Project", full_name: "María Núñez", permission_attested: true};

test("posts the three inputs and presentation metadata only to the same-origin endpoint", async () => {
  const url = "https://github.com/login/oauth/authorize?state=fixture";
  const target = await requesterAuthorizationURL(async (path, init) => {
    assert.equal(path, "/requester/self-serve/sign-in");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.redirect, "error");
    assert.deepEqual(JSON.parse(init.body), {...form, locale: "es-MX", terms_shown: "v1"});
    return globalThis.Response.json({authorization_url: url});
  }, form, "es-MX", "v1");
  assert.equal(target, url);
});

test("does not navigate to non-GitHub continuations", async () => {
  for (const url of ["https://example.com", "https://github.com/other", "https://github.com/login/oauth/authorize#other"]) {
    await assert.rejects(requesterAuthorizationURL(async () => globalThis.Response.json({authorization_url: url}),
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
