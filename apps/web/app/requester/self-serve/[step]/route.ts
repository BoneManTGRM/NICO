// Forward only requester-specific cookies to the pinned backend.
export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const prefix = "/requester/self-serve/";
const oauth = "__Host-nico_requester_oauth";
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
  const front = exactHttpsOrigin(process.env.NICO_REQUESTER_ORIGIN);
  const backend = exactHttpsOrigin(process.env.NICO_REQUESTER_BACKEND_ORIGIN);
  const url = new URL(request.url);
  if (!front || !backend || backend === front || url.origin !== front) return unavailable(503);

  const step = url.pathname.slice(prefix.length);
  const commissioned = process.env.NICO_REQUESTER_HANDOFF_ENABLED === "1";
  const accept = commissioned && step === "accept";
  if (!url.pathname.startsWith(prefix) || (!accept && !["sign-in", "callback", "prefill"].includes(step))) {
    return unavailable(404);
  }
  const start = step === "sign-in";
  const post = start || accept;
  if (request.method !== (post ? "POST" : "GET")) return unavailable(405);
  if (step !== "callback" && url.search) return unavailable(400);
  if (url.search.length > 4096) return unavailable(400);

  const origin = request.headers.get("origin");
  const fetchSite = request.headers.get("sec-fetch-site");
  if ((origin !== null && origin !== front) || (post && origin !== front) ||
      ((step === "prefill" || accept) && fetchSite !== null && fetchSite !== "same-origin")) return unavailable(403);

  const headers = new Headers({Accept: "application/json"});
  if (origin) headers.set("Origin", origin);
  if (fetchSite) headers.set("Sec-Fetch-Site", fetchSite);
  const receipt = commissioned ? session : prefill;
  if (!start || commissioned) {
    const raw = request.headers.get("cookie");
    const cookie = filterReceipt(raw, step === "callback" ? oauth : receipt);
    if (accept && !cookie) return unavailable(403);
    if (cookie) {
      const previous = commissioned && step === "callback" ? filterReceipt(raw, session) : null;
      headers.set("Cookie", previous ? cookie + "; " + previous : cookie);
    }
  }
  try {
    let body: Uint8Array<ArrayBuffer> | undefined;
    if (post) {
      if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") return unavailable(415);
      const form = await formBody(request);
      if (!form) return unavailable(413);
      body = form;
      headers.set("Content-Type", "application/json");
    }
    const upstream = await fetch(new URL(url.pathname + url.search, backend), {
      method: request.method, headers, body, redirect: "manual", cache: "no-store", signal: AbortSignal.timeout(15_000),
    });
    const cookies = upstream.headers.getSetCookie();
    const out = new Headers(privateHeaders);
    if (upstream.status === 303 && step === "callback") {
      const location = upstream.headers.get("location");
      if (!location || !destinations.has(location) || cookies.length !== 2 ||
          cookies.filter((cookie) => checkedCookie(cookie, receipt, 120, "strict")).length !== 1 ||
          cookies.filter((cookie) => checkedCookie(cookie, oauth, 0, "lax")).length !== 1) return unavailable(502);
      out.set("Location", location);
      for (const cookie of cookies) out.append("Set-Cookie", cookie);
      return new Response(null, {status: 303, headers: out});
    }
    if (upstream.status === 204 && step === "prefill" && cookies.length === 0) {
      return new Response(null, {status: 204, headers: out});
    }
    if (upstream.status >= 400 && upstream.status <= 499) return unavailable(upstream.status);
    if (upstream.status !== 200 || step === "callback" ||
        upstream.headers.get("content-type")?.split(";")[0].trim() !== "application/json" ||
        (start ? cookies.length !== 1 || !checkedCookie(cookies[0], oauth, 300, "lax") : cookies.length !== 0)) {
      return unavailable(502);
    }
    if (start) out.append("Set-Cookie", cookies[0]);
    out.set("Content-Type", "application/json");
    return new Response(upstream.body, {status: 200, headers: out});
  } catch {
    return unavailable(502);
  }
}

export const GET = requesterTransport;
export const POST = requesterTransport;
