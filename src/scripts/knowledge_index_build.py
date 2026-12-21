"""The index level of the learning: the index itself (plan 2026-11-30, section 3).

Started by scripts.build_knowledge for the index. It runs the incremental index sync of
scripts/build_hybrid_index.py (fragmentation, embeddings, the condition clean-up, the herb-condition
associations and the new index generation) in the frame of the other levels: a control row per
language in knowledge_runs with its progress, the stop file, the lock and the admin's messages. The
data and whether the index is published stay in the index tables (sync_metadata); a run here only
carries the status, the files done and the time. The sync publishes in several transactions, so a
stop or a crash leaves the publication marker and the next start continues from the documents
already written.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

from backend.ai.knowledge_index_levels import index_prompt_sha256
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.config import Settings
from backend.core.language import LANGUAGES
from backend.core.learning import INDEX_LEVEL, dataset_counters
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = INDEX_LEVEL
# Seconds between two writes of the progress counters.
PROGRESS_SECONDS = 5.0
# Seconds of computed vectors before their speed is trusted for the time left.
RATE_SECONDS = 10.0
# A process that wrote fewer files than this says nothing about the speed of a whole index (the
# server's start and a few large files would dominate), so the earlier figure is kept.
MEASURED_FILES = 100


def build_index(
    repository: KnowledgeRepository,
    settings: Settings,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    # Imported here: the module loads the process pool and the herb catalogs.
    from scripts import build_hybrid_index as index_build

    model_name = index_build.DEFAULT_MODEL
    prompt_sha = index_prompt_sha256(model_name)
    runs: dict[str, int] = {}
    counters: dict[str, dict[str, Any]] = {}
    done: dict[str, int] = dict.fromkeys(LANGUAGES, 0)
    began = time.monotonic()
    last_progress = 0.0
    # The files to write before the dataset size cut them: the popup's "all" total.
    overall = [0]
    # The files this process wrote, whether it computed vectors, and the first measure of their
    # speed (when, how many windows).
    written = [0]
    embedding = [False]
    first: list[tuple[float, int]] = []

    def plan(files: Mapping[str, int]) -> None:
        # Known after the scan: the files to write per language. A resumed run keeps what an
        # earlier process already wrote (those files are skipped by the scan above).
        # What earlier processes of a resumed run wrote counts in the total.
        already_all = sum(
            repository.run_progress(language, LEVEL)[0]
            for language in LANGUAGES
            if repository.resumable_run(language, LEVEL, model_name, prompt_sha) is not None
        )
        for language in LANGUAGES:
            run = repository.resumable_run(language, LEVEL, model_name, prompt_sha)
            if run is None:
                run_id = repository.create_run(language, LEVEL, model_name, prompt_sha, {})
                counters[language] = {}
                already = 0
            else:
                run_id, counters[language] = run.run_id, run.counters
                counters[language]["resumed"] = int(counters[language].get("resumed", 0)) + 1
                already = repository.run_progress(language, LEVEL)[0]
            runs[language] = run_id
            done[language] = already
            counters[language].update(embedding_model=model_name, phase="indexing")
            counters[language].pop("dataset_size", None)
            counters[language].pop("embedding", None)
            counters[language].pop("eta_seconds", None)
            counters[language].update(dataset_counters(size))
            if overall[0] + already_all:
                counters[language]["dataset_total"] = overall[0] + already_all
            repository.start_run(run_id, already + files.get(language, 0), already)
            repository.progress(run_id, already, counters[language])

    def document(source: Any, _written: int, _total: int) -> None:
        nonlocal last_progress
        language = str(source.language)
        done[language] += 1
        written[0] += 1
        now = time.monotonic()
        if now - last_progress < PROGRESS_SECONDS:
            return
        last_progress = now
        total = sum(done.values())
        counters[language]["seconds_per_unit"] = round((now - began) / max(total, 1), 3)
        repository.progress(runs[language], done[language], counters[language])

    # The time left while vectors are computed: the windows left at the speed so far. The files are
    # no measure of it, since their sizes differ a thousandfold.
    def vectors(computed: int, total: int) -> None:
        nonlocal last_progress
        embedding[0] = True
        now = time.monotonic()
        if computed and not first:
            first.append((now, computed))
        if total and now - last_progress < PROGRESS_SECONDS:
            return
        last_progress = now
        eta = None
        if first and now - first[0][0] >= RATE_SECONDS and computed > first[0][1]:
            eta = round((total - computed) * (now - first[0][0]) / (computed - first[0][1]))
        for language, run_id in runs.items():
            counters[language].update(embedding=True, eta_seconds=eta)
            repository.progress(run_id, done[language], counters[language])

    try:
        summary = index_build.build(
            settings.documents_dir,
            model_name,
            sources={"ro": settings.documents_dir, "en": settings.documents_en_dir},
            stop=stop.requested if stop is not None else None,
            on_plan=plan,
            on_document=document,
            limit=size,
            on_total=lambda total: overall.__setitem__(0, total),
            on_embedding=vectors,
        )
    except index_build.BuildInterrupted:
        _finish(repository, runs, counters, done, "paused")
        raise BuildStopped() from None
    except BaseException:
        _finish(repository, runs, counters, done, "failed")
        raise
    generation = repository.index_generation()
    elapsed = time.monotonic() - began
    for language in runs:
        counters[language].update(
            index_generation=generation, phase="done", seconds=round(elapsed, 1)
        )
        # The estimate of the next run starts from a run that computed the vectors of many files;
        # one that reused them would promise a few minutes for half an hour of work.
        counters[language].pop("seconds_per_unit", None)
        if embedding[0] and written[0] >= MEASURED_FILES:
            counters[language]["seconds_per_unit"] = round(elapsed / written[0], 3)
    # A run on all the files that were left to write ends with every unit done.
    for language, run_id in runs.items():
        total = repository.run_progress(language, LEVEL)[1]
        repository.progress(run_id, total, counters[language])
        repository.set_status(run_id, "ready", counters[language])
        repository.publish(run_id, language, LEVEL)
    return {
        "level": LEVEL,
        "published": True,
        "language": LANGUAGES[0],
        "run_id": runs.get(LANGUAGES[0]),
        "items": {"chunks": summary["chunks_written"]},
        **{key: value for key, value in summary.items() if key not in ("status",)},
    }


# A stopped or failed run keeps its progress; the next start continues it.
def _finish(
    repository: KnowledgeRepository,
    runs: Mapping[str, int],
    counters: Mapping[str, dict[str, Any]],
    done: Mapping[str, int],
    status: str,
) -> None:
    for language, run_id in runs.items():
        repository.progress(run_id, done[language], counters[language])
        repository.set_status(run_id, status, counters[language])
