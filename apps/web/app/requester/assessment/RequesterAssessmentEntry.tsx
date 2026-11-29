import {notFound} from "next/navigation";
import RequesterSignInForm from "../../assessment/RequesterSignInForm";
import type {RequesterLocale} from "../../assessment/requesterSignInTransport";

const REVISION = /^[a-z0-9][a-z0-9._-]{0,63}$/;

export default function RequesterAssessmentEntry({locale}: {locale: RequesterLocale}) {
  const terms = process.env.NICO_REQUESTER_TERMS_REVISION;
  if (process.env.NICO_REQUESTER_ENTRY_ENABLED !== "1" || !terms || !REVISION.test(terms)) {
    notFound();
  }
  return <main lang={locale === "es-MX" ? "es-MX" : "en"}>
    <RequesterSignInForm locale={locale} terms={terms}
      handoffEnabled={process.env.NICO_REQUESTER_HANDOFF_ENABLED === "1"} />
  </main>;
}
