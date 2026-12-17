// What the administrator dropped or picked, as rows of the administration page's sources card. The rules mirror
// backend/core/ingestion.py, which checks everything again before anything is uploaded.

export interface DroppedSource {
  kind: "pdf" | "folder";
  // The name as dropped: the PDF's with its extension, or the folder's.
  name: string;
  files: File[];
  // PDFs and other files of a folder whose name is not pagX-Y.pdf.
  ignored: number;
}

export interface FolderPages {
  first: number;
  last: number;
  missing: [number, number][];
  overlap: [string, string] | null;
}

const PART = /^pag(\d+)-(\d+)\.pdf$/i;
// eslint-disable-next-line no-control-regex
const FORBIDDEN = /[<>:"/\\|?*\u0000-\u001f]/g;
const RESERVED = /^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$/i;

const isPdf = (name: string) => name.toLowerCase().endsWith(".pdf");

function isPart(name: string): boolean {
  const match = PART.exec(name);
  return match !== null && Number(match[1]) >= 1 && Number(match[1]) <= Number(match[2]);
}

export function safeName(name: string): string {
  const cleaned = name.normalize("NFC").replace(FORBIDDEN, "_").trim().replace(/[. ]+$/, "");
  return RESERVED.test(cleaned) ? `_${cleaned}` : cleaned;
}

export function sourceName(source: Pick<DroppedSource, "kind" | "name">): string {
  return safeName(source.kind === "pdf" && isPdf(source.name) ? source.name.slice(0, -4) : source.name);
}

export function targetPath(location: string, subfolder: string, name: string): string {
  return [location, subfolder, name, `${name}.pdf.md`].filter(Boolean).join("/");
}

// The book pages of a scanned folder: null when it has no fragment at all.
export function folderPages(files: File[]): FolderPages | null {
  const parts = files
    .map((file) => ({ name: file.name, match: PART.exec(file.name) }))
    .filter((part): part is { name: string; match: RegExpExecArray } => part.match !== null)
    .map((part) => ({ name: part.name, first: Number(part.match[1]), last: Number(part.match[2]) }))
    .sort((a, b) => a.first - b.first || a.last - b.last);
  if (parts.length === 0) return null;
  const pages: FolderPages = { first: parts[0].first, last: parts[parts.length - 1].last, missing: [], overlap: null };
  parts.slice(1).forEach((part, index) => {
    const previous = parts[index];
    if (part.first > previous.last + 1) pages.missing.push([previous.last + 1, part.first - 1]);
    else if (part.first <= previous.last && pages.overlap === null) pages.overlap = [previous.name, part.name];
  });
  return pages;
}

function folderSource(name: string, files: File[]): DroppedSource {
  const kept = files.filter((file) => isPart(file.name));
  return { kind: "folder", name, files: kept, ignored: files.length - kept.length };
}

// The PDFs picked one by one; the other files are only named to the admin.
export function pickedFiles(files: File[]): { sources: DroppedSource[]; ignored: string[] } {
  return {
    sources: files.filter((file) => isPdf(file.name))
      .map((file) => ({ kind: "pdf" as const, name: file.name, files: [file], ignored: 0 })),
    ignored: files.filter((file) => !isPdf(file.name)).map((file) => file.name),
  };
}

// A folder picked with the browser's dialog: only the files directly in it, not in its subfolders.
export function pickedFolder(files: File[]): DroppedSource[] {
  const folders = new Map<string, File[]>();
  for (const file of files) {
    const path = file.webkitRelativePath.split("/");
    if (path.length < 2) continue;
    const inside = folders.get(path[0]) ?? [];
    if (path.length === 2) inside.push(file);
    folders.set(path[0], inside);
  }
  return [...folders].map(([name, inside]) => folderSource(name, inside));
}

const fileOf = (entry: FileSystemFileEntry) => new Promise<File>((resolve, reject) => entry.file(resolve, reject));

// readEntries hands out at most 100 entries a call, until an empty list.
async function filesIn(folder: FileSystemDirectoryEntry): Promise<File[]> {
  const reader = folder.createReader();
  const files: File[] = [];
  for (;;) {
    const entries = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
    if (entries.length === 0) return files;
    for (const entry of entries) {
      if (entry.isFile) files.push(await fileOf(entry as FileSystemFileEntry));
    }
  }
}

// The entries must be taken before the first await: the browser empties the drop after its event.
export async function droppedSources(transfer: DataTransfer): Promise<{ sources: DroppedSource[]; ignored: string[] }> {
  const dropped = [...transfer.items].filter((item) => item.kind === "file")
    .map((item) => ({ entry: item.webkitGetAsEntry(), file: item.getAsFile() }));
  const sources: DroppedSource[] = [];
  // Something dropped from another program may have no entry, only a file.
  const files = dropped.filter(({ entry }) => entry === null).map(({ file }) => file).filter((file) => file !== null);
  for (const { entry } of dropped) {
    if (entry === null) continue;
    if (entry.isDirectory) sources.push(folderSource(entry.name, await filesIn(entry as FileSystemDirectoryEntry)));
    else files.push(await fileOf(entry as FileSystemFileEntry));
  }
  const picked = pickedFiles(files);
  return { sources: [...sources, ...picked.sources], ignored: picked.ignored };
}
