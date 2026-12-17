import { useSyncExternalStore } from "react";
import { api, ApiError } from "../api/client";
import type { NewSource, SourcesState } from "../api/types";
import { tr } from "./texts";

// The upload of a batch lives outside the components, so a card that leaves the page does not stop it. The
// files are sent one after another, in pieces; a lost piece is sent again from the same offset.

export const CHUNK_BYTES = 8 * 1024 * 1024; // keep equal to CHUNK_BYTES in backend/core/ingestion.py
const RETRY_PAUSES_MS = [1000, 2000, 5000, 10000, 20000];

export interface UploadItem {
  source: NewSource;
  files: File[];
}

export interface UploadError {
  id: string;
  source: number | null;
  name: string | null;
  text: string;
}

export interface Upload {
  phase: "creating" | "uploading" | "starting" | "failed";
  batchId: string | null;
  // The numbers the batch gave these sources; `sent` follows the same order.
  indexes: number[];
  sent: number[];
  total: number;
  bytesPerSecond: number | null;
  error: UploadError | null;
}

interface Job {
  items: UploadItem[];
  // The batch they are added to; null for a new one.
  target: string | null;
  // How much of each file the server has confirmed.
  offsets: number[][];
  controller: AbortController;
  repoDir: string | null;
  onState: (state: SourcesState) => void;
  onStored: () => void;
}

let upload: Upload | null = null;
let job: Job | null = null;
const listeners = new Set<() => void>();

function set(next: Upload | null): void {
  upload = next;
  listeners.forEach((listener) => listener());
}

const warnBeforeLeaving = (event: BeforeUnloadEvent) => event.preventDefault();

export function useUpload(): Upload | null {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    () => upload,
  );
}

const pause = (milliseconds: number, signal: AbortSignal) => new Promise<void>((resolve, reject) => {
  const timer = setTimeout(resolve, milliseconds);
  signal.addEventListener("abort", () => { clearTimeout(timer); reject(signal.reason); }, { once: true });
});

// A refusal of the request itself stays one however often it is sent again.
function isFinal(error: unknown): boolean {
  return error instanceof ApiError && [400, 403, 404, 413, 422].includes(error.status)
    && error.code !== "CSRF_FAILED" && error.code !== undefined;
}

// The text for an AI agent (plan 5.6), for what only the browser saw: an upload or a start that failed.
export function clientReport(
  failure: unknown,
  about: { step: "upload" | "start"; repoDir: string | null; item?: UploadItem; progress?: string },
): string {
  const error = failure instanceof ApiError ? failure : null;
  const line = (label: string, value: string | number | null | undefined) => (value === null || value === undefined || value === "" ? [] : [`- ${label}: ${value}`]);
  const source = about.item?.source;
  const name = source?.name ?? "";
  return [
    `# ${source ? tr("interface.sources_report_title", { name }) : tr("interface.sources_error_window_title")}`,
    "",
    tr("interface.sources_report_context", { repo: about.repoDir ?? "medicina-naturista" }),
    ...(source ? [
      "", `## ${tr("interface.sources_report_source")}`, "",
      ...line(tr("interface.sources_report_name"), name),
      ...line(tr("interface.sources_report_kind"), tr(source.kind === "pdf" ? "interface.sources_kind_pdf" : "interface.sources_kind_folder")),
      ...line(tr("interface.sources_report_files"), source.files.length),
      ...line(tr("interface.sources_report_size"), `${(source.files.reduce((sum, file) => sum + file.size, 0) / 1024 ** 2).toFixed(1)} MB`),
      ...line(tr("interface.sources_report_language"), source.language),
      ...line(tr("interface.sources_report_target"), `documents/ro/${[source.location, source.subfolder].filter(Boolean).join("/")}`),
    ] : []),
    "", `## ${tr("interface.sources_report_failure")}`, "",
    ...line(tr("interface.sources_report_step"), tr(about.step === "upload" ? "interface.sources_step_upload" : "interface.sources_step_start")),
    ...line(tr("interface.sources_report_script"), about.step === "upload" ? "src/frontend/lib/sourceUpload.ts, src/backend/ai/ingestion_control.py" : "src/backend/ai/ingestion_control.py, src/scripts/llm_host_agent.py"),
    ...line(tr("interface.sources_report_progress"), about.progress),
    ...line(tr("interface.sources_report_time"), new Date().toISOString()),
    "", `## ${tr("interface.sources_report_error")}`, "",
    ...line(tr("interface.sources_report_code"), error?.code),
    ...line(tr("interface.sources_report_type"), failure instanceof Error ? failure.name : typeof failure),
    ...line(tr("interface.sources_report_status"), error?.status),
    ...line(tr("interface.sources_report_message"), failure instanceof Error ? failure.message : String(failure)),
    "",
  ].join("\n");
}

async function sendFiles(current: Job, batchId: string): Promise<void> {
  const { signal } = current.controller;
  let token = await api.ownerCsrfToken();
  const started = performance.now();
  let sentNow = 0;
  for (const [index, item] of current.items.entries()) {
    for (const [number, file] of item.files.entries()) {
      while (current.offsets[index][number] < file.size) {
        const offset = current.offsets[index][number];
        const piece = file.slice(offset, offset + CHUNK_BYTES);
        for (let attempt = 0; ; attempt += 1) {
          try {
            await api.sendSourcePiece(batchId, upload?.indexes[index] ?? index, number, offset, piece, token, signal);
            break;
          } catch (error) {
            if (signal.aborted || isFinal(error) || attempt >= RETRY_PAUSES_MS.length) {
              throw Object.assign(error instanceof Error ? error : new Error(String(error)), { source: index, offset });
            }
            await pause(RETRY_PAUSES_MS[attempt], signal);
            // Another window of the administrator may have replaced the token's cookie meanwhile.
            if (error instanceof ApiError && error.code === "CSRF_FAILED") token = await api.ownerCsrfToken();
          }
        }
        current.offsets[index][number] = offset + piece.size;
        sentNow += piece.size;
        const seconds = (performance.now() - started) / 1000;
        if (upload) {
          set({
            ...upload,
            sent: current.offsets.map((offsets) => offsets.reduce((sum, value) => sum + value, 0)),
            bytesPerSecond: seconds >= 2 ? sentNow / seconds : upload.bytesPerSecond,
          });
        }
      }
    }
  }
}

async function run(current: Job): Promise<void> {
  window.addEventListener("beforeunload", warnBeforeLeaving);
  try {
    if (upload?.batchId == null) {
      const sources = current.items.map((item) => item.source);
      const state = await (current.target === null ? api.createSourceBatch(sources) : api.addSources(current.target, sources));
      current.onState(state);
      current.onStored();
      if (!state.batch || !upload) return;
      // The new ones are always the last of the batch.
      const indexes = state.batch.sources.slice(-sources.length).map((source) => source.index);
      set({ ...upload, batchId: state.batch.id, indexes, phase: "uploading" });
    }
    const batchId = upload?.batchId;
    if (!batchId || !upload) return;
    const { indexes } = upload;
    set({ ...upload, phase: "uploading", error: null });
    await sendFiles(current, batchId);
    if (upload) set({ ...upload, phase: "starting" });
    current.onState(await api.startSources(batchId, indexes));
    job = null;
    set(null);
  } catch (error) {
    if (current.controller.signal.aborted) return;
    // Refused before anything was stored: the rows stay in the card, with the server's reason.
    if (upload === null || upload.batchId === null) {
      job = null;
      set(null);
      throw error;
    }
    const index = (error as { source?: number }).source ?? null;
    const item = index === null ? undefined : current.items[index];
    const sent = index === null ? 0 : current.offsets[index].reduce((sum, value) => sum + value, 0);
    const size = item?.files.reduce((sum, file) => sum + file.size, 0) ?? 0;
    const megabytes = (bytes: number) => (bytes / 1024 ** 2).toFixed(1);
    set({
      ...upload,
      phase: "failed",
      error: {
        id: `${upload.batchId}:upload:${Date.now()}`,
        source: index,
        name: item?.source.name ?? null,
        text: clientReport(error, {
          step: index === null ? "start" : "upload", repoDir: current.repoDir, item,
          progress: item ? `${megabytes(sent)} / ${megabytes(size)} MB` : undefined,
        }),
      },
    });
  } finally {
    window.removeEventListener("beforeunload", warnBeforeLeaving);
  }
}

// Rejects only when the batch was refused before any upload; a later failure is in the store.
export function startUpload(
  items: UploadItem[],
  { target, repoDir, onState, onStored }: Pick<Job, "target" | "repoDir" | "onState" | "onStored">,
): Promise<void> {
  const total = items.reduce((sum, item) => sum + item.files.reduce((inner, file) => inner + file.size, 0), 0);
  job = { items, offsets: items.map((item) => item.files.map(() => 0)), controller: new AbortController(), target, repoDir, onState, onStored };
  set({ phase: "creating", batchId: null, indexes: [], sent: items.map(() => 0), total, bytesPerSecond: null, error: null });
  return run(job);
}

export function resumeUpload(): void {
  if (job && upload?.phase === "failed") void run(job);
}

// The caller then stops or discards the batch on the server.
export function abandonUpload(): void {
  job?.controller.abort(new DOMException("Upload abandoned", "AbortError"));
  job = null;
  set(null);
}
