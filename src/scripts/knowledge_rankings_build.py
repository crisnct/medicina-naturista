"""The rankings level of the learning: the positive herb rankings and the condition scores (plan
2026-11-30).

Started by scripts.build_knowledge for the rankings, for both index languages. It is the part of the index
build that came after the index itself: for each language the AI classification of the
herb-condition pairs (cached, so a rerun on an unchanged index takes seconds and a first run hours),
its publication together with the warnings projection and, without a model, the scores N1, N2 and N3
of every product and condition that the tops of the chat sort by. The data stays in the herb tables;
a run here is the control row of the learning window: status, requests done of those to send, time.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

import httpx

from backend.ai.knowledge_index_levels import positive_prompt_sha256
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.config import Settings
from backend.core.errors import ApplicationError, OperationCancelled, OperationTimedOut
from backend.core.language import Language
from backend.core.learning import POSITIVE_LEVEL, dataset_counters
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = POSITIVE_LEVEL
# Seconds between two writes of the progress counters.
PROGRESS_SECONDS = 5.0
# The host agent waits up to 60 s for Ollama to answer after starting it.
OLLAMA_START_TIMEOUT_SECONDS = 90.0


# The same Ollama through its address on the host: Compose reaches it by the name the containers
# use, a process on the Windows host through the loopback (as the index build always did).
def host_settings(settings: Settings) -> Settings:
    import sys

    base = urlsplit(settings.herb_association_ai_base)
    if sys.platform == "win32" and base.hostname == "host.docker.internal":
        authority = "127.0.0.1" + (f":{base.port}" if base.port is not None else "")
        return replace(settings, herb_association_ai_base=base._replace(netloc=authority).geturl())
    return settings


# The host Ollama may be stopped (its tray app quit, or a Colibri report stopped it): the host agent
# starts it through the orchestrator's relay and answers at once when it already runs. Without an
# orchestrator the call is skipped and the analysis reports the refused connection itself.
def ensure_ollama(settings: Settings) -> None:
    url = f"http://127.0.0.1:{settings.llm_orchestrator_host_port}/host-agent/ollama/start"
    try:
        httpx.post(url, timeout=OLLAMA_START_TIMEOUT_SECONDS).raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("ollama_start_skipped type=%s", type(exc).__name__)


# The figures of the analysis the page shows under the progress of the rankings.
DETAIL_COUNTERS = (
    "pairs",
    "ambiguous",
    "cache_hits",
    "batches",
    "herbs_pending",
    "reference_names",
)


def build_rankings(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    from backend.ai.herb_condition_scores import rebuild_condition_scores
    from scripts.herb_index_requests import release_index_model
    from scripts.positive_herb_ranking import refresh_positive_ranking

    settings = host_settings(settings)
    model = settings.herb_association_ai_model
    prompt_sha = positive_prompt_sha256(settings)
    run = repository.resumable_run(language, LEVEL, model, prompt_sha)
    if run is None:
        counters: dict[str, Any] = {}
        speed = repository.previous_speed(LEVEL, model)
        if speed is not None:
            counters["seconds_per_unit"] = speed
        run_id = repository.create_run(language, LEVEL, model, prompt_sha, counters)
    else:
        run_id, counters = run.run_id, run.counters
        counters["resumed"] = int(counters.get("resumed", 0)) + 1
        logger.info("knowledge_resume language=%s level=%s run=%s", language, LEVEL, run_id)
    counters.update(index_generation=repository.index_generation(), phase="classifying")
    counters.pop("dataset_size", None)
    counters.update(dataset_counters(size))
    repository.start_run(run_id, 0, 0)
    repository.progress(run_id, 0, counters)
    began = time.monotonic()
    last_progress = 0.0
    totals = [0, 0]
    started: list[bool] = []

    def start_model() -> None:
        ensure_ollama(settings)
        started.append(True)

    # Between two requests of the model, never inside one: the answers already given are cached.
    def cancel() -> None:
        if stop is not None and stop.requested():
            raise OperationCancelled()

    def progress(figures: Mapping[str, Any]) -> None:
        nonlocal last_progress
        totals[0], totals[1] = int(figures.get("completed", 0)), int(figures.get("batches", 0))
        # What the analysis found, for the popup's details (see learning_details()).
        for name in DETAIL_COUNTERS:
            if isinstance(figures.get(name), int):
                counters[name] = figures[name]
        # The plants the model still has to read are the popup's "all" total.
        if figures.get("herbs_pending"):
            counters["dataset_total"] = int(figures["herbs_pending"])
        now = time.monotonic()
        if now - last_progress < PROGRESS_SECONDS and totals[0] < totals[1]:
            return
        last_progress = now
        if totals[0]:
            counters["seconds_per_unit"] = round((now - began) / totals[0], 3)
        repository.start_run(run_id, totals[1], totals[0])
        repository.progress(run_id, totals[0], counters)

    scores: dict[str, Any] = {}

    # The scores of the prepared run, before it replaces the published one (P4): a failure leaves
    # the published ranking and its condition tops as they were.
    def score(prepared_run: str, source: Any) -> None:
        counters["phase"] = "scores"
        repository.progress(run_id, totals[0], counters)
        scored = time.monotonic()
        scores.update(rebuild_condition_scores(prepared_run, source=source))
        counters["scores_seconds"] = round(time.monotonic() - scored, 1)

    try:
        summary = refresh_positive_ranking(
            settings,
            cancel=cancel,
            on_progress=progress,
            herb_limit=size,
            # Only when there is something to ask.
            start_model=start_model,
            before_publish=score,
        )
        if summary.get("status") == "warmed":
            # A run on part of the plants only fills the cache: nothing to rank or publish, the
            # published ranking stays as it is.
            counters.update(
                phase="warmed",
                seconds=round(time.monotonic() - began, 1),
                requests=int(summary.get("requests", 0)),
            )
            repository.start_run(run_id, totals[1], totals[1])
            repository.progress(run_id, totals[1], counters)
            repository.set_status(run_id, "ready", counters)
            return {
                "language": language,
                "level": LEVEL,
                "run_id": run_id,
                "published": False,
                "items": {"requests": int(summary.get("requests", 0))},
            }
        # A run that went on as one on all the plants is not "on N plants".
        counters.pop("dataset_size", None)
        counters["stage_seconds"] = {
            **summary.get("stage_seconds", {}),
            "scores": counters.pop("scores_seconds", 0.0),
        }
    except OperationTimedOut as exc:
        # The time budget, not the admin, stopped it (P5): a failure, resumed from the cache.
        _finish(repository, run_id, totals, counters, "failed")
        raise ApplicationError(
            "KNOWLEDGE_TIME_BUDGET_EXPIRED",
            "HERB_ASSOCIATION_BUILD_TIMEOUT_SECONDS="
            f"{settings.herb_association_build_timeout_seconds} ran out",
        ) from exc
    except OperationCancelled:
        _finish(repository, run_id, totals, counters, "paused")
        raise BuildStopped() from None
    except BaseException:
        _finish(repository, run_id, totals, counters, "failed")
        raise
    finally:
        # The model is the host Ollama's: free its memory, as the index build always did.
        if started:
            release_index_model(settings)
    counters.update(
        phase="done",
        seconds=round(time.monotonic() - began, 1),
        requests=int(summary.get("requests", 0)),
        cache_hits=int(summary.get("cache_hits", 0)),
        score_rows=int(scores.get("rows", 0)),
    )
    repository.start_run(run_id, totals[1], totals[1])
    repository.progress(run_id, totals[1], counters)
    repository.set_status(run_id, "ready", counters)
    repository.publish(run_id, language, LEVEL)
    return {
        "language": language,
        "level": LEVEL,
        "run_id": run_id,
        "published": True,
        "items": {"requests": int(summary.get("requests", 0))},
    }


# A stopped or failed run keeps its progress; the next start continues it from the cache.
def _finish(
    repository: KnowledgeRepository,
    run_id: int,
    totals: list[int],
    counters: dict[str, Any],
    status: str,
) -> None:
    repository.progress(run_id, totals[0], counters)
    repository.set_status(run_id, status, counters)
