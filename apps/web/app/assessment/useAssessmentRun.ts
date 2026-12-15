"use client";

import {
  useEffect,
  useRef,
  useState,
  type Dispatch,
  type SetStateAction,
} from "react";
import {copyFor} from "./assessmentCopy";
import {persistReportLocale, reportLocaleForRequest} from "./assessmentLocale";
import {AssessmentApiError, scopeId, terminal, wait} from "./assessmentModel";
import {preserveRunIdentity, type RunIdentityFallback} from "./assessmentRunIdentity";
import {
  clearPersistedRun,
  discardRejectedIntake,
  readPersistedRun,
  writePersistedRun,
  type PersistedRun,
} from "./assessmentRunPersistence";
import {
  isAmbiguousIntakeOutcome,
  isDefiniteIntakeRejection,
  issueFor,
  requestWithRetry,
  type AssessmentRunIssue,
} from "./assessmentRunRequests";
import {
  compactStrategicHumanEvidence,
  emptyStrategicEvidenceModule,
  type StrategicHumanEvidenceInput,
} from "./strategicEvidence";
import {
  emptyEngagementFieldStates,
  engagementValues,
  isEngagementFieldUnavailable,
  normalizeEngagementFieldStates,
  withEngagementState,
  withEngagementValue,
  type EngagementFieldKey,
  type EngagementFieldState,
  type EngagementFieldStates,
} from "./engagementFieldState";
import {
  isIntakeReservationPending,
  isIntakeReservationProjection,
  reserveComprehensiveRunId,
} from "./assessmentRecoveryIdentity";
import {
  detectRepositoryProvider,
  normalizeRepositorySelection,
  readRepositoryProvider,
} from "./repositoryProvider";
import {
  MAX_POLL_ATTEMPTS,
  POLL_INTERVAL_MS,
  type Locale,
  type EngagementMetadata,
  type Phase,
  type Result,
  type Scope,
  type Service,
} from "./assessmentTypes";

export type {AssessmentRunIssue} from "./assessmentRunRequests";

export type AssessmentRunController = {
  service: Service;
  repository: string;
  client: string;
  project: string;
  authorized: boolean;
  humanEvidence: StrategicHumanEvidenceInput;
  engagementFieldStates: EngagementFieldStates;
  phase: Phase;
  result: Result | null;
  message: string;
  error: string;
  issue: AssessmentRunIssue | null;
  attempt: number;
  elapsed: number;
  running: boolean;
  protectedRunId: string;
  setRepository: (value: string) => void;
  setClient: (value: string) => void;
  setProject: (value: string) => void;
  setAuthorized: (value: boolean) => void;
  setHumanEvidence: Dispatch<SetStateAction<StrategicHumanEvidenceInput>>;
  setEngagementFieldValue: (field: EngagementFieldKey, value: string) => void;
  setEngagementFieldState: (
    field: EngagementFieldKey,
    state: EngagementFieldState,
  ) => void;
  setError: (value: string) => void;
  run: () => Promise<void>;
  retry: () => Promise<void>;
  startNew: () => void;
};

function exactRunId(value: Result | null | undefined): string {
  const direct = value?.run_id;
  const nested = value?.record?.identity?.run_id;
  if ((direct != null && typeof direct !== "string") ||
      (nested != null && typeof nested !== "string") ||
      (direct != null && nested != null && direct.trim() !== nested.trim())) {
    return "";
  }
  return (direct ?? nested ?? "").trim();
}

function validEngagementMetadata(value: unknown): value is EngagementMetadata {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const metadata = value as Record<string, unknown>;
  return metadata.artifact_schema === "nico.comprehensive_engagement_metadata.v1"
    && /^[a-f0-9]{64}$/.test(String(metadata.engagement_metadata_sha256 || ""))
    && [
      "client_name",
      "project_name",
      "primary_technical_contact",
      "access_method",
      "authorized_scope",
    ].every((field) => typeof metadata[field] === "string");
}

function engagementMetadataFor(value: Result | null | undefined): EngagementMetadata | null {
  const direct = value?.engagement_metadata;
  if (validEngagementMetadata(direct)) return direct;
  const retained = value?.record?.engagement_metadata;
  return validEngagementMetadata(retained) ? retained : null;
}

function engagementEvidence(
  primaryTechnicalContact: string,
  accessMethod: string,
  authorizedScope: string,
): StrategicHumanEvidenceInput {
  if (![primaryTechnicalContact, accessMethod, authorizedScope].some((item) => item.trim())) {
    return {};
  }
  return {
    stakeholder_context: {
      evidence: {
        ...(primaryTechnicalContact.trim() ? {primary_technical_contact: [primaryTechnicalContact]} : {}),
        ...(accessMethod.trim() ? {access_method: [accessMethod]} : {}),
        ...(authorizedScope.trim() ? {authorized_scope: [authorizedScope]} : {}),
      },
      reviewer: "",
      observed_at: "",
      source_reference: "",
      excluded: false,
      exclusion_rationale: "",
    },
  };
}

function canonicalProgress(value: Result | null | undefined): number | null {
  const raw = value?.progress_percent ?? value?.record?.progress_percent;
  const numeric = Number(raw);
  return Number.isFinite(numeric)
    ? Math.max(0, Math.min(100, numeric))
    : null;
}

function canonicalStage(value: Result | null | undefined): string {
  return String(
    value?.current_stage || value?.record?.current_stage || "",
  ).trim();
}

function preferMonotonicVisibleResult(
  previous: Result | null,
  incoming: Result,
  service: Service,
): Result {
  if (!previous) {
    return incoming;
  }
  const previousRunId = exactRunId(previous);
  const incomingRunId = exactRunId(incoming);
  if (!previousRunId || !incomingRunId || previousRunId !== incomingRunId) {
    return incoming;
  }

  const previousTerminal = terminal(service, previous);
  const incomingTerminal = terminal(service, incoming);
  if (incomingTerminal) {
    return incoming;
  }
  if (previousTerminal) {
    return previous;
  }

  const previousProgress = canonicalProgress(previous);
  const incomingProgress = canonicalProgress(incoming);
  if (
    previousProgress != null &&
    (incomingProgress == null || incomingProgress < previousProgress)
  ) {
    return previous;
  }

  const previousStage = canonicalStage(previous);
  const incomingStage = canonicalStage(incoming);
  if (
    previousStage &&
    !incomingStage &&
    (incomingProgress == null || incomingProgress === previousProgress)
  ) {
    return previous;
  }
  return incoming;
}

export function useAssessmentRun(locale: Locale): AssessmentRunController {
  const copy = copyFor(locale);
  const service: Service = "comprehensive";
  const [repository, setRepository] = useState("");
  const [client, setClient] = useState("");
  const [project, setProject] = useState("");
  const [authorized, setAuthorized] = useState(false);
  const [humanEvidence, setHumanEvidence] =
    useState<StrategicHumanEvidenceInput>({});
  const [engagementFieldStates, setEngagementFieldStates] =
    useState<EngagementFieldStates>(emptyEngagementFieldStates);
  const [phase, setPhase] = useState<Phase>("idle");
  const [result, setResult] = useState<Result | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [issue, setIssue] = useState<AssessmentRunIssue | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [started, setStarted] = useState<number | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const [protectedRunId, setProtectedRunId] = useState("");
  const sequence = useRef(0);
  const bootstrapped = useRef(false);
  const recoveryInFlight = useRef(false);
  const intakeInFlight = useRef(false);
  const activeContinuationRunId = useRef("");
  const foregroundRefresh = useRef<{runId: string; token: number} | null>(null);
  const latestResult = useRef<Result | null>(null);

  function publishResult(next: Result | null): Result | null {
    const visible = next
      ? preferMonotonicVisibleResult(latestResult.current, next, service)
      : null;
    latestResult.current = visible;
    setResult(visible);
    return visible;
  }

  useEffect(() => {
    document.documentElement.lang = locale;
    const url = new URL(window.location.href);
    if (url.searchParams.get("tier") !== "comprehensive") {
      url.searchParams.set("tier", "comprehensive");
      window.history.replaceState(
        window.history.state,
        "",
        `${url.pathname}${url.search}${url.hash}`,
      );
    }

    if (!bootstrapped.current) {
      bootstrapped.current = true;
      const persisted = readPersistedRun();
      if (persisted) {
        setProtectedRunId(persisted.runId);
        setRepository(persisted.repository);
        setClient(persisted.client);
        setProject(persisted.project);
        setHumanEvidence(engagementEvidence(
          persisted.primaryTechnicalContact,
          persisted.accessMethod,
          persisted.authorizedScope,
        ));
        setEngagementFieldStates(persisted.engagementFieldStates);
        setAuthorized(true);
        void resumePersistedRun(persisted);
      }
    }

    const restoreAfterPageResume = (restoreTerminalUrl = false) => {
      // An explicit URL remains the authority even if another tab changes the
      // shared run pointer. Ordinary page events do not reopen a terminal run.
      const visible = latestResult.current;
      const visibleRunId = exactRunId(visible);
      const persisted = readPersistedRun(restoreTerminalUrl);
      if (!persisted) return;
      if (visibleRunId && visibleRunId !== persisted.runId) {
        if (!recoveryInFlight.current && !intakeInFlight.current) {
          offerSelectedRunRecovery(visibleRunId);
        }
        return;
      }
      if (visible && visibleRunId === persisted.runId && (
        activeContinuationRunId.current === persisted.runId ||
        recoveryInFlight.current ||
        intakeInFlight.current
      )) {
        // Safari can suspend the continuation's three-second timer or request.
        // Get durable status now; don't start a second continuation or intake.
        void refreshVisibleRun(persisted);
        return;
      }
      if (!recoveryInFlight.current && !intakeInFlight.current) {
        void resumePersistedRun(persisted);
      }
    };
    const restorePage = () => {
      if (document.visibilityState === "visible") restoreAfterPageResume();
    };
    const restoreHistory = () => restoreAfterPageResume(true);
    window.addEventListener("pageshow", restorePage);
    window.addEventListener("popstate", restoreHistory);
    window.addEventListener("online", restorePage);
    window.addEventListener("focus", restorePage);
    document.addEventListener("visibilitychange", restorePage);
    return () => {
      window.removeEventListener("pageshow", restorePage);
      window.removeEventListener("popstate", restoreHistory);
      window.removeEventListener("online", restorePage);
      window.removeEventListener("focus", restorePage);
      document.removeEventListener("visibilitychange", restorePage);
      sequence.current += 1;
    };
  }, [locale]);

  useEffect(() => {
    if (!started || !["starting", "running"].includes(phase)) {
      return;
    }
    const update = () =>
      setElapsed(Math.max(0, Math.floor((Date.now() - started) / 1000)));
    update();
    const timer = window.setInterval(update, 1000);
    return () => window.clearInterval(timer);
  }, [started, phase]);

  const running =
    phase === "checking" || phase === "starting" || phase === "running";

  function currentScope(): Scope {
    return {
      customerId: scopeId("customer", client, "default_customer"),
      projectId: scopeId("project", project, "default_project"),
    };
  }

  function currentEngagementValue(field: EngagementFieldKey): string {
    if (field === "client_name") return client;
    if (field === "project_name") return project;
    const stakeholder = humanEvidence.stakeholder_context?.evidence || {};
    return String(stakeholder[field]?.[0] || "");
  }

  function setEngagementFieldValue(
    field: EngagementFieldKey,
    value: string,
  ): void {
    if (field === "client_name") setClient(value);
    else if (field === "project_name") setProject(value);
    else {
      setHumanEvidence((previous) => {
        const module = previous.stakeholder_context || emptyStrategicEvidenceModule();
        const evidence = {...module.evidence};
        if (value) evidence[field] = [value];
        else delete evidence[field];
        return {
          ...previous,
          stakeholder_context: {...module, evidence},
        };
      });
    }
    setEngagementFieldStates((previous) =>
      withEngagementValue(previous, field, value),
    );
  }

  function setEngagementFieldState(
    field: EngagementFieldKey,
    state: EngagementFieldState,
  ): void {
    const value = currentEngagementValue(field);
    setEngagementFieldStates((previous) =>
      withEngagementState(previous, field, state, value),
    );
    if (!isEngagementFieldUnavailable(state)) return;
    if (field === "client_name") setClient("");
    else if (field === "project_name") setProject("");
    else {
      setHumanEvidence((previous) => {
        const module = previous.stakeholder_context || emptyStrategicEvidenceModule();
        const evidence = {...module.evidence};
        delete evidence[field];
        return {
          ...previous,
          stakeholder_context: {...module, evidence},
        };
      });
    }
  }

  function persistedScope(value: PersistedRun): Scope {
    return {
      customerId: value.customerId || "default_customer",
      projectId: value.projectId || "default_project",
    };
  }

  function persistExactRun(
    runResult: Result,
    scope: Scope,
    startedAt: number,
    exactFallback?: PersistedRun,
  ): void {
    const runId = exactRunId(runResult);
    if (!runId) {
      return;
    }
    setProtectedRunId(runId);
    const engagement = engagementMetadataFor(runResult);
    const stored = exactFallback ?? readPersistedRun();
    const fallback = stored?.runId === runId ? stored : null;
    const stakeholder = humanEvidence.stakeholder_context?.evidence || {};
    const clientValue = engagement?.client_name ?? fallback?.client ?? client;
    const projectValue = engagement?.project_name ?? fallback?.project ?? project;
    const primaryTechnicalContact = engagement?.primary_technical_contact
      ?? fallback?.primaryTechnicalContact
      ?? stakeholder.primary_technical_contact?.[0]
      ?? "";
    const accessMethod = engagement?.access_method
      ?? fallback?.accessMethod
      ?? stakeholder.access_method?.[0]
      ?? "";
    const authorizedScope = engagement?.authorized_scope
      ?? fallback?.authorizedScope
      ?? stakeholder.authorized_scope?.[0]
      ?? "";
    const states = engagement
      ? normalizeEngagementFieldStates(
          engagement.field_states,
          engagementValues(
            clientValue,
            projectValue,
            primaryTechnicalContact,
            accessMethod,
            authorizedScope,
          ),
        )
      : fallback?.engagementFieldStates ?? engagementFieldStates;
    writePersistedRun({
      version: 1,
      intakeState: isIntakeReservationProjection(runResult) ? "pending" : "accepted",
      runId,
      repository: String(runResult.repository || fallback?.repository || repository || ""),
      client: clientValue,
      project: projectValue,
      primaryTechnicalContact,
      accessMethod,
      authorizedScope,
      engagementFieldStates: states,
      customerId: String(
        runResult.customer_id || scope.customerId || "default_customer",
      ),
      projectId: String(
        runResult.project_id || scope.projectId || "default_project",
      ),
      startedAt,
      locale,
    });
  }

  function hydrateEngagementMetadata(value: Result): void {
    const engagement = engagementMetadataFor(value);
    if (!engagement) return;
    const clientValue = String(engagement.client_name ?? "");
    const projectValue = String(engagement.project_name ?? "");
    const primaryTechnicalContact = String(engagement.primary_technical_contact ?? "");
    const accessMethod = String(engagement.access_method ?? "");
    const authorizedScope = String(engagement.authorized_scope ?? "");
    setClient(clientValue);
    setProject(projectValue);
    setHumanEvidence(engagementEvidence(
      primaryTechnicalContact,
      accessMethod,
      authorizedScope,
    ));
    setEngagementFieldStates(normalizeEngagementFieldStates(
      engagement.field_states,
      engagementValues(
        clientValue,
        projectValue,
        primaryTechnicalContact,
        accessMethod,
        authorizedScope,
      ),
    ));
  }

  async function verifyRuntimePersistence(): Promise<void> {
    const diagnostics = await requestWithRetry(
      "/diagnostics/comprehensive-runtime",
      {method: "GET"},
      copy,
    );
    const replacementSafe =
      diagnostics.survives_container_replacement_verified === true ||
      diagnostics.persistence?.survives_container_replacement_verified === true;
    if (
      String(diagnostics.status || "").toLowerCase() !== "ready" ||
      !replacementSafe
    ) {
      const reason = String(
        diagnostics.reason ||
          "comprehensive_storage_not_container_replacement_safe",
      );
      throw new AssessmentApiError("Assessment persistence is not ready.", {
        status: 503,
        code: reason,
        retryable: true,
      });
    }
  }

  async function recoverRun(
    runId: string,
    fallback: Partial<RunIdentityFallback> = {},
  ): Promise<Result | null> {
    try {
      const recovered = await requestWithRetry(
        `/assessment/comprehensive-run/${encodeURIComponent(runId)}`,
        {method: "GET"},
        copy,
      );
      if (exactRunId(recovered) !== runId) return null;
      return preserveRunIdentity(recovered, {
        runId,
        repository: fallback.repository,
        customerId: fallback.customerId,
        projectId: fallback.projectId,
        commitSha: fallback.commitSha,
        evidenceLedgerId: fallback.evidenceLedgerId,
      });
    } catch {
      return null;
    }
  }

  function finishTerminalRun(stable: Phase): void {
    clearPersistedRun(true);
    setPhase(stable);
    setStarted(null);
    setMessage(
      stable === "complete" ? copy.comprehensiveComplete
        : stable === "review_required" ? copy.comprehensiveReview : copy.stopped,
    );
  }

  async function refreshVisibleRun(persisted: PersistedRun): Promise<void> {
    const runId = persisted.runId;
    const token = sequence.current;
    if (exactRunId(latestResult.current) !== runId || selectedRunId() !== runId ||
        (foregroundRefresh.current?.runId === runId &&
         foregroundRefresh.current.token === token)) return;
    const request = {runId, token};
    foregroundRefresh.current = request;
    try {
      const snapshot = await recoverRun(runId, {
        repository: persisted.repository,
        customerId: persisted.customerId,
        projectId: persisted.projectId,
      });
      if (!snapshot || token !== sequence.current || selectedRunId() !== runId ||
          exactRunId(latestResult.current) !== runId) return;
      const stable = terminal(service, snapshot);
      // A continuation may already have published a terminal result while the
      // foreground GET was in flight. Do not replace it with a nonterminal reply.
      if (!stable && latestResult.current && terminal(service, latestResult.current)) return;
      const visible = publishResult(snapshot);
      if (visible !== snapshot) return;
      hydrateEngagementMetadata(snapshot);
      if (!stable) return;

      // Invalidate the old polling loop before it can write another continuation
      // response or "in progress" message over this exact authoritative result.
      sequence.current += 1;
      setError("");
      setIssue(null);
      finishTerminalRun(stable);
    } finally {
      if (foregroundRefresh.current === request) foregroundRefresh.current = null;
    }
  }

  async function continueRun(
    initial: Result,
    scope: Scope,
    token: number,
    startedAt = Date.now(),
  ): Promise<void> {
    let current = preserveRunIdentity(initial, {
      runId: String(initial.run_id || initial.record?.identity?.run_id || ""),
      repository: initial.repository,
      customerId: initial.customer_id || scope.customerId,
      projectId: initial.project_id || scope.projectId,
      commitSha: initial.commit_sha || initial.repository_snapshot?.commit_sha,
      evidenceLedgerId: initial.evidence_ledger_id,
    });
    const continuationRunId = exactRunId(current);
    if (!continuationRunId) {
      throw new AssessmentApiError(copy.runIdMissing, {
        status: 500,
        code: "assessment_run_id_missing",
        retryable: false,
      });
    }
    if (activeContinuationRunId.current === continuationRunId) {
      return;
    }
    activeContinuationRunId.current = continuationRunId;

    try {
      // The final iteration consumes the last response without dispatching another
      // continuation. A terminal result at the budget boundary is still authoritative.
      for (let count = 1; count <= MAX_POLL_ATTEMPTS + 1; count += 1) {
        if (token !== sequence.current) {
          return;
        }
        if (selectedRunId() !== continuationRunId) {
          offerSelectedRunRecovery(continuationRunId);
          return;
        }
        current = publishResult(current) || current;
        persistExactRun(current, scope, startedAt);
        hydrateEngagementMetadata(current);
        const stable = terminal(service, current);
        if (stable) {
          setAttempt(Math.min(count, MAX_POLL_ATTEMPTS));
          finishTerminalRun(stable);
          return;
        }
        if (count > MAX_POLL_ATTEMPTS) break;

        setPhase("running");
        setAttempt(count);
        setError("");
        setIssue(null);
        const currentStageId = String(
          current.current_stage || current.record?.current_stage || "",
        );
        setMessage(
          `${copy.service.label}: ${
            copy.stageLabels[currentStageId] ||
            (currentStageId ? copy.unknownStage : "") ||
            copy.phases.running
          }.`,
        );
        const runId = exactRunId(current);
        if (!runId) {
          throw new AssessmentApiError(copy.runIdMissing, {
            status: 500,
            code: "assessment_run_id_missing",
            retryable: false,
          });
        }

        try {
          const intakePending = isIntakeReservationPending(current);
          const continuationPath = intakePending
            ? `/assessment/comprehensive-run/${encodeURIComponent(runId)}`
            : `/assessment/comprehensive-run/${encodeURIComponent(runId)}/continue`;
          const continued = await requestWithRetry(
            continuationPath,
            intakePending
              ? {method: "GET"}
              : {
                  method: "POST",
                  headers: {"Content-Type": "application/json"},
                  body: JSON.stringify({max_stages: 1}),
                },
            copy,
          );
          if (exactRunId(continued) !== continuationRunId) {
            throw new AssessmentApiError(copy.serviceUnavailableMessage, {
              status: 0, code: "assessment_intake_outcome_unknown", retryable: false,
            });
          }
          current = preserveRunIdentity(continued, {
            runId,
            repository: current.repository,
            customerId: current.customer_id || scope.customerId,
            projectId: current.project_id || scope.projectId,
            commitSha:
              current.commit_sha || current.repository_snapshot?.commit_sha,
            evidenceLedgerId: current.evidence_ledger_id,
          });
        } catch (requestError) {
          if (token !== sequence.current || selectedRunId() !== continuationRunId) return;
          const recovered = await recoverRun(runId, {
            repository: current.repository,
            customerId: current.customer_id || scope.customerId,
            projectId: current.project_id || scope.projectId,
            commitSha:
              current.commit_sha || current.repository_snapshot?.commit_sha,
            evidenceLedgerId: current.evidence_ledger_id,
          });
          if (token !== sequence.current || selectedRunId() !== continuationRunId) return;
          if (!recovered) {
            throw requestError;
          }
          current = recovered;
          setMessage(`${copy.service.label}: ${copy.recoveredRunState}`);
        }
        if (token !== sequence.current || selectedRunId() !== continuationRunId) return;
        await wait(POLL_INTERVAL_MS);
        if (token !== sequence.current || selectedRunId() !== continuationRunId) return;
        if (count === MAX_POLL_ATTEMPTS && !terminal(service, current)) {
          // Publication may finish after the last continuation returned. Reconcile
          // through the existing exact-run GET before pausing browser polling.
          current = await recoverRun(runId, {
            repository: current.repository,
            customerId: current.customer_id || scope.customerId,
            projectId: current.project_id || scope.projectId,
            commitSha: current.commit_sha || current.repository_snapshot?.commit_sha,
            evidenceLedgerId: current.evidence_ledger_id,
          }) || current;
        }
      }
      persistExactRun(current, scope, startedAt);
      publishResult(current);
      setPhase("timed_out");
      setStarted(null);
      setMessage("");
      setIssue({
        kind: "service_unavailable",
        title: copy.pollingPausedTitle,
        message: copy.pollingPausedMessage,
        code: "assessment_poll_budget_exhausted",
        requestId: "",
        retryable: true,
        runCreated: !isIntakeReservationProjection(current),
      });
    } finally {
      if (activeContinuationRunId.current === continuationRunId) {
        activeContinuationRunId.current = "";
      }
    }
  }

  function applyIssue(caught: unknown, runCreated: boolean): void {
    const normalized = issueFor(caught, copy, runCreated);
    setPhase(normalized.kind === "run_failed" ? "failed" : "unavailable");
    setStarted(null);
    setIssue(normalized);
    setError("");
    setMessage("");
  }

  function selectedRunId(): string {
    return new URL(window.location.href).searchParams.get("run_id")?.trim()
      || readPersistedRun()?.runId || "";
  }

  function offerSelectedRunRecovery(previousRunId: string): void {
    const selectedId = selectedRunId();
    if (selectedId === previousRunId) return;
    // Release stale visible state without clearing either run's retained identity.
    publishResult(null);
    setProtectedRunId(selectedId);
    setStarted(null);
    setMessage("");
    setError("");
    if (!selectedId) {
      setPhase("idle");
      setIssue(null);
      return;
    }
    const persisted = readPersistedRun(true);
    const error = new AssessmentApiError(copy.serviceUnavailableMessage, {
      status: 0, code: "assessment_selected_run_recovery_required", retryable: true,
    });
    if (persisted?.intakeState === "accepted") applyIssue(error, true);
    else applyPendingIntakeIssue(error);
  }

  async function resumePersistedRun(persisted: PersistedRun): Promise<void> {
    const visibleRunId = exactRunId(latestResult.current);
    if (activeContinuationRunId.current === persisted.runId) {
      return;
    }
    if (visibleRunId && visibleRunId !== persisted.runId) {
      return;
    }
    if (recoveryInFlight.current || intakeInFlight.current) {
      return;
    }
    recoveryInFlight.current = true;
    const token = sequence.current + 1;
    sequence.current = token;
    const scope = persistedScope(persisted);
    setPhase("checking");
    setIssue(null);
    setError("");
    setMessage(copy.readinessCheckingMessage);
    setStarted(persisted.startedAt);
    try {
      const recoveredResponse = await requestWithRetry(
        `/assessment/comprehensive-run/${encodeURIComponent(persisted.runId)}`,
        {method: "GET"},
        copy,
      );
      if (exactRunId(recoveredResponse) !== persisted.runId) {
        throw new AssessmentApiError(copy.serviceUnavailableMessage, {
          status: 0, code: "assessment_intake_outcome_unknown", retryable: false,
        });
      }
      const recovered = preserveRunIdentity(recoveredResponse, {
        runId: persisted.runId,
        repository: persisted.repository,
        customerId: persisted.customerId,
        projectId: persisted.projectId,
      });
      if (token !== sequence.current || selectedRunId() !== persisted.runId) {
        return;
      }
      persistExactRun(recovered, scope, persisted.startedAt, persisted);
      hydrateEngagementMetadata(recovered);
      publishResult(recovered);
      const stable = terminal(service, recovered);
      if (stable) {
        finishTerminalRun(stable);
        return;
      }
      await continueRun(recovered, scope, token, persisted.startedAt);
    } catch (caught) {
      if (token !== sequence.current || selectedRunId() !== persisted.runId) {
        return;
      }
      if (persisted.intakeState === "accepted") {
        applyIssue(caught, true);
      } else {
        applyPendingIntakeIssue(caught);
      }
    } finally {
      recoveryInFlight.current = false;
      if (token === sequence.current) offerSelectedRunRecovery(persisted.runId);
    }
  }

  function applyPendingIntakeIssue(caught: unknown): void {
    const original = issueFor(caught, copy, false);
    const pending = issueFor(new AssessmentApiError(copy.serviceUnavailableMessage, {
      status: 0, code: "assessment_intake_outcome_unknown", retryable: false,
      requestId: original.requestId,
    }), copy, false);
    setPhase("unavailable");
    setStarted(null);
    setMessage("");
    setError("");
    // Keep the actual diagnostic code; uncertainty is conveyed separately by copy.
    setIssue({...pending, code: original.code, retryable: true});
  }

  async function run(): Promise<void> {
    if (intakeInFlight.current || recoveryInFlight.current) return;
    intakeInFlight.current = true;
    try {
      await startIntake();
    } finally {
      intakeInFlight.current = false;
    }
  }

  async function startIntake(): Promise<void> {
    if (
      issue &&
      !issue.runCreated &&
      isAmbiguousIntakeOutcome(issue.code)
    ) {
      setError(
        locale === "es-MX"
          ? "El resultado de la solicitud anterior es incierto. Restablece la solicitud antes de iniciar otra evaluación."
          : "The prior intake outcome is unknown. Reset the request before starting another assessment.",
      );
      return;
    }
    if (exactRunId(latestResult.current) || selectedRunId()) {
      setError(
        locale === "es-MX"
          ? "La ejecución exacta está protegida. Usa «Iniciar una nueva evaluación» antes de crear otra."
          : "The exact run is protected. Use Start new assessment before creating another.",
      );
      setIssue(null);
      return;
    }
    clearPersistedRun(false);
    if (!authorized) {
      setError(copy.authError);
      setIssue(null);
      return;
    }
    const token = sequence.current + 1;
    sequence.current = token;
    const scope = currentScope();
    setPhase("checking");
    publishResult(null);
    setError("");
    setIssue(null);
    setMessage(copy.readinessCheckingMessage);
    setAttempt(0);
    setStarted(null);
    setElapsed(0);

    const selectedProvider = detectRepositoryProvider(repository) || readRepositoryProvider();
    let normalizedRepository;
    try {
      normalizedRepository = normalizeRepositorySelection(selectedProvider, repository);
    } catch (caught) {
      setError(
        locale === "es-MX"
          ? "La URL o el identificador del repositorio no coincide con el proveedor seleccionado. Revisa el formato y vuelve a intentarlo."
          : "The repository URL or identifier does not match the selected provider. Check the format and try again.",
      );
      setIssue(null);
      return;
    }
    const reservedRunId = reserveComprehensiveRunId();
    const normalizedStates = normalizeEngagementFieldStates(
      engagementFieldStates,
      engagementValues(
        client,
        project,
        humanEvidence.stakeholder_context?.evidence.primary_technical_contact?.[0] || "",
        humanEvidence.stakeholder_context?.evidence.access_method?.[0] || "",
        humanEvidence.stakeholder_context?.evidence.authorized_scope?.[0] || "",
      ),
    );
    // Preference storage must not bypass the existing intake recovery checks.
    const reportLocale = reportLocaleForRequest(locale);
    try { persistReportLocale(reportLocale); } catch { /* Recovery admission below owns storage failures. */ }
    const body: Record<string, unknown> = {
      run_id: reservedRunId,
      repository: normalizedRepository.repository,
      provider: normalizedRepository.provider,
      provider_access_mode: "auto",
      customer_id: scope.customerId,
      project_id: scope.projectId,
      client_name: client,
      project_name: project,
      authorized_by: "public_assessment_requester",
      authorization_scope: "authorized defensive repository assessment",
      authorization_confirmed: true,
      authorized: true,
      timeframe_days: 180,
      assessment_depth: "strategic",
      report_language: reportLocale === "es-MX" ? "es-MX" : "en",
      human_evidence: compactStrategicHumanEvidence(humanEvidence),
      engagement_field_states: normalizedStates,
    };
    if (normalizedRepository.provider_organization) {
      body.provider_organization = normalizedRepository.provider_organization;
    }
    if (normalizedRepository.provider_project) {
      body.provider_project = normalizedRepository.provider_project;
    }

    let acceptedRun: Result | null = null;
    let intakeDispatched = false;
    let rejectedIntakeCleared = false;
    const startedAt = Date.now();
    try {
      await verifyRuntimePersistence();
      if (token !== sequence.current) {
        return;
      }
      if (selectedRunId()) {
        offerSelectedRunRecovery("");
        return;
      }
      const stakeholder = humanEvidence.stakeholder_context?.evidence || {};
      writePersistedRun({
        version: 1,
        intakeState: "pending",
        runId: reservedRunId,
        repository: normalizedRepository.repository,
        client,
        project,
        primaryTechnicalContact: stakeholder.primary_technical_contact?.[0] || "",
        accessMethod: stakeholder.access_method?.[0] || "",
        authorizedScope: stakeholder.authorized_scope?.[0] || "",
        engagementFieldStates: normalizedStates,
        customerId: scope.customerId,
        projectId: scope.projectId,
        startedAt,
        locale,
      });
      if (readPersistedRun()?.runId !== reservedRunId) {
        throw new AssessmentApiError(copy.serviceUnavailableMessage, {
          status: 0, code: "assessment_intake_recovery_unavailable", retryable: true,
        });
      }
      setProtectedRunId(reservedRunId);
      setPhase("starting");
      setMessage(`${copy.phases.starting}: ${copy.service.label}`);
      setStarted(startedAt);
      intakeDispatched = true;
      const data = await requestWithRetry(
        "/assessment/comprehensive-intake",
        {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify(body),
        },
        copy,
      );
      if (exactRunId(data) !== reservedRunId) {
        throw new AssessmentApiError(copy.serviceUnavailableMessage, {
          status: 0, code: "assessment_intake_outcome_unknown", retryable: false,
        });
      }
      acceptedRun = data;
      if (token !== sequence.current || readPersistedRun()?.runId !== reservedRunId) {
        return;
      }
      persistExactRun(data, scope, startedAt);
      publishResult(data);
      await continueRun(data, scope, token, startedAt);
    } catch (caught) {
      if (token !== sequence.current) {
        return;
      }
      if (intakeDispatched && readPersistedRun()?.runId !== reservedRunId) return;
      if (!acceptedRun && intakeDispatched) {
        const recovered = await recoverRun(reservedRunId, {
          repository: normalizedRepository.repository,
          customerId: scope.customerId,
          projectId: scope.projectId,
        });
        if (token !== sequence.current || readPersistedRun()?.runId !== reservedRunId) return;
        if (recovered) {
          persistExactRun(recovered, scope, startedAt);
          hydrateEngagementMetadata(recovered);
          publishResult(recovered);
          await continueRun(recovered, scope, token, startedAt);
          return;
        }
      }
      if (!acceptedRun && readPersistedRun()?.runId === reservedRunId) {
        if (isDefiniteIntakeRejection(caught) && discardRejectedIntake(reservedRunId)) {
          rejectedIntakeCleared = true;
          setProtectedRunId("");
        } else {
          applyPendingIntakeIssue(caught);
          return;
        }
      }
      const runCreated = Boolean(acceptedRun?.run_id) && !isIntakeReservationProjection(acceptedRun);
      applyIssue(caught, runCreated);
      if (acceptedRun) {
        persistExactRun(acceptedRun, scope, startedAt);
        publishResult(acceptedRun);
      }
    } finally {
      if (intakeDispatched && !rejectedIntakeCleared && token === sequence.current) {
        offerSelectedRunRecovery(reservedRunId);
      }
    }
  }

  function startNew(): void {
    if (intakeInFlight.current) return;
    sequence.current += 1;
    recoveryInFlight.current = false;
    activeContinuationRunId.current = "";
    setProtectedRunId("");
    clearPersistedRun(false);
    setRepository("");
    setClient("");
    setProject("");
    setAuthorized(false);
    setHumanEvidence({});
    setEngagementFieldStates(emptyEngagementFieldStates());
    setPhase("idle");
    publishResult(null);
    setMessage("");
    setError("");
    setIssue(null);
    setAttempt(0);
    setStarted(null);
    setElapsed(0);
    window.requestAnimationFrame(() =>
      window.scrollTo({top: 0, behavior: "auto"}),
    );
  }

  async function retry(): Promise<void> {
    if (intakeInFlight.current || recoveryInFlight.current) return;
    const persisted = readPersistedRun(true);
    const visibleRunId = exactRunId(latestResult.current);
    if (persisted && visibleRunId && visibleRunId !== persisted.runId) {
      offerSelectedRunRecovery(visibleRunId);
    }
    const runId = String(persisted?.runId || result?.run_id || "").trim();
    if (!runId) {
      if (issue && isAmbiguousIntakeOutcome(issue.code)) {
        return;
      }
      await run();
      return;
    }
    const scope = currentScope();
    const stakeholder = humanEvidence.stakeholder_context?.evidence || {};
    await resumePersistedRun(
      persisted || {
        version: 1,
        runId,
        repository,
        client,
        project,
        primaryTechnicalContact: stakeholder.primary_technical_contact?.[0] || "",
        accessMethod: stakeholder.access_method?.[0] || "",
        authorizedScope: stakeholder.authorized_scope?.[0] || "",
        engagementFieldStates,
        customerId: scope.customerId,
        projectId: scope.projectId,
        startedAt: Date.now(),
        locale,
      },
    );
  }

  return {
    service,
    repository,
    client,
    project,
    authorized,
    humanEvidence,
    engagementFieldStates,
    phase,
    result,
    message,
    error,
    issue,
    attempt,
    elapsed,
    running,
    protectedRunId,
    setRepository,
    setClient: (value) => setEngagementFieldValue("client_name", value),
    setProject: (value) => setEngagementFieldValue("project_name", value),
    setAuthorized,
    setHumanEvidence,
    setEngagementFieldValue,
    setEngagementFieldState,
    setError,
    run,
    retry,
    startNew,
  };
}

/* Compatibility routes remain implementation details: Express, Comprehensive, /assessment/express-run, /assessment/comprehensive-intake. */
