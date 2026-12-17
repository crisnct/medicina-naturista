"""Rules of the source ingestion (plan 2026-12-14): names and places, a batch's state, the time left.

Pure, and shared by the web app (which admits and shows a batch) and scripts.ingest_sources on the
host (which processes it). A batch is a folder of var/ingest: batch.json belongs to the app,
state.json to the host process, and neither writes the other's file.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Literal, NotRequired, TypedDict

Step = Literal["upload", "verify", "merge", "extract", "clean", "translate", "final_clean"]
SourceKind = Literal["pdf", "folder"]
ChosenLanguage = Literal["auto", "ro", "en"]
# What the host process records of a source; the app's view adds the states before and around it.
WorkStatus = Literal["waiting", "running", "published", "error", "stopped"]
SourceStatus = Literal[
    "uploading", "uploaded", "waiting", "running", "published", "warnings", "error", "stopped"
]
BatchStatus = Literal["uploading", "running", "stopping", "finished", "failed", "stopped"]
StepStatus = Literal["done", "running", "pending", "maybe"]

BATCH_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")
# One request carries at most this much of a file; a lost piece is sent again.
CHUNK_BYTES = 8 * 1024 * 1024
# Of one request; a batch takes more while it runs, so its sources are numbered further.
MAX_SOURCES = 50
MAX_SOURCE_INDEX = 9999
# How many sources are read at the same time, each in a process of its own; only one of them scanned.
READERS = 2
MAX_FILES = 1000
# What Windows allows for one folder or file name. The whole path has no limit of its own: the name of
# a source is never shortened, and a place is never refused for its length (the user's rule).
MAX_NAME_CHARS = 255
# The disk must hold the batch twice (the copy and the merged PDF) and keep this much free.
DISK_RESERVE_BYTES = 2 * 1024**3
# A batch nobody started is removed after this long; a failed one stays until the admin decides.
ABANDONED_SECONDS = 24 * 3600
# The host process writes its state every few seconds; older than this, it is not trusted to be
# alive when the host agent cannot be asked.
HEARTBEAT_SECONDS = 120.0

_PART = re.compile(r"pag(\d+)-(\d+)\.pdf", re.IGNORECASE)
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", re.IGNORECASE)


# ---- Names and places ----


# The name of the dropped PDF or folder as a Windows file name: only what Windows refuses changes
# (decision M8); empty when nothing is left of it.
def safe_name(name: str) -> str:
    cleaned = _FORBIDDEN.sub("_", unicodedata.normalize("NFC", name)).strip().rstrip(". ")
    return f"_{cleaned}" if _RESERVED.fullmatch(cleaned) else cleaned


# The name a dropped source gives its folder and file: a PDF's without its extension.
def source_name(kind: SourceKind, dropped: str) -> str:
    if kind == "pdf" and dropped.lower().endswith(".pdf"):
        dropped = dropped[:-4]
    return safe_name(dropped)


def fits_windows(name: str) -> bool:
    """Whether the folder and, longer, the file named after the source are names Windows accepts."""
    return len(f"{name}.pdf.md".encode("utf-16-le")) // 2 <= MAX_NAME_CHARS


def valid_folder(path: str) -> bool:
    """Whether `path` is a plain relative folder path, every component a legal Windows name."""
    return bool(path) and all(part and safe_name(part) == part for part in path.split("/"))


# <location>/<new subfolder>/<name>/<name>.pdf.md, relative to documents/ro.
def target_path(location: str, subfolder: str, name: str) -> str:
    return PurePosixPath(location, subfolder, name, f"{name}.pdf.md").as_posix()


def find_existing(target: str, files: Iterable[str]) -> str | None:
    """The corpus file Windows would treat as `target` (letter case aside), as it is written now."""
    wanted = target.casefold()
    return next((path for path in files if path.casefold() == wanted), None)


@dataclass(frozen=True)
class FolderParts:
    """The pagX-Y.pdf fragments of a scanned book, in page order, by their index in the folder."""

    parts: tuple[tuple[int, int, int], ...]  # first page, last page, index of the file
    missing: tuple[tuple[int, int], ...]
    overlapping: tuple[tuple[str, str], ...]


# The rules of scripts.merge_book_pdfs, for the refusal before anything is uploaded.
def folder_parts(names: Sequence[str]) -> FolderParts:
    parts = sorted(
        (int(match[1]), int(match[2]), index)
        for index, name in enumerate(names)
        if (match := _PART.fullmatch(name)) and 1 <= int(match[1]) <= int(match[2])
    )
    missing = []
    overlapping = []
    for previous, current in zip(parts, parts[1:]):
        if current[0] > previous[1] + 1:
            missing.append((previous[1] + 1, current[0] - 1))
        elif current[0] <= previous[1]:
            overlapping.append((names[previous[2]], names[current[2]]))
    return FolderParts(tuple(parts), tuple(missing), tuple(overlapping))


# ---- The batch's two files ----


class BatchFile(TypedDict):
    name: str
    size: int


class BatchSource(TypedDict):
    index: int
    kind: SourceKind
    # As dropped, for the admin; `name` is what the folder and the file are called.
    dropped: str
    name: str
    location: str
    subfolder: str
    language: ChosenLanguage
    replace: bool
    files: list[BatchFile]
    # The admin gave it up: it is neither shown nor processed.
    gone: bool
    # Its files are still coming from the browser; only a complete source enters `run`.
    uploading: NotRequired[bool]


class Batch(TypedDict):
    """batch.json, written by the web app only."""

    id: str
    createdUtc: str
    # The interface language of the admin who started it: the error report is written in it.
    language: str
    # 0 before the first start; the host process repeats it in its state, so a state left by an
    # earlier attempt is recognized.
    attempt: int
    # The sources the current attempt works on; the process takes those added while it runs.
    run: list[int]
    sources: list[BatchSource]
    # When the admin asked for the computer to be shut down at the end; None once taken back.
    shutdownAsked: NotRequired[float | None]


class SourceError(TypedDict):
    # Tells one failure from the next, so the window opens by itself once for each.
    id: str
    code: str | None
    type: str
    message: str
    step: str
    timeUtc: str


class WorkState(TypedDict):
    status: WorkStatus
    step: Step | None
    done: int
    total: int
    # Seconds the running step has worked, as of the state's `updated`.
    elapsed: float
    # `done` and `elapsed` when the step finished its first unit: what came before is the start of
    # PaddleOCR (about 35 s), which says nothing about the speed.
    firstDone: int
    firstElapsed: float
    finished: list[Step]
    pages: int | None
    scannedPages: int | None
    characters: int | None
    # Characters of the English paragraphs, once the language is known.
    englishCharacters: int | None
    language: Literal["ro", "en"] | None
    # Per step, so a repeated step replaces its own: {"code": ..., and the text's parameters}.
    warnings: dict[str, list[dict[str, Any]]]
    error: SourceError | None


class BatchState(TypedDict):
    """state.json, written by the host process only."""

    batch: str
    attempt: int
    updated: float
    finished: bool
    # The process started vllm-translate and has not stopped it yet: after a crash it is ours.
    translateStarted: bool
    sources: dict[str, WorkState]
    # The moment the computer will be shut down, while it can still be prevented.
    shutdownAt: NotRequired[float | None]
    # The last shutdown made here: a request older than it is used up, also after the restart.
    shutdownDone: NotRequired[float | None]


def shutdown_wanted(batch: Batch, state: BatchState | None) -> bool:
    """Whether the computer is to be shut down when everything is finished."""
    asked = batch.get("shutdownAsked")
    done = state.get("shutdownDone") if state is not None else None
    return asked is not None and (done is None or done < asked)


def new_work_state() -> WorkState:
    return {
        "status": "waiting",
        "step": None,
        "done": 0,
        "total": 0,
        "elapsed": 0.0,
        "firstDone": 0,
        "firstElapsed": 0.0,
        "finished": [],
        "pages": None,
        "scannedPages": None,
        "characters": None,
        "englishCharacters": None,
        "language": None,
        "warnings": {},
        "error": None,
    }


# ---- The host agent's answer ----


@dataclass(frozen=True)
class IngestJobs:
    """The host agent's ingestion process: the batch it works on and how the last one ended."""

    batch: str | None
    active: bool
    stopping: bool
    last: Mapping[str, Any] | None
    repo_dir: str | None

    # The reply is checked field by field; anything malformed counts as no job.
    @classmethod
    def from_agent(cls, reply: Mapping[str, Any]) -> IngestJobs:
        batch, last = reply.get("batch"), reply.get("last")
        repo_dir = reply.get("repoDir")
        return cls(
            batch if isinstance(batch, str) and BATCH_ID.fullmatch(batch) else None,
            reply.get("active") is True,
            reply.get("stopping") is True,
            last if isinstance(last, dict) else None,
            repo_dir if isinstance(repo_dir, str) else None,
        )


# ---- The time left ----

# Seconds per unit before anything was measured on this machine (plan 2026-12-14, F0): the start of
# PaddleOCR, a page merged (straightened and turned), a scanned page read by PaddleOCR, a digital
# page, the start of the translation server, a character translated; a cleaning has a fixed part (the
# dictionaries and the corpus counted once per language) and one per character.
DEFAULT_SPEEDS: Mapping[str, float] = {
    "ocr_start": 35.0,
    "merge_page": 0.4,
    "scanned_page": 1.8,
    "digital_page": 0.1,
    "translate_start": 70.0,
    "translate_character": 1 / 275,
    "clean_fixed": 18.0,
    "clean_character": 1 / 100_000,
}
# A finished step counts half of the remembered speed, so a change of the machine shows soon.
SPEED_SMOOTHING = 0.5
# A step's own speed is used once it has worked this long since its first unit.
MIN_MEASURED_SECONDS = 10.0
# Characters of a book page, until the extraction counted them.
_PAGE_CHARACTERS = 1700


def merged_speeds(stored: Mapping[str, Any] | None) -> dict[str, float]:
    """The default speeds with the remembered ones over them; anything implausible is ignored."""
    speeds = dict(DEFAULT_SPEEDS)
    for name, value in (stored or {}).items():
        if (
            name in speeds
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 < value < 3600
        ):
            speeds[name] = float(value)
    return speeds


# The steps of a source in order; a translation that is not certain yet is left out of the list and
# reported by `translation_open`.
def source_steps(source: BatchSource, language: str | None) -> tuple[Step, ...]:
    steps: list[Step] = ["merge"] if source["kind"] == "folder" else []
    steps += ["extract", "clean"]
    if (language or source["language"]) == "en":
        steps += ["translate", "final_clean"]
    return tuple(steps)


def is_scanned(source: BatchSource, work: WorkState) -> bool:
    """Whether reading the source is PaddleOCR's work; unknown pages count as a text layer."""
    return source["kind"] == "folder" or bool(work["scannedPages"])


def translation_open(source: BatchSource, language: str | None) -> bool:
    return language is None and source["language"] == "auto"


def step_seconds(step: Step, work: WorkState, speeds: Mapping[str, float]) -> float | None:
    """How long a whole step should take; None while the source's pages are not counted."""
    pages = work["pages"]
    if pages is None:
        return None
    characters = work["characters"] or pages * _PAGE_CHARACTERS
    if step == "merge":
        return speeds["ocr_start"] + pages * speeds["merge_page"]
    if step == "extract":
        scanned = work["scannedPages"] or 0
        start = speeds["ocr_start"] if scanned else 0.0
        return start + scanned * speeds["scanned_page"] + (pages - scanned) * speeds["digital_page"]
    if step == "translate":
        return (work["englishCharacters"] or characters) * speeds["translate_character"]
    # The fixed part is paid once per language, not per source: batch_view adds it.
    return characters * speeds["clean_character"]


# Seconds per unit since the step's first one; None until enough were counted.
def measured_speed(work: WorkState) -> float | None:
    units = work["done"] - work["firstDone"]
    seconds = work["elapsed"] - work["firstElapsed"]
    if work["firstDone"] <= 0 or units <= 0 or seconds < MIN_MEASURED_SECONDS:
        return None
    return seconds / units


# The running step's time left: what remains at the speed it has shown, or at the remembered one
# until it has worked long enough. A cleaning counts no units.
def running_seconds(work: WorkState, age: float, speeds: Mapping[str, float]) -> float | None:
    step = work["step"]
    if step is None:
        return None
    elapsed = work["elapsed"]
    done, total = work["done"], work["total"]
    measured = measured_speed(work)
    if total > 0 and measured is not None:
        return max(0.0, (total - done) * measured - age)
    expected = step_seconds(step, work, speeds)
    if expected is None:
        return None
    if total > 0:
        return max(0.0, expected * (total - done) / total - age)
    return max(5.0, expected - elapsed - age)


# ---- What the admin's sources card shows ----


class StepView(TypedDict):
    step: Step
    status: StepStatus


class SourceView(TypedDict):
    index: int
    kind: SourceKind
    name: str
    size: int
    received: int
    files: int
    target: str
    language: ChosenLanguage
    detectedLanguage: str | None
    status: SourceStatus
    steps: list[StepView]
    step: Step | None
    done: int
    total: int
    stepEtaSeconds: int | None
    etaSeconds: int | None
    pages: int | None
    warnings: list[dict[str, Any]]
    error: SourceError | None


class BatchView(TypedDict):
    id: str
    status: BatchStatus
    sources: list[SourceView]
    # The part of the batch's work that is done, 0 to 1; None until the pages are counted.
    progress: float | None
    etaSeconds: int | None
    # The time left leaves out a translation that may still be needed.
    translationOpen: bool
    # No source is at work because the translation server is starting (one to three minutes).
    startingTranslation: bool
    shutdown: bool
    # Seconds until the shutdown, during the last moments in which it can be prevented.
    shutdownSeconds: int | None


class IngestionState(TypedDict):
    agentAvailable: bool
    # The repository on the host, for the error text the browser writes itself.
    repoDir: str | None
    batch: BatchView | None
    folders: NotRequired[list[str]]
    files: NotRequired[list[str]]


@dataclass(frozen=True)
class BatchSnapshot:
    """Everything read about one batch at one moment."""

    batch: Batch
    state: BatchState | None
    jobs: IngestJobs | None
    # Bytes received per source.
    received: Mapping[int, int]
    # Complete, as merged_speeds gives them.
    speeds: Mapping[str, float]
    now: float


def is_working(snapshot: BatchSnapshot) -> bool:
    """Whether the host process works on this batch; without the agent, whether it wrote lately."""
    batch, state, jobs = snapshot.batch, snapshot.state, snapshot.jobs
    if jobs is not None:
        return jobs.active and jobs.batch == batch["id"]
    return (
        batch["attempt"] > 0
        and state is not None
        and state["attempt"] == batch["attempt"]
        and not state["finished"]
        and snapshot.now - state["updated"] < HEARTBEAT_SECONDS
    )


# A process that ended without writing the end of its attempt died: its error never reached the
# state. Nothing is concluded while the agent does not answer.
def process_died(snapshot: BatchSnapshot) -> bool:
    batch, state = snapshot.batch, snapshot.state
    if batch["attempt"] == 0 or snapshot.jobs is None or is_working(snapshot):
        return False
    return state is None or state["attempt"] != batch["attempt"] or not state["finished"]


# The sources a dead process leaves without a result: they carry its error.
def left_unfinished(snapshot: BatchSnapshot) -> tuple[int, ...]:
    if not process_died(snapshot):
        return ()
    batch, state = snapshot.batch, snapshot.state
    current = state is not None and state["attempt"] == batch["attempt"]
    unfinished = []
    for source in batch["sources"]:
        if source["gone"] or source["index"] not in batch["run"]:
            continue
        work = state["sources"].get(str(source["index"])) if state is not None else None
        if work is not None and (
            work["status"] == "published" or (current and work["status"] in ("error", "stopped"))
        ):
            continue
        unfinished.append(source["index"])
    return tuple(unfinished)


def death_error(snapshot: BatchSnapshot, step: Step | None) -> SourceError:
    batch, jobs = snapshot.batch, snapshot.jobs
    last = jobs.last if jobs is not None else None
    known = last is not None and last.get("batch") == batch["id"]
    code = last.get("exitCode") if known and last is not None else None
    finished = last.get("finishedUtc") if known and last is not None else None
    return {
        "id": f"{batch['id']}:{batch['attempt']}:process",
        "code": "INGEST_PROCESS_DIED",
        "type": "ProcessDied",
        "message": f"exit code {code}" if code is not None else "exit code unknown",
        "step": step or "verify",
        "timeUtc": finished
        if isinstance(finished, str)
        else datetime.fromtimestamp(snapshot.now, UTC).isoformat(timespec="seconds"),
    }


def _seconds(value: float | None) -> int | None:
    return None if value is None else round(value)


def _source_view(
    source: BatchSource,
    snapshot: BatchSnapshot,
    working: bool,
    dead: Sequence[int],
) -> tuple[SourceView, float | None, float]:
    batch, state = snapshot.batch, snapshot.state
    index = source["index"]
    size = sum(item["size"] for item in source["files"])
    received = min(size, snapshot.received.get(index, 0))
    recorded = state["sources"].get(str(index)) if state is not None else None
    work = recorded if recorded is not None else new_work_state()
    # The process of a new attempt has not rewritten the state of the previous one yet.
    starting = (
        working
        and index in batch["run"]
        and (state is None or state["attempt"] != batch["attempt"])
        and work["status"] != "published"
    )
    error = work["error"] if work["status"] == "error" and not starting else None
    status: SourceStatus
    if source.get("uploading", False):
        status = "uploaded" if received >= size else "uploading"
    elif index in dead:
        status, error = "error", death_error(snapshot, work["step"])
    elif starting:
        status = "waiting"
    elif work["status"] == "published" and any(work["warnings"].values()):
        status = "warnings"
    else:
        status = work["status"]
    if status == "waiting" and not working:
        # Complete, but nothing is at work: a stop came before its turn.
        status = "stopped"
    running = status == "running"
    language = work["language"]
    steps: list[StepView] = []
    eta: float | None = 0.0
    reading = 0.0
    step_eta: float | None = None
    for step in source_steps(source, language):
        if step in work["finished"]:
            steps.append({"step": step, "status": "done"})
            continue
        active = running and work["step"] == step
        steps.append({"step": step, "status": "running" if active else "pending"})
        if active:
            age = max(0.0, snapshot.now - state["updated"]) if state is not None else 0.0
            seconds = step_eta = running_seconds(work, age, snapshot.speeds)
        else:
            seconds = step_seconds(step, work, snapshot.speeds)
        eta = None if eta is None or seconds is None else eta + seconds
        if step in ("merge", "extract"):
            reading += seconds or 0.0
    if translation_open(source, language):
        steps += [
            {"step": "translate", "status": "maybe"},
            {"step": "final_clean", "status": "maybe"},
        ]
    if status not in ("waiting", "running"):
        eta = step_eta = None
    view: SourceView = {
        "index": index,
        "kind": source["kind"],
        "name": source["dropped"],
        "size": size,
        "received": received,
        "files": len(source["files"]),
        "target": target_path(source["location"], source["subfolder"], source["name"]),
        "language": source["language"],
        "detectedLanguage": language,
        "status": status,
        "steps": steps,
        "step": work["step"] if running else None,
        "done": work["done"] if running else 0,
        "total": work["total"] if running else 0,
        "stepEtaSeconds": _seconds(step_eta),
        "etaSeconds": _seconds(eta),
        "pages": work["pages"],
        "warnings": [item for items in work["warnings"].values() for item in items],
        "error": error,
    }
    return view, eta, reading


# Every step weighs as long as it usually takes, so a book of 500 scanned pages moves the bar more
# than a short one. A translation counts only once the source is known to be English.
def _batch_progress(snapshot: BatchSnapshot) -> float | None:
    state = snapshot.state
    if state is None:
        return None
    done = planned = 0.0
    for source in snapshot.batch["sources"]:
        work = state["sources"].get(str(source["index"]))
        if source["gone"] or work is None:
            continue
        for step in source_steps(source, work["language"]):
            seconds = step_seconds(step, work, snapshot.speeds)
            if seconds is None:
                # Its pages are not counted yet: it joins the total then.
                continue
            planned += seconds
            if step in work["finished"] or work["status"] == "published":
                done += seconds
            elif work["status"] == "running" and work["step"] == step and work["total"] > 0:
                done += seconds * min(1.0, work["done"] / work["total"])
    return round(done / planned, 4) if planned > 0 else None


def batch_view(snapshot: BatchSnapshot) -> BatchView:
    """The batch as the admin's sources card shows it."""
    batch, state, jobs = snapshot.batch, snapshot.state, snapshot.jobs
    working = is_working(snapshot)
    dead = left_unfinished(snapshot)
    views: list[SourceView] = []
    total: float | None = 0.0
    scanned = beside = 0.0
    cleanings: set[str] = set()
    open_translation = False
    translating = False
    for source in batch["sources"]:
        if source["gone"]:
            continue
        view, eta, reading = _source_view(source, snapshot, working, dead)
        views.append(view)
        if view["status"] not in ("waiting", "running"):
            continue
        total = None if total is None or eta is None else total + eta
        work = state["sources"].get(str(source["index"])) if state is not None else None
        if work is not None and is_scanned(source, work):
            scanned += reading
        else:
            beside += reading
        if any(item["step"] == "clean" and item["status"] == "pending" for item in view["steps"]):
            cleanings.add("en" if view["detectedLanguage"] == "en" else "ro")
        if view["detectedLanguage"] == "en":
            cleanings.add("ro")
        open_translation |= translation_open(source, view["detectedLanguage"])
        translating |= any(
            item["step"] == "translate" and item["status"] == "pending" for item in view["steps"]
        )
    if total is not None:
        # The scanned ones are read one after another, the others beside them.
        both = scanned + beside
        total += (
            max(scanned, both / READERS) - both + len(cleanings) * snapshot.speeds["clean_fixed"]
        )
    if total is not None and translating and not (state is not None and state["translateStarted"]):
        total += snapshot.speeds["translate_start"]
    statuses = {view["status"] for view in views}
    status: BatchStatus
    if working:
        status = "stopping" if jobs is not None and jobs.stopping else "running"
    elif any(source.get("uploading", False) and not source["gone"] for source in batch["sources"]):
        status = "uploading"
    elif "error" in statuses:
        status = "failed"
    elif statuses <= {"published", "warnings"}:
        status = "finished"
    else:
        status = "stopped"
    shutdown = shutdown_wanted(batch, state)
    at = state.get("shutdownAt") if state is not None else None
    return {
        "id": batch["id"],
        "status": status,
        "sources": views,
        "progress": _batch_progress(snapshot),
        "etaSeconds": _seconds(total) if working else None,
        "translationOpen": working and open_translation,
        "startingTranslation": working
        and state is not None
        and state["translateStarted"]
        and "running" not in statuses,
        "shutdown": shutdown,
        "shutdownSeconds": max(0, round(at - snapshot.now))
        if working and shutdown and at is not None
        else None,
    }


# ---- The sources that are not indexed as they are ----


class PendingSource(TypedDict):
    path: str
    change: Literal["new", "modified"]


def pending_sources(disk: Mapping[str, str], indexed: Mapping[str, str]) -> list[PendingSource]:
    """The files on disk the index does not hold, or holds in another version (decision D6)."""
    return [
        {"path": path, "change": "modified" if path in indexed else "new"}
        for path, digest in sorted(disk.items(), key=lambda item: item[0].casefold())
        if indexed.get(path) != digest
    ]
