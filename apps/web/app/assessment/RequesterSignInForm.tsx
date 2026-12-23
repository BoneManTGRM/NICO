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

export default function RequesterSignInForm({locale, terms, handoffEnabled = false, pilotOnly = false, automaticEnabled = false}: {
  locale: RequesterLocale;
  terms: string;
  handoffEnabled?: boolean;
  automaticEnabled?: boolean;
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
  const automatic = automaticEnabled && handoffEnabled && !pilotOnly;
  const formElement = useRef<HTMLFormElement>(null);
  const pendingLaunch = useRef<string | undefined>(undefined);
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
          // Never let an old manual handoff borrow the new automatic consent
          // wording, or an automatic handoff continue under manual mode.
          if (!restored.run_id && handoff_id && Boolean(restored.launch_id) !== automatic) return;
          setForm({repository, full_name, permission_attested});
          setHandoffId(handoff_id);
          pendingLaunch.current = !restored.run_id && permission_attested ? restored.launch_id : undefined;
          setRequestRun(request_run_id);
        }
      }
    }).catch(() => {
      // A missing or expired prefill does not prevent a new sign-in.
    });
    return () => { active = false; };
  }, [locale, terms, handoffEnabled, locatorKey, automatic]);

  // Only a fresh return to the initiating tab may submit automatically.
  // The server still authenticates the session, authority, terms and exact run.
  useEffect(() => {
    const launch = pendingLaunch.current;
    if (!automatic || !launch || !handoffId || !requestRun || runId || busy || edited.current) return;
    pendingLaunch.current = undefined;
    try {
      const value = window.sessionStorage.getItem("nico.requester.launch");
      if (!value) return;
      if (!/^[0-9a-f]{32}\.[0-9]{13}$/.test(value)) return;
      const [id, started] = value.split(".");
      if (id !== launch) return;
      window.sessionStorage.removeItem("nico.requester.launch");
      const age = Date.now() - Number(started);
      if (age >= 0 && age < 600_000) formElement.current?.requestSubmit();
    } catch { /* Manual confirmation remains available for this same handoff. */ }
  }, [automatic, handoffId, requestRun, runId, busy]);

  function update(updateFields: Partial<RequesterForm>) {
    // Editing invalidates the pending automatic submission even after reload.
    if (automatic) {
      try { window.sessionStorage.removeItem("nico.requester.launch"); } catch { /* No stored intent. */ }
    }
    pendingLaunch.current = undefined;
    edited.current = true;
    setHandoffId(undefined);
    setRequestRun(undefined);
    setError("");
    setForm((current) => ({...current, ...updateFields}));
  }

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submitting.current || !form.permission_attested ||
        !form.repository.trim() || (!automatic && !form.full_name.trim())) return;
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
      const launch = automatic ? crypto.randomUUID().replaceAll("-", "") : undefined;
      const target = await requesterAuthorizationLaunch(fetch, {
        ...form, full_name: form.full_name.trim() ? form.full_name : "",
      }, locale, terms, launch);
      if (launch) {
        try {
          window.sessionStorage.setItem("nico.requester.launch", launch + "." + Date.now());
        } catch { /* Continue with explicit same-request confirmation. */ }
      }
      postRequesterLaunch(window, target);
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
    </> : <form ref={formElement} onSubmit={start} noValidate>
      <fieldset disabled={busy}>
        {automatic && <p>{locale === "en"
          ? "Enter a public GitHub repository you can authorize. NICO checks the evidence and prepares English and Mexican Spanish PDFs. Downloads appear here when both editions pass verification."
          : "Ingresa un repositorio público de GitHub que puedas autorizar. NICO revisa la evidencia y prepara los PDF en inglés y español de México. Podrás descargarlos aquí cuando ambas versiones pasen la verificación."}</p>}
        <label>{labels.repository}
          <input required placeholder="owner/repository" autoCapitalize="none" spellCheck={false} maxLength={160} value={form.repository}
            onChange={(e) => update({repository: e.target.value})} />
        </label>
        <label>{labels.name}{automatic && (locale === "en" ? " (optional)" : " (opcional)")}
          <input required={!automatic} autoComplete="name" maxLength={200} value={form.full_name}
            onChange={(e) => update({full_name: e.target.value})} />
        </label>
        <label>
          <input type="checkbox" checked={form.permission_attested}
            onChange={(e) => update({permission_attested: e.target.checked})} />
          {labels.permission}
          {automatic && (locale === "en"
            ? " Start after GitHub verifies my access. If I leave my name blank, use my GitHub account ID as the technical contact in the report."
            : " Inicia la evaluación cuando GitHub verifique mi acceso. Si omito mi nombre, usa el ID de mi cuenta de GitHub como contacto técnico en el informe.")}
        </label>
        <button type="submit" disabled={!form.permission_attested ||
          !form.repository.trim() || (!automatic && !form.full_name.trim())}>
          {handoffId ? (busy ? labels.accepting : labels.accept) : busy ? labels.starting :
            automatic ? (locale === "en" ? "Verify with GitHub and start" : "Verificar con GitHub e iniciar") : labels.signIn}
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
