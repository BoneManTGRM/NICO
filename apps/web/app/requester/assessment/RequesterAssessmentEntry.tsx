import {requesterMode} from "../requesterMode";
import {notFound} from "next/navigation";
import RequesterSignInForm from "../../assessment/RequesterSignInForm";
import type {RequesterLocale} from "../../assessment/requesterSignInTransport";

const REVISION = /^[a-z0-9][a-z0-9._-]{0,63}$/;

export default function RequesterAssessmentEntry({locale}: {locale: RequesterLocale}) {
  const terms = process.env.NICO_REQUESTER_TERMS_REVISION;
  const mode = requesterMode();
  if (!mode || process.env.NICO_REQUESTER_ENTRY_ENABLED !== "1" || !terms || !REVISION.test(terms)) {
    notFound();
  }
  const spanish = locale === "es-MX";
  return <main lang={locale}>
    <RequesterSignInForm pilotOnly={mode === "pilot"} locale={locale} terms={terms}
      automaticEnabled={mode === "ordinary" && process.env.NICO_REQUESTER_AUTOMATIC_START === "1"}
      handoffEnabled={process.env.NICO_REQUESTER_HANDOFF_ENABLED === "1"} />
    <nav aria-label={spanish ? "Otras opciones" : "Other options"}>
      <p><a href={spanish ? "/requester/assessment" : "/es/requester/assessment"}
        hrefLang={spanish ? "en" : "es-MX"} lang={spanish ? "en" : "es-MX"}>
        {spanish ? "English" : "Español de México"}</a></p>
      <p><a href={(spanish ? "/es/assessment" : "/assessment") + "?tier=comprehensive#assessment"}>
        {spanish ? "Evaluación Comprehensive con revisión humana" : "Human-reviewed Comprehensive assessment"}
      </a></p>
    </nav>
  </main>;
}
