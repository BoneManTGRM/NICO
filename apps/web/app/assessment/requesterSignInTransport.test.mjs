import {test} from "node:test";
import assert from "node:assert/strict";
import {readRequesterPrefill, requesterAuthorizationURL} from "./requesterSignInTransport.ts";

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
