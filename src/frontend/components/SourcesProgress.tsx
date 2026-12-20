import { type ReactNode, useState } from "react";
import type { SourceBatch, SourceView, SourceWarning } from "../api/types";
import { resumeUpload, type Upload } from "../lib/sourceUpload";
import { locale, tr } from "../lib/texts";
import { formatEta } from "./LearningControl";
import { SourcesBar, type SourcesCommand } from "./SourcesBar";

const STEPS = {
  upload: "interface.sources_step_upload",
  verify: "interface.sources_step_verify",
  merge: "interface.sources_step_merge",
  extract: "interface.sources_step_extract",
  clean: "interface.sources_step_clean",
  translate: "interface.sources_step_translate",
  final_clean: "interface.sources_step_final_clean",
} as const;
const STATUSES = {
  uploading: "interface.sources_status_uploading",
  uploaded: "interface.sources_status_uploaded",
  waiting: "interface.sources_status_waiting",
  running: "interface.sources_status_running",
  published: "interface.sources_status_published",
  warnings: "interface.sources_status_warnings",
  error: "interface.sources_status_error",
  stopped: "interface.sources_status_stopped",
} as const;
// The host process's codes as the admin reads them; the whole failure is in the error window.
const CAUSES = {
  INGEST_PDF_UNREADABLE: "interface.sources_cause_pdf_unreadable",
  INGEST_PDF_PASSWORD: "interface.sources_cause_pdf_password",
  INGEST_PDF_EMPTY: "interface.sources_cause_pdf_empty",
  INGEST_PLACE_INVALID: "interface.sources_cause_place",
  INGEST_PLACE_MISSING: "interface.sources_cause_place",
  INGEST_NAME_TOO_LONG: "interface.sources_cause_name_too_long",
  INGEST_TARGET_EXISTS: "interface.sources_cause_target_exists",
  INGEST_UPLOAD_INCOMPLETE: "interface.sources_cause_upload_incomplete",
  INGEST_NO_FRAGMENTS: "interface.sources_cause_fragments",
  INGEST_PAGES_OVERLAP: "interface.sources_cause_fragments",
  INGEST_MERGED_DIR_UNSET: "interface.sources_cause_merged_dir",
  INGEST_MERGED_DIR_MISSING: "interface.sources_cause_merged_dir",
  INGEST_DIGITS_LOST: "interface.sources_cause_digits_lost",
  INGEST_GPU_BUSY: "interface.sources_cause_gpu_busy",
  INGEST_ORCHESTRATOR_UNAVAILABLE: "interface.sources_cause_orchestrator",
  INGEST_ORCHESTRATOR_ERROR: "interface.sources_cause_orchestrator",
  INGEST_SERVER_STOP_FAILED: "interface.sources_cause_gpu_busy",
  INGEST_TRANSLATION_START_FAILED: "interface.sources_cause_translation",
  INGEST_TRANSLATION_EXITED: "interface.sources_cause_translation",
  INGEST_TRANSLATION_TIMEOUT: "interface.sources_cause_translation",
  INGEST_PROCESS_DIED: "interface.sources_cause_process_died",
} as const;
const causeText = (code: string | null) => tr(code !== null && code in CAUSES
  ? CAUSES[code as keyof typeof CAUSES] : "interface.sources_cause_other");
const MERGED_REASONS = {
  unset: "interface.sources_merged_reason_unset",
  missing: "interface.sources_merged_reason_missing",
  denied: "interface.sources_merged_reason_denied",
  blocked: "interface.sources_merged_reason_blocked",
  other: "interface.sources_merged_reason_other",
} as const;
const PUBLISHED = new Set(["published", "warnings"]);
const MEGABYTE = 1024 ** 2;

const number = (value: number) => value.toLocaleString(locale(), { maximumFractionDigits: 1 });
const pageList = (pages: number[]) => pages.join(", ");

function warningText(warning: SourceWarning): string {
  switch (warning.code) {
    case "pages_uncertain": return tr("interface.sources_warning_pages_uncertain", { pages: pageList(warning.pages) });
    case "pages_empty": return tr("interface.sources_warning_pages_empty", { pages: pageList(warning.pages) });
    case "pages_missing": return tr("interface.sources_warning_pages_missing", {
      pages: warning.ranges.map(([first, last]) => (first === last ? String(first) : `${first}-${last}`)).join(", "),
    });
    case "spreads_whole": return tr("interface.sources_warning_spreads_whole", { file: warning.file, pages: pageList(warning.pages) });
    case "page_count": return tr("interface.sources_warning_page_count", {
      file: warning.file, expected: warning.expected, found: warning.found,
    });
    case "english_left": return tr("interface.sources_warning_english_left", { count: warning.count });
    case "merged_pdf_kept": return tr("interface.sources_warning_merged_pdf_kept", { path: warning.path });
    case "merged_pdf_failed": return tr("interface.sources_warning_merged_pdf_failed", {
      folder: warning.folder, path: warning.path, reason: tr(MERGED_REASONS[warning.reason] ?? MERGED_REASONS.other),
    });
  }
}

// A step that counts nothing (the cleaning) shows a moving bar.
function Bar({ done, total }: { done: number; total: number }) {
  if (total <= 0) {
    return (
      <span className="learning-progress learning-progress-indeterminate" role="progressbar" aria-busy="true"><span /></span>
    );
  }
  const percent = Math.min(100, Math.round((done / total) * 100));
  return (
    <span className="learning-progress" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
      <span style={{ width: `${percent}%` }} />
    </span>
  );
}

// Still on its way from a browser, or complete and not handed over yet.
const isComing = (source: SourceView) => source.status === "uploading" || source.status === "uploaded";

// "Step 2/5 Text extraction": the step at work, or the one a waiting source comes to next. The upload
// is the first; a translation that may not be needed counts until the language is known.
function StepLine({ source, uploading }: { source: SourceView; uploading: boolean }) {
  const open = source.steps.findIndex(({ status }) => status !== "done");
  const index = open < 0 ? source.steps.length - 1 : open;
  const step = uploading ? "upload" : source.error?.step ?? source.step ?? source.steps[index]?.step ?? "upload";
  return (
    <span className="source-step">
      {tr("interface.learning_task_line", { task: uploading ? 1 : index + 2, tasks: source.steps.length + 1 })} {tr(STEPS[step])}
    </span>
  );
}

function Row({ source, batch, upload, busy, onShowErrors, onRetry, onDiscard }: {
  source: SourceView;
  batch: SourceBatch;
  upload: Upload | null;
  busy: boolean;
  onShowErrors: () => void;
  onRetry: (source: number) => void;
  onDiscard: (source: number) => void;
}) {
  const idle = batch.status === "failed" || batch.status === "stopped";
  // Its place in this page's upload; -1 when another page uploads it, or did.
  const slot = upload?.indexes.indexOf(source.index) ?? -1;
  const coming = isComing(source);
  const failedUpload = slot >= 0 && upload?.phase === "failed" && upload.error?.source === slot;
  const status = failedUpload ? "error" : source.status;
  const received = upload?.sent[slot] ?? source.received;
  const uploading = coming && received < source.size;
  const running = source.status === "running";
  const progress = [
    source.total > 0 ? tr("interface.sources_progress", {
      done: number(source.done), total: number(source.total),
      unit: tr(source.step === "translate" ? "interface.sources_unit_characters" : "interface.sources_unit_pages"),
    }) : null,
    source.stepEtaSeconds !== null ? tr("interface.sources_step_eta", { eta: formatEta(source.stepEtaSeconds) }) : null,
    source.etaSeconds !== null ? tr("interface.sources_source_eta", { eta: formatEta(source.etaSeconds) }) : null,
  ].filter(Boolean).join(" · ");
  return (
    <li className="source-row">
      <div className="source-head">
        <span className="source-name">{source.name}</span>
        {/* A source published with warnings says it over their list. */}
        {status !== "warnings" && <span className={`source-status source-status-${status}`}>{tr(STATUSES[status])}</span>}
      </div>
      <p className="source-target">{source.target}</p>
      {!PUBLISHED.has(source.status) && <StepLine source={source} uploading={uploading} />}
      {uploading && (
        <>
          <Bar done={received} total={source.size} />
          <span className="learning-phase">
            {tr("interface.sources_progress", {
              done: number(received / MEGABYTE), total: number(source.size / MEGABYTE), unit: tr("interface.sources_unit_megabytes"),
            })}
          </span>
        </>
      )}
      {running && (
        <>
          <Bar done={source.done} total={source.total} />
          <span className="learning-phase">{progress}</span>
        </>
      )}
      {source.warnings.length > 0 && (
        <details className="source-warnings" open={source.status === "warnings"}>
          <summary>
            {source.status !== "warnings" ? tr("interface.sources_warnings_count", { count: source.warnings.length })
              : source.warnings.length === 1 ? tr("interface.sources_published_warning")
                : tr("interface.sources_published_warnings", { count: source.warnings.length })}
          </summary>
          <ul>{source.warnings.map((warning) => <li key={JSON.stringify(warning)}>{warningText(warning)}</li>)}</ul>
        </details>
      )}
      {source.error && <p className="source-note-error">{causeText(source.error.code)}</p>}
      {(status === "error" || (status === "stopped" && idle) || (coming && slot < 0)) && (
        <div className="source-commands">
          {status === "error" && (
            <button type="button" className="secondary-button" onClick={onShowErrors}>{tr("interface.sources_details")}</button>
          )}
          {failedUpload && (
            <button type="button" className="secondary-button" onClick={resumeUpload}>{tr("interface.sources_retry")}</button>
          )}
          {coming && slot < 0 && (
            <button type="button" className="secondary-button" disabled={busy} onClick={() => onDiscard(source.index)}>
              {tr("interface.sources_discard")}
            </button>
          )}
          {!failedUpload && !coming && idle && (
            <>
              <button type="button" className="secondary-button" disabled={busy} onClick={() => onRetry(source.index)}>
                {tr("interface.sources_retry")}
              </button>
              <button type="button" className="secondary-button" disabled={busy} onClick={() => onDiscard(source.index)}>
                {tr("interface.sources_discard")}
              </button>
            </>
          )}
        </div>
      )}
    </li>
  );
}

// The time left of the whole batch: the processing's, or the upload's at the speed it has shown.
function totalTime(batch: SourceBatch, upload: Upload | null): string | null {
  if (batch.status === "uploading") {
    if (!upload?.bytesPerSecond) return null;
    const sent = upload.sent.reduce((sum, value) => sum + value, 0);
    return tr("interface.sources_total_eta", { eta: formatEta((upload.total - sent) / upload.bytesPerSecond) });
  }
  if (batch.status !== "running" || batch.shutdownSeconds !== null) return null;
  if (batch.etaSeconds === null) return tr("interface.sources_total_unknown");
  const eta = tr("interface.sources_total_eta", { eta: formatEta(batch.etaSeconds) });
  return batch.translationOpen ? tr("interface.sources_total_open", { eta }) : eta;
}

// 95 -> "1:35"
const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

// How much of the whole batch is done: of the upload first, of the processing afterwards.
function totalProgress(batch: SourceBatch, upload: Upload | null): number | null {
  if (batch.status !== "uploading") return batch.progress;
  const coming = batch.sources.filter(isComing);
  const size = coming.reduce((sum, source) => sum + source.size, 0);
  const received = coming.reduce((sum, source) => sum + (upload?.sent[upload.indexes.indexOf(source.index)] ?? source.received), 0);
  return size > 0 ? received / size : null;
}

// A batch that exists: its upload, its steps, its results. Discarding asks once more.
export function SourcesProgress({ batch, upload, busy, refusal, adding, onAdd, onShowErrors, onStop, onShutdown, onRetry, onDiscard }: {
  batch: SourceBatch;
  // This page's own upload of the batch; null when another page does it, or did.
  upload: Upload | null;
  busy: boolean;
  refusal: string | null;
  // The new documents being prepared; null leaves the button that opens them.
  adding: ReactNode;
  onAdd: () => void;
  onShowErrors: () => void;
  onStop: () => void;
  onShutdown: (wanted: boolean) => void;
  onRetry: (source: number | null) => void;
  onDiscard: (source: number | null) => void;
}) {
  const [asking, setAsking] = useState<{ kind: "discard"; source: number | null } | { kind: "stop" } | null>(null);
  const done = batch.sources.filter((source) => PUBLISHED.has(source.status)).length;
  const unfinished = batch.sources.length - done;
  const working = batch.status === "running" || batch.status === "stopping";
  const uploadFailed = upload?.phase === "failed";
  const stop = { kind: "stop", text: tr("interface.sources_stop") } as const;
  const resume = { kind: "play", text: tr("interface.sources_retry"), title: tr("interface.sources_retry_all") } as const;
  let command: SourcesCommand | null = null;
  const uploading = upload !== null && !uploadFailed;
  // Half a file cannot go on later, so a stop that meets an upload asks first.
  const askToStop = batch.sources.some(isComing) ? () => setAsking({ kind: "stop" }) : onStop;
  if (working) command = { ...stop, disabled: busy || batch.status === "stopping", onClick: askToStop };
  else if (uploadFailed) command = { ...resume, disabled: busy, onClick: resumeUpload };
  else if (batch.status === "uploading") command = { ...stop, disabled: busy, onClick: askToStop };
  else if (unfinished > 0) command = { ...resume, disabled: busy, onClick: () => onRetry(null) };
  const question = tr(asking?.kind === "stop" ? "interface.sources_stop_confirm" : "interface.sources_discard_confirm");
  // The ones at work come first, or in a long list they would be out of sight; the others keep their order.
  const running = batch.sources.filter((source) => source.status === "running");
  const shown = [...running, ...batch.sources.filter((source) => source.status !== "running")];
  const finished = batch.status === "finished";
  const total = [tr("interface.sources_total", { total: batch.sources.length, done }), totalTime(batch, upload)];
  return (
    <>
      <SourcesBar text={finished ? tr("interface.sources_last_batch") : total.filter(Boolean).join(" · ")}
        end={finished ? tr("interface.sources_done_of", { total: batch.sources.length, done }) : undefined}
        progress={finished ? null : totalProgress(batch, upload)} command={command}>
        {refusal && <p className="learning-alert" role="alert">{refusal}</p>}
        {asking && (
          <div className="learning-confirm" role="alertdialog" aria-label={question}>
            <p>{question}</p>
            <div className="learning-actions">
              <button type="button" className="study-cache-delete" disabled={busy}
                onClick={() => {
                  if (asking.kind === "stop") onStop();
                  else onDiscard(asking.source);
                  setAsking(null);
                }}>{tr(asking.kind === "stop" ? "interface.sources_stop_yes" : "interface.sources_confirm_yes")}</button>
              <button type="button" className="secondary-button" onClick={() => setAsking(null)}>
                {tr("interface.sources_confirm_no")}
              </button>
            </div>
          </div>
        )}
        {batch.shutdownSeconds !== null && (
          <p className="learning-alert" role="alert">{tr("interface.sources_shutdown_soon", { time: clock(batch.shutdownSeconds) })}</p>
        )}
        <div className="sources-options">
          {!adding && (
            <button type="button" className="secondary-button" onClick={onAdd}>
              <span aria-hidden="true">+</span> {tr("interface.sources_add")}
            </button>
          )}
          {!finished && (
            <label className="sources-shutdown">
              <input type="checkbox" checked={batch.shutdown} disabled={busy} onChange={(event) => onShutdown(event.target.checked)} />
              {tr("interface.sources_shutdown")}
            </label>
          )}
        </div>
      </SourcesBar>
      {adding}
      {batch.status === "stopping" && <p className="learning-info" role="status">{tr("interface.sources_stopping")}</p>}
      {batch.startingTranslation && (
        <p className="learning-info" role="status">{tr("interface.sources_starting_translation")}</p>
      )}
      {uploading ? <p className="learning-note">{tr("interface.sources_upload_note")}</p>
        : batch.status === "uploading" && !upload && <p className="learning-note">{tr("interface.sources_upload_elsewhere")}</p>}
      {working && !uploading && <p className="learning-note">{tr("interface.sources_background_note")}</p>}
      {done > 0 && !working && <p className="learning-info">{tr("interface.sources_reindex_note")}</p>}
      <ul className="source-list">
        {shown.map((source) => (
          <Row key={source.index} source={source} batch={batch} upload={upload} busy={busy}
            onShowErrors={onShowErrors} onRetry={onRetry} onDiscard={(index) => setAsking({ kind: "discard", source: index })} />
        ))}
      </ul>
      {upload?.phase === "failed" && upload.error?.source === null && (
        <div className="source-commands">
          <button type="button" className="secondary-button" onClick={onShowErrors}>{tr("interface.sources_details")}</button>
          <button type="button" className="secondary-button" onClick={resumeUpload}>{tr("interface.sources_retry")}</button>
        </div>
      )}
      {!asking && !working && unfinished > 0 && (batch.status !== "uploading" || uploadFailed) && (
        <div className="learning-actions">
          <button type="button" className="secondary-button" disabled={busy} onClick={() => setAsking({ kind: "discard", source: null })}>
            {tr("interface.sources_discard_all")}
          </button>
        </div>
      )}
    </>
  );
}
