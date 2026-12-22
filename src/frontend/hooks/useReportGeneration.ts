import { locale, tr } from "../lib/texts";
import { useEffect, useRef, type Dispatch, type SetStateAction } from "react";
import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, errorMessage, isSessionUnavailable } from "../api/client";
import type { GenerationLimits, ReportEffort, ReportGeneration, ReportModel, SessionResponse } from "../api/types";
import type { GenerationFeedback, ModelStage } from "../lib/generationFeedback";
import { AI_ACTIVITY_LABELS, MODEL_STAGES } from "../lib/generationFeedback";

const SESSION_KEY = ["session"] as const;
export const activeGeneration = (job: ReportGeneration) => job.state === "accepted" || job.state === "running";
const observingGeneration = (job: ReportGeneration) => activeGeneration(job) || job.workerActive === true;
const stages: Record<string, string> = {
  get queued() { return tr("interface.generation_queued_stage"); },
  get stopping_model() { return tr("interface.generation_stopping_model_stage"); },
  get checking_resources() { return tr("interface.generation_checking_resources_stage"); }, get awaiting_resources() { return tr("interface.generation_awaiting_resources_stage"); },
  get warming_model() { return tr("interface.generation_warming_model_stage"); },
  get preparing() { return tr("interface.generation_prepare_stage"); }, get generating() { return tr("interface.generation_write_stage"); }, get validating() { return tr("interface.generation_validate_stage"); },
  get checking_studies() { return tr("interface.generation_checking_studies_stage"); },
  get rendering_pdf() { return tr("interface.generation_pdf_stage"); }, get publishing() { return tr("interface.generation_publish_stage"); },
};
const stageOrder = Object.keys(stages);

// Source names are not translated.
const studySources = { europe_pmc: "Europe PMC", pubmed: "PubMed", clinicaltrials: "ClinicalTrials.gov", ema: "EMA" };

// The study check's own progress; while its model is loaded, the job's model stage says so. It
// names a source only while requests go to it.
function studyLabel(job: ReportGeneration): string | undefined {
  const studies = job.studies;
  if (!studies || job.stage !== "checking_studies" || !studies.total) return undefined;
  const counts = { done: studies.done, total: studies.total };
  const names = (studies.sources ?? []).map((source) => studySources[source]);
  const sources = new Intl.ListFormat(locale(), { type: "conjunction" }).format(names);
  if (studies.phase === "searching") {
    return sources ? tr("interface.generation_studies_searching_in", { ...counts, sources })
      : tr("interface.generation_studies_searching", counts);
  }
  if (studies.phase === "analyzing") {
    return sources ? tr("interface.generation_studies_downloading", { ...counts, sources })
      : tr("interface.generation_studies_analyzing", counts);
  }
  return undefined;
}

function currentGeneration(sessionJob: ReportGeneration, polledJob?: ReportGeneration): ReportGeneration {
  if (!polledJob || polledJob.jobId !== sessionJob.jobId) return sessionJob;
  // Session refreshes and job polling can complete in either order. A terminal
  // session snapshot must not be replaced by an older active job cache entry.
  if (!activeGeneration(sessionJob)) {
    if (activeGeneration(polledJob) || sessionJob.workerActive === false) return sessionJob;
  }
  if (activeGeneration(sessionJob) && activeGeneration(polledJob)
    && (sessionJob.previewVersion ?? 0) > (polledJob.previewVersion ?? 0)) return sessionJob;
  // The study check goes back to the model stages when it loads its model.
  if (activeGeneration(sessionJob) && activeGeneration(polledJob) && !polledJob.studies
    && stageOrder.indexOf(sessionJob.stage) > stageOrder.indexOf(polledJob.stage)) return sessionJob;
  return polledJob;
}
const transient = (error: unknown) => !(error instanceof ApiError)
  || [502, 503, 504].includes(error.status)
  || (error.status === 429 && error.code === "RATE_LIMIT");

export function useReportGeneration(
  session: SessionResponse | undefined,
  setFeedback: Dispatch<SetStateAction<Record<string, GenerationFeedback>>>,
  setNeedsRecovery: Dispatch<SetStateAction<boolean>>,
  setBanner: Dispatch<SetStateAction<string | null>>,
) {
  const client = useQueryClient();
  const handled = useRef(new Set<string>());
  const blocked = useRef(new Set<string>());
  const activitySnapshots = useRef(new Map<string, { updatedAt: number; receivedAt: number }>());
  const jobs = session?.generations ?? [];
  const update = (job: ReportGeneration) => client.setQueryData<SessionResponse>(SESSION_KEY, (old) => old ? {
    ...old, generations: [...(old.generations ?? []).filter((item) => item.jobId !== job.jobId), job],
  } : old);
  const queries = useQueries({ queries: jobs.map((job) => ({
    queryKey: ["report-generation", job.jobId],
    queryFn: ({ signal }: { signal: AbortSignal }) => api.getGeneration(job.jobId, signal),
    initialData: job,
    enabled: observingGeneration(currentGeneration(job, client.getQueryData<ReportGeneration>(["report-generation", job.jobId]))) && !blocked.current.has(job.jobId),
    retry: false,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
    refetchInterval: (query: { state: { data: ReportGeneration | undefined; error: Error | null; fetchFailureCount: number; errorUpdateCount: number } }) => {
      if (!query.state.data || !observingGeneration(currentGeneration(job, query.state.data)) || (query.state.error && !transient(query.state.error))) return false;
      return query.state.error ? Math.min(15000, 3000 * 2 ** Math.min(query.state.errorUpdateCount, 3)) : 3000;
    },
  })) });

  const cancel = useMutation({
    mutationFn: api.cancelGeneration,
    onSuccess: (job) => { client.setQueryData(["report-generation", job.jobId], job); update(job); },
    onError: (error) => setBanner(errorMessage(error, tr("interface.generation_cancel_failed"))),
  });

  const skip = useMutation({
    mutationFn: api.skipStudies,
    onSuccess: (job) => { client.setQueryData(["report-generation", job.jobId], job); update(job); },
    onError: (error) => setBanner(errorMessage(error, tr("interface.generation_skip_studies_failed"))),
  });

  const decide = useMutation({
    mutationFn: api.decideResources,
    onSuccess: (job) => { client.setQueryData(["report-generation", job.jobId], job); update(job); },
    onError: (error) => setBanner(errorMessage(error, tr("interface.colibri_resources_decision_failed"))),
  });

  const observed = queries.map((query, index) => currentGeneration(jobs[index], query.data));

  useEffect(() => {
    queries.forEach((query, index) => {
      const job = observed[index];
      if (!job) return;
      if (!observingGeneration(job)) blocked.current.delete(job.jobId);
      if (query.error && observingGeneration(job)) {
        if (query.error instanceof ApiError && query.error.code === "MODEL_FORBIDDEN" && !blocked.current.has(job.jobId)) {
          void client.invalidateQueries({ queryKey: ["report-models"] });
        }
        const fatal = !transient(query.error);
        if (fatal) blocked.current.add(job.jobId);
        if (isSessionUnavailable(query.error)) setNeedsRecovery(true);
        setFeedback((old) => {
          const message = fatal ? errorMessage(query.error, tr("common.generation_unavailable")) : tr("interface.generation_connection_lost");
          return old[job.searchId]?.message === message ? old : { ...old, [job.searchId]: { message, progress: fatal ? undefined : message } };
        });
        return;
      }
      if (observingGeneration(job)) return;
      if (handled.current.has(job.jobId)) return;
      handled.current.add(job.jobId);
      if (jobs.filter((item) => item.searchId === job.searchId).at(-1)?.jobId !== job.jobId) return;
      if (job.partial) setBanner(tr("common.partial_report_notice"));
      if (job.state !== "succeeded") setFeedback((old) => ({ ...old, [job.searchId]: { message: job.message ?? tr("interface.generation_failed") } }));
      else {
        setFeedback((old) => { if (!old[job.searchId]) return old; const next = { ...old }; delete next[job.searchId]; return next; });
        // The panel shows the model of the last published report.
        void client.invalidateQueries({ queryKey: ["report-models"] });
      }
      // Read canonical history, never append a terminal result more than once.
      void api.getSession().then((fresh) => client.setQueryData(SESSION_KEY, fresh)).catch((error: unknown) => {
        setBanner(errorMessage(error, tr("interface.generation_sync_failed")));
      });
    });
  });

  const start = useMutation({
    mutationFn: async ({ searchId, minScore, model, effort, limits, requestId }: { searchId: string; minScore: number; model: ReportModel; effort: ReportEffort; limits?: GenerationLimits; requestId: string }) => {
      const job = await api.generateReport(searchId, minScore, model, requestId, effort, limits);
      if (!job.jobId || !job.state) throw new ApiError(409, tr("interface.generation_contract_changed"), "API_CONTRACT_CHANGED");
      return job;
    },
    // Reuse requestId if the admission response was lost in transit.
    retry: (count, error) => count < 1 && transient(error),
    retryDelay: (count, error) => error instanceof ApiError && error.status === 429
      ? Math.max(1, error.retryAfter ?? 5) * 1000
      : Math.min(1000 * 2 ** count, 10000),
    onSuccess: (job) => {
      sessionStorage.removeItem(`report-request:${job.searchId}`);
      setFeedback((old) => { const next = { ...old }; delete next[job.searchId]; return next; });
      update(job);
    },
    onError: (error, { searchId }) => {
      if (error instanceof ApiError && error.status < 500) sessionStorage.removeItem(`report-request:${searchId}`);
      if (error instanceof ApiError && error.status === 403) void client.invalidateQueries({ queryKey: ["report-models"] });
      if (isSessionUnavailable(error)) setNeedsRecovery(true);
      setFeedback((old) => ({ ...old, [searchId]: { message: errorMessage(error, tr("interface.generation_start_failed")), requiresAuthorization: error instanceof ApiError && error.status === 403 } }));
      // Recover an admitted job even when both admission responses were lost.
      void api.getSession().then((fresh) => client.setQueryData(SESSION_KEY, fresh)).catch(() => {});
    },
  });
  const feedback: Record<string, GenerationFeedback> = {};
  const latestJobBySearch = new Map(jobs.map((job) => [job.searchId, job.jobId]));
  for (const [index, job] of observed.entries()) {
    if (latestJobBySearch.get(job.searchId) !== job.jobId) continue;
    if (!observingGeneration(job) && !blocked.current.has(job.jobId)) {
      feedback[job.searchId] = {
        message: job.state === "succeeded" ? "" : job.message ?? tr("interface.generation_failed"),
        streamPreview: job.streamPreview,
        reportPreview: job.reportPreview,
        batchesCompleted: job.batchesCompleted,
        batchesTotal: job.batchesTotal,
        batchPreviews: job.batchPreviews,
        thinkingPreview: job.thinkingPreview,
        streamTokensPerSecond: job.streamTokensPerSecond,
        thinkingTokensPerSecond: job.thinkingTokensPerSecond,
        completed: job.state === "succeeded" && Boolean(job.reportPreview ?? job.streamPreview),
        terminal: true,
        generationId: job.jobId,
      };
      continue;
    }
    if (!observingGeneration(job) || blocked.current.has(job.jobId)) continue;
    const updatedAt = queries[index]?.dataUpdatedAt ?? 0;
    let snapshot = activitySnapshots.current.get(job.jobId);
    if (!snapshot || snapshot.updatedAt !== updatedAt) {
      snapshot = { updatedAt, receivedAt: performance.now() };
      activitySnapshots.current.set(job.jobId, snapshot);
    }
    const aiActivity = activeGeneration(job) && job.stage === "generating" && !queries[index]?.error
      ? job.aiActivity : undefined;
    feedback[job.searchId] = {
      message: "", progress: !activeGeneration(job) ? tr("interface.generation_stopping") : queries[index]?.error ? tr("interface.generation_connection_lost") : job.stage === "queued" && job.queuePosition ? tr("interface.generation_queue_position", { position: job.queuePosition }) : job.studies && skip.variables === job.jobId && !skip.isError ? tr("interface.generation_studies_stopping") : studyLabel(job) ?? (aiActivity ? AI_ACTIVITY_LABELS[aiActivity.phase] : undefined) ?? stages[job.stage] ?? tr("interface.generation_preparing"),
      cancel: activeGeneration(job) ? () => (job.studies ? skip : cancel).mutate(job.jobId) : undefined,
      studies: activeGeneration(job) ? job.studies ?? undefined : undefined,
      generationId: job.jobId,
      generationStartedAt: job.startedAt,
      waitingInQueue: job.state === "accepted" || job.stage === "queued",
      // The report is written when the study check changes models: no warm-up window then.
      modelStage: activeGeneration(job) && !job.studies && MODEL_STAGES.includes(job.stage) ? job.stage as ModelStage : undefined,
      resourceCheck: activeGeneration(job) && job.stage === "awaiting_resources" ? job.resourceCheck : undefined,
      decideResources: activeGeneration(job) && job.stage === "awaiting_resources"
        ? (decision) => decide.mutate({ jobId: job.jobId, decision }) : undefined,
      decisionPending: decide.isPending,
      modelName: job.model,
      streamPreview: job.streamPreview,
      reportPreview: job.reportPreview,
      batchesCompleted: job.batchesCompleted,
      batchesTotal: job.batchesTotal,
      batchPreviews: job.batchPreviews,
      thinkingPreview: job.thinkingPreview,
      streamTokensPerSecond: job.streamTokensPerSecond,
      thinkingTokensPerSecond: job.thinkingTokensPerSecond,
      aiActivity,
      activityReceivedAt: snapshot.receivedAt,
    };
  }
  const activeSearches = new Set(observed.filter((job) => observingGeneration(job) && !blocked.current.has(job.jobId)).map((job) => job.searchId));
  if (start.isPending && start.variables) {
    const searchId = start.variables.searchId;
    activeSearches.add(searchId);
    feedback[searchId] = {
      message: "",
      get progress() { return tr("interface.generation_requesting"); },
      waitingInQueue: true,
    };
  }
  return {
    feedback,
    activeSearches,
    isGenerating: start.isPending || observed.some((job) => observingGeneration(job) && !blocked.current.has(job.jobId)),
    generate: (searchId: string, minScore: number, model: ReportModel, effort: ReportEffort = "low", limits?: GenerationLimits) => {
      const fingerprint = JSON.stringify({ minScore, model, effort, limits });
      const key = `report-request:${searchId}`;
      let saved: { fingerprint: string; requestId: string } | null = null;
      try { saved = JSON.parse(sessionStorage.getItem(key) ?? "null"); } catch { /* Ignore malformed stale storage. */ }
      const requestId = saved?.fingerprint === fingerprint ? saved.requestId : crypto.randomUUID();
      sessionStorage.setItem(key, JSON.stringify({ fingerprint, requestId }));
      start.mutate({ searchId, minScore, model, effort, limits, requestId });
    },
  };
}
