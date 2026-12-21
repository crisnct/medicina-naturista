"""The safety lists level of the learning: the product safety lists and, on request, the warnings
(plan 2026-11-30).

Started by scripts.build_knowledge for the safety lists. The safety lists are what the bilingual extension of
the index build wrote after the rankings (HERB_SAFETY_EXTENSION_PRODUCTS): the model's own
knowledge about the chosen products, asked once per product for both languages, merged without
exact duplicates, filtered, validated and published for both languages in one pass. Without the extension there is nothing to build and
the level counts as published at once. With `--caution` it instead recomputes the warnings (the
caution ranking) of the active positive ranking and publishes them, without a model: the learning
window's "Warnings" command; they stay out of the chain because they are only built on request. The
data stays in the herb tables; a run here is the control row of the window.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Mapping
from typing import Any

from backend.ai.knowledge_index_levels import safety_model, safety_prompt_sha256
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.config import Settings, safety_vllm_choice
from backend.core.errors import ApplicationError, OperationCancelled, OperationTimedOut
from backend.core.language import LANGUAGES, RANKING_LANGUAGE, language_scope
from backend.core.learning import SAFETY_LEVEL, dataset_counters
from scripts.knowledge_rankings_build import host_settings
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = SAFETY_LEVEL
# Seconds between two reads of the run's counters.
PROGRESS_SECONDS = 5.0


def build_safety(
    repository: KnowledgeRepository,
    settings: Settings,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    from scripts.herb_index_requests import release_index_model
    from scripts.herb_safety_index import run_safety_index

    settings = host_settings(settings)
    model = safety_model(settings)
    prompt_sha = safety_prompt_sha256(settings)
    runs: dict[str, int] = {}
    counters: dict[str, dict[str, Any]] = {}
    for language in LANGUAGES:
        run = repository.resumable_run(language, LEVEL, model, prompt_sha)
        if run is None:
            counters[language] = {}
            runs[language] = repository.create_run(language, LEVEL, model, prompt_sha, {})
        else:
            runs[language], counters[language] = run.run_id, run.counters
            counters[language]["resumed"] = int(counters[language].get("resumed", 0)) + 1
        counters[language].update(
            index_generation=repository.index_generation(),
            extension=bool(settings.herb_safety_extension_products),
            phase="safety" if settings.herb_safety_extension_products else "done",
        )
        counters[language].pop("dataset_size", None)
        counters[language].update(dataset_counters(size))
        repository.start_run(runs[language], 0, 0)
        repository.progress(runs[language], 0, counters[language])
    began = time.monotonic()
    figures: dict[str, Any] = {}
    finished = threading.Event()

    def write_progress(done: int | None = None, total: int | None = None) -> None:
        done = int(figures.get("safety_batches_completed", 0)) if done is None else done
        total = int(figures.get("safety_batches", 0)) if total is None else total
        # The work is one pass for both languages: the first language's row carries its units.
        for language, run_id in runs.items():
            own = language == LANGUAGES[0]
            if done and own:
                counters[language]["seconds_per_unit"] = round((time.monotonic() - began) / done, 3)
            # The products the model still has to read are the popup's "all" total.
            if figures.get("safety_products_pending"):
                counters[language]["dataset_total"] = int(figures["safety_products_pending"])
            repository.start_run(run_id, total if own else 0, min(done, total) if own else 0)
            repository.progress(run_id, min(done, total) if own else 0, counters[language])

    # The coordinators fill `figures` from their own threads; the units are the product requests.
    def watch() -> None:
        while not finished.wait(PROGRESS_SECONDS):
            try:
                write_progress()
            except Exception:  # a progress write never stops the build
                logger.warning("knowledge_progress_not_written level=%s", LEVEL, exc_info=True)

    def cancel() -> None:
        if stop is not None and stop.requested():
            raise OperationCancelled()

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    requests = 0
    try:
        if settings.herb_safety_extension_products:
            prepared = run_safety_index(settings, cancel=cancel, counters=figures, limit=size)
            requests = int(prepared.get("product_safety_ai_requests", 0))
            if prepared.get("status") != "warmed":
                for run_id in (prepared["run_id_ro"], prepared["run_id_en"]):
                    run_safety_index(settings, publish=run_id)
    except OperationTimedOut as exc:
        # The time budget, not the admin, stopped it (P5): a failure, resumed from the cache.
        finished.set()
        _finish(repository, runs, counters, figures, "failed")
        raise ApplicationError(
            "KNOWLEDGE_TIME_BUDGET_EXPIRED",
            f"HERB_SAFETY_BUILD_TIMEOUT_SECONDS={settings.herb_safety_build_timeout_seconds} ran out",
        ) from exc
    except OperationCancelled:
        finished.set()
        _finish(repository, runs, counters, figures, "paused")
        raise BuildStopped() from None
    except BaseException:
        finished.set()
        _finish(repository, runs, counters, figures, "failed")
        raise
    finally:
        finished.set()
        thread.join(timeout=2)
        # Free the host Ollama's memory. A vLLM server is stopped by the extension itself.
        released: set[str] = set()
        ollama_model = "" if safety_vllm_choice(settings) else settings.herb_safety_generation_model
        for name in (settings.herb_association_ai_model, ollama_model):
            if name and name not in released:
                released.add(name)
                release_index_model(_with_model(settings, name))
    total = int(figures.get("safety_batches", 0))
    # A run on part of the products only filled the cache: the published lists stay as they are.
    warmed = (
        size is not None
        and bool(settings.herb_safety_extension_products)
        and figures.get("progress_stage") == "ready"
        and figures.get("status") == "warmed"
    )
    for code, run_id in runs.items():
        counters[code].update(
            phase="warmed" if warmed else "done",
            seconds=round(time.monotonic() - began, 1),
            requests=requests,
        )
        own = code == LANGUAGES[0]
        repository.start_run(run_id, total if own else 0, total if own else 0)
        repository.progress(run_id, total if own else 0, counters[code])
        repository.set_status(run_id, "ready", counters[code])
        if not warmed:
            # A run that went on as one on all the products is not "on N products".
            counters[code].pop("dataset_size", None)
            repository.progress(run_id, total if own else 0, counters[code])
            repository.publish(run_id, code, LEVEL)
    return {
        "level": LEVEL,
        "language": LANGUAGES[0],
        "run_id": runs[LANGUAGES[0]],
        "published": not warmed,
        "items": {"requests": requests},
    }


# The warnings of the active positive ranking, prepared from the local rules and the stored answers
# and published; Romanian like the ranking, which English reads. No model, a few seconds.
def build_warnings(settings: Settings) -> dict[str, Any]:
    from scripts.caution_herb_ranking import run_caution_ranking

    published: dict[str, Any] = {}
    with language_scope(RANKING_LANGUAGE):
        prepared = run_caution_ranking(settings)
        published[RANKING_LANGUAGE] = run_caution_ranking(settings, publish=prepared["run_id"])
    return {"level": LEVEL, "warnings": True, "published": True, "runs": published}


def _with_model(settings: Settings, name: str) -> Settings:
    from dataclasses import replace

    return replace(settings, herb_association_ai_model=name)


# A stopped or failed run keeps its progress; the next start continues it from the cache.
def _finish(
    repository: KnowledgeRepository,
    runs: Mapping[str, int],
    counters: Mapping[str, dict[str, Any]],
    figures: Mapping[str, Any],
    status: str,
) -> None:
    total = int(figures.get("safety_batches", 0))
    done = min(int(figures.get("safety_batches_completed", 0)), total)
    for language, run_id in runs.items():
        own = language == LANGUAGES[0]
        repository.start_run(run_id, total if own else 0, done if own else 0)
        repository.progress(run_id, done if own else 0, counters[language])
        repository.set_status(run_id, status, counters[language])
