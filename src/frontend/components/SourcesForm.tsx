import { type DragEvent, useId, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../api/client";
import type { SourceBatch, SourceLanguage } from "../api/types";
import {
  type DroppedSource, droppedSources, folderPages, pickedFiles, pickedFolder, safeName, sourceName, targetPath,
} from "../lib/sourceDrop";
import { clientReport, startUpload, useUpload } from "../lib/sourceUpload";
import { tr } from "../lib/texts";
import { SourcesBar, type SourcesCommand, SourcesCommandButton } from "./SourcesBar";

export const SOURCES_KEY = ["sources"];
// The folder whose sources every user sees (core/source_scope.py).
const SAFE_FOLDER = "Surse sigure";
const LANGUAGES = {
  auto: "interface.sources_language_auto",
  ro: "interface.sources_language_ro",
  en: "interface.sources_language_en",
} as const;

// A dropped source the admin has not sent yet.
export interface Draft {
  key: number;
  source: DroppedSource;
  location: string;
  subfolder: string;
  language: SourceLanguage;
  replace: boolean;
}

interface Note {
  text: string;
  blocking: boolean;
}

const isSafe = (folder: string) => folder === SAFE_FOLDER || folder.startsWith(`${SAFE_FOLDER}/`);
const rangeText = ([first, last]: [number, number]) => (first === last ? String(first) : `${first}-${last}`);

function megabytes(files: File[]): string {
  return `${(files.reduce((sum, file) => sum + file.size, 0) / 1024 ** 2).toFixed(1)} MB`;
}

// The corpus as the host reads it: the folders and the files of documents/ro.
interface Places {
  folders: string[];
  files: string[];
}

function draftTarget(draft: Draft): string | null {
  const name = sourceName(draft.source);
  return draft.location && name ? targetPath(draft.location, draft.subfolder.trim(), name) : null;
}

// What the admin should know about a row; a blocking note keeps "Process" closed.
function draftNotes(draft: Draft, drafts: Draft[], { files }: Places): { notes: Note[]; existing: string | null } {
  const notes: Note[] = [];
  const { source } = draft;
  if (source.kind === "folder") {
    const pages = folderPages(source.files);
    if (pages === null) notes.push({ text: tr("interface.sources_note_no_fragments"), blocking: true });
    else {
      if (pages.overlap) {
        notes.push({ text: tr("interface.sources_note_overlap", { first: pages.overlap[0], second: pages.overlap[1] }), blocking: true });
      }
      if (pages.missing.length > 0) {
        notes.push({ text: tr("interface.sources_note_missing", { ranges: pages.missing.map(rangeText).join(", ") }), blocking: false });
      }
    }
    if (source.ignored > 0) notes.push({ text: tr("interface.sources_note_ignored", { count: source.ignored }), blocking: false });
  }
  if (source.files.some((file) => file.size === 0)) notes.push({ text: tr("interface.sources_note_empty"), blocking: true });
  const subfolder = draft.subfolder.trim();
  if (subfolder && safeName(subfolder) !== subfolder) notes.push({ text: tr("interface.sources_note_subfolder"), blocking: true });
  const folded = draftTarget(draft)?.toLowerCase() ?? null;
  if (folded && drafts.some((other) => other.key !== draft.key && draftTarget(other)?.toLowerCase() === folded)) {
    notes.push({ text: tr("interface.sources_note_duplicate"), blocking: true });
  }
  const existing = files.find((path) => path.toLowerCase() === folded) ?? null;
  if (existing === null) {
    const fileName = `/${sourceName(source)}.pdf.md`.toLowerCase();
    const elsewhere = files.find((path) => path.toLowerCase().endsWith(fileName));
    if (elsewhere) {
      notes.push({ text: tr("interface.sources_note_elsewhere", { path: elsewhere.split("/").slice(0, -1).join("/") }), blocking: false });
    }
  }
  return { notes, existing };
}

// Whether a row can be processed: a place is chosen and nothing about it blocks.
function isReady(draft: Draft, drafts: Draft[], places: Places): boolean {
  const { notes, existing } = draftNotes(draft, drafts, places);
  return draftTarget(draft) !== null && !notes.some((note) => note.blocking) && (existing === null || draft.replace);
}

// The corpus folders as an indented tree; the one everyone sees says so.
function PlaceOptions({ folders }: { folders: string[] }) {
  return folders.map((folder) => {
    const parts = folder.split("/");
    const name = `${"   ".repeat(parts.length - 1)}${parts[parts.length - 1]}`;
    return (
      <option key={folder} value={folder}>
        {folder === SAFE_FOLDER ? tr("interface.sources_place_safe_mark", { folder: name }) : name}
      </option>
    );
  });
}

function DraftRow({ draft, drafts, places, disabled, onChange, onRemove }: {
  draft: Draft;
  drafts: Draft[];
  places: Places;
  disabled: boolean;
  onChange: (change: Partial<Draft>) => void;
  onRemove: () => void;
}) {
  const id = useId();
  const { source } = draft;
  const pages = source.kind === "folder" ? folderPages(source.files) : null;
  const { notes, existing } = draftNotes(draft, drafts, places);
  const target = draftTarget(draft);
  return (
    <li className="source-row">
      <div className="source-head">
        <span className="source-name">{source.name}</span>
        <span className="learning-note">
          {tr(source.kind === "pdf" ? "interface.sources_kind_pdf" : "interface.sources_kind_folder")} · {megabytes(source.files)}
          {pages && ` · ${tr("interface.sources_fragments", { count: source.files.length, first: pages.first, last: pages.last })}`}
        </span>
        <button type="button" className="learning-dialog-close" disabled={disabled}
          aria-label={tr("interface.sources_remove", { name: source.name })}
          title={tr("interface.sources_remove", { name: source.name })} onClick={onRemove}>×</button>
      </div>
      <div className="source-fields">
        <label htmlFor={`${id}-place`}>
          <span>{tr("interface.sources_column_place")}</span>
          <select id={`${id}-place`} value={draft.location} disabled={disabled}
            aria-label={tr("interface.sources_place_label", { name: source.name })}
            onChange={(event) => onChange({ location: event.target.value, replace: false })}>
            <option value="">{tr("interface.sources_place_choose")}</option>
            <PlaceOptions folders={places.folders} />
          </select>
        </label>
        <label htmlFor={`${id}-subfolder`}>
          <span>{tr("interface.sources_subfolder_label")}</span>
          <input id={`${id}-subfolder`} type="text" value={draft.subfolder} maxLength={200} disabled={disabled} autoComplete="off"
            onChange={(event) => onChange({ subfolder: event.target.value, replace: false })} />
        </label>
        <label htmlFor={`${id}-language`}>
          <span>{tr("interface.sources_column_language")}</span>
          <select id={`${id}-language`} value={draft.language} disabled={disabled}
            aria-label={tr("interface.sources_language_label", { name: source.name })}
            onChange={(event) => onChange({ language: event.target.value as SourceLanguage })}>
            {(Object.keys(LANGUAGES) as SourceLanguage[]).map((language) => (
              <option key={language} value={language}>{tr(LANGUAGES[language])}</option>
            ))}
          </select>
        </label>
      </div>
      {target && <p className="source-target"><span>{tr("interface.sources_column_result")}:</span> {target}</p>}
      {isSafe(draft.location) && <p className="source-safe">{tr("interface.sources_place_safe")}</p>}
      {(notes.length > 0 || existing) && (
        <ul className="source-notes" aria-label={tr("interface.sources_column_notes")}>
          {notes.map((note) => <li key={note.text} className={note.blocking ? "source-note-error" : undefined}>{note.text}</li>)}
          {existing && (
            <li className={draft.replace ? undefined : "source-note-error"}>
              {tr("interface.sources_note_exists")}
              <label className="source-replace">
                <input type="checkbox" checked={draft.replace} disabled={disabled}
                  onChange={(event) => onChange({ replace: event.target.checked })} />
                {tr("interface.sources_note_replace")}
              </label>
            </li>
          )}
        </ul>
      )}
    </li>
  );
}

let nextKey = 1;

// New rows take the place of the last row; with no rows, that of the last one sent, also after a reload.
const PLACE_KEY = "sources-last-place";
type Place = Pick<Draft, "location" | "subfolder">;

function sentPlace(): Place {
  try {
    const saved = JSON.parse(localStorage.getItem(PLACE_KEY) ?? "null") as Partial<Place> | null;
    if (typeof saved?.location === "string" && typeof saved.subfolder === "string") {
      return { location: saved.location, subfolder: saved.subfolder };
    }
  } catch {
    // A browser that refuses storage starts from the default folder.
  }
  return { location: SAFE_FOLDER, subfolder: "" };
}

function rememberPlace({ location, subfolder }: Place) {
  try {
    localStorage.setItem(PLACE_KEY, JSON.stringify({ location, subfolder }));
  } catch {
    // A browser that refuses storage forgets the place at a reload.
  }
}

export interface NewSources {
  // A file is being dragged over the card, or a dropped folder is being read.
  over: boolean;
  reading: boolean;
  ignored: string[];
  add: (dropped: { sources: DroppedSource[]; ignored: string[] }) => void;
  // For the whole card: a file may be dropped anywhere in it.
  onDragOver: (event: DragEvent) => void;
  onDragLeave: (event: DragEvent) => void;
  onDrop: (event: DragEvent) => void;
}

// What the admin drops or picks, as new rows.
export function useNewSources(
  setDrafts: (update: (drafts: Draft[]) => Draft[]) => void,
  repoDir: string | null,
  onFailure: (text: string) => void,
): NewSources {
  const [over, setOver] = useState(false);
  const [reading, setReading] = useState(false);
  const [ignored, setIgnored] = useState<string[]>([]);
  // Between "Process" and the server's answer the rows are the ones being sent.
  const sending = useUpload()?.phase === "creating";
  const add = (dropped: { sources: DroppedSource[]; ignored: string[] }) => {
    setDrafts((current) => {
      const last = current[current.length - 1];
      const { location, subfolder } = last ?? sentPlace();
      return [...current, ...dropped.sources.map((source): Draft => ({
        key: nextKey++, source, location, subfolder, language: "auto", replace: false,
      }))];
    });
    setIgnored(dropped.ignored);
  };
  const drop = async (transfer: DataTransfer) => {
    setReading(true);
    try {
      add(await droppedSources(transfer));
    } catch (error) {
      onFailure(clientReport(error, { step: "upload", repoDir }));
    } finally {
      setReading(false);
    }
  };
  return {
    over, reading, ignored, add,
    // Without this a file dropped in the card would open in the browser instead of the page.
    onDragOver: (event) => {
      event.preventDefault();
      setOver(!sending);
    },
    onDragLeave: (event) => {
      if (!(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget))) setOver(false);
    },
    onDrop: (event) => {
      event.preventDefault();
      setOver(false);
      if (!sending) void drop(event.dataTransfer);
    },
  };
}

// The drop area and the rows to fill in; nothing is uploaded before "Process". Beside a batch it is
// the section of the new documents, which join that batch.
export function SourcesForm({ batch, drafts, setDrafts, incoming, repoDir, onFailure, onClose }: {
  batch: SourceBatch | null;
  drafts: Draft[];
  setDrafts: (update: (drafts: Draft[]) => Draft[]) => void;
  incoming: NewSources;
  repoDir: string | null;
  onFailure: (text: string) => void;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const filesRef = useRef<HTMLInputElement>(null);
  const folderRef = useRef<HTMLInputElement>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const upload = useUpload();
  const places = useQuery({
    queryKey: ["source-places"],
    queryFn: ({ signal }) => api.getSources(true, signal),
    gcTime: 0,
    retry: false,
  });
  const known: Places = { folders: places.data?.folders ?? [], files: places.data?.files ?? [] };
  const busy = upload?.phase === "creating";
  const { over, reading, ignored, add } = incoming;

  const process = async () => {
    setRefusal(null);
    const items = drafts.map(({ source, location, subfolder, language, replace }) => ({
      source: {
        kind: source.kind, name: source.name, location, subfolder: subfolder.trim(), language, replace,
        files: source.files.map((file) => ({ name: file.name, size: file.size })),
      },
      files: source.files,
    }));
    try {
      await startUpload(items, {
        // A batch with everything published only shows its results: a new one takes its place.
        target: batch === null || batch.status === "finished" ? null : batch.id,
        repoDir,
        onState: (state) => client.setQueryData(SOURCES_KEY, state),
        // The batch holds them from now on: its rows replace these.
        onStored: () => {
          rememberPlace(drafts[drafts.length - 1]);
          setDrafts(() => []);
          onClose();
        },
      });
    } catch (error) {
      setRefusal(error instanceof ApiError && error.code ? error.message : tr("interface.sources_command_failed"));
      // A row the server refuses is the admin's to correct; anything else is a failure to hand over.
      if (!(error instanceof ApiError) || error.status >= 500) onFailure(clientReport(error, { step: "upload", repoDir }));
      void places.refetch();
    }
  };
  const command: SourcesCommand = {
    kind: "play", text: tr("interface.sources_process"), onClick: () => void process(),
    // One upload at a time; the rows can be prepared meanwhile.
    disabled: upload !== null || drafts.length === 0 || !places.data?.agentAvailable
      || batch?.status === "stopping" || !drafts.every((draft) => isReady(draft, drafts, known)),
  };
  const alert = refusal && <p className="learning-alert" role="alert">{refusal}</p>;
  const content = (
    <>
      <div className={`source-drop${over ? " source-drop-over" : ""}`}>
        <p>{tr(reading ? "interface.sources_reading" : "interface.sources_drop")}</p>
        <div className="source-pick">
          <button type="button" className="secondary-button" disabled={busy} onClick={() => filesRef.current?.click()}>
            {tr("interface.sources_pick_files")}
          </button>
          <button type="button" className="secondary-button" disabled={busy} onClick={() => folderRef.current?.click()}>
            {tr("interface.sources_pick_folder")}
          </button>
        </div>
        <input ref={filesRef} type="file" accept="application/pdf,.pdf" multiple hidden tabIndex={-1}
          aria-label={tr("interface.sources_pick_files")}
          onChange={(event) => {
            add(pickedFiles([...(event.target.files ?? [])]));
            event.target.value = "";
          }} />
        {/* The attribute has no React type; without it the picker offers files, not folders. */}
        <input ref={folderRef} type="file" hidden tabIndex={-1} {...{ webkitdirectory: "" }}
          aria-label={tr("interface.sources_pick_folder")}
          onChange={(event) => {
            add({ sources: pickedFolder([...(event.target.files ?? [])]), ignored: [] });
            event.target.value = "";
          }} />
      </div>
      {ignored.length > 0 && (
        <p className="learning-alert" role="status">{tr("interface.sources_ignored_dropped", { names: ignored.join(", ") })}</p>
      )}
      {places.data && !places.data.agentAvailable && (
        <p className="learning-alert" role="alert">{tr("interface.sources_agent_unavailable")}</p>
      )}
      {places.isError && (
        <p className="learning-alert" role="alert">
          {places.error instanceof ApiError && places.error.code ? places.error.message : tr("interface.sources_state_failed")}
        </p>
      )}
      {drafts.length > 0 && (
        <ul className="source-list">
          {drafts.map((draft) => (
            <DraftRow key={draft.key} draft={draft} drafts={drafts} places={known} disabled={busy}
              onChange={(change) => setDrafts((current) => current.map((item) => (item.key === draft.key ? { ...item, ...change } : item)))}
              onRemove={() => setDrafts((current) => current.filter((item) => item.key !== draft.key))} />
          ))}
        </ul>
      )}
    </>
  );
  if (batch === null) {
    return (
      <>
        <SourcesBar text={tr("interface.sources_total", { total: drafts.length, done: 0 })} command={busy
          // Until the server has the batch there is nothing to stop yet.
          ? { kind: "stop", text: tr("interface.sources_stop"), disabled: true, onClick: () => undefined } : command}>
          {alert}
        </SourcesBar>
        <p className="learning-note">{tr("interface.sources_intro")}</p>
        {content}
      </>
    );
  }
  // Beside a finished batch's results the drop area is always there, alone until something is in it.
  if (batch.status === "finished" && drafts.length === 0) return <div className="sources-next">{alert}{content}</div>;
  return (
    <section className="sources-new" aria-label={tr("interface.sources_added", { count: drafts.length })}>
      <div className="source-total">
        <strong>{tr("interface.sources_added", { count: drafts.length })}</strong>
        <div className="sources-new-commands">
          <SourcesCommandButton command={command} />
          {drafts.length === 0 && (
            <button type="button" className="learning-dialog-close" aria-label={tr("interface.sources_close")}
              title={tr("interface.sources_close")} onClick={onClose}>×</button>
          )}
        </div>
      </div>
      {alert}
      {content}
    </section>
  );
}
