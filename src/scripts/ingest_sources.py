r"""Turn a batch of uploaded PDFs and scan folders into clean Romanian Markdown sources.

Started by the LLM host agent for the app's "Surse" window (plan 2026-12-14), or by hand on a
prepared batch. A batch is var/ingest/<id>/: batch.json and the uploaded files come from the app,
everything else is written here. Nothing half-processed ever enters documents/ro: a source is
processed inside its batch folder and moved into the corpus, whole, at the end.

Order of a batch: every source is merged (scan folders) and extracted; a Romanian one is cleaned and
published as soon as it is read; the English ones are translated together once nothing is left to
read, so PaddleOCR and the translation server never share the GPU. Sources the admin adds meanwhile
(batch.json, `run`) join the queue; during a translation they wait for its end. A failed source never
stops the others. Every finished step leaves its file in the batch folder, so a new start continues
from there.

A scanned source is merged and extracted alone on the GPU; beside it goes one with a text layer, which
hardly needs the GPU, or two such sources together. Two scanned ones at once were measured on
2026-12-14: each got slower, and large pages did not fit in half of the GPU memory. Every source is
read in a process of its own (`--read`), because PyMuPDF is not thread-safe. A reader writes only its source's folder: what it reports goes
through a pipe to the batch's process, the only one that writes state.json and speeds.json.

    PYTHONPATH=src python -m scripts.ingest_sources --batch 20261214-153000-a1b2c3
    ... --source 0 --step extract     one step of one source, again, without publishing anything
"""

from __future__ import annotations

import argparse
import csv
import importlib.metadata
import json
import logging
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

import httpx
import pymupdf

from backend.config import ROOT, Settings
from backend.core.error_report import log_section, redact
from backend.core.ingestion import (
    BATCH_ID,
    READERS,
    SPEED_SMOOTHING,
    Batch,
    BatchSource,
    BatchState,
    SourceError,
    Step,
    WorkState,
    find_existing,
    fits_windows,
    folder_parts,
    is_scanned,
    measured_speed,
    merged_speeds,
    new_work_state,
    safe_name,
    shutdown_wanted,
    source_steps,
    target_path,
    valid_folder,
)
from backend.core.ingestion_report import Surroundings, ingestion_report
from backend.core.language import language_scope, validate_language
from scripts.build_hybrid_index import normalize_text
from scripts.clean_documents import DigitInvariantError, SingleFileCleaner
from scripts.extract_pdf_markdown import extract_markdown
from scripts.merge_book_pdfs import MergeReport, PdfPart, merge_pdfs
from scripts.pdf_paddle import GpuMemoryError
from scripts.pdf_paddle_worker import run_at_full_speed
from scripts.translate_en_to_ro import (
    DEFAULT_MODEL,
    Translator,
    english_letters,
    load_names,
    split_document,
    translate_document,
)
from scripts.translate_ro_to_en import PersistentMap

logger = logging.getLogger("naturist.ingest")

DEFAULT_ROOT = ROOT / "var" / "ingest"
STOPPED_EXIT = 130
TRANSLATION_SERVICE = "vllm-translate"
# The report models' servers, stopped like any model this application leaves on the GPU.
_RUNNING = frozenset({"running", "restarting"})
# A stop may first wait for another change of the orchestrator; a start first stops Colibri (up to
# 120 s) and unloads the host Ollama (up to 60 s).
_ORCHESTRATOR_TIMEOUT = httpx.Timeout(420.0, connect=5.0)
_POLL_SECONDS = 2.0
_STATE_SECONDS = 2.0
_STOP_CHECK_SECONDS = 0.5
# Windows refuses to replace a file another process is reading (the app, the virus scanner).
_REPLACE_SECONDS = 15.0
_LOG_LINES = 200
# How long the admin can still prevent the shutdown after everything is finished.
_SHUTDOWN_SECONDS = 120.0
# An upload that has written nothing for this long was abandoned: it no longer holds the shutdown.
_UPLOAD_SILENCE_SECONDS = 300.0
# A stopped reader ends between two pages; the longest wait is for PaddleOCR's models to load.
_READER_STOP_SECONDS = 90.0
# The GPU memory of the scanned source's PaddleOCR, which a 300 DPI page never filled. A source with a
# text layer may still hold a scanned cover: it gets what is left, less a reserve for the desktop.
_OCR_MEMORY_MB = 6000
_OCR_MIN_MEMORY_MB = 3000
_OCR_RESERVE_MB = 500
# The files each step leaves in the source's folder.
_OUTPUTS: Mapping[str, str] = {
    "merge": "merged.pdf",
    "extract": "extracted.md",
    "clean": "cleaned.md",
    "translate": "translated.md",
    "final_clean": "final.md",
}
_PACKAGES: Mapping[str, tuple[str, ...]] = {
    "verify": ("PyMuPDF",),
    "merge": ("PyMuPDF", "numpy"),
    "extract": ("PyMuPDF", "numpy"),
    "translate": ("httpx", "psycopg"),
}
_OCR_PACKAGES = ("paddlepaddle_gpu", "paddleocr", "numpy")
_ERROR_CODE = re.compile(r"([A-Z][A-Z0-9_]+):")


class IngestionStopped(Exception):
    """The stop file appeared: the admin stopped the batch."""


class IngestionError(RuntimeError):
    """A refusal with a code, written "CODE: what happened"."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")


class GpuShareTooSmall(Exception):
    """A page needs more than what the scanned source leaves free: this one is read as a scanned one."""


def _out_of_gpu(exc: BaseException | None) -> bool:
    while exc is not None:
        if isinstance(exc, GpuMemoryError):
            return True
        exc = exc.__cause__
    return False


# Written next to the target and moved over it, so a reader never sees half a file.
def write_atomic(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8", newline="")
    _replace(temporary, path)


def _replace(source: Path, target: Path) -> None:
    deadline = time.monotonic() + _REPLACE_SECONDS
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


# For the time estimate only: the extractor's own test reads every image of the page (0.6 s on a
# scan), this one only its place (9 ms).
def looks_scanned(page: pymupdf.Page) -> bool:
    area = page.rect.get_area()
    for image in page.get_images(full=True):
        try:
            box = page.get_image_bbox(image)
        except ValueError:
            # Listed by the page but never drawn on it.
            continue
        if area > 0 and (box & page.rect).get_area() >= 0.85 * area:
            return True
    return False


class Orchestrator:
    """The GPU through the llm-orchestrator: what holds it leaves, the translation server comes."""

    def __init__(self, settings: Settings, http: httpx.Client) -> None:
        self._base = f"http://127.0.0.1:{settings.llm_orchestrator_host_port}"
        self._warmup_seconds = settings.vllm_warmup_timeout_seconds
        self._http = http
        self.translation_base = f"http://127.0.0.1:{os.environ.get('VLLM_HOST_PORT') or 8000}"

    def _call(self, method: str, path: str) -> tuple[int, dict[str, Any]]:
        try:
            response = self._http.request(method, self._base + path, timeout=_ORCHESTRATOR_TIMEOUT)
        except httpx.HTTPError as exc:
            raise IngestionError(
                "INGEST_ORCHESTRATOR_UNAVAILABLE",
                f"the llm-orchestrator does not answer on {self._base} ({type(exc).__name__})",
            ) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        return response.status_code, body if isinstance(body, dict) else {}

    def _states(self) -> dict[str, dict[str, str]]:
        status, body = self._call("GET", "/status")
        if status != 200:
            raise IngestionError("INGEST_ORCHESTRATOR_ERROR", str(body.get("error") or status))
        return {
            group: {name: str(item.get("state")) for name, item in body.get(group, {}).items()}
            for group in ("managed", "observed")
        }

    def stop(self, service: str) -> None:
        status, body = self._call("POST", f"/stop/{service}")
        if status != 200:
            raise IngestionError(
                "INGEST_SERVER_STOP_FAILED", f"{service}: {body.get('error') or status}"
            )

    # Before PaddleOCR, which needs up to 6 GB. An index build or a translation started by hand is
    # somebody's work: it is never stopped, unless this batch left the server running in a crash.
    def free_gpu(self, *, own_translation: bool) -> None:
        states = self._states()
        for service, state in states["observed"].items():
            if state not in _RUNNING:
                continue
            if service == TRANSLATION_SERVICE and own_translation:
                self.stop(service)
            else:
                raise IngestionError("INGEST_GPU_BUSY", f"{service} is running")
        for service, state in states["managed"].items():
            if state in _RUNNING:
                self.stop(service)
        status, body = self._call("GET", "/host-agent/status")
        if status == 200 and body.get("running"):
            status, body = self._call("POST", "/host-agent/stop")
            if status != 200:
                raise IngestionError("INGEST_GPU_BUSY", "the Colibri server did not stop")
        status, body = self._call("POST", "/host-agent/ollama/unload")
        if status == 409:
            raise IngestionError("INGEST_GPU_BUSY", "Ollama models are still loaded")
        if status != 200:
            # Without an agent or an Ollama there is nothing to unload; a full GPU shows by itself.
            logger.warning("ollama_unload_skipped status=%s code=%s", status, body.get("error"))

    def _serving(self) -> bool:
        try:
            response = self._http.get(f"{self.translation_base}/v1/models", timeout=3.0)
            response.raise_for_status()
            return any(item.get("id") == DEFAULT_MODEL for item in response.json().get("data", []))
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    # A server that already runs is used and left running, unless this batch started it.
    @contextmanager
    def translation_server(
        self, checkpoint: Callable[[], None], started: Callable[[bool], None], own: bool
    ) -> Iterator[float | None]:
        """The translation server, ready; yields how long it took to start, None when it ran."""
        seconds = None
        running = self._states()["observed"].get(TRANSLATION_SERVICE) in _RUNNING
        ours = own or not running
        try:
            begun = time.monotonic()
            if not running:
                started(True)
                status, body = self._call("POST", f"/start/{TRANSLATION_SERVICE}")
                if status != 200:
                    raise IngestionError(
                        "INGEST_TRANSLATION_START_FAILED", str(body.get("error") or status)
                    )
            self._wait(checkpoint)
            if not running:
                seconds = time.monotonic() - begun
            yield seconds
        finally:
            if ours:
                self._stop_quietly()
                started(False)

    def _wait(self, checkpoint: Callable[[], None]) -> None:
        deadline = time.monotonic() + self._warmup_seconds
        while not self._serving():
            checkpoint()
            state = self._states()["observed"].get(TRANSLATION_SERVICE)
            if state not in _RUNNING:
                raise IngestionError(
                    "INGEST_TRANSLATION_EXITED",
                    f"{TRANSLATION_SERVICE} stopped while starting (state {state})",
                )
            if time.monotonic() >= deadline:
                raise IngestionError(
                    "INGEST_TRANSLATION_TIMEOUT",
                    f"{TRANSLATION_SERVICE} served no model after {self._warmup_seconds} s",
                )
            time.sleep(_POLL_SECONDS)

    # A stop that fails leaves the server on the GPU, which the next start reports; it must not turn
    # finished translations into errors.
    def _stop_quietly(self) -> None:
        try:
            self.stop(TRANSLATION_SERVICE)
        except IngestionError as exc:
            logger.error("translation_server_left_running reason=%s", exc)


class Reader:
    """The process that merges and extracts one source. Its messages, one JSON line each, reach the
    batch's thread through `events`; the last one, None, comes when the process has ended."""

    def __init__(
        self,
        source: BatchSource,
        command: list[str],
        start: Mapping[str, Any],
        memory_mb: int,
        events: queue.Queue[tuple[Reader, dict[str, Any] | None]],
    ) -> None:
        self.source = source
        self.scanned = not start["shared"]
        # Set by the message of a reader whose share of the GPU was too small.
        self.crowded = False
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={**os.environ, "PADDLE_GPU_MEMORY_MB": str(memory_mb)},
        )
        assert self._process.stdin is not None and self._process.stdout is not None
        try:
            with self._process.stdin as stdin:
                stdin.write(json.dumps(start).encode("ascii"))
        except OSError:
            # It died at once; its exit code tells the rest.
            pass
        threading.Thread(
            target=self._listen, args=(self._process.stdout, events), daemon=True
        ).start()

    def _listen(
        self,
        output: IO[bytes],
        events: queue.Queue[tuple[Reader, dict[str, Any] | None]],
    ) -> None:
        with output:
            for line in output:
                try:
                    events.put((self, json.loads(line)))
                except ValueError:
                    # A process killed in the middle of a line.
                    logger.warning("reader_message_broken index=%s", self.source["index"])
        self._process.wait()
        events.put((self, None))

    @property
    def exit_code(self) -> int | None:
        return self._process.poll()

    def wait(self, seconds: float) -> None:
        try:
            self._process.wait(timeout=max(0.0, seconds))
        except subprocess.TimeoutExpired:
            logger.warning("reader_not_stopped index=%s", self.source["index"])

    def kill(self) -> None:
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait()


class Ingestion:
    """One attempt at one batch; every public method runs on the main thread."""

    def __init__(
        self,
        root: Path,
        batch_id: str,
        settings: Settings,
        stop_file: Path | None,
        channel: IO[bytes] | None = None,
    ):
        # Only in a reader: where its messages go, instead of the batch's own files.
        self._channel = channel
        self._shares_gpu = False
        self.root = root
        self.folder = root / batch_id
        self.settings = settings
        self._stop_file = stop_file
        batch = read_json(self.folder / "batch.json")
        if batch is None:
            raise IngestionError("INGEST_BATCH_MISSING", f"no batch.json in {self.folder}")
        self.batch: Batch = batch  # type: ignore[assignment]
        self._speeds_path = root / "speeds.json"
        self.speeds = merged_speeds(read_json(self._speeds_path))
        previous = read_json(self.folder / "state.json") or {}
        sources: dict[str, WorkState] = {}
        for source in self.batch["sources"]:
            key = str(source["index"])
            sources[key] = {**new_work_state(), **previous.get("sources", {}).get(key, {})}
        self.state: BatchState = {
            "batch": batch_id,
            "attempt": self.batch["attempt"],
            "updated": time.time(),
            "finished": False,
            "translateStarted": bool(previous.get("translateStarted")),
            "sources": sources,
            "shutdownDone": previous.get("shutdownDone"),
        }
        # Everything is finished and nobody prevented the shutdown the admin asked for.
        self.shut_down = False
        self._documents = settings.documents_dir.resolve()
        self._cleaner = SingleFileCleaner(self._documents.parent)
        self._counted: set[str] = set()
        self._http = httpx.Client()
        self._orchestrator = Orchestrator(settings, self._http)
        # The step at work and when it began, for the state's elapsed time.
        self._current: tuple[WorkState, float] | None = None
        self._saved = 0.0
        self._checked = 0.0
        # Every source this attempt has taken, and where it waits: to be read with the GPU, to be read
        # beside, to be cleaned, to be translated.
        self._taken: list[BatchSource] = []
        self._scanned: deque[BatchSource] = deque()
        self._digital: deque[BatchSource] = deque()
        self._extracted: deque[BatchSource] = deque()
        self._english: list[BatchSource] = []
        self._readers: list[Reader] = []
        self._ended: deque[Reader] = deque()
        self._events: queue.Queue[tuple[Reader, dict[str, Any] | None]] = queue.Queue()
        # What PaddleOCR may use beside a scanned source; None while the GPU is not freed.
        self._gpu_share: int | None = None

    # ---- State, progress and stop ----

    def _save(self) -> None:
        if self._current is not None:
            work, started = self._current
            work["elapsed"] = round(time.monotonic() - started, 1)
        if self._channel is not None:
            if self._current is not None:
                self._send({"work": self._current[0]})
            self._saved = time.monotonic()
            return
        self.state["updated"] = time.time()
        write_atomic(self.folder / "state.json", json.dumps(self.state, ensure_ascii=False))
        self._saved = time.monotonic()

    # A pipe nobody reads any more: the batch's process died, and its reader must not outlive it.
    def _send(self, message: Mapping[str, Any]) -> None:
        assert self._channel is not None
        try:
            self._channel.write(json.dumps(message).encode("ascii") + b"\n")
            self._channel.flush()
        except OSError:
            raise IngestionStopped() from None

    # Called by every step between two pages, segments or lines: the stop takes effect here.
    def checkpoint(self) -> None:
        now = time.monotonic()
        if self._stop_file is not None and now - self._checked >= _STOP_CHECK_SECONDS:
            self._checked = now
            if self._stop_file.exists():
                raise IngestionStopped()
        self._hear()
        if now - self._saved >= _STATE_SECONDS:
            try:
                self._save()
            except OSError as exc:
                # The next call writes it again; a missed heartbeat must not cost the work.
                logger.warning("state_write_failed type=%s", type(exc).__name__)
                self._saved = now

    def _progress(self, work: WorkState) -> Callable[[int, int], None]:
        def progress(done: int, total: int) -> None:
            work["done"], work["total"] = done, total
            if self._current is not None:
                work["elapsed"] = round(time.monotonic() - self._current[1], 1)
                if done > 0 and work["firstDone"] == 0:
                    work["firstDone"], work["firstElapsed"] = done, work["elapsed"]
            self.checkpoint()

        return progress

    # The speed of a step that counted units, without the time before its first one.
    def _remember_step(self, name: str, work: WorkState) -> None:
        self._remember(name, measured_speed(work), 1)

    def _remember(self, name: str, seconds: float | None, units: float) -> None:
        if seconds is None or units <= 0 or seconds <= 0:
            return
        if self._channel is not None:
            self._send({"speed": name, "seconds": seconds, "units": units})
            return
        measured = seconds / units
        self.speeds[name] = round(
            SPEED_SMOOTHING * measured + (1 - SPEED_SMOOTHING) * self.speeds[name], 8
        )
        try:
            write_atomic(self._speeds_path, json.dumps(self.speeds, indent=1))
        except OSError as exc:
            logger.warning("speeds_write_failed type=%s", type(exc).__name__)

    # ---- Paths ----

    def _dir(self, source: BatchSource) -> Path:
        return self.folder / str(source["index"])

    def _output(self, source: BatchSource, step: str) -> Path:
        return self._dir(source) / _OUTPUTS[step]

    def _work(self, source: BatchSource) -> WorkState:
        return self.state["sources"][str(source["index"])]

    def _existing(self, source: BatchSource) -> Path | None:
        """The corpus file this source replaces, as Windows matches names."""
        files = [
            path.relative_to(self._documents).as_posix() for path in self._documents.rglob("*.md")
        ]
        found = find_existing(
            target_path(source["location"], source["subfolder"], source["name"]), files
        )
        return self._documents / found if found is not None else None

    # A file already there is refused unless the admin agreed to replace it. The batch's own text is
    # no conflict: a process that died right after the publication left it there.
    def _refuse_existing(self, source: BatchSource, existing: Path | None) -> None:
        if existing is None or source["replace"]:
            return
        last = self._output(source, source_steps(source, self._work(source)["language"])[-1])
        if not last.is_file() or last.read_bytes() != existing.read_bytes():
            raise IngestionError("INGEST_TARGET_EXISTS", existing.name)

    # ---- The steps ----

    # Nothing from batch.json is trusted as a path: the app checked it, and it is checked again here,
    # where the corpus is written.
    def verify(self, source: BatchSource) -> None:
        location, subfolder, name = source["location"], source["subfolder"], source["name"]
        target = self._documents / target_path(location, subfolder, name)
        if (
            not valid_folder(location)
            or (subfolder and safe_name(subfolder) != subfolder)
            or not name
            or safe_name(name) != name
            or not target.resolve().is_relative_to(self._documents)
        ):
            raise IngestionError("INGEST_PLACE_INVALID", target.name)
        if not (self._documents / location).is_dir():
            raise IngestionError("INGEST_PLACE_MISSING", f"documents/ro/{location}")
        if not fits_windows(name):
            raise IngestionError("INGEST_NAME_TOO_LONG", f"{len(name)} characters")
        self._refuse_existing(source, self._existing(source))
        if source["kind"] == "folder":
            self._merged_dir()
        work = self._work(source)
        if "extract" in work["finished"]:
            return
        if "merge" in work["finished"]:
            work["pages"], work["scannedPages"] = self._count_pages(
                [self._output(source, "merge")], [source["name"]]
            )
            return
        paths = []
        for number, item in enumerate(source["files"]):
            path = self._dir(source) / f"{number}.pdf"
            if not path.is_file() or path.stat().st_size != item["size"]:
                raise IngestionError("INGEST_UPLOAD_INCOMPLETE", item["name"])
            paths.append(path)
        if source["kind"] == "folder":
            found = folder_parts([item["name"] for item in source["files"]])
            if not found.parts:
                raise IngestionError("INGEST_NO_FRAGMENTS", "no pagX-Y.pdf file")
            if found.overlapping:
                first, second = found.overlapping[0]
                raise IngestionError("INGEST_PAGES_OVERLAP", f"{first} and {second}")
            work["warnings"]["verify"] = (
                [{"code": "pages_missing", "ranges": [list(gap) for gap in found.missing]}]
                if found.missing
                else []
            )
        work["pages"], work["scannedPages"] = self._count_pages(
            paths, [item["name"] for item in source["files"]]
        )

    def _count_pages(self, paths: list[Path], names: list[str]) -> tuple[int, int]:
        pages = scanned = 0
        for path, name in zip(paths, names):
            try:
                document = pymupdf.open(path, filetype="pdf")
            except (RuntimeError, ValueError) as exc:
                raise IngestionError("INGEST_PDF_UNREADABLE", f"{name}: {exc}") from exc
            with document:
                if document.needs_pass:
                    raise IngestionError("INGEST_PDF_PASSWORD", name)
                if not len(document):
                    raise IngestionError("INGEST_PDF_EMPTY", name)
                for number in range(len(document)):
                    scanned += looks_scanned(document[number])
                    self.checkpoint()
                pages += len(document)
        return pages, scanned

    # The folder of the merged books: never in the code, read only here (decision D11).
    def _merged_dir(self) -> Path:
        configured = os.environ.get("INGEST_MERGED_PDF_DIR", "").strip()
        if not configured:
            raise IngestionError("INGEST_MERGED_DIR_UNSET", "INGEST_MERGED_PDF_DIR is not set")
        folder = Path(configured)
        if not folder.is_dir():
            raise IngestionError("INGEST_MERGED_DIR_MISSING", f"{folder} does not exist")
        return folder

    def merge(self, source: BatchSource) -> None:
        work = self._work(source)
        names = [item["name"] for item in source["files"]]
        parts = [
            PdfPart(self._dir(source) / f"{index}.pdf", first, last)
            for first, last, index in folder_parts(names).parts
        ]
        report = MergeReport()
        merge_pdfs(
            parts, self._output(source, "merge"), progress=self._progress(work), report=report
        )
        self._remember_step("merge_page", work)
        self._remember("ocr_start", work["firstElapsed"], 1)
        original = {f"{index}.pdf": name for index, name in enumerate(names)}
        work["warnings"]["merge"] = [
            *(
                {"code": "spreads_whole", "file": original[name], "pages": numbers}
                for name, numbers in report.whole.items()
            ),
            *(
                {
                    "code": "page_count",
                    "file": original[name],
                    "expected": expected,
                    "found": found,
                }
                for name, (expected, found) in report.mismatched.items()
            ),
        ]
        work["pages"], work["scannedPages"] = self._count_pages(
            [self._output(source, "merge")], [source["name"]]
        )

    def extract(self, source: BatchSource) -> None:
        work = self._work(source)
        pdf = (
            self._output(source, "merge")
            if source["kind"] == "folder"
            else self._dir(source) / "0.pdf"
        )
        report_path = self._dir(source) / "extraction.json"
        pages, characters = extract_markdown(
            pdf,
            self._output(source, "extract"),
            report_path=report_path,
            title=source["name"],
            progress=self._progress(work),
        )
        # Only a book of one kind of pages tells the speed of that kind.
        scanned = work["scannedPages"] or 0
        if scanned >= 0.95 * pages:
            self._remember_step("scanned_page", work)
        elif scanned == 0:
            self._remember_step("digital_page", work)
        work["pages"], work["characters"] = pages, characters
        entries = (read_json(report_path) or {}).get("pages", [])
        empty = [entry["page"] for entry in entries if not entry.get("lines")]
        uncertain = [
            entry["page"] for entry in entries if entry.get("uncertain") and entry.get("lines")
        ]
        work["warnings"]["extract"] = [
            *([{"code": "pages_uncertain", "pages": uncertain}] if uncertain else []),
            *([{"code": "pages_empty", "pages": empty}] if empty else []),
        ]
        self._detect_language(source)

    # English when over half of the letters of its paragraphs are in English paragraphs, so a
    # Romanian book with English quotes starts no translation (plan 5.1).
    def _detect_language(self, source: BatchSource) -> None:
        work = self._work(source)
        text = normalize_text(self._output(source, "extract").read_text(encoding="utf-8"))
        text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
        english, judged = english_letters(text)
        if source["language"] == "auto":
            work["language"] = "en" if 2 * english > judged else "ro"
        else:
            work["language"] = source["language"]
        work["englishCharacters"] = sum(
            len(piece) for is_english, piece in split_document(text) if is_english
        )
        logger.info(
            "language index=%s english_letters=%s judged_letters=%s language=%s",
            source["index"],
            english,
            judged,
            work["language"],
        )

    # The first cleaning of an English book uses the English dictionary and corpus; the second, after
    # the translation, the Romanian ones (decisions D13, D14).
    def _clean(self, source: BatchSource, before: str, after: str, language: str) -> None:
        started = time.monotonic()
        if language not in self._counted:
            self._cleaner.prepare(language, self.checkpoint)
            self._counted.add(language)
            self._remember("clean_fixed", time.monotonic() - started, 1)
            started = time.monotonic()
        text = self._output(source, before).read_text(encoding="utf-8")
        try:
            cleaned = self._cleaner.clean(
                text,
                language=language,
                stem=f"{source['name']}.pdf",
                exclude=self._existing(source) if source["replace"] else None,
                checkpoint=self.checkpoint,
            )
        except DigitInvariantError as exc:
            # A lost number may be a dose: the source is refused, not published (decision M7).
            missing = [number for _file, numbers in exc.violations for number in numbers]
            raise IngestionError(
                "INGEST_DIGITS_LOST",
                f"{len(missing)} numbers would be lost: {', '.join(missing[:20])}",
            ) from exc
        self._remember("clean_character", time.monotonic() - started, len(text))
        with (self._dir(source) / f"corrections-{after}.tsv").open(
            "w", encoding="utf-8", newline=""
        ) as handle:
            writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
            writer.writerow(("line", "rule", "before", "after", "pass"))
            for iteration, number, rule, old, new in cleaned.corrections:
                writer.writerow((number, rule, old, new, iteration))
        write_atomic(self._output(source, after), cleaned.text)

    def clean(self, source: BatchSource) -> None:
        self._clean(source, "extract", "clean", self._work(source)["language"] or "ro")

    def final_clean(self, source: BatchSource) -> None:
        self._clean(source, "translate", "final_clean", "ro")

    def translate(self, source: BatchSource) -> None:
        work = self._work(source)
        text = normalize_text(self._output(source, "clean").read_text(encoding="utf-8"))
        total = sum(len(piece) for is_english, piece in split_document(text) if is_english)
        work["englishCharacters"] = total
        progress = self._progress(work)
        progress(0, total)
        done = 0

        def count(characters: int) -> None:
            nonlocal done
            done += characters
            progress(min(done, total), total)

        # Beside the batches: a stopped or repeated translation asks only for what is missing.
        cache = PersistentMap(self.root / "translations.jsonl")
        try:
            with httpx.Client(base_url=self._orchestrator.translation_base, timeout=900) as client:
                translator = Translator(client, DEFAULT_MODEL, load_names(self.settings), cache)
                translated, _paragraphs = translate_document(
                    text, source["name"], translator, on_characters=count
                )
        finally:
            cache.close()
        # Segments answered from the cache would make the server look faster than it is.
        if translator.accepted > 20 * translator.cached:
            self._remember_step("translate_character", work)
        left = sum(1 for is_english, _ in split_document(translated) if is_english)
        work["warnings"]["translate"] = [{"code": "english_left", "count": left}] if left else []
        write_atomic(self._output(source, "translate"), translated)

    # ---- Publication ----

    def publish(self, source: BatchSource) -> None:
        """Move the finished text into the corpus, then save the merged PDF and drop the uploads."""
        work = self._work(source)
        last = source_steps(source, work["language"])[-1]
        existing = self._existing(source)
        self._refuse_existing(source, existing)
        target = existing or self._documents / target_path(
            source["location"], source["subfolder"], source["name"]
        )
        if existing is not None and source["replace"]:
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            backup = self.root / "backup" / stamp / existing.relative_to(self._documents)
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(existing, backup)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(".ingest.tmp")
        try:
            shutil.copyfile(self._output(source, last), temporary)
            _replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        work["status"] = "published"
        work["error"] = None
        work["warnings"]["publish"] = []
        merged_kept = False
        if source["kind"] == "folder":
            try:
                self._save_merged(source)
            except (OSError, IngestionError) as exc:
                # The book is already published: the PDF stays in the batch folder (plan 5.1).
                logger.error("merged_pdf_not_saved index=%s reason=%s", source["index"], exc)
                merged_kept = True
                work["warnings"]["publish"] = [
                    {"code": "merged_pdf_kept", "path": str(self._output(source, "merge"))}
                ]
        self._drop_files(source, keep_merged=merged_kept)

    # An existing PDF is never overwritten: the next free "Name (2).pdf" is taken (decision M4).
    def _save_merged(self, source: BatchSource) -> None:
        folder = self._merged_dir()
        temporary = folder / f".ingest-{self.folder.name}-{source['index']}.tmp"
        try:
            shutil.copyfile(self._output(source, "merge"), temporary)
            number = 1
            while True:
                suffix = f" ({number})" if number > 1 else ""
                target = folder / f"{source['name']}{suffix}.pdf"
                number += 1
                if target.exists():
                    continue
                try:
                    # Unlike os.replace, refused on Windows when the name was taken meanwhile.
                    os.rename(temporary, target)
                except FileExistsError:
                    continue
                logger.info("merged_pdf_saved index=%s name=%s", source["index"], target.name)
                return
        finally:
            temporary.unlink(missing_ok=True)

    # The corrections stay for a reading until the batch is closed; everything large goes.
    def _drop_files(self, source: BatchSource, *, keep_merged: bool) -> None:
        for path in self._dir(source).iterdir():
            if path.suffix == ".tsv" or (keep_merged and path == self._output(source, "merge")):
                continue
            try:
                path.unlink()
            except OSError as exc:
                logger.warning("file_kept name=%s type=%s", path.name, type(exc).__name__)

    # ---- Errors ----

    def _record(self, source: BatchSource, step: Step, exc: BaseException) -> None:
        work = self._work(source)
        code = _ERROR_CODE.match(str(exc))
        now = datetime.now(UTC)
        work["status"] = "error"
        error: SourceError = {
            "id": f"{self.batch['id']}:{self.batch['attempt']}:{source['index']}",
            "code": code[1] if code else None,
            "type": type(exc).__name__,
            "message": redact(str(exc)),
            "step": step,
            "timeUtc": now.isoformat(timespec="seconds"),
        }
        work["error"] = error
        logger.error(
            "source_failed index=%s step=%s", source["index"], step, exc_info=(type(exc), exc, None)
        )
        log = self.folder / "process.log"
        command = (
            "$env:PYTHONPATH = 'src'; .venv\\Scripts\\python.exe -m scripts.ingest_sources "
            f"--batch {self.batch['id']} --source {source['index']} --step {step}"
        )
        if self.root != DEFAULT_ROOT:
            command += f' --root "{self.root}"'
        with language_scope(validate_language(self.batch["language"])):
            text = ingestion_report(
                source,
                work,
                error,
                Surroundings(
                    repo_dir=str(ROOT),
                    batch_dir=str(self._dir(source)),
                    log_path=str(log),
                    command=command,
                    trace="".join(traceback.format_exception(exc)),
                    log=_tail(log),
                    server_log=_server_log() if step == "translate" else None,
                    environment=_environment(step, self.root),
                ),
            )
        try:
            write_atomic(self._dir(source) / "error.md", text)
        except OSError as failure:
            logger.error("error_report_failed type=%s", type(failure).__name__)

    # ---- The batch ----

    # Any failure of one source is recorded and the batch goes on (decision M6); only the admin's
    # stop leaves this method as an exception.
    def _guarded(self, source: BatchSource, step: Step, action: Callable[[], None]) -> bool:
        work = self._work(source)
        if work["status"] == "error":
            return False
        work["status"], work["step"] = "running", step
        work["done"] = work["total"] = work["firstDone"] = 0
        work["elapsed"] = work["firstElapsed"] = 0.0
        self._current = (work, time.monotonic())
        self._save()
        logger.info("step_started index=%s step=%s", source["index"], step)
        try:
            action()
        except (IngestionStopped, KeyboardInterrupt):
            raise
        except Exception as exc:
            if self._shares_gpu and _out_of_gpu(exc):
                raise GpuShareTooSmall() from exc
            if self._current is not None:
                work["elapsed"] = round(time.monotonic() - self._current[1], 1)
            self._record(source, step, exc)
            return False
        finally:
            self._current = None
        if step != "verify" and step not in work["finished"]:
            work["finished"].append(step)
        if work["status"] == "running":
            work["status"] = "waiting"
        work["step"] = None
        logger.info("step_finished index=%s step=%s", source["index"], step)
        self._save()
        return True

    def _run_step(self, source: BatchSource, step: Step) -> bool:
        if step in self._work(source)["finished"]:
            return True
        actions: dict[str, Callable[[BatchSource], None]] = {
            "merge": self.merge,
            "extract": self.extract,
            "clean": self.clean,
            "translate": self.translate,
            "final_clean": self.final_clean,
        }
        return self._guarded(source, step, lambda: actions[step](source))

    # A publication belongs to the last cleaning: its failure is that step's, and repeating it finds
    # the text ready.
    def _publish(self, source: BatchSource, step: Step) -> None:
        self._guarded(source, step, lambda: self.publish(source))

    # The finished steps whose files are still there, up to the first one to do again.
    def _kept_steps(self, source: BatchSource) -> list[Step]:
        work = self._work(source)
        kept: list[Step] = []
        for step in source_steps(source, work["language"]):
            if step not in work["finished"] or not self._output(source, step).is_file():
                break
            kept.append(step)
        return kept

    def run(self) -> None:
        try:
            self._take_new()
            while True:
                self._process()
                self.state["finished"] = True
                self._save()
                # The app queues a source in batch.json, then looks whether this process has finished:
                # in this order, none is left between the two.
                if not self._take_new() and not self._count_down():
                    return
                self.state["finished"] = False
                self._save()
        finally:
            self.state["shutdownAt"] = None
            for source in self._taken:
                work = self._work(source)
                if work["status"] in ("waiting", "running"):
                    work["status"], work["step"] = "stopped", None
            self.state["finished"] = True
            self._save()

    # The last moments before the shutdown: a stop, the box unticked or a new source prevents it.
    def _count_down(self) -> bool:
        """Wait while the shutdown can be prevented; True when a source came instead."""
        deadline = time.time() + _SHUTDOWN_SECONDS
        while shutdown_wanted(self.batch, self.state):
            if self._is_receiving():
                # The admin is still adding: the last moments begin after that.
                deadline = time.time() + _SHUTDOWN_SECONDS
                self.state["shutdownAt"] = None
            elif self.state.get("shutdownAt") is None:
                self.state["shutdownAt"] = deadline
                self._save()
                logger.info("shutdown_countdown seconds=%s", _SHUTDOWN_SECONDS)
            if time.time() >= deadline:
                self.shut_down = True
                self.state["shutdownDone"] = time.time()
                return False
            time.sleep(1.0)
            self.checkpoint()
            if self._take_new():
                self.state["shutdownAt"] = None
                return True
        return False

    def _is_receiving(self) -> bool:
        """Whether a source of the batch is being uploaded right now."""
        newest = 0.0
        for source in self.batch["sources"]:
            if source.get("uploading", False) and not source["gone"]:
                folder = self._dir(source)
                for path in (folder, *folder.glob("*.pdf")):
                    try:
                        newest = max(newest, path.stat().st_mtime)
                    except OSError:
                        continue
        return time.time() - newest < _UPLOAD_SILENCE_SECONDS

    def _take_new(self) -> bool:
        """Take the sources of `run` not taken yet: at the start all of them, later the added ones."""
        batch = read_json(self.folder / "batch.json")
        # Unreadable at the moment the app replaces it: the next call reads it.
        if batch is None or batch.get("attempt") != self.batch["attempt"]:
            return False
        self.batch = batch  # type: ignore[assignment]
        known = {source["index"] for source in self._taken}
        published = {
            index for index, work in self.state["sources"].items() if work["status"] == "published"
        }
        new = [
            source
            for source in self.batch["sources"]
            if source["index"] in self.batch["run"]
            and source["index"] not in known
            and not source["gone"]
            and str(source["index"]) not in published
        ]
        if not new:
            return False
        for source in new:
            self._taken.append(source)
            work = self.state["sources"].setdefault(str(source["index"]), new_work_state())
            work["finished"] = self._kept_steps(source)
            work["status"], work["step"], work["error"] = "waiting", None, None
            work["done"] = work["total"] = 0
            (self._dir(source) / "error.md").unlink(missing_ok=True)
        logger.info("sources_taken indexes=%s", [source["index"] for source in new])
        self._save()
        for source in new:
            if self._guarded(source, "verify", lambda source=source: self.verify(source)):  # type: ignore[misc]
                work = self._work(source)
                if "extract" in work["finished"]:
                    self._extracted.append(source)
                elif is_scanned(source, work):
                    self._scanned.append(source)
                else:
                    self._digital.append(source)
        return True

    def _process(self) -> None:
        while True:
            self._read()
            if not self._english:
                return
            self._translate()

    def _translate(self) -> None:
        sources, self._english = self._english, []
        self._gpu_share = None
        self._translate_all([s for s in sources if "translate" not in self._work(s)["finished"]])
        for source in sources:
            if "translate" in self._work(source)["finished"] and self._run_step(
                source, "final_clean"
            ):
                self._publish(source, "final_clean")

    # ---- The sources read side by side ----

    def _read(self) -> None:
        """Read what waits and publish each Romanian source once it is read."""
        try:
            while True:
                self._take_new()
                self._fill_readers()
                if self._extracted:
                    source = self._extracted.popleft()
                    if self._run_step(source, "clean"):
                        if self._work(source)["language"] == "en":
                            self._english.append(source)
                        else:
                            self._publish(source, "clean")
                elif self._readers:
                    self._hear(_STOP_CHECK_SECONDS)
                elif not (self._scanned or self._digital):
                    return
                self.checkpoint()
                while self._ended:
                    self._reader_ended(self._ended.popleft())
        except IngestionStopped:
            # The readers watch the same file; each ends after the page it is at.
            deadline = time.monotonic() + _READER_STOP_SECONDS
            for reader in self._readers:
                reader.wait(deadline - time.monotonic())
            # A source finished meanwhile is not read again by the next start.
            self._hear()
            raise
        finally:
            for reader in self._readers:
                reader.kill()
            self._readers.clear()

    def _fill_readers(self) -> None:
        if (self._scanned or self._digital) and self._gpu_share is None:
            if not self._free_gpu([*self._scanned, *self._digital]):
                self._scanned.clear()
                self._digital.clear()
                return
            self._gpu_share = _memory_beside()
        free = len(self._readers) < READERS
        if self._scanned and free and not any(reader.scanned for reader in self._readers):
            self._start_reader(self._scanned.popleft(), _OCR_MEMORY_MB, False)
        while self._digital and len(self._readers) < READERS:
            share = self._gpu_share or _OCR_MIN_MEMORY_MB
            self._start_reader(self._digital.popleft(), share, True)

    def _hear(self, seconds: float = 0.0) -> None:
        """Take what the readers have sent, waiting at most `seconds` for a first message."""
        while self._readers:
            try:
                reader, message = self._events.get(block=seconds > 0, timeout=seconds)
            except queue.Empty:
                return
            seconds = 0.0
            if message is None:
                self._ended.append(reader)
            else:
                self._take(reader, message)

    def _start_reader(self, source: BatchSource, memory_mb: int, shared: bool) -> None:
        command = [sys.executable, "-m", "scripts.ingest_sources", "--batch", self.batch["id"]]
        command += ["--root", str(self.root), "--read", str(source["index"])]
        if self._stop_file is not None:
            command += ["--stop-file", str(self._stop_file)]
        start = {"work": self._work(source), "shared": shared}
        logger.info("reader_started index=%s gpu_memory_mb=%s", source["index"], memory_mb)
        try:
            self._readers.append(Reader(source, command, start, memory_mb, self._events))
        except OSError as exc:
            self._record(source, "merge" if source["kind"] == "folder" else "extract", exc)
            self._save()

    def _take(self, reader: Reader, message: dict[str, Any]) -> None:
        if "work" in message:
            self.state["sources"][str(reader.source["index"])] = message["work"]
        elif "speed" in message:
            self._remember(message["speed"], message["seconds"], message["units"])
        elif message.get("crowded"):
            reader.crowded = True

    def _reader_ended(self, reader: Reader) -> None:
        self._readers.remove(reader)
        source, code = reader.source, reader.exit_code
        work = self._work(source)
        logger.info("reader_ended index=%s code=%s", source["index"], code)
        if code == STOPPED_EXIT:
            raise IngestionStopped()
        if reader.crowded:
            logger.warning("reader_crowded index=%s", source["index"])
            work["status"], work["step"] = "waiting", None
            work["done"] = work["total"] = 0
            self._scanned.append(source)
        elif code != 0:
            step = work["step"] or ("merge" if source["kind"] == "folder" else "extract")
            self._record(
                source,
                step,
                IngestionError("INGEST_PROCESS_DIED", f"the reader's exit code {code}"),
            )
        elif work["status"] != "error":
            self._extracted.append(source)
        self._save()

    def read_source(self, index: int, start: Mapping[str, Any]) -> None:
        """In a reader: merge and extract one source, whose state so far comes in `start`."""
        source = next(s for s in self.batch["sources"] if s["index"] == index)
        self.state["sources"][str(index)] = start["work"]
        self._shares_gpu = bool(start["shared"])
        try:
            if source["kind"] != "folder" or self._run_step(source, "merge"):
                self._run_step(source, "extract")
        except GpuShareTooSmall:
            self._send({"crowded": True})
        else:
            self._send({"work": self._work(source)})

    # A GPU that cannot be freed fails every source that still has to be read.
    def _free_gpu(self, sources: list[BatchSource]) -> bool:
        try:
            self._orchestrator.free_gpu(own_translation=self.state["translateStarted"])
        except IngestionError as exc:
            for source in sources:
                self._record(source, "merge" if source["kind"] == "folder" else "extract", exc)
            self._save()
            return False
        self._translation_started(False)
        return True

    def _translation_started(self, value: bool) -> None:
        self.state["translateStarted"] = value
        self._save()

    def _translate_all(self, sources: list[BatchSource]) -> None:
        if not sources:
            return
        ready = False
        try:
            with self._orchestrator.translation_server(
                self.checkpoint, self._translation_started, self.state["translateStarted"]
            ) as seconds:
                ready = True
                if seconds is not None:
                    self._remember("translate_start", seconds, 1)
                for source in sources:
                    self._run_step(source, "translate")
        except IngestionError as exc:
            if ready:
                raise
            # The server never came up: every source waiting for it fails with the same cause.
            for source in sources:
                self._record(source, "translate", exc)
            self._save()

    # For the command of the error text: the step again, alone, without publishing.
    def run_single(self, index: int, step: Step) -> bool:
        source = next((s for s in self.batch["sources"] if s["index"] == index), None)
        if source is None:
            raise IngestionError("INGEST_BATCH_MISSING", f"no source {index} in this batch")
        work = self._work(source)
        work["status"], work["error"] = "waiting", None
        if step == "verify":
            return self._guarded(source, step, lambda: self.verify(source))
        work["finished"] = [item for item in work["finished"] if item != step]
        try:
            if step in ("merge", "extract") and not self._free_gpu([source]):
                return False
            if step == "translate":
                self._translate_all([source])
                return work["status"] != "error"
            return self._run_step(source, step)
        finally:
            if work["status"] in ("waiting", "running"):
                work["status"], work["step"] = "stopped", None
            self.state["finished"] = True
            self._save()


# The GPU memory a PaddleOCR may use beside the scanned source's, of what is free before both start.
def _memory_beside() -> int:
    answer = _command_output(
        "nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"
    )
    try:
        free = int((answer or "").splitlines()[0])
    except (IndexError, ValueError):
        logger.warning("gpu_memory_unknown")
        return _OCR_MIN_MEMORY_MB
    return max(_OCR_MIN_MEMORY_MB, free - _OCR_MEMORY_MB - _OCR_RESERVE_MB)


# ---- The surroundings of a failure ----


def _tail(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return "\n".join(log_section(text, "=== ingestion").splitlines()[-_LOG_LINES:])


def _command_output(*command: str) -> str | None:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return (completed.stdout + completed.stderr).strip() or None


def _server_log() -> str | None:
    return _command_output("docker", "logs", "--tail", "100", f"medicina-{TRANSLATION_SERVICE}")


def _environment(step: str, root: Path) -> list[tuple[str, str]]:
    rows = [("Python", f"{platform.python_version()} ({platform.platform()})")]
    versions = []
    for package in _PACKAGES.get(step, ()):
        try:
            versions.append(f"{package} {importlib.metadata.version(package)}")
        except importlib.metadata.PackageNotFoundError:
            versions.append(f"{package} -")
    if versions:
        rows.append(("Packages", ", ".join(versions)))
    if step in ("merge", "extract"):
        # The other environment cannot be imported here; its installed versions are folder names.
        found = [
            folder.name.removesuffix(".dist-info").replace("-", " ")
            for package in _OCR_PACKAGES
            for folder in (ROOT / ".venv-ocr" / "Lib" / "site-packages").glob(
                f"{package}-*.dist-info"
            )
        ]
        rows.append((".venv-ocr", ", ".join(found) or "-"))
    gpu = _command_output(
        "nvidia-smi",
        "--query-gpu=name,memory.used,memory.total",
        "--format=csv,noheader",
    )
    if gpu:
        rows.append(("GPU", gpu.splitlines()[0]))
    holders = _command_output(
        "nvidia-smi",
        "--query-compute-apps=pid,process_name,used_memory",
        "--format=csv,noheader",
    )
    if holders:
        rows.append(("GPU processes", "; ".join(holders.splitlines())))
    free = shutil.disk_usage(root).free / 1024**3
    rows.append(("Disk", f"{free:.1f} GB free on {root.drive or root}"))
    return rows


# The messages keep a private copy of stdout; whatever else is written there (MuPDF's own notes) goes
# to the log with stderr.
def _read_in_this_process(root: Path, batch_id: str, index: int, stop_file: Path | None) -> int:
    channel = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    start = json.loads(sys.stdin.buffer.read())
    settings = Settings.from_env(dotenv=True)
    try:
        Ingestion(root, batch_id, settings, stop_file, channel).read_source(index, start)
    except (IngestionStopped, KeyboardInterrupt):
        return STOPPED_EXIT
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--batch", required=True, help="the batch's folder name")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--stop-file", type=Path, help="the process stops once this file exists")
    parser.add_argument("--source", type=int, help="only this source, with --step")
    parser.add_argument(
        "--step", choices=("verify", *_OUTPUTS), help="repeat only this step, without publishing"
    )
    parser.add_argument(
        "--read", type=int, help="internal: merge and extract this source for the batch's process"
    )
    args = parser.parse_args(argv)
    if not BATCH_ID.fullmatch(args.batch):
        parser.error("--batch must be a batch's folder name")
    if (args.source is None) != (args.step is None):
        parser.error("--source and --step go together")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # One line per request says nothing the progress does not.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    run_at_full_speed()
    if args.read is not None:
        return _read_in_this_process(args.root.resolve(), args.batch, args.read, args.stop_file)
    settings = Settings.from_env(dotenv=True)
    ingestion = Ingestion(args.root.resolve(), args.batch, settings, args.stop_file)
    try:
        if args.step is not None:
            return 0 if ingestion.run_single(args.source, args.step) else 1
        ingestion.run()
    except (IngestionStopped, KeyboardInterrupt):
        logger.info("ingestion_stopped batch=%s", args.batch)
        return STOPPED_EXIT
    logger.info("ingestion_finished batch=%s", args.batch)
    if ingestion.shut_down:
        # The host agent shuts Windows down when this process has ended (shutdownDone in state.json).
        logger.info("computer_shutdown_handed_to_agent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
