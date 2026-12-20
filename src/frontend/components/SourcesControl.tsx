import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import type { SourcesState } from "../api/types";
import { abandonUpload, clientReport, useUpload } from "../lib/sourceUpload";
import { tr } from "../lib/texts";
import { formatEta } from "./LearningControl";
import { LearningErrorDialog } from "./LearningErrorDialog";
import { type Draft, SOURCES_KEY, SourcesForm, useNewSources } from "./SourcesForm";
import { SourcesProgress } from "./SourcesProgress";

const REFRESH_OPEN_MS = 3000;
const REFRESH_CLOSED_MS = 15000;
// The errors whose window already opened by itself, so each opens once (plan 2026-12-14, 5.6).
const SEEN_KEY = "naturist_sources_errors_seen";

// The batch of new sources: read often by the administration page, rarely by the short state beside
// the chat. Only the admin asks: anyone else gets 403.
export function useSources(open: boolean, enabled = true) {
  return useQuery({
    queryKey: SOURCES_KEY,
    queryFn: ({ signal }) => api.getSources(false, signal),
    refetchInterval: open ? REFRESH_OPEN_MS : REFRESH_CLOSED_MS,
    retry: false,
    enabled,
  });
}

// The batch's short state under "Administration" beside the chat; null when nothing is at work.
export function sourcesSummary(state: SourcesState | undefined): string | null {
  const batch = state?.batch;
  switch (batch?.status) {
    case "uploading": return tr("interface.sources_summary_uploading");
    case "running": return batch.etaSeconds === null ? tr("interface.sources_summary_running")
      : tr("interface.sources_summary_eta", { eta: formatEta(batch.etaSeconds) });
    case "stopping": return tr("interface.sources_summary_stopping");
    case "failed": return tr("interface.sources_summary_failed");
    default: return null;
  }
}

// Whether the batch failed or one of its sources did.
export function sourcesFailed(state: SourcesState | undefined): boolean {
  const batch = state?.batch;
  return batch != null && (batch.status === "failed" || batch.sources.some((source) => source.error !== null));
}

function seenErrors(): string[] {
  try {
    const seen: unknown = JSON.parse(localStorage.getItem(SEEN_KEY) ?? "[]");
    return Array.isArray(seen) ? seen.filter((item) => typeof item === "string") : [];
  } catch {
    return [];
  }
}

function rememberErrors(ids: string[]): void {
  try {
    localStorage.setItem(SEEN_KEY, JSON.stringify([...seenErrors(), ...ids].slice(-200)));
  } catch {
    // A browser that refuses storage opens the window again after a reload.
  }
}

// The administration page's panel of the new sources: the drop area, the rows to fill in and the
// batch at work. A PDF may be dropped anywhere in the panel, and only there. Hidden behind another
// tab it keeps the rows and still opens its error window.
export function SourcesPanel({ hidden }: { hidden: boolean }) {
  const client = useQueryClient();
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [adding, setAdding] = useState(false);
  // The batch's own error texts, read from the server, or a text this page wrote itself.
  const [shown, setShown] = useState<{ kind: "batch" } | { kind: "text"; text: string } | null>(null);
  const opened = useRef(new Set<string>());
  const upload = useUpload();
  const query = useSources(true);
  const state = query.data;
  const batch = state?.batch ?? null;
  const repoDir = state?.repoDir ?? null;
  const onFailure = (text: string) => setShown({ kind: "text", text });
  const incoming = useNewSources(setDrafts, repoDir, onFailure);
  const command = useMutation({
    mutationFn: (send: () => Promise<SourcesState>) => send(),
    onSuccess: (next) => client.setQueryData(SOURCES_KEY, next),
    onError: (error) => {
      // The server's refusals (409) say what to do; the others are failures to hand over.
      if (!(error instanceof ApiError) || error.status !== 409) {
        onFailure(clientReport(error, { step: "start", repoDir }));
      }
      void client.invalidateQueries({ queryKey: SOURCES_KEY });
    },
  });
  const errors = (batch?.sources ?? []).filter((source) => source.error !== null);
  const ids = errors.map((source) => source.error?.id ?? "").join("\n");
  const texts = useQuery({
    queryKey: ["source-errors", batch?.id, ids],
    queryFn: ({ signal }) => api.getSourceErrors(batch?.id ?? "", signal),
    enabled: shown?.kind === "batch" && batch !== null && errors.length > 0,
    gcTime: 0,
    retry: 1,
  });

  // Each failure opens the window by itself once, also one that came while the page was closed.
  useEffect(() => {
    if (!ids) return;
    const seen = new Set([...seenErrors(), ...opened.current]);
    const fresh = ids.split("\n").filter((id) => !seen.has(id));
    if (fresh.length === 0) return;
    fresh.forEach((id) => opened.current.add(id));
    rememberErrors(fresh);
    setShown({ kind: "batch" });
  }, [ids]);
  const uploadError = upload?.error ?? null;
  useEffect(() => {
    if (!uploadError || opened.current.has(uploadError.id)) return;
    opened.current.add(uploadError.id);
    setShown({ kind: "text", text: uploadError.text });
  }, [uploadError]);

  const onShowErrors = () => setShown(uploadError ? { kind: "text", text: uploadError.text } : { kind: "batch" });
  const refusal = command.error instanceof ApiError && command.error.code ? command.error.message
    : command.error ? tr("interface.sources_command_failed") : null;
  const text = shown?.kind === "text" ? shown.text
    : texts.isError ? clientReport(texts.error, { step: "start", repoDir })
      : texts.data?.text ?? null;
  const title = shown?.kind !== "batch" || errors.length === 0 ? tr("interface.sources_error_window_title")
    : errors.length > 1 ? tr("interface.sources_error_window_title_many", { count: errors.length })
      : tr("interface.sources_report_title", { name: errors[0].name });
  const finished = batch?.status === "finished";
  const form = (
    <SourcesForm batch={batch} drafts={drafts} setDrafts={setDrafts} incoming={incoming} repoDir={repoDir}
      onFailure={onFailure} onClose={() => setAdding(false)} />
  );
  return (
    <div className={`admin-panel-body admin-sources${incoming.over ? " admin-sources-over" : ""}`} hidden={hidden}
      onDragOver={incoming.onDragOver} onDragLeave={incoming.onDragLeave} onDrop={incoming.onDrop}>
      <h2>{tr("interface.admin_sources_title")}</h2>
      {query.isError && <p className="learning-alert" role="alert">{tr("interface.sources_state_failed")}</p>}
      {state && batch && !state.agentAvailable && (
        <p className="learning-alert" role="status">{tr("interface.sources_agent_unavailable")}</p>
      )}
      {state === undefined ? !query.isError && <span className="loader" aria-hidden="true" />
        : batch ? (
          // A finished batch only shows its results, beside the drop area of the next one.
          <div className={finished && drafts.length === 0 ? "sources-finished" : undefined}>
            <SourcesProgress batch={batch} upload={upload?.batchId === batch.id ? upload : null} busy={command.isPending}
              refusal={refusal} onShowErrors={onShowErrors}
              adding={finished || adding || incoming.reading || drafts.length > 0 ? form : null} onAdd={() => setAdding(true)}
              onStop={() => {
                abandonUpload();
                command.mutate(() => api.stopSources(batch.id));
              }}
              onShutdown={(wanted) => command.mutate(() => api.setSourcesShutdown(batch.id, wanted))}
              onRetry={(source) => command.mutate(() => api.retrySource(batch.id, source))}
              onDiscard={(source) => {
                if (source === null) abandonUpload();
                command.mutate(() => api.discardSource(batch.id, source));
              }} />
          </div>
        ) : form}
      {shown && createPortal(
        <LearningErrorDialog onClose={() => setShown(null)}
          view={{ title, error: null, code: null, exitCode: null, finishedUtc: null, log: null, text }} />,
        document.body,
      )}
    </div>
  );
}
