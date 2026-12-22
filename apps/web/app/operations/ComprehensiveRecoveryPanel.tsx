"use client";

import {useEffect, useMemo, useState} from "react";
import {copyFor} from "../assessment/assessmentCopy";
import styles from "./operations.module.css";
import PrivateCheckoutRecovery from "./PrivateCheckoutRecovery";

type RecoveryLocale = "en" | "es-MX";
const ARTIFACT_INTEGRITY_STAGE = "final_report_artifact_integrity";
const ARTIFACT_INTEGRITY_CODE = "comprehensive_report_artifact_integrity_invalid";

type ComprehensiveProjection = {
  run_id?: string;
  repository?: string;
  commit_sha?: string;
  status?: string;
  current_stage?: string;
  progress_percent?: number;
  terminal?: boolean;
  human_review_required?: boolean;
  client_delivery_allowed?: boolean;
  approval_status?: string;
  delivery_status?: string;
  error_code?: string;
  failure_code?: string;
  renderer_failure_receipts?: Array<{
    publication_lease_id: string;
    elapsed_seconds: number;
    render_clock: {last_phase: string; last_mark_ms: number};
  }>;
  final_renderer_retry_status?: "available" | "exhausted";
  technical_reason?: string;
  failure_reason?: string;
  blocked_reason?: string;
  response_projection?: {
    artifact_integrity_valid?: boolean;
    review_package_invalidated_by_artifact_mismatch?: boolean;
  };
  record?: {
    current_stage?: string;
    stage_results?: Record<string, Record<string, unknown>>;
  };
};

type Props = {
  apiUrl: string;
  locale?: RecoveryLocale;
  refreshKey: string;
  targetRunId: string;
  returnPath?: string;
};

function detailMessage(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return fallback;
  const record = payload as Record<string, unknown>;
  const detail = record.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const nested = detail as Record<string, unknown>;
    const message = String(nested.message || nested.code || "").trim();
    if (message) return message;
  }
  return String(record.message || record.error || fallback);
}

function artifactIntegrityBlocked(run: ComprehensiveProjection | null): boolean {
  return run?.response_projection?.review_package_invalidated_by_artifact_mismatch === true
    || String(run?.delivery_status || "").trim().toLowerCase() === "blocked_artifact_integrity"
    || String(run?.approval_status || "").trim().toLowerCase() === "invalidated_artifact_mismatch"
    || [run?.error_code, run?.failure_code].some(
      (value) => String(value || "").trim().toLowerCase() === ARTIFACT_INTEGRITY_CODE,
    );
}

function runStage(run: ComprehensiveProjection | null): string {
  if (artifactIntegrityBlocked(run)) return ARTIFACT_INTEGRITY_STAGE;
  return String(run?.current_stage || run?.record?.current_stage || "unknown").trim();
}

function failureReason(
  run: ComprehensiveProjection | null,
  unavailable: string,
  artifactIntegrityReason: string,
): string {
  if (artifactIntegrityBlocked(run)) return artifactIntegrityReason;
  const direct = String(
    run?.technical_reason
      || run?.failure_reason
      || run?.blocked_reason
      || "",
  ).trim();
  if (direct) return direct;
  if (!run?.record?.stage_results) return unavailable;
  const stage = runStage(run);
  const result = run.record.stage_results[stage];
  if (!result || typeof result !== "object") return unavailable;
  return String(
    result.technical_reason
      || result.reason
      || result.error
      || result.message
      || unavailable,
  );
}

function recoverable(run: ComprehensiveProjection | null): boolean {
  if (!run?.terminal) return false;
  return ["blocked", "failed", "error", "interrupted"].includes(
    String(run.status || "").trim().toLowerCase(),
  );
}

const SPANISH_STATUS_LABELS: Record<string, string> = {
  blocked: "Bloqueada",
  failed: "Fallida",
  error: "Error",
  interrupted: "Interrumpida",
  rejected: "Rechazada",
  complete: "Completa",
  completed: "Completada",
  verified: "Verificada",
  running: "En ejecución",
  queued: "En cola",
  pending: "Pendiente",
  starting: "Iniciando",
  review_required: "Revisión requerida",
};

function stageDisplayLabel(stageId: string, locale: RecoveryLocale): string {
  const canonical = String(stageId || "").trim();
  if (canonical === ARTIFACT_INTEGRITY_STAGE) {
    return locale === "es-MX"
      ? "Integridad del paquete de informe final"
      : "Final report package integrity";
  }
  const labels = copyFor(locale).stageLabels as Record<string, string>;
  return labels[canonical] || canonical.replaceAll("_", " ");
}

function statusDisplayLabel(statusId: string, locale: RecoveryLocale, notLoaded: string): string {
  const canonical = String(statusId || "").trim();
  if (!canonical) return notLoaded;
  return locale === "es-MX"
    ? SPANISH_STATUS_LABELS[canonical.toLowerCase()] || canonical
    : canonical;
}

export default function ComprehensiveRecoveryPanel({
  apiUrl,
  locale = "en",
  refreshKey,
  targetRunId,
  returnPath = "/assessment",
}: Props) {
  const [run, setRun] = useState<ComprehensiveProjection | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const spanish = locale === "es-MX";
  const copy = spanish ? {
    unavailable: "No disponible",
    lookupFailed: "Falló la consulta de recuperación de NICO Comprehensive",
    lookupIdentityMismatch: "La consulta de recuperación devolvió el ID de otra ejecución de NICO Comprehensive.",
    recoveryFailed: "Falló la recuperación de NICO Comprehensive",
    recoveryIdentityMismatch: "La recuperación de NICO Comprehensive cambió el ID exacto de ejecución.",
    remainedBlockedPrefix: "La ejecución exacta permaneció bloqueada en",
    remainedBlockedSuffix: "La evidencia conservada no se convirtió en un resultado aprobado.",
    eyebrow: "Recuperación de NICO Comprehensive",
    heading: "Reanudar la ejecución exacta conservada de NICO Comprehensive",
    notLoaded: "Sin cargar",
    exactIdentity: "ID exacto de ejecución",
    exactIdentityDetail: "Este control nunca crea una ejecución de reemplazo. Vuelve a ingresar al mismo límite público de continuación de la ejecución exacta que usa el espacio de evaluación y conserva el registro duradero.",
    currentStage: "Etapa actual",
    artifactIntegrityGate: "Control de integridad del artefacto",
    stageAuthority: "La etapa que falló permanece como fuente autoritativa hasta que la recuperación tenga éxito.",
    artifactIntegrityAuthority: "El paquete exacto permanece bloqueado hasta que se restablezca y se vuelva a validar su integridad.",
    artifactIntegrityReason: "El paquete exacto del informe final no superó la validación de integridad. La entrega al cliente permanece bloqueada hasta que el paquete conservado se repare y se vuelva a validar.",
    progress: "Progreso",
    progressIntegrity: "La recuperación no fabrica trabajo completado.",
    repository: "Repositorio",
    exactCommit: "Commit exacto",
    exactCommitMissing: "Commit exacto sin cargar",
    clientDelivery: "Entrega al cliente",
    allowed: "Autorizada",
    blocked: "Bloqueada",
    humanReview: "La revisión humana sigue siendo obligatoria.",
    preservedReason: "Motivo técnico conservado",
    working: "Procesando…",
    reload: "Volver a cargar el estado de la ejecución exacta",
    resume: "Reanudar el mismo ID de ejecución de NICO Comprehensive",
    helper: "No se requiere un token de operador para esta recuperación acotada de NICO Comprehensive porque utiliza las rutas públicas existentes de estado y continuación de la ejecución exacta. La revisión humana y la entrega al cliente permanecen cerradas de forma segura. La primera continuación de recuperación está limitada a una etapa; un fallo terminal repetido permanece bloqueado y visible.",
  } : {
    unavailable: "Unavailable",
    lookupFailed: "Comprehensive recovery lookup failed",
    lookupIdentityMismatch: "The recovery lookup returned a different Comprehensive run identity.",
    recoveryFailed: "Comprehensive recovery failed",
    recoveryIdentityMismatch: "Comprehensive recovery changed the exact run identity.",
    remainedBlockedPrefix: "The exact run remained blocked at",
    remainedBlockedSuffix: "Preserved evidence was not converted into a passing result.",
    eyebrow: "Comprehensive recovery",
    heading: "Resume the preserved exact Comprehensive run",
    notLoaded: "not loaded",
    exactIdentity: "Exact run identity",
    exactIdentityDetail: "This control never creates a replacement run. It re-enters the same public exact-run continuation boundary used by the assessment workspace and preserves the durable record.",
    currentStage: "Current stage",
    artifactIntegrityGate: "Artifact integrity gate",
    stageAuthority: "The failed stage remains authoritative until recovery succeeds.",
    artifactIntegrityAuthority: "The exact package remains blocked until artifact integrity is restored and revalidated.",
    artifactIntegrityReason: "The exact final report package failed artifact-integrity validation. Client delivery remains blocked until the preserved package is repaired and revalidated.",
    progress: "Progress",
    progressIntegrity: "Recovery does not fabricate completed work.",
    repository: "Repository",
    exactCommit: "Exact commit",
    exactCommitMissing: "Exact commit not loaded",
    clientDelivery: "Client delivery",
    allowed: "Allowed",
    blocked: "Blocked",
    humanReview: "Human review remains required.",
    preservedReason: "Preserved failure reason",
    working: "Working...",
    reload: "Reload exact run state",
    resume: "Resume same Comprehensive run ID",
    helper: "No operator token is required for this bounded Comprehensive recovery because it uses the existing public exact-run status and continuation routes. Human review and client delivery remain fail closed. The first recovery continuation is limited to one stage; a repeated terminal failure remains blocked and visible.",
  };
  const integrityBlocked = useMemo(() => artifactIntegrityBlocked(run), [run]);
  const stage = useMemo(() => runStage(run), [run]);
  const reason = useMemo(
    () => failureReason(run, copy.unavailable, copy.artifactIntegrityReason),
    [run, copy.unavailable, copy.artifactIntegrityReason],
  );

  async function loadExactRun(): Promise<ComprehensiveProjection | null> {
    if (!apiUrl || !targetRunId) return null;
    setLoading(true);
    setError("");
    try {
      const response = await fetch(
        `${apiUrl}/assessment/comprehensive-run/${encodeURIComponent(targetRunId)}` + "?renderer_receipt=1",
        {
          cache: "no-store",
          credentials: "same-origin",
          headers: {
            "Accept": "application/json",
            "Cache-Control": "no-store",
            // Read the revision-bound summary, not the full retained report.
            // Keep Resume on its existing explicit one-stage mutation path.
            "X-NICO-Browser-Projection": "terminal-manifest-v1",
          },
        },
      );
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(detailMessage(payload, `${copy.lookupFailed} (${response.status}).`));
      }
      const exact = payload as ComprehensiveProjection;
      if (String(exact.run_id || "") !== targetRunId) {
        throw new Error(copy.lookupIdentityMismatch);
      }
      setRun(exact);
      return exact;
    } catch (requestError) {
      setRun(null);
      setError(requestError instanceof Error ? requestError.message : `${copy.lookupFailed}.`);
      return null;
    } finally {
      setLoading(false);
    }
  }

  async function resumeExactRun() {
    if (!apiUrl || !targetRunId || !recoverable(run) || run?.final_renderer_retry_status === "exhausted") return;
    setLoading(true);
    setError("");
    try {
      const response = await fetch(
        `${apiUrl}/assessment/comprehensive-run/${encodeURIComponent(targetRunId)}/continue`,
        {
          method: "POST",
          cache: "no-store",
          credentials: "same-origin",
          headers: {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
          },
          body: JSON.stringify({max_stages: 1}),
        },
      );
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(detailMessage(payload, `${copy.recoveryFailed} (${response.status}).`));
      }
      const recovered = payload as ComprehensiveProjection;
      if (String(recovered.run_id || "") !== targetRunId) {
        throw new Error(copy.recoveryIdentityMismatch);
      }
      setRun(recovered);
      if (
        recovered.terminal === true
        && ["blocked", "failed", "error", "interrupted"].includes(
          String(recovered.status || "").trim().toLowerCase(),
        )
      ) {
        throw new Error(
          `${copy.remainedBlockedPrefix} ${stageDisplayLabel(runStage(recovered), locale)}. ${copy.remainedBlockedSuffix}`,
        );
      }

      const target = new URL(returnPath, window.location.origin);
      target.searchParams.set("tier", "comprehensive");
      target.searchParams.set("run_id", targetRunId);
      window.location.assign(`${target.pathname}${target.search}${target.hash}`);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : `${copy.recoveryFailed}.`);
      setLoading(false);
    }
  }

  useEffect(() => {
    if (refreshKey && targetRunId) void loadExactRun();
  }, [refreshKey]);

  return (
    <section className={styles.panel} data-comprehensive-recovery="true" data-recovery-locale={locale} lang={spanish ? "es-MX" : undefined}>
      <div className={styles.sectionHead}>
        <div>
          <p className={styles.eyebrow}>{copy.eyebrow}</p>
          <h2>{copy.heading}</h2>
        </div>
        <span
          className={`${styles.pill} ${recoverable(run) ? styles.warn : run ? styles.good : styles.neutral}`}
          data-status-id={run?.status || "not_loaded"}
          title={run?.status || "not_loaded"}
        >
          {statusDisplayLabel(run?.status || "", locale, copy.notLoaded)}
        </span>
      </div>

      <div className={styles.nextAction}>
        <b>{copy.exactIdentity}</b>
        <p><code title={targetRunId}>{targetRunId}</code>. {copy.exactIdentityDetail}</p>
      </div>

      <div className={styles.gridFour}>
        <article className={styles.detailCard}><span>{integrityBlocked ? copy.artifactIntegrityGate : copy.currentStage}</span><b data-stage-id={run ? stage : "not_loaded"} title={run ? stage : "not_loaded"}>{run ? stageDisplayLabel(stage, locale) : copy.notLoaded}</b><small>{integrityBlocked ? copy.artifactIntegrityAuthority : copy.stageAuthority}</small></article>
        <article className={styles.detailCard}><span>{copy.progress}</span><b>{run && Number.isFinite(Number(run.progress_percent)) ? `${Number(run.progress_percent).toFixed(2)}%` : copy.notLoaded}</b><small>{copy.progressIntegrity}</small></article>
        <article className={styles.detailCard}><span>{copy.repository}</span><b>{run?.repository || copy.notLoaded}</b><small>{run?.commit_sha ? `${copy.exactCommit} ${run.commit_sha.slice(0, 12)}` : copy.exactCommitMissing}</small></article>
        <article className={styles.detailCard}><span>{copy.clientDelivery}</span><b data-delivery-state={run?.client_delivery_allowed === true ? "allowed" : "blocked"}>{run?.client_delivery_allowed === true ? copy.allowed : copy.blocked}</b><small>{copy.humanReview}</small></article>
      </div>

      {run ? <div className={styles.nextAction}>
        <b>{copy.preservedReason}</b>
        <p>{reason}</p>
      </div> : null}

      {error ? <div className={styles.error}>{error}</div> : null}

      <div className={styles.filters}>
        <button type="button" onClick={() => void loadExactRun()} disabled={loading}>
          {loading ? copy.working : copy.reload}
        </button>
        <div />
        <button type="button" onClick={() => void resumeExactRun()} disabled={loading || !recoverable(run) || run?.final_renderer_retry_status === "exhausted"}>
          {copy.resume}
        </button>
      </div>

      {run?.run_id === targetRunId && run?.renderer_failure_receipts?.map(receipt => (
        <p className={styles.helper} key={receipt.publication_lease_id}>
          {spanish ? "Intento de PDF" : "PDF attempt"} <code>{receipt.publication_lease_id}</code>
          {" · "}{spanish ? "Última fase registrada" : "Last recorded phase"} {receipt.render_clock.last_phase}
          {" ("}{receipt.render_clock.last_mark_ms} ms) · {spanish ? "Tiempo observado" : "Observed elapsed time"} {receipt.elapsed_seconds.toFixed(3)} s
        </p>
      ))}
      {run?.final_renderer_retry_status === "exhausted" ? <p className={styles.helper} role="status">
        {spanish
          ? "No quedan reintentos del renderizador para esta versión. La evaluación y sus evidencias siguen guardadas."
          : "No renderer retries remain on this version. The assessment and its evidence are still saved."}
      </p> : null}
      <p className={styles.helper}>{copy.helper}</p>
      {recoverable(run) && stage === "dependency_security_static_analysis" ?
        <PrivateCheckoutRecovery key={targetRunId} runId={targetRunId} spanish={spanish} returnPath={returnPath} /> : null}
    </section>
  );
}
