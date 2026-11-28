// This transport never reserves an assessment or sends a report.
export type RequesterLocale = "en" | "es-MX";
export type RequesterForm = {
  repository: string;
  full_name: string;
  permission_attested: boolean;
};

const path = "/requester/self-serve";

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
): Promise<RequesterForm | null> {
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
  return {
    repository: data.repository,
    full_name: data.full_name,
    permission_attested: data.permission_attested && data.terms_shown === terms,
  };
}
