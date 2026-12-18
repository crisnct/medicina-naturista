"""Level 9 of the learning: the microorganisms each bioactive substance of level 8 acts against and,
as a second pass, the substances that act against each catalog microorganism (plans 2026-12-18).

Started by scripts.build_knowledge --level 9. It reads the published level 8's substances and the
microorganism catalog and needs no GPU. The substances' English names are sent 40 per request and
each once, then the catalog names of the bacteria, fungi and viruses 25 per request and each once,
to KNOWLEDGE_L9_MODEL (a cloud model). Every validated answer is cached, so a stopped run goes on
from where it was and a new level 8 or catalog asks only what is new. The names the model gave are
matched exactly, to the catalog by name or alias in the first pass and to the level 8 substances in
the second; those it does not know are only counted. The run's tables are written in one
transaction and published with the run, which is the control row of the window.
"""

from __future__ import annotations

import logging
import random
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from backend.ai.herb_substance_repository import SubstanceRepository
from backend.ai.knowledge_microbes import catalog_hash
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.ai.substance_microbe_repository import AskedSubstance, MicrobeRepository
from backend.ai.substance_microbes import (
    CACHE_KIND,
    MICROBE_CACHE_KIND,
    MICROBES_PER_REQUEST,
    SAMPLE,
    SUBSTANCES_PER_REQUEST,
    CatalogMicrobe,
    MicrobeAnswer,
    MicrobeMatcher,
    MicrobeSubstanceAnswer,
    MicrobeSubstances,
    SubstanceMicrobes,
    cache_key,
    microbe_cache_key,
    microbe_line,
    microbe_request_message,
    microbe_substances_prompt,
    microbes_prompt,
    parse_answers,
    parse_microbe_answers,
    prompt_sha256,
    request_message,
    resolve,
    resolve_microbe,
    validate_answer,
    validate_microbe_answer,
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
# The choice of a run on part of the data (--size): reproducible, so a bigger size holds a smaller
# one's substances and microorganisms. A size of N asks N substances and N microorganisms (A20).
SIZE_SEED = 20261218
# How many of the names outside the catalog the counters keep, the most frequent first: the
# candidates for an alias.
UNMATCHED_KEPT = 100

_Item = TypeVar("_Item")


# The items of a run on part of the data, in the order `order` gives.
def _chosen(items: Sequence[_Item], size: int | None, order: Callable[[_Item], Any]) -> list[_Item]:
    if size is None or size >= len(items):
        return list(items)
    shuffled = list(items)
    random.Random(SIZE_SEED).shuffle(shuffled)
    return sorted(shuffled[:size], key=order)


@dataclass(frozen=True)
class _Pass:
    """One kind of request of the level: what is asked, how it is cached and how it is read."""

    # The identity of each unit (a substance key, a microorganism id), its cache key, the line the
    # model sees and the cache's subject text.
    cache_keys: Mapping[Any, str]
    lines: Mapping[Any, str]
    subjects: Mapping[Any, str]
    cache_kind: str
    system: str
    per_request: int
    request: Callable[[Sequence[str]], str]
    parse: Callable[[str, int], Mapping[int, Any]]
    validate: Callable[[Any], Any]


# Every unit's answer of one pass, from the cache and then from the model: the missing ones are
# asked, and those still missing or invalid after it once more. `before` is the units the earlier
# pass has done and `total` those of the whole level, so the card counts both passes as one.
def _ask(build: CloudBuild, spec: _Pass, before: int, total: int) -> dict[Any, Any]:
    model = build.client.model
    cached = build.store.cached(list(spec.cache_keys.values()))
    answers: dict[Any, Any] = {}
    for unit, stored in spec.cache_keys.items():
        if stored not in cached:
            continue
        # An answer stored under an older validation that no longer passes is asked again.
        try:
            answers[unit] = spec.validate(cached[stored])
        except ValueError:
            continue
    build.counters["cache_hits"] = int(build.counters.get("cache_hits", 0)) + len(answers)
    build.units_total, build.units_done = total, before + len(answers)
    build.write(force=True)
    began, asked_from = time.monotonic(), build.units_done

    def handle(job: CloudJob, text: str) -> None:
        try:
            found = spec.parse(text, len(job.units))
        except ValueError:
            build.invalid()
            return
        build.store.save_answers(
            model,
            [
                (
                    spec.cache_keys[job.units[position]],
                    spec.cache_kind,
                    spec.subjects[job.units[position]],
                    SAMPLE,
                    answer.payload(),
                )
                for position, answer in found.items()
            ],
        )
        for position, answer in found.items():
            answers[job.units[position]] = answer
            build.counters["invalid_entries"] = (
                int(build.counters.get("invalid_entries", 0)) + answer.dropped
            )
        build.units_done = before + len(answers)
        if build.units_done > asked_from:
            build.counters["seconds_per_unit"] = round(
                (time.monotonic() - began) / (build.units_done - asked_from), 3
            )

    for _attempt in range(2):
        jobs = [
            CloudJob(
                SAMPLE,
                chunk,
                spec.system,
                spec.request([spec.lines[unit] for unit in chunk]),
            )
            for chunk in chunks(
                [unit for unit in spec.cache_keys if unit not in answers], spec.per_request
            )
        ]
        build.send(jobs, handle)
    return answers


def _substance_pass(build: CloudBuild, asked: Sequence[AskedSubstance]) -> _Pass:
    model = build.client.model
    return _Pass(
        cache_keys={substance.key: cache_key(substance.key, model) for substance in asked},
        lines={substance.key: substance.name_en for substance in asked},
        subjects={substance.key: substance.key for substance in asked},
        cache_kind=CACHE_KIND,
        system=microbes_prompt(),
        per_request=SUBSTANCES_PER_REQUEST,
        request=request_message,
        parse=parse_answers,
        validate=validate_answer,
    )


def _microbe_pass(build: CloudBuild, asked: Sequence[CatalogMicrobe]) -> _Pass:
    model = build.client.model
    return _Pass(
        cache_keys={microbe.id: microbe_cache_key(microbe, model) for microbe in asked},
        lines={microbe.id: microbe_line(microbe) for microbe in asked},
        subjects={microbe.id: microbe_line(microbe) for microbe in asked},
        cache_kind=MICROBE_CACHE_KIND,
        system=microbe_substances_prompt(),
        per_request=MICROBES_PER_REQUEST,
        request=microbe_request_message,
        parse=parse_microbe_answers,
        validate=validate_microbe_answer,
    )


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
    catalog = data.read_catalog()
    asked = _chosen(substances, size, lambda substance: substance.key)
    asked_microbes = _chosen(catalog, size, lambda microbe: microbe.id)
    partial = size if len(asked) < len(substances) or len(asked_microbes) < len(catalog) else None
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
        "cache_hits",
    ):
        counters.pop(name, None)
    # The level 8 run it was asked about: DEPENDENCIES compares it with the published one. The
    # units of the card are the substances and the microorganisms, both passes together.
    counters.update(
        phase="microbes",
        dataset_total=len(substances) + len(catalog),
        l8_run_id=substances_run_id,
    )
    build = CloudBuild(repository, store, CloudClient(settings, model), run_id, counters, stop)
    total = len(asked) + len(asked_microbes)
    build.units_total = total
    build.write(force=True)
    began = time.monotonic()
    try:
        if not settings.deepseek_api_key():
            raise ApplicationError(
                "KNOWLEDGE_MODEL_KEY_MISSING",
                f"DEEPSEEK_API_KEY is not set; level 9 asks {model} through DeepSeek's API",
            )
        build.begin_costs(LEVEL)
        answers = _ask(build, _substance_pass(build, asked), 0, total)
        counters["phase"] = "microorganisms"
        build.write(force=True)
        microbe_answers = _ask(build, _microbe_pass(build, asked_microbes), len(asked), total)
        counters["phase"] = "storing"
        build.write(force=True)
        matcher = MicrobeMatcher(catalog)
        results = {key: resolve(answer, matcher) for key, answer in answers.items()}
        names = {substance.key: substance for substance in substances}
        microbe_results = {
            microbe_id: resolve_microbe(answer, names.keys())
            for microbe_id, answer in microbe_answers.items()
        }
        data.write_run(
            run_id, substances_run_id, asked, results, asked_microbes, microbe_results, names
        )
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
        **_microbe_figures(len(asked_microbes), microbe_answers, microbe_results),
        unmatched_names=_unmatched(results),
        unmatched_substances=_unmatched_substances(microbe_results),
    )
    build.units_total = build.units_done = total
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
            "microorganisms_asked": len(asked_microbes),
            "microorganisms_with_substances": counters["microbes_with_links"],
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


# The second pass's figures: how many microorganisms were asked, answered, answered with an empty
# list (the model knows none), and what became of the names (A18): the plan's gate reads them.
def _microbe_figures(
    asked: int,
    answers: Mapping[int, MicrobeSubstanceAnswer],
    results: Mapping[int, MicrobeSubstances],
) -> dict[str, int]:
    return {
        "microbes_asked": asked,
        "microbes_unanswered": asked - len(answers),
        "microbes_empty": sum(not answer.substances for answer in answers.values()),
        "microbes_with_links": sum(bool(found.effects) for found in results.values()),
        "microbe_links": sum(len(found.effects) for found in results.values()),
        "microbe_names": sum(found.named for found in results.values()),
        "microbe_names_unmatched": sum(len(found.unmatched) for found in results.values()),
    }


# The names the catalog does not know, the most frequent first.
def _unmatched(results: Mapping[str, SubstanceMicrobes]) -> dict[str, int]:
    counts = Counter(name for found in results.values() for name in found.unmatched)
    return dict(counts.most_common(UNMATCHED_KEPT))


# The substance names of the second pass that are no level 8 substance, the most frequent first.
def _unmatched_substances(results: Mapping[int, MicrobeSubstances]) -> dict[str, int]:
    counts = Counter(name for found in results.values() for name in found.unmatched)
    return dict(counts.most_common(UNMATCHED_KEPT))


# A stopped or failed run keeps its progress; the next start continues it from the cache.
def _finish(build: CloudBuild, status: str) -> None:
    build.write(force=True)
    build.repository.set_status(build.run_id, status, build.counters)
