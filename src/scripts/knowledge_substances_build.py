"""The substances level of the learning: the bioactive substances of the catalog products (plan
2026-12-15).

Started by scripts.build_knowledge for the substances level. It reads only the catalog and needs no
GPU: the covered products are sent, by their Latin and English names, to KNOWLEDGE_SUBSTANCES_MODEL
(a cloud model; only this level and the microorganisms may use one), 25 per request and every product once; then every distinct
substance is asked, once as well, for its Romanian name and its activities. Each validated answer
is cached per product and per substance, so a stopped run goes on from where it was and a catalog
change asks only the new products. A product or substance whose answer is missing or invalid is
asked once more, then left without data and counted. The run's tables and its model edges are
written in one transaction and published with the run, which is the control row of the window.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Sequence
from typing import Any

from backend.ai.duke_contents import SOURCE as DUKE_SOURCE
from backend.ai.herb_substance_repository import SubstanceRepository
from backend.ai.herb_substances import (
    PRODUCTS_PER_REQUEST,
    SAMPLES,
    SUBSTANCES_PER_REQUEST,
    ProductAnswer,
    ProductResult,
    SubstanceAnswer,
    SubstanceResult,
    activities_prompt,
    catalog_hash,
    fold_synonyms,
    merge_product,
    merge_substance,
    model_edges,
    parse_products,
    parse_substances,
    product_cache_key,
    product_line,
    products_message,
    products_prompt,
    prompt_sha256,
    substance_cache_key,
    substances_message,
    validate_product,
    validate_substance,
)
from backend.ai.herbs import Herb
from backend.ai.knowledge_consolidation import term_synonyms
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.ai.source_contents import merge_duke
from backend.config import Settings
from backend.core.errors import ApplicationError
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import SUBSTANCES_LEVEL, dataset_counters
from scripts.knowledge_cloud import CloudBuild, CloudClient, CloudJob, chunks
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = SUBSTANCES_LEVEL
# The control row's language; the data does not depend on it (A8).
LANGUAGE = RANKING_LANGUAGE
# The choice of a run on part of the products (--size): reproducible, so a bigger size holds a
# smaller one's products.
SIZE_SEED = 20261215


# The products of a run on part of the catalog.
def _chosen(herbs: Sequence[Herb], size: int | None) -> list[Herb]:
    if size is None or size >= len(herbs):
        return list(herbs)
    shuffled = list(herbs)
    random.Random(SIZE_SEED).shuffle(shuffled)
    return sorted(shuffled[:size], key=lambda herb: herb.id)


# Every product's answers, from the cache and then from the model: all the missing ones are asked,
# and those still missing or invalid after it once more. The units are the products.
def _ask_products(build: CloudBuild, herbs: Sequence[Herb]) -> dict[tuple[int, int], ProductAnswer]:
    model = build.client.model
    lines = {herb.id: line for herb in herbs if (line := product_line(herb)) is not None}
    askable = [herb for herb in herbs if herb.id in lines]
    keys = {
        (herb.id, sample): product_cache_key(lines[herb.id], model, sample)
        for herb in askable
        for sample in SAMPLES
    }
    cached = build.store.cached(list(keys.values()))
    answers: dict[tuple[int, int], ProductAnswer] = {}
    for herb in askable:
        for sample in SAMPLES:
            raw = cached.get(keys[(herb.id, sample)])
            if raw is None:
                continue
            # An answer stored under an older validation that no longer passes is asked again.
            try:
                answers[(herb.id, sample)] = validate_product(raw, herb)
            except ValueError:
                continue
    build.counters["cache_hits"] = len(answers)
    # A product is done once both its answers are in, or it cannot be asked.
    settled = len(herbs) - len(askable)

    def done() -> int:
        return settled + sum(
            all((herb.id, sample) in answers for sample in SAMPLES) for herb in askable
        )

    build.units_total, build.units_done = len(herbs), done()
    build.write(force=True)
    began, asked_from = time.monotonic(), build.units_done

    def handle(job: CloudJob, text: str) -> None:
        try:
            found = parse_products(text, job.units)
        except ValueError:
            build.invalid()
            return
        build.store.save_answers(
            model,
            [
                (keys[(herb_id, job.sample)], "product", str(herb_id), job.sample, answer.payload())
                for herb_id, answer in found.items()
            ],
        )
        answers.update(((herb_id, job.sample), answer) for herb_id, answer in found.items())
        build.units_done = done()
        if build.units_done > asked_from:
            build.counters["seconds_per_unit"] = round(
                (time.monotonic() - began) / (build.units_done - asked_from), 3
            )

    system = products_prompt()
    for _attempt in range(2):
        jobs = [
            CloudJob(sample, chunk, system, products_message([lines[herb.id] for herb in chunk]))
            for sample in SAMPLES
            for chunk in chunks(
                [herb for herb in askable if (herb.id, sample) not in answers],
                PRODUCTS_PER_REQUEST,
            )
        ]
        build.send(jobs, handle)
    return answers


# Every distinct substance's activities, like the products: cached per substance and sample, asked
# 50 per request, the missing ones once more. Its units are the substances.
def _ask_substances(
    build: CloudBuild, names: dict[str, str]
) -> dict[tuple[str, int], SubstanceAnswer]:
    model = build.client.model
    ordered = sorted(names)
    keys = {
        (key, sample): substance_cache_key(key, model, sample)
        for key in ordered
        for sample in SAMPLES
    }
    cached = build.store.cached(list(keys.values()))
    answers: dict[tuple[str, int], SubstanceAnswer] = {}
    for pair, cache_key in keys.items():
        if cache_key not in cached:
            continue
        try:
            answers[pair] = validate_substance(cached[cache_key])
        except ValueError:
            continue
    build.counters["cache_hits"] = int(build.counters.get("cache_hits", 0)) + len(answers)

    def done() -> int:
        return sum(all((key, sample) in answers for sample in SAMPLES) for key in ordered)

    build.counters["phase"] = "activities"
    build.units_total, build.units_done = len(ordered), done()
    build.write(force=True)
    began, asked_from = time.monotonic(), build.units_done

    def handle(job: CloudJob, text: str) -> None:
        try:
            found = parse_substances(text, len(job.units))
        except ValueError:
            build.invalid()
            return
        build.store.save_answers(
            model,
            [
                (
                    keys[(job.units[position], job.sample)],
                    "substance",
                    job.units[position],
                    job.sample,
                    answer.payload(),
                )
                for position, answer in found.items()
            ],
        )
        answers.update(
            ((job.units[position], job.sample), answer) for position, answer in found.items()
        )
        build.units_done = done()
        # The time left of this phase is told from the substances' own speed.
        if build.units_done > asked_from:
            build.counters["seconds_per_fragment"] = round(
                (time.monotonic() - began) / (build.units_done - asked_from), 3
            )

    system = activities_prompt()
    for _attempt in range(2):
        jobs = [
            CloudJob(sample, chunk, system, substances_message([names[key] for key in chunk]))
            for sample in SAMPLES
            for chunk in chunks(
                [key for key in ordered if (key, sample) not in answers], SUBSTANCES_PER_REQUEST
            )
        ]
        build.send(jobs, handle)
    build.counters.pop("seconds_per_fragment", None)
    return answers


def build_substances(
    repository: KnowledgeRepository,
    settings: Settings,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    model = settings.knowledge_substances_model
    store = SubstanceRepository()
    catalog = store.read_products()
    herbs = _chosen(catalog, size)
    partial = size if len(herbs) < len(catalog) else None
    prompt_sha = prompt_sha256(catalog_hash(catalog, store.read_sources_hash()))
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
        "unpriced_requests",
        "input_tokens",
        "output_tokens",
    ):
        counters.pop(name, None)
    counters.update(phase="substances", dataset_total=len(catalog))
    build = CloudBuild(repository, store, CloudClient(settings, model), run_id, counters, stop)
    build.units_total = len(herbs)
    build.write(force=True)
    began = time.monotonic()
    try:
        if not settings.deepseek_api_key():
            raise ApplicationError(
                "KNOWLEDGE_MODEL_KEY_MISSING",
                f"DEEPSEEK_API_KEY is not set; the substances level asks {model} through "
                "DeepSeek's API",
            )
        build.begin_costs(LEVEL)
        product_answers = _ask_products(build, herbs)
        products = [
            merge_product(
                herb,
                [product_answers[(herb.id, s)] for s in SAMPLES if (herb.id, s) in product_answers],
            )
            for herb in herbs
        ]
        names: dict[str, str] = {}
        for product in products:
            for content in product.contents:
                names.setdefault(content.key, content.name)
        substance_answers = _ask_substances(build, names)
        named = {
            key: merge_substance(
                key,
                name,
                [substance_answers[(key, s)] for s in SAMPLES if (key, s) in substance_answers],
            )
            for key, name in names.items()
        }
        # Every name was asked on its own (its answer is cached under it); the other names of one
        # substance become the kept one only here.
        synonyms = store.read_synonyms()
        products, substances = fold_synonyms(products, named, synonyms)
        # The public sources' amounts go over the model's (plan 2026-12-24); no archive loaded leaves
        # the level as it was.
        duke = store.read_duke()
        if duke is not None:
            products, duke_figures = merge_duke(
                herbs, products, substances, synonyms, duke, store.read_oil_sources()
            )
            counters.update(duke_figures.counters())
        counters["phase"] = "storing"
        build.write(force=True)
        edges = model_edges(
            {herb.id: herb.ro for herb in herbs}, products, substances, term_synonyms(LANGUAGE)
        )
        store.write_run(run_id, products, substances, edges)
    except (BuildStopped, KeyboardInterrupt):
        _finish(build, "paused")
        raise BuildStopped() from None
    except BaseException:
        _finish(build, "failed")
        raise
    counters.update(
        phase="done",
        seconds=round(time.monotonic() - began, 1),
        **_figures(products, substances, len(edges)),
    )
    build.units_total = build.units_done = len(herbs)
    build.write(force=True)
    repository.set_status(run_id, "ready", counters)
    repository.publish(run_id, LANGUAGE, LEVEL)
    return {
        "language": LANGUAGE,
        "level": LEVEL,
        "run_id": run_id,
        "published": True,
        "items": {"products": counters["products_with_data"], "substances": len(substances)},
    }


# What the run found, for its counters: the plan's checks after a full run read them.
def _figures(
    products: Sequence[ProductResult], substances: dict[str, SubstanceResult], edges: int
) -> dict[str, int]:
    contents = [content for product in products for content in product.contents]
    return {
        "products": len(products),
        "products_with_data": sum(bool(product.contents) for product in products),
        "products_unanswered": sum(product.answers == 0 for product in products),
        "substances": len(substances),
        "substances_without_activity": sum(not found.activities for found in substances.values()),
        "contents": len(contents),
        "contents_duke": sum(content.origin == DUKE_SOURCE for content in contents),
        "model_edges": edges,
    }


# A stopped or failed run keeps its progress; the next start continues it from the cache.
def _finish(build: CloudBuild, status: str) -> None:
    build.counters.pop("seconds_per_fragment", None)
    build.write(force=True)
    build.repository.set_status(build.run_id, status, build.counters)
