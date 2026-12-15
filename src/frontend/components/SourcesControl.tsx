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

function SourcesDialog({ state, failed, drafts, setDrafts, onShowErrors, onFailure, onClose }: {
  state: SourcesState | undefined;
  failed: boolean;
  drafts: Draft[];
  setDrafts: (update: (drafts: Draft[]) => Draft[]) => void;
  onShowErrors: () => void;
  onFailure: (text: string) => void;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const upload = useUpload();
  const [adding, setAdding] = useState(false);
  const incoming = useNewSources(setDrafts, state?.repoDir ?? null, onFailure);
  const command = useMutation({
    mutationFn: (send: () => Promise<SourcesState>) => send(),
    onSuccess: (next) => client.setQueryData(SOURCES_KEY, next),
    onError: (error) => {
      // The server's refusals (409) say what to do; the others are failures to hand over.
      if (!(error instanceof ApiError) || error.status !== 409) {
        onFailure(clientReport(error, { step: "start", repoDir: state?.repoDir ?? null }));
      }
      void client.invalidateQueries({ queryKey: SOURCES_KEY });
    },
  });

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const previousFocus = document.activeElement;
    if (typeof dialog.showModal === "function") dialog.showModal();
    return () => {
      if (typeof dialog.close === "function") dialog.close();
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, []);

  const batch = state?.batch ?? null;
  const refusal = command.error instanceof ApiError && command.error.code ? command.error.message
    : command.error ? tr("interface.sources_command_failed") : null;
  const form = (
    <SourcesForm batch={batch} drafts={drafts} setDrafts={setDrafts} incoming={incoming} repoDir={state?.repoDir ?? null}
      onFailure={onFailure} onClose={() => setAdding(false)} />
  );
  return createPortal(
    <dialog ref={dialogRef} className={`learning-dialog sources-dialog${incoming.over ? " sources-dialog-over" : ""}`}
      aria-labelledby="sources-title"
      onDragOver={incoming.onDragOver} onDragLeave={incoming.onDragLeave} onDrop={incoming.onDrop}
      onCancel={(event) => {
        // The file picker's own "cancel" bubbles up to here too.
        if (event.target !== event.currentTarget) return;
        event.preventDefault();
        onClose();
      }}>
      <header className="learning-dialog-header">
        <h2 id="sources-title">{tr("interface.sources_title")}</h2>
        <button type="button" className="learning-dialog-close" aria-label={tr("interface.sources_close")}
          title={tr("interface.sources_close")} onClick={onClose}>×</button>
      </header>
      <div className="learning-scroll">
        {failed && <p className="learning-alert" role="alert">{tr("interface.sources_state_failed")}</p>}
        {state === undefined ? !failed && <span className="loader" aria-hidden="true" />
          : batch ? (
            <>
              {!state.agentAvailable && <p className="learning-alert" role="status">{tr("interface.sources_agent_unavailable")}</p>}
              <SourcesProgress batch={batch} upload={upload?.batchId === batch.id ? upload : null} busy={command.isPending}
                refusal={refusal} onShowErrors={onShowErrors}
                adding={adding || incoming.reading || drafts.length > 0 ? form : null} onAdd={() => setAdding(true)}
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
            </>
          ) : form}
      </div>
    </dialog>,
    document.body,
  );
}

function summary(state: SourcesState | undefined, uploading: boolean): string {
  const batch = state?.batch;
  if (uploading || batch?.status === "uploading") return tr("interface.sources_summary_uploading");
  switch (batch?.status) {
    case "running": return batch.etaSeconds === null ? tr("interface.sources_summary_running")
      : tr("interface.sources_summary_eta", { eta: formatEta(batch.etaSeconds) });
    case "stopping": return tr("interface.sources_summary_stopping");
    case "failed": return tr("interface.sources_summary_failed");
    case "stopped": return tr("interface.sources_summary_stopped");
    case "finished": return tr("interface.sources_summary_finished");
    default: return tr("interface.sources_subtitle");
  }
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

// The admin's button to the new sources, above the users' access. The error window belongs to it and
// not to the sources' window, because a failure opens it whether that one is open or not.
export function SourcesControl() {
  const [open, setOpen] = useState(false);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  // The batch's own error texts, read from the server, or a text this page wrote itself.
  const [shown, setShown] = useState<{ kind: "batch" } | { kind: "text"; text: string } | null>(null);
  const opened = useRef(new Set<string>());
  const upload = useUpload();
  const query = useQuery({
    queryKey: SOURCES_KEY,
    queryFn: ({ signal }) => api.getSources(false, signal),
    refetchInterval: open ? REFRESH_OPEN_MS : REFRESH_CLOSED_MS,
    retry: false,
  });
  const batch = query.data?.batch ?? null;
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

  const working = upload !== null || batch?.status === "running" || batch?.status === "stopping";
  const text = shown?.kind === "text" ? shown.text
    : texts.isError ? clientReport(texts.error, { step: "start", repoDir: query.data?.repoDir ?? null })
      : texts.data?.text ?? null;
  const title = shown?.kind !== "batch" || errors.length === 0 ? tr("interface.sources_error_window_title")
    : errors.length > 1 ? tr("interface.sources_error_window_title_many", { count: errors.length })
      : tr("interface.sources_report_title", { name: errors[0].name });
  return (
    <>
      <button type="button" className={`learning-button${working ? " learning-button-active learning-button-l0" : ""}`}
        aria-haspopup="dialog" aria-expanded={open} title={tr("interface.sources_open")} onClick={() => setOpen(true)}>
        <span aria-hidden="true">📚</span>
        <span className="learning-button-text">
          <span className="learning-button-title">{tr("interface.sources_title")}</span>
          <span className="learning-button-state">{summary(query.data, upload !== null)}</span>
        </span>
      </button>
      {open && (
        <SourcesDialog state={query.data} failed={query.isError} drafts={drafts} setDrafts={setDrafts}
          onShowErrors={() => setShown(uploadError ? { kind: "text", text: uploadError.text } : { kind: "batch" })}
          onFailure={(value) => setShown({ kind: "text", text: value })} onClose={() => setOpen(false)} />
      )}
      {shown && createPortal(
        <LearningErrorDialog onClose={() => setShown(null)}
          view={{ title, error: null, code: null, exitCode: null, finishedUtc: null, log: null, text }} />,
        document.body,
      )}
    </>
  );
}
