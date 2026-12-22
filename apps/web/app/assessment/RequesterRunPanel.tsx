"use client";

import {useEffect, useRef, useState} from "react";
import {downloadBlob} from "./downloadBlob";
import {postRequesterLaunch, readRequesterPdf, readRequesterProgress, RequesterAuthenticationRequired, RequesterReadDenied, requesterRecoveryLaunch} from "./requesterSignInTransport";
import type {RequesterLocale, RequesterProgress} from "./requesterSignInTransport";

const copy = {
  en: {
    waiting: "Analysis finished. The PDFs are not cleared for download. Both editions must pass verification. Refresh progress to check again without restarting the assessment.",
    title: "Assessment progress", stages: "Stages completed", review: "Automated report · No human review",
    queued: "Queued", running: "Running", completed: "Completed", blocked: "Blocked", failed: "Failed",
    checking: "Checking progress…", retry: "Refresh progress", signIn: "Verify with GitHub to see progress",
    error: "Progress is unavailable. You can retry or verify your GitHub access.",
    download: {en: "Download English PDF", "es-MX": "Download Mexican Spanish PDF"},
    downloadAuth: "Verify with GitHub to download", downloadError: "The approved PDF is unavailable.",
    authError: "Could not open GitHub. Try again.",
  },
  "es-MX": {
    waiting: "Terminó el análisis. Los PDF aún no están autorizados para descarga. Ambas versiones deben pasar la verificación. Actualiza el progreso para consultar el estado sin reiniciar la evaluación.",
    title: "Progreso de la evaluación", stages: "Etapas completadas", review: "Informe automatizado · Sin revisión humana",
    queued: "En espera", running: "En curso", completed: "Completada", blocked: "Bloqueada", failed: "Fallida",
    checking: "Consultando el progreso…", retry: "Actualizar progreso", signIn: "Verificar con GitHub para ver el progreso",
    error: "El progreso no está disponible. Inténtalo de nuevo o verifica tu acceso con GitHub.",
    download: {en: "Descargar PDF en inglés", "es-MX": "Descargar PDF en español de México"},
    downloadAuth: "Verificar con GitHub para descargar", downloadError: "El PDF aprobado no está disponible.",
    authError: "No se pudo abrir GitHub. Inténtalo de nuevo.",
  },
} as const;

const pilotCopy = {
  en: {
    title: "Download test progress", waiting: "Checking for the two test PDFs.",
    download: {en: "Download English test PDF", "es-MX": "Download Mexican Spanish test PDF"},
    downloadError: "The test PDF is unavailable.",
  },
  "es-MX": {
    title: "Progreso de la prueba de descarga", waiting: "Buscando los dos PDF de prueba.",
    download: {en: "Descargar PDF de prueba en inglés", "es-MX": "Descargar PDF de prueba en español de México"},
    downloadError: "El PDF de prueba no está disponible.",
  },
} as const;

function nextRead(progress: RequesterProgress): number | undefined {
  if (progress.status === "running" || progress.status === "queued") return 15_000;
  if (progress.status === "completed" && progress.available_locales.length < 2) return 30_000;
}

export default function RequesterRunPanel({runId, locale, initial, pilotOnly = false}: {
  runId: string; locale: RequesterLocale; initial?: RequesterProgress; pilotOnly?: boolean;
}) {
  const labels = pilotOnly ? {...copy[locale], ...pilotCopy[locale]} : copy[locale];
  const [progress, setProgress] = useState(initial);
  const [readState, setReadState] = useState<"loading" | "ready" | "expired" | "error">(initial ? "ready" : "loading");
  const [revision, setRevision] = useState(0);
  const [downloadAuth, setDownloadAuth] = useState<RequesterLocale>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pendingPdf = useRef<{language: RequesterLocale; controller: AbortController}>();
  const progressRead = useRef<AbortController>();
  useEffect(() => {
    setBusy(false);
    setDownloadAuth(undefined);
    return () => {
      pendingPdf.current?.controller.abort();
      pendingPdf.current = undefined;
    };
  }, [runId, pilotOnly]);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    // Allow time for asynchronous issuance without polling a withheld pair forever.
    // A manual refresh starts a new window, as does returning to the page.
    let remainingReads = 10;
    function scheduleRead(current: RequesterProgress) {
      const delay = nextRead(current);
      if (!delay) return;
      if (!pilotOnly && current.status === "completed" && current.available_locales.length < 2) {
        if (remainingReads === 0) return;
        remainingReads -= 1;
      } else {
        remainingReads = 10;
      }
      timer = window.setTimeout(refresh, delay);
    }
    function cancelRead() {
      window.clearTimeout(timer);
      progressRead.current?.abort();
    }
    async function refresh() {
      cancelRead();
      if (!active || document.visibilityState === "hidden") return;
      const controller = new AbortController();
      progressRead.current = controller;
      try {
        const current = await readRequesterProgress(fetch, runId, controller.signal);
        if (!active || controller.signal.aborted) return;
        // A newer successful read can withdraw one edition while its bytes are buffered.
        const pending = pendingPdf.current;
        if (pending && !current.available_locales.includes(pending.language)) pending.controller.abort();
        setDownloadAuth(undefined);
        setProgress(current);
        setReadState("ready");
        scheduleRead(current);
      } catch (failure) {
        if (!active || controller.signal.aborted) return;
        if (failure instanceof RequesterReadDenied) pendingPdf.current?.controller.abort();
        setProgress(undefined);
        setReadState(failure instanceof RequesterAuthenticationRequired ? "expired" : "error");
      }
    }
    function onVisibility() {
      if (document.visibilityState === "hidden") {
        cancelRead();
        pendingPdf.current?.controller.abort();
        setProgress(undefined);
        setReadState("loading");
      } else {
        remainingReads = 10;
        void refresh();
      }
    }
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) onVisibility();
    }
    if (initial && revision === 0) {
      scheduleRead(initial);
    } else {
      void refresh();
    }
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pageshow", onPageShow);
    return () => {
      active = false;
      cancelRead();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pageshow", onPageShow);
    };
  }, [runId, initial, revision, pilotOnly]);

  async function save(language: RequesterLocale) {
    if (pendingPdf.current) return;
    const controller = new AbortController();
    pendingPdf.current = {language, controller};
    setBusy(true);
    setError("");
    try {
      const result = await readRequesterPdf(fetch, runId, language, controller.signal);
      if (controller.signal.aborted) return;
      // A new revision can make the same language available again. Confirm
      // the exact buffered bytes against the current grant before saving.
      const current = await readRequesterProgress(fetch, runId, controller.signal, {locale: language, blob: result.blob});
      if (current.status !== "completed" || !current.available_locales.includes(language)) {
        throw new RequesterReadDenied("requester_pdf_unavailable");
      }
      if (!controller.signal.aborted) downloadBlob(result.blob, result.filename);
    } catch (failure) {
      if (!controller.signal.aborted) {
        // Hide the last authorized projection until the server confirms access again.
        progressRead.current?.abort();
        setProgress(undefined);
        if (failure instanceof RequesterAuthenticationRequired) {
          setReadState("expired");
          setDownloadAuth(language);
        } else {
          setReadState("loading");
          setError(labels.downloadError);
          setRevision(v => v + 1);
        }
      }
    } finally {
      if (pendingPdf.current?.controller === controller) {
        pendingPdf.current = undefined;
        setBusy(false);
      }
    }
  }

  async function verify(language?: RequesterLocale) {
    if (busy) return;
    setBusy(true);
    setError("");
    // A successful OAuth callback can deliver an attachment directly. Keep the
    // requester page open while GitHub verifies this download in another tab.
    const tab = language ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    try {
      const launch = await requesterRecoveryLaunch(fetch, {
        action: language ? "download" : "progress", run_id: runId, locale: language || locale,
      });
      postRequesterLaunch(tab || window, launch);
    } catch {
      tab?.close();
      setError(labels.authError);
    } finally {
      setBusy(false);
    }
  }

  return <section aria-label={labels.title}>
    <h3>{labels.title}</h3>
    <div role="status">{progress?.status === "completed" && !progress.available_locales.length ? <p>{labels.waiting}</p> : null}</div>
    {progress ? <>
      <p>{labels[progress.status]}{!pilotOnly && <> · {labels.stages} {progress.completed_stages}/{progress.total_stages}</>}</p>
      {!pilotOnly && progress.total_stages > 0 ? <progress aria-label={labels.stages} max={progress.total_stages} value={progress.completed_stages} /> : null}
      {progress.available_locales.length ? <div>
        <p>{labels.review}</p>
        {progress.available_locales.map(language =>
          <button key={language} type="button" disabled={busy} onClick={() => save(language)}>{labels.download[language]}</button>)}
      </div> : null}
    </> : readState === "loading" ? <p>{labels.checking}</p> : null}
    {readState === "error" ? <p role="alert">{labels.error}</p> : null}
    {downloadAuth ? <button type="button" disabled={busy} onClick={() => verify(downloadAuth)}>
      {labels.downloadAuth} ({downloadAuth})
    </button> : null}
    {(readState === "expired" || readState === "error") ?
      <button type="button" disabled={busy} onClick={() => verify()}>{labels.signIn}</button> : null}
    <button type="button" disabled={busy} onClick={() => setRevision(v => v + 1)}>{labels.retry}</button>
    {error ? <p role="alert">{error}</p> : null}
  </section>;
}
