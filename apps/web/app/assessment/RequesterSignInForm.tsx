"use client";

import {useEffect, useRef, useState} from "react";
import type {FormEvent} from "react";
import {postRequesterLaunch, acceptRequesterAssessment, readRequesterPrefill, requesterAuthorizationLaunch} from "./requesterSignInTransport";
import {consumeCallbackProgress, RequesterAuthenticationRequired, requesterRecoveryLaunch} from "./requesterSignInTransport";
import RequesterRunPanel from "./RequesterRunPanel";
import type {RequesterForm, RequesterLocale, RequesterPrefill, RequesterProgress} from "./requesterSignInTransport";

const copy = {
  en: {
    title: "Self-serve assessment", repository: "GitHub repository", name: "Full name",
    permission: "I have permission to authorize this assessment.",
    signIn: "Continue with GitHub", starting: "Opening GitHub…",
    accept: "Request assessment", accepting: "Submitting request…",
    accepted: "Assessment request accepted. Run ID",
    recover: "Return to my assessment with GitHub", open: "Open an assessment by run ID", id: "Run ID",
    retry: "Could not confirm your request. Try again to check the same request.",
    denied: "Sign in again to verify your authority for this repository.",
    error: "Could not continue with GitHub. Check the form and try again.",
  },
  "es-MX": {
    title: "Evaluación de autoservicio", repository: "Repositorio de GitHub", name: "Nombre completo",
    permission: "Tengo permiso para autorizar esta evaluación.",
    signIn: "Continuar con GitHub", starting: "Abriendo GitHub…",
    accept: "Solicitar evaluación", accepting: "Enviando solicitud…",
    accepted: "Solicitud de evaluación aceptada. ID de ejecución",
    recover: "Volver a mi evaluación con GitHub", open: "Abrir una evaluación con su ID", id: "ID de ejecución",
    retry: "No se pudo confirmar la solicitud. Inténtalo de nuevo para consultar la misma solicitud.",
    denied: "Vuelve a iniciar sesión para verificar tu autorización para este repositorio.",
    error: "No se pudo continuar con GitHub. Revisa el formulario e inténtalo de nuevo.",
  },
} as const;

const pilotCopy = {
  en: {
    title: "Private download test",
    detail: "Use GitHub to verify access and download two test PDFs. NICO runs no assessment during this test.",
    permission: "I have permission to use this repository for the private download test.",
    accept: "Request test PDFs", accepted: "Download test accepted. Run ID",
    recover: "Return to my download test with GitHub", open: "Open a download test by run ID",
  },
  "es-MX": {
    title: "Prueba de descarga privada",
    detail: "Verifica tu acceso con GitHub y descarga dos PDF de prueba. NICO no realiza ninguna evaluación durante esta prueba.",
    permission: "Tengo permiso para usar este repositorio en la prueba de descarga privada.",
    accept: "Solicitar los PDF de prueba", accepted: "Solicitud de prueba aceptada. ID de ejecución",
    recover: "Volver a mi prueba de descarga con GitHub", open: "Abrir una prueba de descarga con su ID",
  },
} as const;

// The locator can select a run for fresh sign-in. It grants no access to progress or files.
function rememberRun(locatorKey: string, id: string) {
  try { window.localStorage.setItem(locatorKey, id); } catch { /* Storage can be unavailable. */ }
}

export default function RequesterSignInForm({locale, terms, handoffEnabled = false, pilotOnly = false}: {
  locale: RequesterLocale;
  terms: string;
  handoffEnabled?: boolean;
  pilotOnly?: boolean;
}) {
  const pilot = pilotOnly ? pilotCopy[locale] : undefined;
  const labels = {...copy[locale], ...pilot};
  const locatorKey = pilotOnly ? "nico.requester.pilot.lastRun" : "nico.requester.lastRun";
  const [form, setForm] = useState<RequesterForm>({
    repository: "", full_name: "", permission_attested: false,
  });
  const [handoffId, setHandoffId] = useState<string>();
  const [requestRun, setRequestRun] = useState<string>();
  const [returnRun, setReturnRun] = useState<string>();
  const [enteredRun, setEnteredRun] = useState("");
  const [initialProgress, setInitialProgress] = useState<RequesterProgress>();
  const [runId, setRunId] = useState<string>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const edited = useRef(false);
  const submitting = useRef(false);
  // React may repeat an effect. Never request the one-time prefill twice for
  // the same mounted form. The parent remounts on an actual terms/locale change.
  const readback = useRef<Promise<RequesterPrefill | null> | undefined>(undefined);

  useEffect(() => {
    let active = true;
    if (handoffEnabled) {
      try {
        const saved = window.localStorage.getItem(locatorKey);
        if (saved && /^comprun_[0-9a-f]{32}$/.test(saved)) setReturnRun(saved);
      } catch { /* Sign-in remains available without browser storage. */ }
    }
    readback.current ??= readRequesterPrefill(fetch, locale, terms);
    void readback.current.then((restored) => {
      if (active && restored && !edited.current && !submitting.current) {
        if (restored.run_id) {
          rememberRun(locatorKey, restored.run_id);
          setRunId(restored.run_id);
        }
        if (restored.recovered === true) {
          try {
            setInitialProgress(consumeCallbackProgress(window.sessionStorage, restored.run_id, locale));
          } catch { /* Direct progress reads remain available when storage is disabled. */ }
        } else {
          const {handoff_id, request_run_id, repository, full_name, permission_attested} = restored;
          setForm({repository, full_name, permission_attested});
          setHandoffId(handoff_id);
          setRequestRun(request_run_id);
        }
      }
    }).catch(() => {
      // A missing or expired prefill does not prevent a new sign-in.
    });
    return () => { active = false; };
  }, [locale, terms, handoffEnabled, locatorKey]);

  function update(updateFields: Partial<RequesterForm>) {
    edited.current = true;
    setHandoffId(undefined);
    setRequestRun(undefined);
    setError("");
    setForm((current) => ({...current, ...updateFields}));
  }

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current || !form.permission_attested ||
        !form.repository.trim() || !form.full_name.trim()) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      if (handoffId) {
        if (requestRun) {
          rememberRun(locatorKey, requestRun);
          setReturnRun(requestRun);
        }
        const accepted = await acceptRequesterAssessment(fetch, handoffId, locale, terms, requestRun);
        if (accepted) {
          rememberRun(locatorKey, accepted);
          setRunId(accepted);
        } else {
          setHandoffId(undefined);
          setError(labels.denied);
        }
        setBusy(false);
        submitting.current = false;
        return;
      }
      postRequesterLaunch(window, await requesterAuthorizationLaunch(fetch, form, locale, terms));
    } catch (failure) {
      if (failure instanceof RequesterAuthenticationRequired && requestRun && handoffId) {
        try {
          postRequesterLaunch(window, await requesterRecoveryLaunch(fetch, {
            action: "accept", run_id: requestRun, handoff_id: handoffId, locale, terms_shown: terms,
          }));
          return;
        } catch (cause) {
          if (cause instanceof RequesterAuthenticationRequired) {
            setHandoffId(undefined);
            setError(labels.denied);
            setBusy(false);
            submitting.current = false;
            return;
          }
        }
      }
      setError(handoffId ? labels.retry : labels.error);
      setBusy(false);
      submitting.current = false;
    }
  }

  async function returnToAssessment(id: string) {
    if (!/^comprun_[0-9a-f]{32}$/.test(id) || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      postRequesterLaunch(window, await requesterRecoveryLaunch(fetch, {action: "progress", run_id: id, locale}));
    } catch {
      setError(labels.error);
      setBusy(false);
      submitting.current = false;
    }
  }

  return <section aria-label={labels.title}>
    <h2>{labels.title}</h2>
    {pilot && <p>{pilot.detail}</p>}
    {runId ? <>
      <p role="status">{labels.accepted} <code>{runId}</code></p>
      <RequesterRunPanel pilotOnly={pilotOnly} runId={runId} locale={locale} initial={initialProgress} />
    </> : <form onSubmit={start} noValidate>
      <fieldset disabled={busy}>
        <label>{labels.repository}
          <input required maxLength={160} value={form.repository}
            onChange={(e) => update({repository: e.target.value})} />
        </label>
        <label>{labels.name}
          <input required autoComplete="name" maxLength={200} value={form.full_name}
            onChange={(e) => update({full_name: e.target.value})} />
        </label>
        <label>
          <input type="checkbox" checked={form.permission_attested}
            onChange={(e) => update({permission_attested: e.target.checked})} />
          {labels.permission}
        </label>
        <button type="submit" disabled={!form.permission_attested ||
          !form.repository.trim() || !form.full_name.trim()}>
          {handoffId ? (busy ? labels.accepting : labels.accept) : (busy ? labels.starting : labels.signIn)}
        </button>
      </fieldset>
      {handoffEnabled && returnRun && !handoffId ?
        <button type="button" disabled={busy} onClick={() => returnToAssessment(returnRun)}>{labels.recover}</button> : null}
      {error ? <p role="alert">{error}</p> : null}
    </form>}
    {handoffEnabled && !runId && !handoffId ? <details>
      <summary>{labels.open}</summary>
      <label>{labels.id}<input value={enteredRun} maxLength={40} autoComplete="off"
        autoCapitalize="none" spellCheck={false} onChange={e => setEnteredRun(e.target.value.trim())} /></label>
      <button type="button" disabled={busy || !/^comprun_[0-9a-f]{32}$/.test(enteredRun)}
        onClick={() => returnToAssessment(enteredRun)}>{labels.signIn}</button>
    </details> : null}
  </section>;
}
