import { tr } from "../lib/texts";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { api, ApiError, errorMessage, isSessionUnavailable } from "../api/client";
import type { ChatMessage, EmbeddingModelStatus, GenerationLimitDefaults, GenerationLimits, ReportEffort, ReportModel, ReportModelDetails, SearchSignals, ResourceInvalidations, SessionResponse } from "../api/types";

import { reconcileRetention } from "../lib/retention";
import type { GenerationFeedback } from "../lib/generationFeedback";
import { useReportGeneration } from "./useReportGeneration";
import { useAdminNotices } from "./useAdminNotices";

// How often the chat asks again while a model in use holds the memory a load needs.
const MODEL_WAIT_MS = 3000;

const SESSION_KEY = ["session"] as const;
const REPORT_MODELS_KEY = ["report-models"] as const;

class AcceptedMessageError extends Error {
  constructor(readonly original: unknown) {
    super("Message accepted, processing failed");
  }
}

// `enabled` is false until the access is confirmed: nothing is asked for before that.
export function useConversation(enabled = true) {
  const queryClient = useQueryClient();
  const [banner, setBanner] = useState<string | null>(null);
  const [needsSessionRecovery, setNeedsSessionRecovery] = useState(false);
  const [generationFeedback, setGenerationFeedback] = useState<Record<string, GenerationFeedback>>({});
  // True while POST /api/search is in flight — separate from the send
  // mutation's own isPending (which also covers the fast first phase), so
  // the chat can show a "thinking" indicator only for the slow part.
  const [isSearching, setIsSearching] = useState(false);
  const [isClassifying, setIsClassifying] = useState(false);
  const [isLoadingEmbeddingModel, setIsLoadingEmbeddingModel] = useState(false);
  const [isLoadingClassifierModel, setIsLoadingClassifierModel] = useState(false);
  const [isWaitingForModel, setIsWaitingForModel] = useState(false);

  // Brings a local model into Ollama for the chat. While a model in use (a running report's,
  // vllm-embed, vllm-translate) holds the memory it needs, the chat says so and asks again, with
  // the status request, which no rate limit counts, until that memory is free.
  const prepareModel = async (
    status: () => Promise<EmbeddingModelStatus>,
    load: () => Promise<EmbeddingModelStatus>,
    setLoading: (loading: boolean) => void,
  ) => {
    try {
      for (;;) {
        const current = await status();
        if (current.loaded) return;
        if (!current.busy) {
          setIsWaitingForModel(false);
          setLoading(true);
          const result = await load();
          setLoading(false);
          if (!result.busy) return;
        }
        setIsWaitingForModel(true);
        await new Promise((resolve) => window.setTimeout(resolve, MODEL_WAIT_MS));
      }
    } finally {
      setLoading(false);
      setIsWaitingForModel(false);
    }
  };

  const sessionQuery = useQuery({ queryKey: SESSION_KEY, queryFn: api.getSession, retry: false, enabled });
  const history = sessionQuery.data?.history ?? [];
  const reportModelsQuery = useQuery({
    queryKey: REPORT_MODELS_KEY,
    queryFn: api.getReportModels,
    retry: false,
    enabled,
    // Authorization may change in the separate owner tab.
    refetchOnWindowFocus: "always",
  });

  const reconnectSession = useMutation({
    mutationFn: api.getSession,
    retry: false,
    onSuccess: (session) => {
      queryClient.setQueryData(SESSION_KEY, session);
      setNeedsSessionRecovery(false);
      setGenerationFeedback({});
      setBanner(tr("interface.session_reconnected"));
    },
    onError: (error) => setBanner(errorMessage(error, tr("interface.session_reconnect_failed"))),
  });

  const appendMessages = useCallback(
    (messages: ChatMessage[], result: ResourceInvalidations = {}) => {
      queryClient.setQueryData(SESSION_KEY, (old: SessionResponse | undefined) => ({
        ...old,
        history: reconcileRetention([...(old?.history ?? []), ...messages], result),
        latestReportId: result.evictedReportIds?.includes(old?.latestReportId ?? "") ? null : old?.latestReportId,
      }));
    },
    [queryClient],
  );

  const sendMessage = useMutation({
    // Echo immediately, classify, then continue only the selected branch.
    // Classification and retrieval have separate indicators and no automatic retries.
    mutationFn: async ({
      message,
      categories,
      signals,
      onAccepted,
    }: {
      message: string;
      categories: string[];
      signals: SearchSignals;
      onAccepted?: () => void;
    }) => {
      const first = await api.sendMessage(message, categories, signals);
      appendMessages(first.messages, first);
      if (first.cancelled) return;
      onAccepted?.();
      try {
        let routed = first;
        if (first.classifyMessage) {
          if (first.contextRevision === undefined) throw new Error("Missing message revision");
          setIsClassifying(true);
          try {
            const revision = first.contextRevision;
            let classified = await api.classifyMessage(revision);
            if (classified.loadClassifierModel) {
              await prepareModel(api.getClassifierModel, api.loadClassifierModel, setIsLoadingClassifierModel);
              classified = await api.classifyMessage(revision, true);
            }
            routed = classified;
            appendMessages(routed.messages, routed);
          } finally {
            setIsClassifying(false);
          }
        }
        if (routed.cancelled) return;
        if (routed.startSearch) {
          setIsSearching(true);
          try {
            let startSearch = true;
            if (routed.identifyCondition) {
              await prepareModel(api.getClassifierModel, api.loadClassifierModel, setIsLoadingClassifierModel);
              const condition = await api.identifyCondition(routed.contextRevision);
              appendMessages(condition.messages, condition);
              startSearch = condition.startSearch && !condition.cancelled;
            }
            // The semantic and the questions signals both compare the embedded message.
            if (startSearch && (signals.semantic || signals.questions)) {
              await prepareModel(api.getEmbeddingModel, api.loadEmbeddingModel, setIsLoadingEmbeddingModel);
            }
            if (startSearch) {
              const second = await api.search(routed.contextRevision);
              appendMessages(second.messages, second);
              if (second.removedCategoryIds?.length) {
                setBanner(tr("interface.session_categories_changed"));
                void queryClient.invalidateQueries({ queryKey: ["categories"] });
              }
            }
          } finally {
            setIsSearching(false);
          }
        }
      } catch (error) {
        throw new AcceptedMessageError(error);
      }
    },
    retry: false,
    onError: (error) => {
      const original = error instanceof AcceptedMessageError ? error.original : error;
      if (isSessionUnavailable(original)) {
        setNeedsSessionRecovery(true);
        setBanner(error instanceof AcceptedMessageError
          ? tr("interface.session_accepted_unavailable")
          : tr("interface.session_unavailable"));
        return;
      }
      const detail = errorMessage(original, tr("interface.session_retry_hint"));
      setBanner(error instanceof AcceptedMessageError
        ? tr("interface.session_processing_failed", { detail: detail })
        : tr("interface.session_send_failed", { detail: detail }));
      if (original instanceof ApiError && original.code === "CATEGORY_SELECTION_STALE") {
        void queryClient.invalidateQueries({ queryKey: ["categories"] });
      }
    },
  });

  const generation = useReportGeneration(sessionQuery.data, setGenerationFeedback, setNeedsSessionRecovery, setBanner);
  const sessionError = sessionQuery.error;
  const sessionErrorMessage = sessionError instanceof ApiError && sessionError.code === "RATE_LIMIT"
    ? tr("interface.session_rate_limited", { guidance: sessionError.retryAfter
      ? tr("interface.session_retry_after", { retry_after: sessionError.retryAfter })
      : tr("interface.session_retry_later") })
    : sessionError ? errorMessage(sessionError, tr("interface.session_load_failed")) : null;

  const visibleGenerationFeedback = { ...generationFeedback };
  for (const [searchId, feedback] of Object.entries(generation.feedback)) {
    // Keep retained text without hiding an error from starting a new attempt.
    visibleGenerationFeedback[searchId] = feedback.terminal
      ? { ...feedback, ...visibleGenerationFeedback[searchId] }
      : feedback;
  }

  const reportModels = reportModelsQuery.data?.models ?? [];
  const defaultReportModel = reportModelsQuery.data?.defaultModel ?? reportModels[0];
  const allowedReportModels = reportModelsQuery.data?.allowedModels
    ?? [];
  const effortReportModels = reportModelsQuery.data?.effortModels ?? [];
  // Only the admin has report models to allow; the server refuses everyone else.
  useAdminNotices(allowedReportModels.length > 0, appendMessages);
  // Present only for the admin; the panel hides the limits without it.
  const { batchMaxChars, batchWorkers, maxOutputTokens, thinkingTokens, tokenBounds } = reportModelsQuery.data ?? {};
  const generationLimitDefaults: GenerationLimitDefaults | undefined = batchMaxChars && batchWorkers && maxOutputTokens && thinkingTokens && tokenBounds
    ? { batchMaxChars, batchWorkers, maxOutputTokens, thinkingTokens, tokenBounds } : undefined;
  const reportModelDetails: ReportModelDetails = {
    contextTokens: reportModelsQuery.data?.contextTokens ?? {},
    parallelContextTokens: reportModelsQuery.data?.parallelContextTokens ?? {},
    defaultEfforts: reportModelsQuery.data?.defaultEfforts ?? {},
    lastReportModel: reportModelsQuery.data?.lastReportModel,
  };

  return {
    history: history.map((message) => message.kind === "generate" ? { ...message, busy: generation.activeSearches.has(message.searchId) } : message),
    reportModels,
    defaultReportModel,
    allowedReportModels,
    effortReportModels,
    generationLimitDefaults,
    reportModelDetails,
    latestReportId: sessionQuery.data?.latestReportId,
    documentCounts: sessionQuery.data?.documentCounts,
    generationFeedback: visibleGenerationFeedback,
    isLoading: sessionQuery.isLoading,
    isReady: sessionQuery.isSuccess,
    isError: sessionQuery.isError,
    sessionError: sessionErrorMessage,
    retrySession: () => { void sessionQuery.refetch(); },
    banner,
    needsSessionRecovery,
    isReconnecting: reconnectSession.isPending,
    reconnectSession: () => reconnectSession.mutate(),
    clearBanner: () => setBanner(null),
    sendMessage: (message: string, categories: string[], signals: SearchSignals, onAccepted?: () => void) =>
      sendMessage.mutate({ message, categories, signals, onAccepted }),
    isSending: sendMessage.isPending,
    isSearching,
    isClassifying,
    isLoadingEmbeddingModel,
    isLoadingClassifierModel,
    isWaitingForModel,
    isGenerating: generation.isGenerating,
    generateReport: (searchId: string, minScore: number, model: ReportModel | undefined = defaultReportModel, effort: ReportEffort = "low", limits?: GenerationLimits) => {
      if (model && allowedReportModels.includes(model)) generation.generate(searchId, minScore, model, effort, limits);
    },
  };
}
