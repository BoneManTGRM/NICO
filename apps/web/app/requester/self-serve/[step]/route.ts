import {requesterMode} from "../../requesterMode";
import {callbackProgressKey, checkedProgress} from "../../../assessment/requesterSignInTransport";

// Forward only requester-specific cookies to the pinned backend.
export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const prefix = "/requester/self-serve/";
const completion = "__Host-nico_requester_completion";
const protocol = "direct-return-v1";
const prefill = "__Host-nico_requester_prefill";
const session = "__Host-nico_requester_session";
const handle = /^[A-Za-z0-9_-]{43}$/;
const maxFormBytes = 4096;
const privateHeaders = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"};
const destinations = new Set(["/requester/assessment", "/es/requester/assessment"]);

function unavailable(status: number) {
  return Response.json({reason: "requester_sign_in_unavailable"}, {status, headers: privateHeaders});
}

function exactHttpsOrigin(value: string | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && value === url.origin ? url.origin : null;
  } catch {
    return null;
  }
}

function filterReceipt(raw: string | null, name: string): string | null {
  const matches = (raw ?? "").split(";").map((item) => item.trim())
    .filter((item) => item.startsWith(name + "="));
  return matches.length === 1 && handle.test(matches[0].slice(name.length + 1)) ? matches[0] : null;
}

function checkedCookie(raw: string, name: string, age: number, site: string): boolean {
  const [pair, ...fields] = raw.split(";").map((item) => item.trim());
  const expected = [`max-age=${age}`, "path=/", "secure", "httponly", `samesite=${site}`];
  return pair.startsWith(name + "=") &&
    (age === 0 ? pair === name + "=" : handle.test(pair.slice(name.length + 1))) &&
    fields.length === expected.length && expected.every((field) => fields.map((part) => part.toLowerCase()).includes(field));
}

async function formBody(request: Request): Promise<Uint8Array<ArrayBuffer> | null> {
  if (!request.body) return null;
  const reader = request.body.getReader();
  const bytes = new Uint8Array(maxFormBytes);
  let used = 0;
  try {
    while (true) {
      const next = await reader.read();
      if (next.done) return bytes.slice(0, used);
      if (next.value.length > bytes.length - used) {
        void reader.cancel().catch(() => undefined);
        return null;
      }
      bytes.set(next.value, used);
      used += next.value.length;
    }
  } finally {
    reader.releaseLock();
  }
}

async function requesterTransport(request: Request): Promise<Response> {
  if (process.env.NICO_REQUESTER_ENTRY_ENABLED !== "1") return unavailable(404);
  const mode = requesterMode();
  if (!mode) return unavailable(503);
  const front = exactHttpsOrigin(process.env.NICO_REQUESTER_ORIGIN);
  const backend = exactHttpsOrigin(process.env.NICO_REQUESTER_BACKEND_ORIGIN);
  const url = new URL(request.url);
  if (!front || !backend || backend === front || url.origin !== front) return unavailable(503);

  const step = url.pathname.slice(prefix.length);
  const commissioned = process.env.NICO_REQUESTER_HANDOFF_ENABLED === "1";
  const privateRead = step === "progress" || step === "download";
  const accept = step === "accept";
  const recover = step === "recover";
  if (!url.pathname.startsWith(prefix) || !(["sign-in", "complete", "prefill"].includes(step) ||
      (commissioned && (accept || privateRead || recover)))) {
    return unavailable(404);
  }
  const start = step === "sign-in" || recover;
  const post = start || accept || privateRead;
  if (request.method !== (post ? "POST" : "GET")) return unavailable(405);
  if (url.search) return unavailable(400);

  const origin = request.headers.get("origin");
  const fetchSite = request.headers.get("sec-fetch-site");
  if ((origin !== null && origin !== front) || (post && origin !== front) ||
      ((step === "prefill" || accept || privateRead || recover) && fetchSite !== null && fetchSite !== "same-origin")) return unavailable(403);

  const headers = new Headers({Accept: "application/json", "X-Nico-Requester-Protocol": protocol});
  if (step === "complete") headers.set("Origin", front);
  else if (origin) headers.set("Origin", origin);
  if (fetchSite) headers.set("Sec-Fetch-Site", fetchSite);
  const receipt = commissioned ? session : prefill;
  if (!start || commissioned) {
    const raw = request.headers.get("cookie");
    const cookie = filterReceipt(raw, step === "complete" ? completion : receipt);
    if (step === "complete" && !cookie) return unavailable(403);
    if (accept && !cookie) return unavailable(403);
    if (privateRead && !cookie) return unavailable(401);
    if (cookie) {
      const previous = commissioned && step === "complete" ? filterReceipt(raw, session) : null;
      headers.set("Cookie", previous ? cookie + "; " + previous : cookie);
    }
  }
  try {
    let body: Uint8Array<ArrayBuffer> | undefined;
    let expectedFilename: string | undefined;
    let progressRun: string | undefined;
    if (post) {
      if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") return unavailable(415);
      const form = await formBody(request);
      if (!form) return unavailable(413);
      if (privateRead) {
        let input;
        try { input = JSON.parse(new TextDecoder().decode(form)); }
        catch { return unavailable(400); }
        if (!input || typeof input.run_id !== "string" || !/^comprun_[0-9a-f]{32}$/.test(input.run_id)) return unavailable(400);
        if (step === "download") {
          if (!["en", "es-MX"].includes(input.locale)) return unavailable(400);
          expectedFilename = `nico-${input.run_id}-${input.locale}.pdf`;
          headers.set("Accept", "application/pdf");
        } else {
          progressRun = input.run_id;
        }
      }
      body = form;
      headers.set("Content-Type", "application/json");
    }
    // Resolve the destination from the configured origin and the allowed step,
    // never by resolving a raw request path or query as a URL reference.
    const upstreamUrl = new URL(backend);
    const backendPrefix = mode === "pilot" ? "/internal/requester-pilot/self-serve/" : prefix;
    upstreamUrl.pathname = backendPrefix + "direct-v1/" + step;
    if (upstreamUrl.origin !== backend) return unavailable(503);
    const upstream = await fetch(upstreamUrl, {
      method: step === "complete" ? "POST" : request.method, headers, body, redirect: "manual", cache: "no-store", signal: AbortSignal.timeout(15_000),
    });
    const cookies = upstream.headers.getSetCookie();
    const out = new Headers(privateHeaders);
    if (upstream.status === 200 && commissioned && (step === "download" || step === "complete") &&
        upstream.headers.get("Content-Type") === "application/pdf") {
      const language = upstream.headers.get("Content-Language");
      const filename = /^attachment; filename="(nico-comprun_[0-9a-f]{32}-(en|es-MX)\.pdf)"$/.exec(
        upstream.headers.get("Content-Disposition") ?? "",
      );
      if (!filename || language !== filename[2] || !upstream.body ||
          (step === "download" ? filename[1] !== expectedFilename || cookies.length !== 0
            : cookies.length !== 1 || !checkedCookie(cookies[0], completion, 0, "lax"))) return unavailable(502);
      out.set("Content-Type", "application/pdf");
      out.set("Content-Disposition", `attachment; filename="${filename[1]}"`);
      out.set("Content-Language", language);
      out.set("X-Content-Type-Options", "nosniff");
      if (step === "complete") out.append("Set-Cookie", cookies[0]);
      return new Response(upstream.body, {headers: out});
    }
    if (upstream.status === 200 && commissioned && (step === "complete" || step === "progress") &&
        upstream.headers.get("Content-Type")?.split(";")[0] === "application/json") {
      const value = await upstream.json();
      const progress = checkedProgress(value, step === "progress" ? progressRun : value.run_id);
      if (step === "progress") {
        if (cookies.length) return unavailable(502);
        return Response.json(progress, {headers: out});
      }
      const locale = upstream.headers.get("Content-Language");
      if ((locale !== "en" && locale !== "es-MX") || cookies.length !== 2 ||
          cookies.filter(c => checkedCookie(c, session, 120, "strict")).length !== 1 ||
          cookies.filter(c => checkedCookie(c, completion, 0, "lax")).length !== 1) return unavailable(502);
      // Transfer only the projection authorized by this consumed callback. No bearer
      // token, grant, PDF or run data goes into the navigation URL.
      const target = locale === "en" ? "/requester/assessment" : "/es/requester/assessment";
      const nonce = globalThis.crypto.randomUUID();
      const state = JSON.stringify({progress, locale}).replace(/</g, "\\u003c");
      const transfer = `try{const value=${state};value.received=Date.now();sessionStorage.setItem(${JSON.stringify(callbackProgressKey)},JSON.stringify(value));}catch{}location.replace(${JSON.stringify(target)});`;
      out.set("Content-Type", "text/html; charset=utf-8");
      out.set("Content-Security-Policy", `default-src 'none'; script-src 'nonce-${nonce}'; base-uri 'none'; frame-ancestors 'none'`);
      out.set("X-Content-Type-Options", "nosniff");
      for (const cookie of cookies) out.append("Set-Cookie", cookie);
      return new Response(`<!doctype html><html lang="${locale}"><title>NICO</title><script nonce="${nonce}">${transfer}</script><a href="${target}">NICO</a></html>`, {headers: out});
    }
    if (upstream.status === 303 && step === "complete") {
      const location = upstream.headers.get("location");
      if (!location || !destinations.has(location) || cookies.length !== 2 ||
          cookies.filter((cookie) => checkedCookie(cookie, receipt, 120, "strict")).length !== 1 ||
          cookies.filter((cookie) => checkedCookie(cookie, completion, 0, "lax")).length !== 1) return unavailable(502);
      out.set("Location", location);
      for (const cookie of cookies) out.append("Set-Cookie", cookie);
      return new Response(null, {status: 303, headers: out});
    }
    if (upstream.status === 204 && step === "prefill" && cookies.length === 0) {
      return new Response(null, {status: 204, headers: out});
    }
    if (step === "complete" && upstream.status >= 400) {
      // A top-level OAuth return can be denied after an account switch or a
      // stale grant. Give the requester a way back without exposing its cause.
      out.set("Content-Type", "text/html; charset=utf-8");
      out.set("Content-Security-Policy", "default-src 'none'; base-uri 'none'; frame-ancestors 'none'");
      out.set("X-Content-Type-Options", "nosniff");
      if (cookies.length === 1 && checkedCookie(cookies[0], completion, 0, "lax")) out.append("Set-Cookie", cookies[0]);
      return new Response('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1">' +
        '<title>GitHub verification</title><main><p>GitHub verification could not complete.</p>' +
        `<a href="/requester/assessment">${mode === "pilot" ? "Return to download test" : "Return to assessment"}</a><div lang="es-MX">` +
        '<p>No se pudo completar la verificación con GitHub.</p>' +
        `<a href="/es/requester/assessment">${mode === "pilot" ? "Volver a la prueba de descarga" : "Volver a la evaluación"}</a>` +
        '</div></main></html>', {status: upstream.status < 500 ? upstream.status : 502, headers: out});
    }
    if (step === "progress" && upstream.status === 503) return unavailable(503);
    if (upstream.status >= 400 && upstream.status <= 499) return unavailable(upstream.status);
    if (upstream.status !== 200 || step === "complete" || step === "download" ||
        upstream.headers.get("content-type")?.split(";")[0].trim() !== "application/json" ||
        (start ? cookies.length !== 1 || !checkedCookie(cookies[0], completion, 300, "lax") : cookies.length !== 0)) {
      return unavailable(502);
    }
    if (start) {
      const prepared = await upstream.json();
      if (prepared?.protocol !== protocol || typeof prepared.launch !== "string" || !handle.test(prepared.launch))
        return unavailable(502);
      out.append("Set-Cookie", cookies[0]);
      return Response.json({protocol, action: backend + backendPrefix + "railway-start", launch: prepared.launch}, {headers: out});
    }
    out.set("Content-Type", "application/json");
    return new Response(upstream.body, {status: 200, headers: out});
  } catch {
    return unavailable(502);
  }
}

export const GET = requesterTransport;
export const POST = requesterTransport;
