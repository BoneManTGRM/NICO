import {requesterBackendFor} from "../requester/requesterOrigins.cjs";

export type RequesterLocale = "en" | "es-MX";
export type RequesterForm = {
  repository: string;
  full_name: string;
  permission_attested: boolean;
};
const nativeDeliveryNotices = ["native_checks_unverified", "native_scope_unverified", "native_baseline_failed", "native_build_unverified", "native_profile_unsupported",
  "native_cppcheck_timeout", "native_cppcheck_truncated", "native_cppcheck_fallback",
  "native_source_unsupported", "native_replays_unverified", "native_asan_replay_unverified", "native_ubsan_replay_unverified"] as const;
export type NativeDeliveryNotice = typeof nativeDeliveryNotices[number];
export type RequesterProgress = {
  run_id: string;
  status: "queued" | "running" | "completed" | "blocked" | "failed";
  completed_stages: number;
  total_stages: number;
  available_locales: RequesterLocale[];
  delivery_notice?: NativeDeliveryNotice;
};
export type RequesterPrefill = (RequesterForm & {recovered?: false; handoff_id?: string; request_run_id?: string; run_id?: string})
  | {recovered: true; run_id: string};

type RecoveryRequest =
  | {action: "accept"; run_id: string; locale: RequesterLocale; handoff_id: string; terms_shown: string}
  | {action: "resume" | "progress" | "download"; run_id: string; locale: RequesterLocale};


const path = "/requester/self-serve";
const handle = /^[A-Za-z0-9_-]{43}$/;
const runId = /^comprun_[0-9a-f]{32}$/;

type RailwayLaunch = {action: string; launch: string};

export function postRequesterLaunch(target: Window, launch: RailwayLaunch) {
  const form = target.document.createElement("form");
  form.method = "POST";
  form.action = launch.action;
  const input = target.document.createElement("input");
  input.type = "hidden";
  input.name = "launch";
  input.value = launch.launch;
  form.append(input);
  target.document.body.append(form);
  form.submit();
  form.remove();
}

export async function requesterAuthorizationLaunch(
  request: typeof fetch,
  form: RequesterForm,
  locale: RequesterLocale,
  terms: string,
): Promise<RailwayLaunch> {
  return await prepareLaunch(request, "/sign-in", {...form, locale, terms_shown: terms});
}

export function requesterRecoveryLaunch(request: typeof fetch, recovery: RecoveryRequest): Promise<RailwayLaunch> {
  if (!runId.test(recovery.run_id)) throw new Error("invalid_requester_run");
  return prepareLaunch(request, "/recover", recovery);
}

async function prepareLaunch(request: typeof fetch, endpoint: string, body: object): Promise<RailwayLaunch> {
  const browserOrigin = typeof window === "undefined" ? undefined : window.location.origin;
  const approved = requesterBackendFor(browserOrigin);
  if (browserOrigin && !approved) throw new Error("requester_sign_in_unavailable");
  const response = await request(path + endpoint, {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
  if (endpoint === "/recover" && [401, 403, 404, 409, 410].includes(response.status)) {
    throw new RequesterAuthenticationRequired();
  }
  if (!response.ok) throw new Error("requester_sign_in_unavailable");
  const data = await response.json();
  if (data?.protocol !== "direct-return-v1" || typeof data.launch !== "string" || !handle.test(data.launch) ||
      typeof data.action !== "string") throw new Error("requester_sign_in_unavailable");
  const url = new URL(data.action);
  if ((approved && url.origin !== approved) || url.protocol !== "https:" || url.username || url.password || url.search || url.hash ||
      !["/requester/self-serve/railway-start", "/internal/requester-pilot/self-serve/railway-start"].includes(url.pathname) ||
      data.action !== url.origin + url.pathname) throw new Error("requester_sign_in_unavailable");
  return {action: url.href, launch: data.launch};
}

export async function readRequesterPrefill(
  request: typeof fetch,
  locale: RequesterLocale,
  terms: string,
  signal?: AbortSignal,
): Promise<RequesterPrefill | null> {
  const response = await request(path + "/prefill", {
    method: "GET",
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal,
  });
  if (response.status === 204) return null;
  if (!response.ok) throw new Error("requester_prefill_unavailable");
  const data = await response.json();
  if (data?.recovered === true) {
    if (data.locale !== locale || typeof data.run_id !== "string" || !runId.test(data.run_id)) {
      throw new Error("requester_prefill_unavailable");
    }
    return {recovered: true, run_id: data.run_id};
  }
  if (data?.locale !== locale || typeof data.repository !== "string" ||
      data.repository.length === 0 || data.repository.length > 160 ||
      typeof data.full_name !== "string" || !data.full_name.trim() || data.full_name.length > 400 ||
      typeof data.permission_attested !== "boolean" || typeof data.terms_shown !== "string") {
    throw new Error("requester_prefill_unavailable");
  }
  const restored: RequesterPrefill = {
    repository: data.repository,
    full_name: data.full_name,
    permission_attested: data.permission_attested && data.terms_shown === terms,
  };
  if (data.handoff_id !== undefined || data.run_id !== undefined || data.request_run_id !== undefined) {
    if (typeof data.handoff_id !== "string" || !handle.test(data.handoff_id) ||
        (data.request_run_id !== undefined && (typeof data.request_run_id !== "string" || !runId.test(data.request_run_id))) ||
        (data.request_run_id !== undefined && data.run_id !== undefined && data.request_run_id !== data.run_id) ||
        (data.run_id !== undefined && (typeof data.run_id !== "string" || !runId.test(data.run_id)))) {
      throw new Error("requester_prefill_unavailable");
    }
    if (restored.permission_attested) {
      restored.handoff_id = data.handoff_id;
      if (data.request_run_id !== undefined) restored.request_run_id = data.request_run_id;
      if (data.run_id !== undefined) restored.run_id = data.run_id;
    }
  }
  return restored;
}

export async function acceptRequesterAssessment(
  request: typeof fetch, handoffId: string, locale: RequesterLocale, terms: string, expectedRun?: string,
): Promise<string | null> {
  if (!handle.test(handoffId)) throw new Error("requester_handoff_unavailable");
  const response = await request(path + "/accept", {
    method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({handoff_id: handoffId, locale, terms_shown: terms}),
  });
  // Definitive rejection requires fresh sign-in. An ambiguous result must
  // retain the original handle so that retry returns the very same run.
  if (response.status === 401) throw new RequesterAuthenticationRequired();
  if ([403, 409, 410].includes(response.status)) return null;
  if (!response.ok) throw new Error("requester_handoff_unavailable");
  const data = await response.json();
  if (typeof data?.run_id !== "string" || !runId.test(data.run_id) ||
      (expectedRun !== undefined && data.run_id !== expectedRun)) {
    throw new Error("requester_handoff_unavailable");
  }
  return data.run_id;
}

export class RequesterReadDenied extends Error {}
export class RequesterAuthenticationRequired extends RequesterReadDenied {}

export const callbackProgressKey = "nico.requester.callbackProgress";

export function consumeCallbackProgress(storage: Storage, id: string, locale: RequesterLocale) {
  const raw = storage.getItem(callbackProgressKey);
  storage.removeItem(callbackProgressKey);
  if (!raw || raw.length > 1024) return undefined;
  try {
    const value = JSON.parse(raw);
    const age = Date.now() - value.received;
    if (!Number.isSafeInteger(value.received) || age < 0 || age > 10_000 || value.locale !== locale) return undefined;
    return checkedProgress(value.progress, id);
  } catch {
    return undefined;
  }
}


export function checkedProgress(data: RequesterProgress, expectedRun: string): RequesterProgress {
  if (typeof expectedRun !== "string" || !runId.test(expectedRun) || data?.run_id !== expectedRun || !["queued", "running", "completed", "blocked", "failed"].includes(data.status)
      || !Number.isSafeInteger(data.completed_stages) || !Number.isSafeInteger(data.total_stages)
      || data.completed_stages < 0 || data.completed_stages > data.total_stages
      || !Array.isArray(data.available_locales) || data.available_locales.length > 2
      || (data.available_locales.length > 0 && data.status !== "completed")
      || !data.available_locales.every((value) => value === "en" || value === "es-MX")
      || new Set(data.available_locales).size !== data.available_locales.length
      || (data.delivery_notice !== undefined && (!nativeDeliveryNotices.includes(data.delivery_notice) ||
          data.status !== "completed" || data.available_locales.length !== 0))) {
    throw new Error("invalid_requester_progress");
  }
  return {run_id: data.run_id, status: data.status, completed_stages: data.completed_stages,
    total_stages: data.total_stages, available_locales: data.available_locales,
    ...(data.delivery_notice ? {delivery_notice: data.delivery_notice} : {})};
}

async function readBound(request: typeof fetch, endpoint: string, body: {run_id: string; locale?: RequesterLocale},
                         signal?: AbortSignal): Promise<Response> {
  if (!runId.test(body.run_id)) throw new Error("invalid_requester_run");
  return request(path + endpoint, {
    method: "POST", credentials: "same-origin", redirect: "error", cache: "no-store", signal,
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
}

function checkRead(response: Response) {
  if (response.status === 401) throw new RequesterAuthenticationRequired();
  if (response.status === 403 || response.status === 404) throw new RequesterReadDenied("requester_read_unavailable");
  if (!response.ok) throw new Error("requester_read_unavailable");
}

function waitForProgressRetry(delay: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    function cancel() {
      clearTimeout(timer);
      reject(signal?.reason);
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", cancel);
      resolve();
    }, delay);
    if (signal?.aborted) cancel();
    else signal?.addEventListener("abort", cancel, {once: true});
  });
}

export async function readRequesterProgress(
  request: typeof fetch, id: string, signal?: AbortSignal, buffered?: {locale: RequesterLocale; blob: Blob},
) {
  const body = buffered ? {
    run_id: id,
    buffered_pdf: {
      locale: buffered.locale,
      sha256: Array.from(
        new Uint8Array(await crypto.subtle.digest("SHA-256", await buffered.blob.arrayBuffer())),
        byte => byte.toString(16).padStart(2, "0"),
      ).join(""),
    },
  } : {run_id: id};
  let response = await readBound(request, "/progress", body, signal);
  // A worker can move the bound revision between authorized reads. Only poll
  // this run again; the panel aborts both the wait and fetch when it is hidden.
  for (const delay of [500, 1000]) {
    if (response.status !== 503) break;
    await response.body?.cancel();
    await waitForProgressRetry(delay, signal);
    response = await readBound(request, "/progress", body, signal);
  }
  checkRead(response);
  return checkedProgress(await response.json(), id);
}

export async function readRequesterPdf(request: typeof fetch, id: string, locale: RequesterLocale, signal?: AbortSignal) {
  const response = await readBound(request, "/download", {run_id: id, locale}, signal);
  checkRead(response);
  const filename = `nico-${id}-${locale}.pdf`;
  if (response.headers.get("Content-Type") !== "application/pdf" ||
      response.headers.get("Content-Language") !== locale ||
      response.headers.get("Content-Disposition") !== `attachment; filename="${filename}"`) {
    throw new Error("requester_pdf_unavailable");
  }
  const blob = await response.blob();
  if (await blob.slice(0, 5).text() !== "%PDF-") throw new Error("requester_pdf_unavailable");
  return {blob, filename};
}
