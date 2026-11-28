import type {Phase, Result} from "./assessmentTypes";

const FINAL_STAGE = "final_comprehensive_report_generation";

/** Display only: artifact links, terminal state, review and delivery keep their own guards. */
export function assessmentPackagePresentation(
  result: Result | null,
  phase: Phase,
  stageId: string,
  approved: boolean,
): {draftReady: boolean; finalStatusPending: boolean; finalPackageUnconfirmed: boolean} {
  const final = result?.record?.stage_results?.[FINAL_STAGE];
  // In contrast to reportFor(), do not fall back to intermediate-stage reports.
  const report = final?.report_package || final?.reports || result?.reports;
  const authoritativeBoundary = result?.record?.assessment_package_complete === true
    || (result?.terminal === true && (phase === "review_required" || phase === "complete"));
  const hasFinalArtifact = Boolean(report && (
    report.pdf_available === true || report.pdf_base64
    || report.markdown_available === true || report.markdown
    || report.html_available === true || report.html
    || report.json_available === true || report.json
  ));
  return {
    draftReady: !approved && authoritativeBoundary && hasFinalArtifact && phase !== "failed",
    finalStatusPending: phase === "running" && stageId === "client_acceptance_pending",
    finalPackageUnconfirmed: phase === "review_required" && !hasFinalArtifact,
  };
}
