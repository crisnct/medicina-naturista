"""The microbes level of the learning: the microorganisms each bioactive substance acts against
and, as a second pass, the substances that act against each catalog microorganism (plans
2026-12-18).

Started by scripts.build_knowledge for the microbes level. It reads the published substances and the
microorganism catalog and needs no GPU. The substances' English names are sent 40 per request and
each once, then the catalog names of the bacteria, fungi and viruses 25 per request and each once,
to KNOWLEDGE_MICROBES_MODEL (a cloud model). Every validated answer is cached, so a stopped run goes
on from where it was and new substances or a new catalog ask only what is new. The names the model
gave are matched exactly, to the catalog by name or alias in the first pass and to the published
substances in the second; those it does not know are only counted. The run's tables are written in one
transaction and published with the run, which is the control row of the window.

Then the evidence phase (plan 2026-12-19-dovada-pubmed-pentru-l9.md): every pair with a score that
either pass found is searched in PubMed, Europe PMC and ClinicalTrials.gov (plan
2026-12-23-mai-multe-surse-in-dovada-perechilor.md), by the substance's English name and the
microorganism's name and aliases, and the number of results that name both is stored per pair and
source, outside the run. A pair already answered by a source (and not older than 180 days) is not
asked of it again. The readers keep only the pairs with a result from any source.

Then the PubChem phase (plan 2026-12-19-l9-din-pubchem.md, scripts.knowledge_pubchem): the laboratory
measurements of each substance on each microorganism and cancer, stored with the run. A pair measured
with an effect takes its score from the concentration and a pair tested without effect leaves the
formulas, whatever the model said; the other pairs stay, marked untested.
"""

from __future__ import annotations

import logging
import random
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar

from backend.ai.herb_substance_repository import SubstanceRepository
from backend.ai.knowledge_microbes import catalog_hash
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.ai.pair_evidence import (
    KEPT_RESULTS,
    SOURCES,
    Search,
    any_supported,
    due,
    searches,
    supported,
)
from backend.ai.pair_evidence_search import EvidenceSources, SourceError
from backend.ai.pubchem_repository import PubChemRepository
from backend.ai.substance_microbe_repository import AskedSubstance, MicrobeRepository
from backend.ai.substance_microbes import (
    CACHE_KIND,
    CONDITION_CACHE_KIND,
    CONDITIONS_PER_REQUEST,
    MICROBE_CACHE_KIND,
    MICROBES_PER_REQUEST,
    SAMPLE,
    SUBSTANCES_PER_REQUEST,
    CatalogMicrobe,
    ConditionTarget,
    MicrobeAnswer,
    MicrobeMatcher,
    MicrobeSubstanceAnswer,
    MicrobeSubstances,
    SubstanceMicrobes,
    cache_key,
    condition_cache_key,
    condition_line,
    condition_request_message,
    condition_substances_prompt,
    microbe_cache_key,
    microbe_line,
    microbe_request_message,
    microbe_substances_prompt,
    microbes_prompt,
    parse_answers,
    parse_condition_answers,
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
from scripts.knowledge_pubchem import read_pubchem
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
# The evidence phase: searches in flight at once for each source (its client's limiter spaces them)
# and how many answers are written together, so a stopped run keeps what the sources already answered.
EVIDENCE_WORKERS = 4
EVIDENCE_BATCH = 50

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


def _condition_pass(build: CloudBuild, asked: Sequence[ConditionTarget]) -> _Pass:
    model = build.client.model
    return _Pass(
        cache_keys={target.id: condition_cache_key(target, model) for target in asked},
        lines={target.id: condition_line(target) for target in asked},
        subjects={target.id: condition_line(target) for target in asked},
        cache_kind=CONDITION_CACHE_KIND,
        system=condition_substances_prompt(),
        per_request=CONDITIONS_PER_REQUEST,
        request=condition_request_message,
        parse=parse_condition_answers,
        validate=validate_microbe_answer,
    )


# The searches wait only on the client's limiter; the build's thread watches the stop.
def _no_checkpoint() -> None:
    return None


# What the evidence phase did for one kind of pair: the units it counts on the card (a pair and a
# source each), the pairs it covers, those any source found a result for, those whose answers were
# all stored already, and the pairs each source found a result for.
@dataclass(frozen=True)
class _Evidence:
    units: int
    checked: int
    kept: int
    cached: int
    by_source: Mapping[str, int]


# The evidence phase: asks every source the settings leave on (PubMed, Europe PMC, ClinicalTrials.gov)
# about each pair (`subjects` holds the substance's English name, the microorganism's or condition's
# name and its aliases), skipping the answers it already holds. With `conditions` the pairs are of a
# substance and a condition. `before` is the units done so far, so the card goes on counting. A stop
# or a failure keeps every answer received. A source that does not answer is left out and the others
# go on (its pairs are asked again by the next run); when none answers the phase fails.
def _check_pairs(
    build: CloudBuild,
    data: MicrobeRepository,
    settings: Settings,
    subjects: Mapping[tuple[str, int], tuple[str, str, Sequence[str]]],
    before: int,
    conditions: bool = False,
) -> _Evidence:
    pairs = sorted(subjects)
    sources = EvidenceSources(settings)
    try:
        wanted = {pair: searches(*subjects[pair], sources=sources.available) for pair in pairs}
        stored = data.read_evidence(pairs, conditions)
        now = datetime.now(UTC)
        missing = [
            (pair, search)
            for pair in pairs
            for search in wanted[pair]
            if due(stored.get(pair, {}).get(search.source), search, now)
        ]
        units = sum(len(found) for found in wanted.values())
        build.units_total = before + units
        build.units_done = build.units_total - len(missing)
        build.write(force=True)
        if missing:
            _ask_sources(build, data, sources, missing, conditions)
            stored = data.read_evidence(pairs, conditions)
        waiting_pairs = {pair for pair, _ in missing}
    finally:
        sources.close()
    return _Evidence(
        units,
        len(pairs),
        sum(any_supported(stored[pair].values()) for pair in pairs if pair in stored),
        len(pairs) - len(waiting_pairs),
        {
            source: sum(
                supported(stored[pair][source].results)
                for pair in pairs
                if pair in stored and source in stored[pair]
            )
            for source in SOURCES
        },
    )


# The searches of `missing`, the sources side by side: each has its own threads, so one waiting for a
# slow limiter never holds back another's searches. A stop ends in BuildStopped, and what was answered
# is saved.
def _ask_sources(
    build: CloudBuild,
    data: MicrobeRepository,
    sources: EvidenceSources,
    missing: Sequence[tuple[tuple[str, int], Search]],
    conditions: bool,
) -> None:
    failed: dict[str, str] = {}
    found: list[tuple[str, int, str, int, Sequence[str], str]] = []

    def ask(search: Search) -> tuple[int, list[str]] | None:
        # A source that already failed is not asked again: its retries are slow.
        if search.source in failed:
            return None
        try:
            total, items = sources.find(search, KEPT_RESULTS, _no_checkpoint)
        except SourceError as exc:
            failed.setdefault(search.source, str(exc))
            return None
        return total, [identifier for identifier, _ in items]

    began, asked, stopping = time.monotonic(), 0, False
    pools = {source: ThreadPoolExecutor(EVIDENCE_WORKERS) for source in sources.available}
    try:
        waiting: dict[Future[tuple[int, list[str]] | None], tuple[tuple[str, int], Search]] = {
            pools[search.source].submit(ask, search): (pair, search) for pair, search in missing
        }
        while waiting:
            finished, _ = wait(waiting, timeout=1.0, return_when=FIRST_COMPLETED)
            for future in finished:
                pair, search = waiting.pop(future)
                answer = future.result()
                asked += 1
                if answer is not None:
                    found.append((*pair, search.source, answer[0], answer[1], search.text))
            if len(found) >= EVIDENCE_BATCH:
                data.save_evidence(found, conditions)
                found.clear()
            if asked:
                build.units_done = build.units_total - len(missing) + asked
                build.counters["seconds_per_unit"] = round((time.monotonic() - began) / asked, 3)
                build.write()
            if not stopping and build.stop is not None and build.stop.requested():
                stopping = True
                for future in [future for future in waiting if future.cancel()]:
                    del waiting[future]
    finally:
        for pool in pools.values():
            pool.shutdown(cancel_futures=True)
        data.save_evidence(found, conditions)
    if stopping:
        raise BuildStopped()
    if failed:
        build.counters["evidence_sources_unavailable"] = sorted(
            {*build.counters.get("evidence_sources_unavailable", []), *failed}
        )
        logger.warning("knowledge_evidence_source_unavailable sources=%s", ",".join(sorted(failed)))
    if set(failed) >= set(sources.available):
        raise ApplicationError(
            "KNOWLEDGE_EVIDENCE_SOURCE_UNAVAILABLE",
            f"no source answered the evidence phase: {'; '.join(failed.values())}",
        )


def build_microbes(
    repository: KnowledgeRepository,
    settings: Settings,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    model = settings.knowledge_microbes_model
    store = SubstanceRepository()
    data = MicrobeRepository()
    substances_run_id, substances = data.read_substances()
    if substances_run_id is None:
        raise ApplicationError(
            "KNOWLEDGE_LOWER_LEVEL_REQUIRED",
            "the microbes level asks about the published substances, and there are none",
        )
    catalog = data.read_catalog()
    targets = data.read_condition_targets()
    asked = _chosen(substances, size, lambda substance: substance.key)
    asked_microbes = _chosen(catalog, size, lambda microbe: microbe.id)
    asked_conditions = _chosen(targets, size, lambda target: target.id)
    partial = (
        size
        if len(asked) < len(substances)
        or len(asked_microbes) < len(catalog)
        or len(asked_conditions) < len(targets)
        else None
    )
    catalog_sha = catalog_hash(repository.microbe_entries())
    prompt_sha = prompt_sha256(catalog_sha)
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
        # Present only on a run that finished its evidence phase: the readers' gate looks for it.
        "pairs_checked",
        "pairs_with_articles",
        "pairs_from_cache",
        "condition_pairs_checked",
        "condition_pairs_with_articles",
        "condition_pairs_from_cache",
        *(f"pairs_{source}" for source in SOURCES),
        *(f"condition_pairs_{source}" for source in SOURCES),
        "evidence_sources_unavailable",
        "pubchem_checked",
    ):
        counters.pop(name, None)
    # The substances run it was asked about: DEPENDENCIES compares it with the published one. The
    # units of the card are the substances, the microorganisms and the target conditions, the
    # three passes together.
    counters.update(
        phase="microbes",
        dataset_total=len(substances) + len(catalog) + len(targets),
        substances_run_id=substances_run_id,
    )
    build = CloudBuild(repository, store, CloudClient(settings, model), run_id, counters, stop)
    total = len(asked) + len(asked_microbes) + len(asked_conditions)
    build.units_total = total
    build.write(force=True)
    began = time.monotonic()
    try:
        if not settings.deepseek_api_key():
            raise ApplicationError(
                "KNOWLEDGE_MODEL_KEY_MISSING",
                f"DEEPSEEK_API_KEY is not set; the microbes level asks {model} through DeepSeek's "
                "API",
            )
        build.begin_costs(LEVEL)
        answers = _ask(build, _substance_pass(build, asked), 0, total)
        counters["phase"] = "microorganisms"
        build.write(force=True)
        microbe_answers = _ask(build, _microbe_pass(build, asked_microbes), len(asked), total)
        counters["phase"] = "condition_substances"
        build.write(force=True)
        condition_answers = _ask(
            build,
            _condition_pass(build, asked_conditions),
            len(asked) + len(asked_microbes),
            total,
        )
        matcher = MicrobeMatcher(catalog)
        results = {key: resolve(answer, matcher) for key, answer in answers.items()}
        names = {substance.key: substance for substance in substances}
        synonyms = {name: kept for name, (kept, _) in store.read_synonyms().items()}
        microbe_results = {
            microbe_id: resolve_microbe(answer, names.keys(), synonyms)
            for microbe_id, answer in microbe_answers.items()
        }
        condition_results = {
            condition_id: resolve_microbe(answer, names.keys(), synonyms)
            for condition_id, answer in condition_answers.items()
        }
        # Every pair with a score, from either pass: a score of 0 claims nothing and is not asked.
        pairs = {
            (key, microbe_id)
            for key, result in results.items()
            for microbe_id, score in result.effects.items()
            if score > 0
        } | {
            (key, microbe_id)
            for microbe_id, found in microbe_results.items()
            for key, score in found.effects.items()
            if score > 0
        }
        microbes = {microbe.id: microbe for microbe in catalog}
        english = {target.id: target.name_en for target in targets}
        counters["phase"] = "evidence"
        evidence = _check_pairs(
            build,
            data,
            settings,
            {
                (key, microbe_id): (
                    names[key].name_en,
                    microbes[microbe_id].name,
                    microbes[microbe_id].aliases,
                )
                for key, microbe_id in pairs
            },
            total,
        )
        total += evidence.units
        condition_evidence = _check_pairs(
            build,
            data,
            settings,
            {
                (key, condition_id): (names[key].name_en, english[condition_id], ())
                for condition_id, found in condition_results.items()
                for key, score in found.effects.items()
                if score > 0
            },
            total,
            conditions=True,
        )
        total += condition_evidence.units
        # The laboratory measurements of PubChem (plan 2026-12-19-l9-din-pubchem.md): a pair it measured
        # beats the model's score, and one it found tested without effect leaves the formulas.
        build.units_total = total
        measured = read_pubchem(
            build,
            PubChemRepository(),
            asked,
            catalog,
            catalog_sha,
            frozenset(target.id for target in asked_conditions if target.kind == "cancer"),
        )
        total = build.units_total
        counters["phase"] = "storing"
        build.write(force=True)
        asked_ids = {microbe.id for microbe in asked_microbes}
        measured_microbes = {
            pair: effect for pair, effect in measured.microorganisms.items() if pair[1] in asked_ids
        }
        data.write_run(
            run_id, substances_run_id, asked, results, asked_microbes, microbe_results, names
        )
        data.write_conditions(run_id, asked_conditions, condition_results, names)
        PubChemRepository().write_effects(run_id, measured_microbes, measured.conditions)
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
        **_condition_figures(len(asked_conditions), condition_answers, condition_results),
        pairs_checked=evidence.checked,
        pairs_with_articles=evidence.kept,
        pairs_from_cache=evidence.cached,
        condition_pairs_checked=condition_evidence.checked,
        condition_pairs_with_articles=condition_evidence.kept,
        condition_pairs_from_cache=condition_evidence.cached,
        # Per source, to see in the administration page where the gate's pairs come from.
        **{f"pairs_{source}": count for source, count in evidence.by_source.items()},
        **{
            f"condition_pairs_{source}": count
            for source, count in condition_evidence.by_source.items()
        },
        # Present only on a run that went through the PubChem phase: the readers mark the pairs it
        # did not measure as untested.
        pubchem_checked=len(asked),
        **measured.figures,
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


# The figures of the pass per condition, as those of the second pass.
def _condition_figures(
    asked: int,
    answers: Mapping[int, MicrobeSubstanceAnswer],
    results: Mapping[int, MicrobeSubstances],
) -> dict[str, int]:
    return {
        "conditions_asked": asked,
        "conditions_unanswered": asked - len(answers),
        "conditions_empty": sum(not answer.substances for answer in answers.values()),
        "conditions_with_links": sum(bool(found.effects) for found in results.values()),
        "condition_links": sum(len(found.effects) for found in results.values()),
        "condition_names": sum(found.named for found in results.values()),
        "condition_names_unmatched": sum(len(found.unmatched) for found in results.values()),
    }


# The names the catalog does not know, the most frequent first.
def _unmatched(results: Mapping[str, SubstanceMicrobes]) -> dict[str, int]:
    counts = Counter(name for found in results.values() for name in found.unmatched)
    return dict(counts.most_common(UNMATCHED_KEPT))


# The substance names of the second pass that are no published substance, the most frequent first.
def _unmatched_substances(results: Mapping[int, MicrobeSubstances]) -> dict[str, int]:
    counts = Counter(name for found in results.values() for name in found.unmatched)
    return dict(counts.most_common(UNMATCHED_KEPT))


# A stopped or failed run keeps its progress; the next start continues it from the cache.
def _finish(build: CloudBuild, status: str) -> None:
    build.write(force=True)
    build.repository.set_status(build.run_id, status, build.counters)
