"use client";

import {useEffect, useRef, useState} from "react";
import type {FormEvent} from "react";
import {acceptRequesterAssessment, readRequesterPrefill, requesterAuthorizationURL} from "./requesterSignInTransport";
import type {RequesterForm, RequesterLocale, RequesterPrefill} from "./requesterSignInTransport";

const copy = {
  en: {
    title: "Self-serve assessment", repository: "GitHub repository", name: "Full name",
    permission: "I have permission to authorize this assessment.",
    signIn: "Continue with GitHub", starting: "Opening GitHub…",
    accept: "Request assessment", accepting: "Submitting request…",
    accepted: "Assessment request accepted. Run ID",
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
    retry: "No se pudo confirmar la solicitud. Inténtalo de nuevo para consultar la misma solicitud.",
    denied: "Vuelve a iniciar sesión para verificar tu autorización para este repositorio.",
    error: "No se pudo continuar con GitHub. Revisa el formulario e inténtalo de nuevo.",
  },
} as const;

export default function RequesterSignInForm({locale, terms}: {
  locale: RequesterLocale;
  terms: string;
}) {
  const labels = copy[locale];
  const [form, setForm] = useState<RequesterForm>({
    repository: "", full_name: "", permission_attested: false,
  });
  const [handoffId, setHandoffId] = useState<string>();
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
    readback.current ??= readRequesterPrefill(fetch, locale, terms);
    void readback.current.then((restored) => {
      if (active && restored && !edited.current && !submitting.current) {
        const {handoff_id, run_id, ...fields} = restored;
        setForm(fields);
        setHandoffId(handoff_id);
        setRunId(run_id);
      }
    }).catch(() => {
      // A missing or expired prefill does not prevent a new sign-in.
    });
    return () => { active = false; };
  }, [locale, terms]);

  function update(updateFields: Partial<RequesterForm>) {
    edited.current = true;
    setHandoffId(undefined);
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
        const accepted = await acceptRequesterAssessment(fetch, handoffId, locale, terms);
        if (accepted) {
          setRunId(accepted);
        } else {
          setHandoffId(undefined);
          setError(labels.denied);
        }
        setBusy(false);
        submitting.current = false;
        return;
      }
      window.location.assign(await requesterAuthorizationURL(fetch, form, locale, terms));
    } catch {
      setError(handoffId ? labels.retry : labels.error);
      setBusy(false);
      submitting.current = false;
    }
  }

  return <section aria-label={labels.title}>
    <h2>{labels.title}</h2>
    {runId ? <p role="status">{labels.accepted} <code>{runId}</code></p> : <form onSubmit={start} noValidate>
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
      {error ? <p role="alert">{error}</p> : null}
    </form>}
  </section>;
}
