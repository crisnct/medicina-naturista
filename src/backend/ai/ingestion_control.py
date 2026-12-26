"""The admin's ingestion of new sources (plan 2026-12-14): admission, upload, start, stop and state.

The web process only fills a batch folder of var/ingest and reads what the host process writes there;
scripts.ingest_sources, started by the LLM host agent through the orchestrator's relay, does the work
and is the only one that writes into the corpus. One batch exists at a time, and its state lives in
its files, so it survives an app restart and shows the same in every tab.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import threading
import time
from collections.abc import AsyncIterator, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Protocol, cast

from backend.core.errors import ApplicationError
from backend.core.ingestion import (
    ABANDONED_SECONDS,
    BATCH_ID,
    CHUNK_BYTES,
    DISK_RESERVE_BYTES,
    MAX_SOURCE_INDEX,
    Batch,
    BatchSnapshot,
    BatchSource,
    BatchState,
    ChosenLanguage,
    IngestionState,
    IngestJobs,
    PendingSource,
    SourceKind,
    batch_view,
    death_error,
    find_existing,
    fits_windows,
    folder_parts,
    is_working,
    left_unfinished,
    merged_speeds,
    new_work_state,
    pending_sources,
    process_died,
    safe_name,
    source_name,
    target_path,
    valid_folder,
)
from backend.core.ingestion_report import Surroundings, ingestion_report
from backend.core.language import current_language
from backend.core.learning import LearningNotice
from backend.core.texts import tr

logger = logging.getLogger("naturist.ingestion")

# How long one reading serves every chat, like the learning's notice.
_NOTICE_SECONDS = 3.0
# How long one comparison of the corpus with the index serves the learning card (plan 5.5).
_PENDING_SECONDS = 60.0
_PURGE_SECONDS = 600.0
# The memory one upload request holds; the rest of its piece is on disk already.
_WRITE_BYTES = 1024 * 1024
MAX_FILE_BYTES = 4 * 1024**3
_BATCH_FILE = "batch.json"
_STATE_FILE = "state.json"
_READ_ATTEMPTS = 4
# The host process may be reading batch.json at the moment it is replaced.
_WRITE_ATTEMPTS = 20
# How long sources added to a process that is just ending wait for it to take them or to end.
_TAKE_SECONDS = 15.0


@dataclass(frozen=True)
class CorpusFiles:
    """The corpus on the host's disk: the folders of documents/ro, and path to SHA-256 of both
    languages' files (ro/…, en/…)."""

    folders: tuple[str, ...]
    files: Mapping[str, str]


class IngestionRuntime(Protocol):
    """The host agent's side (ai.model_runtime.VllmRuntime)."""

    def ingest_jobs(self) -> IngestJobs | None: ...
    def start_ingestion(self, batch: str) -> None: ...
    def stop_ingestion(self) -> None: ...
    def stop_translation_server(self) -> None: ...
    def corpus(self) -> CorpusFiles: ...


@dataclass(frozen=True)
class NewFile:
    name: str
    size: int


@dataclass(frozen=True)
class NewSource:
    """One row of the admin's sources card, as the browser sends it; nothing in it is trusted."""

    kind: SourceKind
    dropped: str
    location: str
    subfolder: str
    language: ChosenLanguage
    replace: bool
    files: tuple[NewFile, ...]


def _refused(code: str, name: str, status: int = 422) -> ApplicationError:
    return ApplicationError(code, tr(f"errors.{code.lower()}", name=name), status)


def admit(
    sources: Sequence[NewSource],
    corpus: CorpusFiles,
    *,
    first_index: int = 0,
    taken: Collection[str] = (),
) -> list[BatchSource]:
    """The rows as a batch's sources, or the first reason to refuse them; the host checks again.
    `taken` are the results the batch's other sources will have."""
    folders = {folder.casefold(): folder for folder in corpus.folders}
    romanian = [path.removeprefix("ro/") for path in corpus.files if path.startswith("ro/")]
    admitted: list[BatchSource] = []
    targets = {target.casefold() for target in taken}
    for index, source in enumerate(sources, first_index):
        shown = source.dropped[:200]
        location = folders.get(source.location.casefold())
        if location is None or not valid_folder(location):
            raise _refused("INGESTION_PLACE_INVALID", shown)
        if source.subfolder and safe_name(source.subfolder) != source.subfolder:
            raise _refused("INGESTION_SUBFOLDER_INVALID", shown)
        name = source_name(source.kind, source.dropped)
        if not name:
            raise _refused("INGESTION_NAME_INVALID", shown)
        if not fits_windows(name):
            raise _refused("INGESTION_NAME_TOO_LONG", shown)
        if not source.files or any(not 0 < item.size <= MAX_FILE_BYTES for item in source.files):
            raise _refused("INGESTION_FILE_INVALID", shown)
        if source.kind == "folder":
            found = folder_parts([item.name for item in source.files])
            if len(found.parts) != len(source.files):
                raise _refused("INGESTION_FRAGMENTS_MISSING", shown)
            if found.overlapping:
                raise _refused("INGESTION_FRAGMENTS_OVERLAP", shown)
        elif len(source.files) != 1:
            raise _refused("INGESTION_FILE_INVALID", shown)
        target = target_path(location, source.subfolder, name)
        if target.casefold() in targets:
            raise _refused("INGESTION_TARGET_REPEATED", shown)
        targets.add(target.casefold())
        if find_existing(target, romanian) is not None and not source.replace:
            raise _refused("INGESTION_TARGET_EXISTS", shown, 409)
        admitted.append(
            {
                "index": index,
                "kind": source.kind,
                "dropped": source.dropped,
                "name": name,
                "location": location,
                "subfolder": source.subfolder,
                "language": source.language,
                "replace": source.replace,
                "files": [{"name": item.name, "size": item.size} for item in source.files],
                "gone": False,
                "uploading": True,
            }
        )
    return admitted


def _storage_failed(exc: OSError) -> ApplicationError:
    logger.error("ingestion_storage_failed type=%s", type(exc).__name__)
    return ApplicationError("SOURCES_STORAGE_FAILED", tr("errors.sources_storage_failed"), 503)


# The other side replaces the file while it is read, so a torn or missing moment is tried again.
def _read_json(path: Path) -> dict[str, Any] | None:
    for attempt in range(_READ_ATTEMPTS):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            if attempt + 1 < _READ_ATTEMPTS:
                time.sleep(0.05)
    return None


class IngestionControl:
    def __init__(
        self,
        folder: Path,
        runtime: IngestionRuntime | None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._folder = folder
        self._runtime = runtime
        self._clock = clock
        # Orders the changes of batch.json and of the uploads; never held while the agent is asked
        # for anything but a start.
        self._lock = threading.Lock()
        self._uploading: set[tuple[str, int, int]] = set()
        # Bytes on disk per file of the batch being uploaded: asking Docker's mount for the size of
        # every file on every poll takes seconds.
        self._received: dict[str, dict[tuple[int, int], int]] = {}
        # The last state read, for the moment the host process is replacing the file.
        self._state: tuple[str, BatchState] | None = None
        self._notice: tuple[float, LearningNotice] | None = None
        self._notice_lock = threading.Lock()
        self._purged = 0.0
        # The attempt whose translation server was stopped here after its process died.
        self._released: tuple[str, int] | None = None

    # ---- Files ----

    def _batch_dir(self, batch_id: str) -> Path:
        if not BATCH_ID.fullmatch(batch_id):
            raise self._missing()
        return self._folder / batch_id

    @staticmethod
    def _missing() -> ApplicationError:
        return ApplicationError(
            "INGESTION_BATCH_MISSING", tr("errors.ingestion_batch_missing"), 404
        )

    def _current(self) -> Batch | None:
        """The newest batch: ids start with their time."""
        try:
            names = sorted(
                (name for name in os.listdir(self._folder) if BATCH_ID.fullmatch(name)),
                reverse=True,
            )
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise _storage_failed(exc) from exc
        for name in names:
            batch = _read_json(self._folder / name / _BATCH_FILE)
            if batch is not None:
                return cast(Batch, batch)
        return None

    def _require(self, batch_id: str) -> Batch:
        batch = _read_json(self._batch_dir(batch_id) / _BATCH_FILE)
        if batch is None:
            raise self._missing()
        return cast(Batch, batch)

    def _write(self, batch: Batch) -> None:
        path = self._folder / batch["id"] / _BATCH_FILE
        temporary = path.with_name(f".{path.name}.tmp")
        try:
            temporary.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")
            for attempt in range(_WRITE_ATTEMPTS):
                try:
                    os.replace(temporary, path)
                    return
                except PermissionError:
                    if attempt + 1 == _WRITE_ATTEMPTS:
                        raise
                    time.sleep(0.05)
        except OSError as exc:
            raise _storage_failed(exc) from exc

    def _read_state(self, batch_id: str) -> BatchState | None:
        state = _read_json(self._folder / batch_id / _STATE_FILE)
        if state is not None:
            self._state = (batch_id, cast(BatchState, state))
        if self._state is not None and self._state[0] == batch_id:
            return self._state[1]
        return None

    def _received_sizes(self, batch: Batch) -> dict[tuple[int, int], int]:
        known = self._received.get(batch["id"])
        if known is None:
            known = {}
            for source in batch["sources"]:
                if not source.get("uploading", False):
                    continue
                for number in range(len(source["files"])):
                    path = self._folder / batch["id"] / str(source["index"]) / f"{number}.pdf"
                    try:
                        known[source["index"], number] = path.stat().st_size
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        raise _storage_failed(exc) from exc
            self._received = {batch["id"]: known}
        return known

    def _snapshot(self, batch: Batch, jobs: IngestJobs | None) -> BatchSnapshot:
        coming = {source["index"] for source in batch["sources"] if source.get("uploading", False)}
        received = {
            source["index"]: 0
            if source["index"] in coming
            else sum(item["size"] for item in source["files"])
            for source in batch["sources"]
        }
        if coming:
            for (index, _number), size in self._received_sizes(batch).items():
                if index in coming:
                    received[index] += size
        return BatchSnapshot(
            batch,
            self._read_state(batch["id"]) if batch["attempt"] else None,
            jobs,
            received,
            merged_speeds(_read_json(self._folder / "speeds.json")),
            self._clock(),
        )

    # ---- State ----

    def _jobs(self) -> IngestJobs | None:
        return self._runtime.ingest_jobs() if self._runtime is not None else None

    def state(self, *, places: bool = False) -> IngestionState:
        """The batch as it is now; `places` adds the corpus folders and files the card offers."""
        self._purge()
        jobs = self._jobs()
        batch = self._current()
        snapshot = self._snapshot(batch, jobs) if batch is not None else None
        if snapshot is not None:
            self._release_translation(snapshot)
        state: IngestionState = {
            "agentAvailable": jobs is not None,
            "repoDir": jobs.repo_dir if jobs is not None else None,
            "batch": batch_view(snapshot) if snapshot is not None else None,
        }
        if places and jobs is not None and self._runtime is not None:
            corpus = self._runtime.corpus()
            state["folders"] = list(corpus.folders)
            state["files"] = [
                path.removeprefix("ro/") for path in corpus.files if path.startswith("ro/")
            ]
        return state

    # A process that died while it translated left its server on the GPU, where the chat's own models
    # would wait for it forever. The next attempt starts it again.
    def _release_translation(self, snapshot: BatchSnapshot) -> None:
        attempt = (snapshot.batch["id"], snapshot.batch["attempt"])
        if (
            self._runtime is None
            or self._released == attempt
            or snapshot.state is None
            or not snapshot.state["translateStarted"]
            or not process_died(snapshot)
        ):
            return
        self._released = attempt
        logger.warning("ingestion_translation_server_left batch=%s", attempt[0])
        try:
            self._runtime.stop_translation_server()
        except ApplicationError as exc:
            logger.error("ingestion_translation_server_stop_failed code=%s", exc.code)

    # Whether the ingestion has closed the chat, read by every chat on its own timer. A state that
    # cannot be read leaves the chat open, like the learning's.
    def notice(self) -> LearningNotice:
        with self._notice_lock:
            now = time.monotonic()
            if self._notice is not None and now - self._notice[0] < _NOTICE_SECONDS:
                return self._notice[1]
            notice: LearningNotice = {
                "inProgress": False,
                "etaSeconds": None,
                "activity": None,
                "queue": [],
                "kind": "ingestion",
            }
            try:
                jobs = self._jobs()
                # Without a process no file is read: that is almost always.
                if jobs is None or jobs.active:
                    batch = self._current()
                    if batch is not None and batch["attempt"]:
                        snapshot = self._snapshot(batch, jobs)
                        if is_working(snapshot):
                            notice["inProgress"] = True
                            notice["etaSeconds"] = batch_view(snapshot)["etaSeconds"]
            except (ApplicationError, OSError, KeyError, TypeError):
                logger.warning("ingestion_notice_unavailable", exc_info=True)
            self._notice = (now, notice)
            return notice

    def in_progress(self) -> bool:
        return self.notice()["inProgress"]

    def _require_idle(self, batch: Batch) -> BatchSnapshot:
        snapshot = self._snapshot(batch, self._jobs())
        if is_working(snapshot):
            raise ApplicationError("INGESTION_BATCH_BUSY", tr("errors.ingestion_batch_busy"), 409)
        return snapshot

    def _require_runtime(self) -> IngestionRuntime:
        if self._runtime is None:
            raise ApplicationError(
                "LLM_ORCHESTRATOR_UNAVAILABLE", tr("errors.llm_orchestrator_unavailable"), 503
            )
        return self._runtime

    # ---- Admission and upload ----

    def _admission(self) -> CorpusFiles:
        runtime = self._require_runtime()
        if runtime.ingest_jobs() is None:
            raise ApplicationError(
                "LLM_HOST_AGENT_UNAVAILABLE", tr("errors.llm_host_agent_unavailable"), 503
            )
        return runtime.corpus()

    # Under the lock: the folders of the admitted sources, on a disk that can hold them.
    def _make_folders(self, batch_id: str, admitted: Sequence[BatchSource]) -> None:
        # Only a scan folder is held twice: its fragments and the merged PDF.
        size = sum(
            item["size"] * (2 if source["kind"] == "folder" else 1)
            for source in admitted
            for item in source["files"]
        )
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(self._folder).free
            needed = size + DISK_RESERVE_BYTES
            if free < needed:
                raise ApplicationError(
                    "INGESTION_DISK_FULL",
                    tr(
                        "errors.ingestion_disk_full",
                        needed=f"{needed / 1024**3:.1f}",
                        free=f"{free / 1024**3:.1f}",
                    ),
                    507,
                )
            for source in admitted:
                (self._folder / batch_id / str(source["index"])).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise _storage_failed(exc) from exc

    def create(self, sources: Sequence[NewSource]) -> IngestionState:
        """A new batch; it takes the place of one whose every source is published."""
        admitted = admit(sources, self._admission())
        with self._lock:
            self._purge(force=True)
            previous = self._current()
            if previous is not None:
                if batch_view(self._snapshot(previous, self._jobs()))["status"] != "finished":
                    raise ApplicationError(
                        "INGESTION_BATCH_EXISTS", tr("errors.ingestion_batch_exists"), 409
                    )
                self._delete(self._batch_dir(previous["id"]))
            now = datetime.fromtimestamp(self._clock(), UTC)
            batch_id = f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"
            self._make_folders(batch_id, admitted)
            batch: Batch = {
                "id": batch_id,
                "createdUtc": now.isoformat(timespec="seconds"),
                "language": current_language(),
                "attempt": 0,
                "run": [],
                "sources": admitted,
            }
            self._write(batch)
            self._received = {batch_id: {}}
        logger.info("ingestion_batch_created batch=%s sources=%s", batch_id, len(admitted))
        return self.state()

    def add(self, batch_id: str, sources: Sequence[NewSource]) -> IngestionState:
        """More sources for a batch, also while it is processed; they wait for their upload."""
        corpus = self._admission()
        with self._lock:
            batch = self._require(batch_id)
            state = self._read_state(batch_id) if batch["attempt"] else None
            works = state["sources"] if state is not None else {}
            # A published one is in the corpus already, where the admission looks too.
            taken = [
                target_path(row["location"], row["subfolder"], row["name"])
                for row in batch["sources"]
                if not row["gone"]
                and works.get(str(row["index"]), new_work_state())["status"] != "published"
            ]
            first = 1 + max(row["index"] for row in batch["sources"])
            if first + len(sources) > MAX_SOURCE_INDEX:
                raise ApplicationError(
                    "INGESTION_BATCH_EXISTS", tr("errors.ingestion_batch_exists"), 409
                )
            admitted = admit(sources, corpus, first_index=first, taken=taken)
            self._make_folders(batch_id, admitted)
            self._received_sizes(batch)
            self._write({**batch, "sources": [*batch["sources"], *admitted]})
        logger.info("ingestion_sources_added batch=%s sources=%s", batch_id, len(admitted))
        return self.state()

    def _open_upload(self, batch_id: str, source: int, number: int, offset: int) -> BinaryIO:
        with self._lock:
            batch = self._require(batch_id)
            row = next((item for item in batch["sources"] if item["index"] == source), None)
            if (
                row is None
                or row["gone"]
                or not row.get("uploading", False)
                or number >= len(row["files"])
            ):
                raise self._missing()
            sizes = self._received_sizes(batch)
            key = (batch_id, source, number)
            # A piece already received may come again (its answer was lost); a gap never passes.
            if key in self._uploading or offset > sizes.get((source, number), 0):
                raise self._chunk_invalid()
            path = self._folder / batch_id / str(source) / f"{number}.pdf"
            try:
                handle = path.open("r+b" if path.exists() else "x+b")
                handle.seek(offset)
                handle.truncate()
            except OSError as exc:
                raise _storage_failed(exc) from exc
            sizes[source, number] = offset
            self._uploading.add(key)
            return handle

    @staticmethod
    def _chunk_invalid() -> ApplicationError:
        return ApplicationError(
            "INGESTION_CHUNK_INVALID", tr("errors.ingestion_chunk_invalid"), 409
        )

    async def receive(
        self, batch_id: str, source: int, number: int, offset: int, pieces: AsyncIterator[bytes]
    ) -> int:
        """Write one piece of a file at `offset` as it arrives; returns the bytes of the file held."""
        handle = await asyncio.to_thread(self._open_upload, batch_id, source, number, offset)
        position = offset
        try:
            limit = min(
                offset + CHUNK_BYTES, await asyncio.to_thread(self._size, batch_id, source, number)
            )
            buffer = bytearray()
            async for piece in pieces:
                if position + len(buffer) + len(piece) > limit:
                    raise self._chunk_invalid()
                buffer += piece
                if len(buffer) >= _WRITE_BYTES:
                    await asyncio.to_thread(self._append, handle, bytes(buffer))
                    position += len(buffer)
                    buffer.clear()
            if buffer:
                await asyncio.to_thread(self._append, handle, bytes(buffer))
                position += len(buffer)
            return position
        finally:
            await asyncio.to_thread(self._close_upload, handle, batch_id, source, number, position)

    def _size(self, batch_id: str, source: int, number: int) -> int:
        row = next(item for item in self._require(batch_id)["sources"] if item["index"] == source)
        return row["files"][number]["size"]

    @staticmethod
    def _append(handle: BinaryIO, data: bytes) -> None:
        try:
            handle.write(data)
        except OSError as exc:
            raise _storage_failed(exc) from exc

    def _close_upload(
        self, handle: BinaryIO, batch_id: str, source: int, number: int, size: int
    ) -> None:
        try:
            handle.close()
        except OSError as exc:
            logger.error("ingestion_upload_close_failed type=%s", type(exc).__name__)
            # What reached the disk is unknown: the size is read again.
            size = -1
        with self._lock:
            self._uploading.discard((batch_id, source, number))
            if size < 0:
                self._received.pop(batch_id, None)
            elif batch_id in self._received:
                self._received[batch_id][source, number] = size

    # ---- Start, stop, discard ----

    # Under the lock. Whether every byte of a source is here and no piece of it is being written.
    def _is_complete(self, batch: Batch, row: BatchSource) -> bool:
        if not row.get("uploading", False):
            return True
        sizes = self._received_sizes(batch)
        return not any(key[:2] == (batch["id"], row["index"]) for key in self._uploading) and all(
            sizes.get((row["index"], number)) == item["size"]
            for number, item in enumerate(row["files"])
        )

    # Under the lock: a new attempt at the sources of `run`.
    def _launch(self, batch: Batch, run: list[int]) -> None:
        started: Batch = {
            **batch,
            "attempt": batch["attempt"] + 1,
            "run": run,
            "language": current_language(),
        }
        self._write(started)
        try:
            self._require_runtime().start_ingestion(batch["id"])
        except ApplicationError:
            # Nothing runs: the batch is as it was, and can be started again.
            self._write(batch)
            raise
        logger.info("ingestion_started batch=%s sources=%s", batch["id"], len(run))

    def process(self, batch_id: str, sources: Collection[int]) -> IngestionState:
        """The upload of these sources is complete: they join the process at work, or start one."""
        self._require_runtime()
        with self._lock:
            batch = self._require(batch_id)
            rows = [row for row in batch["sources"] if row["index"] in sources and not row["gone"]]
            if not rows or len(rows) != len(set(sources)):
                raise self._missing()
            if not all(self._is_complete(batch, row) for row in rows):
                raise ApplicationError(
                    "INGESTION_UPLOAD_INCOMPLETE", tr("errors.ingestion_upload_incomplete"), 409
                )
            working = is_working(self._snapshot(batch, self._jobs()))
            for row in rows:
                row["uploading"] = False
            indexes = [row["index"] for row in rows]
            if working:
                batch["run"] += [index for index in indexes if index not in batch["run"]]
                self._write(batch)
                logger.info("ingestion_queued batch=%s sources=%s", batch_id, len(indexes))
            else:
                self._launch(batch, indexes)
        if working:
            self._await_taken(batch_id, indexes)
        self._notice = None
        return self.state()

    # The process reads batch.json once more after it wrote that it finished, so a source queued before
    # that is always taken. One queued later may meet a process that is ending: it gets a new one.
    def _await_taken(self, batch_id: str, indexes: list[int]) -> None:
        deadline = time.monotonic() + _TAKE_SECONDS
        while time.monotonic() < deadline:
            with self._lock:
                batch = self._require(batch_id)
                snapshot = self._snapshot(batch, self._jobs())
                state, jobs = snapshot.state, snapshot.jobs
                if jobs is not None and jobs.stopping:
                    return
                if not is_working(snapshot):
                    self._launch(batch, indexes)
                    return
                if (
                    state is not None
                    and state["attempt"] == batch["attempt"]
                    and not state["finished"]
                ):
                    return
            time.sleep(0.5)

    def start(self, batch_id: str, source: int | None = None) -> IngestionState:
        """Go on with one source, or with everything uploaded and not published yet."""
        self._require_runtime()
        with self._lock:
            batch = self._require(batch_id)
            snapshot = self._require_idle(batch)
            published = {
                int(index)
                for index, work in (snapshot.state["sources"] if snapshot.state else {}).items()
                if work["status"] == "published"
            }
            run = [
                row["index"]
                for row in batch["sources"]
                if not row["gone"]
                and not row.get("uploading", False)
                and row["index"] not in published
                and source in (None, row["index"])
            ]
            if not run:
                raise self._missing()
            self._launch(batch, run)
        self._notice = None
        return self.state()

    def stop(self, batch_id: str) -> IngestionState:
        """Stop the process and the uploads; a source that came whole stays and can be started."""
        with self._lock:
            batch = self._require(batch_id)
            coming = [
                row for row in batch["sources"] if row.get("uploading", False) and not row["gone"]
            ]
            lost = [row for row in coming if not self._is_complete(batch, row)]
            for row in coming:
                row["uploading"] = False
                row["gone"] = row in lost
            if all(row["gone"] for row in batch["sources"]):
                self._delete(self._batch_dir(batch_id))
                self._received.pop(batch_id, None)
                return self.state()
            if coming:
                self._write(batch)
            for row in lost:
                self._drop(batch_id, row["index"])
        if batch["attempt"]:
            self._require_runtime().stop_ingestion()
        self._notice = None
        return self.state()

    def set_shutdown(self, batch_id: str, wanted: bool) -> IngestionState:
        """Whether the host process shuts the computer down once everything is finished."""
        with self._lock:
            batch = self._require(batch_id)
            batch["shutdownAsked"] = self._clock() if wanted else None
            self._write(batch)
        logger.info("ingestion_shutdown batch=%s wanted=%s", batch_id, wanted)
        return self.state()

    def discard(self, batch_id: str, source: int | None = None) -> IngestionState:
        """Give up one source, or the whole batch with its files; what is published stays."""
        with self._lock:
            batch = self._require(batch_id)
            rows = [row for row in batch["sources"] if not row["gone"]]
            chosen = next((row for row in rows if row["index"] == source), None)
            if source is not None and chosen is None:
                raise self._missing()
            # The process never touches a source that is still being uploaded.
            if chosen is None or not chosen.get("uploading", False):
                self._require_idle(batch)
            if chosen is None or len(rows) == 1:
                self._delete(self._batch_dir(batch_id))
                self._received.pop(batch_id, None)
            else:
                chosen["gone"] = True
                self._write(batch)
                self._drop(batch_id, chosen["index"])
        logger.info("ingestion_discarded batch=%s source=%s", batch_id, source)
        return self.state()

    # Under the lock. A source already marked as gone: a file that resists is only space, and it goes
    # with the batch.
    def _drop(self, batch_id: str, index: int) -> None:
        for key in [key for key in self._received.get(batch_id, {}) if key[0] == index]:
            del self._received[batch_id][key]
        shutil.rmtree(self._batch_dir(batch_id) / str(index), ignore_errors=True)

    @staticmethod
    def _delete(folder: Path) -> None:
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise _storage_failed(exc) from exc

    # A batch nobody started is only an interrupted upload; its age is its newest file's.
    def _purge(self, *, force: bool = False) -> None:
        now = self._clock()
        if not force and now - self._purged < _PURGE_SECONDS:
            return
        self._purged = now
        try:
            batch = self._current()
            if batch is None or batch["attempt"]:
                return
            folder = self._folder / batch["id"]
            newest = max(
                (path.stat().st_mtime for path in (folder, *folder.rglob("*"))), default=now
            )
            if now - newest > ABANDONED_SECONDS:
                self._delete(folder)
                self._received.pop(batch["id"], None)
                logger.info("ingestion_abandoned_removed batch=%s", batch["id"])
        except (OSError, ApplicationError) as exc:
            logger.warning("ingestion_purge_failed type=%s", type(exc).__name__)

    # ---- Errors ----

    def errors(self, batch_id: str) -> str:
        """The error texts of the batch's failed sources, for the admin's error window (plan 5.6)."""
        batch = self._require(batch_id)
        jobs = self._jobs()
        snapshot = self._snapshot(batch, jobs)
        dead = left_unfinished(snapshot)
        repo = jobs.repo_dir if jobs is not None and jobs.repo_dir else "medicina-naturista"
        separator = "\\" if "\\" in repo else "/"
        batch_path = separator.join((repo, "var", "ingest", batch_id))
        texts = []
        for source in batch["sources"]:
            if source["gone"]:
                continue
            index = source["index"]
            work = (
                snapshot.state["sources"].get(str(index)) if snapshot.state is not None else None
            ) or new_work_state()
            error = death_error(snapshot, work["step"]) if index in dead else work["error"]
            if error is None or (index not in dead and work["status"] != "error"):
                continue
            text = None
            if index not in dead:
                try:
                    text = (self._folder / batch_id / str(index) / "error.md").read_text(
                        encoding="utf-8"
                    )
                except OSError as exc:
                    logger.warning("ingestion_error_text_missing type=%s", type(exc).__name__)
            if text is None:
                last = jobs.last if jobs is not None else None
                log = last.get("log") if last and last.get("batch") == batch_id else None
                text = ingestion_report(
                    source,
                    work,
                    error,
                    Surroundings(
                        repo_dir=repo,
                        batch_dir=separator.join((batch_path, str(index))),
                        log_path=separator.join((batch_path, "process.log")),
                        log=log if isinstance(log, str) else None,
                    ),
                )
            texts.append(text.strip("\n"))
        return "\n\n---\n\n".join(texts)


class PendingSources:
    """The sources on disk that the index does not hold as they are (decision D6), for the index.

    One comparison serves everyone for a minute; a new index generation or the end of an ingestion
    makes the next one fresh. None when the host agent or the database cannot be asked.
    """

    def __init__(
        self,
        corpus: Callable[[], CorpusFiles],
        indexed: Callable[[], Mapping[str, str]],
        working: Callable[[], bool],
    ) -> None:
        self._corpus = corpus
        self._indexed = indexed
        self._working = working
        self._lock = threading.Lock()
        self._read: tuple[float, object, list[PendingSource] | None] | None = None

    def __call__(self, generation: str | None) -> list[PendingSource] | None:
        key = (generation, self._working())
        with self._lock:
            now = time.monotonic()
            if (
                self._read is not None
                and self._read[1] == key
                and now - self._read[0] < _PENDING_SECONDS
            ):
                return self._read[2]
            try:
                found: list[PendingSource] | None = pending_sources(
                    self._corpus().files, self._indexed()
                )
            except ApplicationError as exc:
                logger.warning("pending_sources_unavailable code=%s", exc.code)
                found = None
            self._read = (now, key, found)
            return found
