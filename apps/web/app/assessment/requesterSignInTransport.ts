export type RequesterLocale = "en" | "es-MX";
export type RequesterForm = {
  repository: string;
  full_name: string;
  permission_attested: boolean;
};
export type RequesterPrefill = RequesterForm & {handoff_id?: string; run_id?: string};

const path = "/requester/self-serve";
const handle = /^[A-Za-z0-9_-]{43}$/;
const runId = /^comprun_[0-9a-f]{32}$/;

export async function requesterAuthorizationURL(
  request: typeof fetch,
  form: RequesterForm,
  locale: RequesterLocale,
  terms: string,
): Promise<string> {
  const response = await request(path + "/sign-in", {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({...form, locale, terms_shown: terms}),
  });
  if (!response.ok) throw new Error("requester_sign_in_unavailable");
  const data = await response.json();
  if (typeof data?.authorization_url !== "string" || data.authorization_url.length > 8192) {
    throw new Error("requester_sign_in_unavailable");
  }
  const url = new URL(data.authorization_url);
  if (url.origin !== "https://github.com" || url.username || url.password ||
      url.pathname !== "/login/oauth/authorize" || url.hash) {
    throw new Error("requester_sign_in_unavailable");
  }
  return url.href;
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
  if (data.handoff_id !== undefined || data.run_id !== undefined) {
    if (typeof data.handoff_id !== "string" || !handle.test(data.handoff_id) ||
        (data.run_id !== undefined && (typeof data.run_id !== "string" || !runId.test(data.run_id)))) {
      throw new Error("requester_prefill_unavailable");
    }
    if (restored.permission_attested) {
      restored.handoff_id = data.handoff_id;
      if (data.run_id !== undefined) restored.run_id = data.run_id;
    }
  }
  return restored;
}

export async function acceptRequesterAssessment(
  request: typeof fetch, handoffId: string, locale: RequesterLocale, terms: string,
): Promise<string | null> {
  if (!handle.test(handoffId)) throw new Error("requester_handoff_unavailable");
  const response = await request(path + "/accept", {
    method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({handoff_id: handoffId, locale, terms_shown: terms}),
  });
  // Definitive rejection requires fresh sign-in. An ambiguous result must
  // retain the original handle so that retry returns the very same run.
  if ([401, 403, 409, 410].includes(response.status)) return null;
  if (!response.ok) throw new Error("requester_handoff_unavailable");
  const data = await response.json();
  if (typeof data?.run_id !== "string" || !runId.test(data.run_id)) {
    throw new Error("requester_handoff_unavailable");
  }
  return data.run_id;
}
