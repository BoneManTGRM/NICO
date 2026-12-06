import type {NextRequest} from "next/server";
import {setProofServingIdentity} from "../../../../../lib/proof-serving-identity";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";
export const maxDuration = 45;

const HEALTH_WARMUP_BUDGET_MS = 28_000;
const HEALTH_REQUEST_TIMEOUT_MS = 8_000;
const HEALTH_RETRY_DELAY_MS = 2_000;
const DIAGNOSTIC_TIMEOUT_MS = 14_000;
const DIAGNOSTIC_RETRY_DELAY_MS = 1_000;
const TRANSIENT_STATUS = new Set([408, 425, 429, 500, 502, 503, 504]);

type JsonRecord = Record<string, unknown>;

type BackendResolution = {
  backend: URL | null;
  configuredCount: number;
  conflict: boolean;
};

type UpstreamObservation = {
  railwayIdentity?: string | null;
  httpStatus: number | null;
  payload: JsonRecord;
  failureClass: string;
};

type WarmupResult = UpstreamObservation & {
  attempts: number;
  elapsedMs: number;
  healthy: boolean;
};

type DiagnosticResult = UpstreamObservation & {
  attempts: number;
  elapsedMs: number;
};

const RELEASE_MODE_DISCLOSURE = {
  diagnostic_scope: "human_reviewed_comprehensive_runtime",
  release_modes: {
    human_reviewed_comprehensive: {
      human_specialist_review_required: true,
      exact_report_approval_required: true,
      separate_client_delivery_authorization_required: true,
    },
    authorized_automated_technical_assessment: {
      human_specialist_review_required: false,
      human_reviewed: false,
      authorization_mode: "automated_policy",
      deterministic_review_queue_must_be_empty: true,
      client_label: "Authorized — Automated Technical Assessment",
    },
  },
} as const;

function record(value: unknown): JsonRecord {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as JsonRecord
    : {};
}

function configuredBackend(): BackendResolution {
  const candidates = [
    process.env.NICO_API_URL,
    process.env.NICO_BACKEND_URL,
    process.env.NEXT_PUBLIC_NICO_API_URL,
  ];
  const seen = new Map<string, URL>();

  for (const raw of candidates) {
    const configured = String(raw || "").trim();
    if (!configured) continue;
    try {
      const url = new URL(configured.endsWith("/") ? configured : `${configured}/`);
      if (url.username || url.password) continue;
      if (!["http:", "https:"].includes(url.protocol)) continue;
      if (process.env.NODE_ENV === "production" && url.protocol !== "https:") continue;
      seen.set(url.href, url);
    } catch {
      // Invalid deployment values are reported through the bounded response below.
    }
  }

  const values = [...seen.values()];
  return {
    backend: values.length === 1 ? values[0] : null,
    configuredCount: values.length,
    conflict: values.length > 1,
  };
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function boundedHeaders(requestId: string, upstreamRequests: number): HeadersInit {
  return {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "CDN-Cache-Control": "no-store",
    "Vercel-CDN-Cache-Control": "no-store",
    "X-Request-ID": requestId,
    "X-NICO-Readiness-Upstream-Requests": String(upstreamRequests),
  };
}

function blockedReadiness(
  requestId: string,
  reason: string,
  message: string,
  upstreamRequests: number,
  extra: JsonRecord = {},
  retryable = false,
  upstreamStatus: number | null = null,
): Response {
  return Response.json(
    {
      status: "blocked",
      configured: false,
      reason,
      message,
      retryable,
      detail: {
        code: reason,
        message,
        retryable,
        request_id: requestId,
      },
      survives_container_replacement_verified: false,
      persistence: {
        survives_container_replacement_verified: false,
        durability_verified: false,
      },
      preflight_proxy: {
        status: retryable ? "transient_failure" : "bounded_failure",
        upstream_requests: upstreamRequests,
        upstream_status: upstreamStatus,
        health_warmup_budget_ms: HEALTH_WARMUP_BUDGET_MS,
        health_request_timeout_ms: HEALTH_REQUEST_TIMEOUT_MS,
        health_retry_delay_ms: HEALTH_RETRY_DELAY_MS,
        diagnostic_timeout_ms: DIAGNOSTIC_TIMEOUT_MS,
        diagnostic_retry_delay_ms: DIAGNOSTIC_RETRY_DELAY_MS,
        browser_retry_authoritative: false,
        retry_requires_explicit_user_action: retryable,
        ...extra,
      },
      human_review_required: true,
      client_delivery_allowed: false,
      ...RELEASE_MODE_DISCLOSURE,
    },
    {
      // The dedicated route already owns the complete bounded warm-up cycle.
      // Returning a semantic blocked payload over HTTP 200 prevents the browser's
      // generic retry policy from repeating that entire cycle.
      status: 200,
      headers: boundedHeaders(requestId, upstreamRequests),
    },
  );
}

function upstreamReason(payload: JsonRecord, status: number | null, fallback: string): string {
  const detail = record(payload.detail);
  return String(
    detail.code
      || payload.reason
      || payload.code
      || (status ? `comprehensive_runtime_upstream_${status}` : fallback),
  ).trim();
}

async function observeUpstream(
  url: URL,
  requestId: string,
  timeoutMs: number,
  proofIdentity = false,
): Promise<UpstreamObservation> {
  try {
    const response = await fetch(url, {
      method: "GET",
      headers: {
        Accept: "application/json",
        ...(proofIdentity ? {"X-NICO-Proof-Identity": "1"} : {}),
        "Cache-Control": "no-cache",
        "X-Request-ID": requestId,
      },
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.timeout(timeoutMs),
    });
    const payload = record(await response.json().catch(() => null));
    return {
      httpStatus: response.status,
      railwayIdentity: response.headers.get("X-NICO-Railway-Identity"),
      payload,
      failureClass: Object.keys(payload).length ? "" : `upstream_${response.status}_invalid_json`,
    };
  } catch (error) {
    return {
      httpStatus: null,
      payload: {},
      failureClass: error instanceof DOMException && error.name === "TimeoutError"
        ? "timeout"
        : "network_error",
    };
  }
}

async function warmBackend(backend: URL, requestId: string): Promise<WarmupResult> {
  const startedAt = Date.now();
  const deadline = startedAt + HEALTH_WARMUP_BUDGET_MS;
  let attempts = 0;
  let latest: UpstreamObservation = {
    httpStatus: null,
    payload: {},
    failureClass: "not_attempted",
  };

  while (Date.now() < deadline) {
    attempts += 1;
    const remaining = Math.max(1, deadline - Date.now());
    latest = await observeUpstream(
      new URL("/health", backend),
      requestId,
      Math.min(HEALTH_REQUEST_TIMEOUT_MS, remaining),
    );
    const healthy = (
      latest.httpStatus != null
      && latest.httpStatus >= 200
      && latest.httpStatus < 300
      && String(latest.payload.status || "").toLowerCase() === "ok"
    );
    if (healthy) {
      return {
        ...latest,
        attempts,
        elapsedMs: Date.now() - startedAt,
        healthy: true,
      };
    }
    const delay = Math.min(HEALTH_RETRY_DELAY_MS, Math.max(0, deadline - Date.now()));
    if (delay > 0) await wait(delay);
  }

  return {
    ...latest,
    attempts,
    elapsedMs: Date.now() - startedAt,
    healthy: false,
  };
}

function retryableDiagnostic(observation: UpstreamObservation): boolean {
  const runtimeStatus = String(observation.payload.status || "").toLowerCase();
  const transportReady = (
    observation.httpStatus != null
    && observation.httpStatus >= 200
    && observation.httpStatus < 300
  );
  if (transportReady && runtimeStatus === "ready") {
    return false;
  }
  if (observation.failureClass) {
    return true;
  }
  if (observation.httpStatus == null || TRANSIENT_STATUS.has(observation.httpStatus)) {
    return true;
  }
  if (!transportReady) {
    return false;
  }
  const detail = record(observation.payload.detail);
  return observation.payload.retryable === true || detail.retryable === true;
}

async function observeDiagnostic(backend: URL, requestId: string, proofIdentity: boolean): Promise<DiagnosticResult> {
  const startedAt = Date.now();
  const deadline = startedAt + DIAGNOSTIC_TIMEOUT_MS;
  let attempts = 0;
  let latest: UpstreamObservation = {
    httpStatus: null,
    payload: {},
    failureClass: "not_attempted",
  };

  while (Date.now() < deadline) {
    attempts += 1;
    const remaining = Math.max(1, deadline - Date.now());
    latest = await observeUpstream(
      new URL("/diagnostics/comprehensive-runtime", backend),
      requestId,
      remaining,
      proofIdentity,
    );
    if (!retryableDiagnostic(latest)) {
      break;
    }
    const delay = Math.min(
      DIAGNOSTIC_RETRY_DELAY_MS,
      Math.max(0, deadline - Date.now()),
    );
    if (delay <= 0) {
      break;
    }
    await wait(delay);
  }

  return {
    ...latest,
    attempts,
    elapsedMs: Date.now() - startedAt,
  };
}

export async function GET(request: NextRequest): Promise<Response> {
  const requestId = request.headers.get("x-request-id") || crypto.randomUUID();
  const resolution = configuredBackend();

  if (resolution.conflict) {
    return blockedReadiness(
      requestId,
      "assessment_backend_configuration_conflict",
      "Multiple assessment backend origins are configured.",
      0,
      {backend_candidate_count: resolution.configuredCount},
    );
  }
  if (!resolution.backend) {
    return blockedReadiness(
      requestId,
      "assessment_backend_not_configured",
      "The assessment backend URL is unavailable or unsafe for this deployment.",
      0,
      {backend_candidate_count: resolution.configuredCount},
    );
  }

  // Railway can return a temporary edge error while a sleeping container imports
  // the production application. Poll only the lightweight health endpoint inside
  // one bounded warm-up budget, then ask the authoritative Comprehensive route.
  // The diagnostic may be retried only for transient/retryable observations and
  // only inside the existing 14-second diagnostic budget. Health can wake the
  // process but can never authorize an assessment.
  const warmup = await warmBackend(resolution.backend, requestId);
  const proofIdentity = request.headers.get("X-NICO-Proof-Identity") === "1";
  const diagnostic = await observeDiagnostic(resolution.backend, requestId, proofIdentity);
  const upstreamRequests = warmup.attempts + diagnostic.attempts;

  if (
    diagnostic.httpStatus != null
    && diagnostic.httpStatus >= 200
    && diagnostic.httpStatus < 300
    && Object.keys(diagnostic.payload).length
  ) {
    const headers = new Headers(boundedHeaders(requestId, upstreamRequests));
    if (proofIdentity) setProofServingIdentity(headers, diagnostic.railwayIdentity);
    return Response.json({
      ...diagnostic.payload,
      ...RELEASE_MODE_DISCLOSURE,
    }, {
      status: 200,
      headers,
    });
  }

  const reason = upstreamReason(
    diagnostic.payload,
    diagnostic.httpStatus,
    "assessment_backend_unreachable",
  );
  const transient = diagnostic.httpStatus == null || TRANSIENT_STATUS.has(diagnostic.httpStatus);
  return blockedReadiness(
    requestId,
    reason,
    transient
      ? "The Comprehensive assessment service did not become ready within the bounded warm-up window."
      : "The Comprehensive assessment service is not ready yet.",
    upstreamRequests,
    {
      backend_candidate_count: 1,
      warmup_healthy: warmup.healthy,
      warmup_attempts: warmup.attempts,
      warmup_elapsed_ms: warmup.elapsedMs,
      warmup_http_status: warmup.httpStatus,
      warmup_failure_class: warmup.failureClass,
      diagnostic_attempts: diagnostic.attempts,
      diagnostic_elapsed_ms: diagnostic.elapsedMs,
      diagnostic_http_status: diagnostic.httpStatus,
      diagnostic_failure_class: diagnostic.failureClass,
      health_used_as_readiness_evidence: false,
    },
    transient,
    diagnostic.httpStatus,
  );
}
