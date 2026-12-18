"""Level 9 of the learning: the microorganisms each bioactive substance of level 8 acts against
(plan 2026-12-18).

Started by scripts.build_knowledge --level 9. It reads the published level 8's substances and the
microorganism catalog and needs no GPU: the substances' English names alone are sent, 40 per
request and each once, to KNOWLEDGE_L9_MODEL (a cloud model). Every validated answer is cached per
substance, so a stopped run goes on from where it was and a new level 8 asks only its new
substances. The names the model gave are matched to the catalog exactly, by name or alias; those it
does not know are only counted. The run's tables are written in one transaction and published with
the run, which is the control row of the window.
"""

from __future__ import annotations

import logging
import random
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from backend.ai.herb_substance_repository import SubstanceRepository
from backend.ai.knowledge_microbes import catalog_hash
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.ai.substance_microbe_repository import AskedSubstance, MicrobeRepository
from backend.ai.substance_microbes import (
    CACHE_KIND,
    SAMPLE,
    SUBSTANCES_PER_REQUEST,
    MicrobeAnswer,
    MicrobeMatcher,
    SubstanceMicrobes,
    cache_key,
    microbes_prompt,
    parse_answers,
    prompt_sha256,
    request_message,
    resolve,
    validate_answer,
)
from backend.config import Settings
from backend.core.errors import ApplicationError
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import MICROBES_LEVEL, dataset_counters
from scripts.knowledge_cloud import CloudBuild, CloudClient, CloudJob, chunks
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = MICROBES_LEVEL
# The control row's language; the data does not depend on it.
LANGUAGE = RANKING_LANGUAGE
# The choice of a run on part of the substances (--size): reproducible, so a bigger size holds a
# smaller one's substances.
SIZE_SEED = 20261218
# How many of the names outside the catalog the counters keep, the most frequent first: the
# candidates for an alias.
UNMATCHED_KEPT = 100


# The substances of a run on part of level 8.
def _chosen(substances: Sequence[AskedSubstance], size: int | None) -> list[AskedSubstance]:
    if size is None or size >= len(substances):
        return list(substances)
    shuffled = list(substances)
    random.Random(SIZE_SEED).shuffle(shuffled)
    return sorted(shuffled[:size], key=lambda substance: substance.key)


# Every substance's answer, from the cache and then from the model: the missing ones are asked,
# and those still missing or invalid after it once more. The units are the substances.
def _ask(build: CloudBuild, asked: Sequence[AskedSubstance]) -> dict[str, MicrobeAnswer]:
    model = build.client.model
    keys = {substance.key: cache_key(substance.key, model) for substance in asked}
    cached = build.store.cached(list(keys.values()))
    answers: dict[str, MicrobeAnswer] = {}
    for key, stored in keys.items():
        if stored not in cached:
            continue
        # An answer stored under an older validation that no longer passes is asked again.
        try:
            answers[key] = validate_answer(cached[stored])
        except ValueError:
            continue
    build.counters["cache_hits"] = len(answers)
    build.units_total, build.units_done = len(asked), len(answers)
    build.write(force=True)
    began, asked_from = time.monotonic(), build.units_done
    names = {substance.key: substance.name_en for substance in asked}

    def handle(job: CloudJob, text: str) -> None:
        try:
            found = parse_answers(text, len(job.units))
        except ValueError:
            build.invalid()
            return
        build.store.save_answers(
            model,
            [
                (keys[job.units[position]], CACHE_KIND, job.units[position], SAMPLE, a.payload())
                for position, a in found.items()
            ],
        )
        for position, answer in found.items():
            answers[job.units[position]] = answer
            build.counters["invalid_entries"] = (
                int(build.counters.get("invalid_entries", 0)) + answer.dropped
            )
        build.units_done = len(answers)
        if build.units_done > asked_from:
            build.counters["seconds_per_unit"] = round(
                (time.monotonic() - began) / (build.units_done - asked_from), 3
            )

    system = microbes_prompt()
    for _attempt in range(2):
        jobs = [
            CloudJob(SAMPLE, chunk, system, request_message([names[key] for key in chunk]))
            for chunk in chunks(
                [substance.key for substance in asked if substance.key not in answers],
                SUBSTANCES_PER_REQUEST,
            )
        ]
        build.send(jobs, handle)
    return answers


def build_microbes(
    repository: KnowledgeRepository,
    settings: Settings,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    model = settings.knowledge_l9_model
    store = SubstanceRepository()
    data = MicrobeRepository()
    substances_run_id, substances = data.read_substances()
    if substances_run_id is None:
        raise ApplicationError(
            "KNOWLEDGE_LOWER_LEVEL_REQUIRED",
            "level 9 asks about the substances of the published level 8, and there is none",
        )
    asked = _chosen(substances, size)
    partial = size if len(asked) < len(substances) else None
    prompt_sha = prompt_sha256(catalog_hash(repository.microbe_entries()))
    run = repository.resumable_run(LANGUAGE, LEVEL, model, prompt_sha, partial)
    if run is None:
        counters: dict[str, Any] = {}
        speed = repository.previous_speed(LEVEL, model)
        if speed is not None:
            counters["seconds_per_unit"] = speed
        counters.update(dataset_counters(partial))
        run_id = repository.create_run(LANGUAGE, LEVEL, model, prompt_sha, counters)
    else:
        run_id, counters = run.run_id, run.counters
        counters["resumed"] = int(counters.get("resumed", 0)) + 1
        logger.info("knowledge_resume language=%s level=%s run=%s", LANGUAGE, LEVEL, run_id)
    for name in (
        "requests",
        "invalid_requests",
        "invalid_entries",
        "unpriced_requests",
        "input_tokens",
        "output_tokens",
    ):
        counters.pop(name, None)
    # The level 8 run it was asked about: DEPENDENCIES compares it with the published one.
    counters.update(phase="microbes", dataset_total=len(substances), l8_run_id=substances_run_id)
    build = CloudBuild(repository, store, CloudClient(settings, model), run_id, counters, stop)
    build.units_total = len(asked)
    build.write(force=True)
    began = time.monotonic()
    try:
        if not settings.deepseek_api_key():
            raise ApplicationError(
                "KNOWLEDGE_MODEL_KEY_MISSING",
                f"DEEPSEEK_API_KEY is not set; level 9 asks {model} through DeepSeek's API",
            )
        build.begin_costs(LEVEL)
        answers = _ask(build, asked)
        counters["phase"] = "storing"
        build.write(force=True)
        matcher = MicrobeMatcher(data.read_catalog())
        results = {key: resolve(answer, matcher) for key, answer in answers.items()}
        data.write_run(run_id, substances_run_id, asked, results)
    except (BuildStopped, KeyboardInterrupt):
        _finish(build, "paused")
        raise BuildStopped() from None
    except BaseException:
        _finish(build, "failed")
        raise
    counters.update(
        phase="done",
        seconds=round(time.monotonic() - began, 1),
        **_figures(len(asked), answers, results),
        unmatched_names=_unmatched(results),
    )
    build.units_total = build.units_done = len(asked)
    build.write(force=True)
    repository.set_status(run_id, "ready", counters)
    repository.publish(run_id, LANGUAGE, LEVEL)
    return {
        "language": LANGUAGE,
        "level": LEVEL,
        "run_id": run_id,
        "published": True,
        "items": {
            "substances": len(asked),
            "microorganisms": counters["microorganisms"],
        },
    }


# What the run found, for its counters: the plan's checks after a run read them.
def _figures(
    asked: int, answers: Mapping[str, MicrobeAnswer], results: Mapping[str, SubstanceMicrobes]
) -> dict[str, int]:
    names = sum(
        len(answer.named(field))
        for answer in answers.values()
        for field in ("bacteria", "fungi", "viruses")
    )
    return {
        "substances": asked,
        "substances_unanswered": asked - len(answers),
        "substances_with_links": sum(bool(found.effects) for found in results.values()),
        "substances_without_any": sum(not found.listed for found in results.values()),
        "links": sum(len(found.effects) for found in results.values()),
        "microorganisms": len({id_ for found in results.values() for id_ in found.effects}),
        "names": names,
        "names_unmatched": sum(len(found.unmatched) for found in results.values()),
        "kind_mismatches": sum(found.kind_mismatches for found in results.values()),
    }


# The names the catalog does not know, the most frequent first.
def _unmatched(results: Mapping[str, SubstanceMicrobes]) -> dict[str, int]:
    counts = Counter(name for found in results.values() for name in found.unmatched)
    return dict(counts.most_common(UNMATCHED_KEPT))


# A stopped or failed run keeps its progress; the next start continues it from the cache.
def _finish(build: CloudBuild, status: str) -> None:
    build.write(force=True)
    build.repository.set_status(build.run_id, status, build.counters)
