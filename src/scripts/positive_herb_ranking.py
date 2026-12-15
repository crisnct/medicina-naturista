"""Explicit, resumable positive-ranking stages used by the existing index CLI."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any
from uuid import uuid4

from backend.ai.client import AIUnavailable
from backend.ai.herb_association_classification import (
    Work,
    cache_key,
    classification_prompt,
    decide,
    group_fragment_works,
    pack_batches,
    parse_response,
    relation_id,
    semantic_config,
    serialize_batch,
    verified_recommendation,
)
from backend.ai.herb_association_rules import (
    Decision,
    classify_rule,
    combine_fragment_decisions,
    scoped_warning,
)
from backend.ai.herb_association_scope import LocalConditionScope
from backend.ai.herb_caution_repository import CautionRepository
from backend.ai.herb_positive_repository import PositiveRepository, Snapshot
from backend.ai.herb_product_safety_repository import ProductSafetyRepository
from backend.config import Settings, parse_safety_scope
from backend.core.operation_context import OperationBudget, checkpoint, operation_budget
from scripts.herb_index_requests import (
    emit_index_event,
    index_batch,
    make_client,
    model_digest,
    write_when_free,
)
from scripts.herb_product_safety_index import ProductSafetyCoordinator
from scripts.herb_safety_index import format_duration, workflow_progress

# The decision of a part the model never answered: too large for a request (review 2026-12-15, P6).
SKIPPED = Decision("unclear", "rule", "skipped_too_large")


# Only technical identifiers and aggregate counters reach the operator log.
def run_positive_ranking(
    settings: Settings,
    *,
    analyze: bool = False,
    publish: str | None = None,
    resume: str | None = None,
    repository: PositiveRepository | None = None,
    caution_repository: CautionRepository | None = None,
    safety_repository: ProductSafetyRepository | None = None,
    cancel: Callable[[], None] | None = None,
    on_progress: Callable[[Mapping[str, Any]], None] | None = None,
    herb_limit: int | None = None,
    known_digest: str | None = None,
    source: Snapshot | None = None,
) -> dict:
    # `source` is the snapshot the caller already read (refresh_positive_ranking reads it once for
    # all its stages, review 2026-12-15, X12); the manifest checks under lock still guard it.
    # `known_digest` (nothing left to ask, see refresh_positive_ranking) stands for the model's
    # identity, so that the run is prepared and published without reaching the model.
    # `herb_limit` (the popup's dataset size) classifies only the ambiguous pairs of the first N
    # plants that still have some, keeps the answers in the cache and returns before the ranking is
    # prepared: nothing is published, the next run on all the data finds those answers cached.
    # `cancel` raises OperationCancelled when the admin stops the level (checked between two
    # requests, the answers already cached are kept); `on_progress` sees the counters after each
    # request (the learning window's units: requests done of the batches to send).
    # Injected repositories stay hermetic unless the caller also supplies a caution adapter.
    if repository is None:
        repository = PositiveRepository()
        caution_repository = caution_repository or CautionRepository(repository.pool)
        safety_repository = safety_repository or ProductSafetyRepository(repository.pool)
    caution = caution_repository
    safety = safety_repository
    # The bilingual extension owns safety generations through its explicit commands, so the
    # ranking must neither prepare nor publish a single-product generation beside it.
    if parse_safety_scope(settings.herb_safety_extension_products).mode != "off":
        safety = None
    started = time.monotonic()
    stage_seconds: dict[str, float] = {}

    def timed(stage: str, since: float) -> float:
        now = time.monotonic()
        stage_seconds[stage] = round(stage_seconds.get(stage, 0.0) + now - since, 1)
        return now

    counters: dict = {
        "run_id": resume or str(uuid4()),
        "requests": 0,
        "completed": 0,
        "progress_stage": "analysis",
        "stage_seconds": stage_seconds,
    }
    safety_coordinator: ProductSafetyCoordinator | None = None
    stopped = threading.Event()

    def progress() -> None:
        elapsed = time.monotonic() - started
        warning_metrics = (
            safety_coordinator.progress_metrics() if safety_coordinator is not None else None
        )
        metrics = workflow_progress(counters, elapsed, warning_metrics)
        emit_index_event(
            {
                **{key: value for key, value in counters.items() if key != "elapsed_seconds"},
                "association_ai_requests": counters["requests"],
                "ai_requests_sent_total": counters["requests"]
                + counters.get("warnings_only_ai_requests", 0),
                "elapsed(hh:mm:ss)": format_duration(elapsed),
                **metrics,
            }
        )

    def heartbeat() -> None:
        while not stopped.wait(60):
            progress()

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        with operation_budget(
            OperationBudget(
                started
                + settings.herb_association_build_timeout_seconds
                + (settings.herb_safety_build_timeout_seconds if safety is not None else 0),
                time.monotonic,
                cancel or (lambda: None),
            )
        ):
            if publish:
                counters["progress_stage"] = "publication"
                publication_digest = known_digest or model_digest(settings)
                if caution is None:
                    repository.publish(publish, settings, digest=publication_digest)
                else:
                    caution_run = caution.prepared_for_positive(publish)
                    if caution_run is None:
                        caution_run = caution.prepare(publish, settings, source)["run_id"]
                    caution.publish(caution_run, settings, positive_digest=publication_digest)
                    counters["caution_run_id"] = caution_run
                if safety is not None and safety.is_ready(publish):
                    safety.publish(publish, settings, digest=publication_digest)
                    counters["safety_run_id"] = publish
                # After the caution and safety generations, so none is left pointing at a deleted run.
                counters["superseded_runs_deleted"] = repository.delete_superseded(publish)
                timed("publication", started)
                counters.update(run_id=publish, status="published")
                return counters
            if source is None:
                source = repository.read_snapshot()
            data = source
            scope_catalog = LocalConditionScope(data.conditions, data.condition_synonyms)
            semantic = semantic_config(settings)
            prompt = classification_prompt()
            if semantic_config(settings) != semantic:
                raise ValueError("POSITIVE_CONFIGURATION_CHANGED")
            digest = repository.analysis_digest(semantic) if analyze else known_digest
            digest = digest or (None if analyze else model_digest(settings))
            rules, ambiguous = {}, []
            retained: dict[str, list] = {}
            # An ambiguous relation asks one part, or one per section of a long fragment: the
            # relation it verifies and the view the model is shown.
            asked: dict[str, list[str]] = {}
            views: dict[str, Work] = {}
            groups = group_fragment_works(data.works, data.conditions)
            members = {relation_id(group.work): group.evidence for group in groups}
            data = replace(data, works=tuple(work for group in groups for work in group.evidence))
            for group in groups:
                checkpoint()
                work = group.work
                local = [classify_rule(*original) for original in group.originals]
                resolved = []
                for original, decision in zip(group.originals, local, strict=True):
                    warning = scoped_warning(*original)
                    for existing in (decision, warning):
                        if existing is not None:
                            resolved.append(
                                replace(
                                    existing,
                                    quotes=tuple(
                                        (a + original[0].start, b + original[0].start)
                                        for a, b in existing.quotes
                                    ),
                                )
                            )
                recommendation = verified_recommendation(
                    work,
                    condition_name=data.conditions[work[1].condition_id],
                    scope_catalog=scope_catalog,
                )
                if recommendation is not None:
                    resolved.append(recommendation)
                # A relation that a rule already finds positive is not asked: the positive wins
                # whatever the model says (combine_fragment_decisions; review 2026-12-15, X12).
                if any(decision is None for decision in local) and not any(
                    decision.label == "positive" for decision in resolved
                ):
                    parts = scope_catalog.model_parts(
                        work, sections=settings.herb_association_sections
                    )
                    for part, view in parts:
                        ambiguous.append(part)
                        views[relation_id(part)] = view
                    asked[relation_id(work)] = [relation_id(part) for part, _ in parts]
                    retained[relation_id(work)] = resolved
                else:
                    decision = combine_fragment_decisions(resolved)
                    rules.update({relation_id(original): decision for original in group.evidence})
            keys = {
                relation_id(w): cache_key(
                    views[relation_id(w)],
                    {
                        **semantic,
                        "herb_name": data.names[w[1].herb_id],
                        "condition_name": data.conditions[w[1].condition_id],
                        "condition_synonyms": data.condition_synonyms.get(w[1].condition_id, ()),
                    },
                    digest or "unverified",
                )
                for w in ambiguous
            }
            cached = repository.cached(list(keys.values())) if digest else {}
            unresolved: dict[str, Work] = {}
            for work in ambiguous:
                key = keys[relation_id(work)]
                if key not in cached:
                    unresolved.setdefault(key, views[relation_id(work)])
            key_of_view = {relation_id(view): key for key, view in unresolved.items()}
            # The plants that still need the model: the popup's "all" total, and the ones a run on
            # part of the data takes (lowest ids first).
            herbs_pending = sorted({work[1].herb_id for work in unresolved.values()})
            counters["herbs_pending"] = len(herbs_pending)
            # Nothing left for the model: the run goes on and publishes like one on all the plants.
            if not herbs_pending:
                herb_limit = None
            if herb_limit is not None:
                chosen = set(herbs_pending[:herb_limit])
                unresolved = {
                    key: work for key, work in unresolved.items() if work[1].herb_id in chosen
                }
            # A relation too large for one request, or one the model refuses for its context, is
            # skipped and named in the counters instead of stopping the level at every start
            # (review 2026-12-15, P6). It stays unclear, without an answer, and is asked again by
            # the next run.
            oversized: list[Work] = []
            batches = pack_batches(
                list(unresolved.values()),
                settings,
                data.names,
                data.conditions,
                condition_synonyms=data.condition_synonyms,
                prompt=prompt,
                skipped=oversized,
            )

            def skip(works: list[Work]) -> None:
                counters["skipped_relations"] = counters.get("skipped_relations", 0) + len(works)
                counters["skipped_fragments"] = sorted(
                    {
                        *counters.get("skipped_fragments", ()),
                        *(u.passage.chunk_id for u, _ in works),
                    }
                )

            if oversized:
                skip(oversized)
            counters.update(
                units=len({u.identity for u, _ in data.works}),
                pairs=len(data.works),
                distinct_relations=len(groups),
                rules=len(rules),
                ambiguous=len(ambiguous),
                cache_hits=sum(
                    len(members[identifier])
                    for identifier, parts in asked.items()
                    if all(keys[part] in cached for part in parts)
                ),
                reference_names=data.reference_count,
                batches=len(batches),
                digest_verified=not analyze,
            )
            stage = timed("analysis", started)
            if analyze:
                counters.update(status="analyzed", model_digest=digest)
                # The snapshot goes back to refresh_positive_ranking for the next stages (X12),
                # outside the counters, which are written as JSON.
                return {**counters, "source": source}
            if len(batches) > settings.herb_association_ai_max_requests:
                raise ValueError("POSITIVE_REQUEST_LIMIT")
            assert digest is not None
            state = repository.create_run(counters["run_id"], data, semantic, digest, bool(resume))
            safety_coordinator = (
                ProductSafetyCoordinator(
                    settings,
                    safety,
                    counters["run_id"],
                    digest,
                    resume=bool(resume) or state["status"] == "ready",
                    counters=counters,
                )
                if safety is not None
                else None
            )
            if state["status"] == "ready":
                if caution is not None:
                    counters["progress_stage"] = "caution_preparation"
                    caution_run = caution.prepared_for_positive(counters["run_id"])
                    if caution_run is None:
                        caution_run = caution.prepare(counters["run_id"], settings, source)[
                            "run_id"
                        ]
                    counters["caution_run_id"] = caution_run
                if safety_coordinator is not None:
                    safety_coordinator.prepare(
                        client_factory=make_client, digest_verifier=model_digest
                    )
                counters["status"] = "ready"
                return counters
            counters["progress_stage"] = "associations"
            if on_progress is not None:
                on_progress(counters)
            client = make_client(settings) if batches else None
            try:
                for number, batch in enumerate(batches, 1):
                    assert client is not None
                    checkpoint()
                    payload = serialize_batch(
                        batch,
                        data.names,
                        data.conditions,
                        condition_synonyms=data.condition_synonyms,
                    )
                    write_when_free(
                        repository.admit_request,
                        counters["run_id"],
                        settings.herb_association_ai_max_requests,
                    )
                    counters["requests"] += 1
                    system = prompt
                    max_tokens = settings.herb_association_ai_max_output_tokens
                    with index_batch(
                        settings,
                        run_id=counters["run_id"],
                        kind="associations",
                        batch=number,
                        batches=len(batches),
                        system=system,
                        user=payload,
                        max_tokens=max_tokens,
                    ):
                        try:
                            raw = client.complete_json(system, payload, max_tokens)
                        except AIUnavailable as error:
                            if error.reason != "context_limit":
                                raise
                            raw = None
                        checkpoint()
                        entries = (
                            {
                                key_of_view[relation_id(view)]: answer
                                for view, answer in zip(
                                    batch, parse_response(raw, len(batch)), strict=True
                                )
                            }
                            if raw is not None
                            else {}
                        )
                        if entries:
                            write_when_free(repository.save_cache, entries)
                        else:
                            skip(batch)
                    cached.update(entries)
                    counters["completed"] += 1
                    if on_progress is not None:
                        on_progress(counters)
            finally:
                if client is not None:
                    client.http.close()
            if herb_limit is not None:
                timed("requests", stage)
                counters["status"] = "warmed"
                return counters
            stage = timed("requests", stage)
            counters["progress_stage"] = "ranking_preparation"
            if semantic_config(settings) != semantic or classification_prompt() != prompt:
                raise ValueError("POSITIVE_CONFIGURATION_CHANGED")
            if known_digest is None and model_digest(settings) != digest:
                raise ValueError("POSITIVE_MODEL_CHANGED")
            # The cached answers are judged by today's verification, then joined with the rules.
            parts_by_id = {relation_id(work): work for work in ambiguous}
            decisions = dict(rules)
            evidence_keys = {}
            for identifier, part_ids in asked.items():
                # A skipped part has no answer: it counts as unclear, by a rule of its own (the
                # evidence of a model decision must name an answer).
                answered = [part_id for part_id in part_ids if keys[part_id] in cached]
                judged = [
                    decide(
                        cached[keys[part_id]],
                        parts_by_id[part_id],
                        scope_catalog=scope_catalog,
                        max_passage_chars=settings.herb_association_ai_max_passage_chars,
                    )
                    for part_id in answered
                ] + [SKIPPED for part_id in part_ids if keys[part_id] not in cached]
                decision = combine_fragment_decisions([*judged, *retained[identifier]])
                for original in members[identifier]:
                    decisions[relation_id(original)] = decision
                    if not answered:
                        continue
                    # The answer of the part that holds this mention.
                    holder = next(
                        (
                            part_id
                            for part_id in answered
                            if original[1].mention in parts_by_id[part_id][1].mentions
                        ),
                        answered[0],
                    )
                    evidence_keys[relation_id(original)] = keys[holder]
            counters["elapsed_seconds"] = round(time.monotonic() - started, 3)
            repository.finish(counters["run_id"], data, decisions, evidence_keys, counters)
            stage = timed("preparation", stage)
            if caution is not None:
                counters["progress_stage"] = "caution_preparation"
                projected_run = caution.prepare(counters["run_id"], settings, source)
                counters.update(
                    caution_run_id=projected_run["run_id"],
                    caution_unknown_count=projected_run["unknown_count"],
                )
                timed("caution", stage)
            if safety_coordinator is not None:
                safety_coordinator.prepare(client_factory=make_client, digest_verifier=model_digest)
            counters["status"] = "ready"
            return counters
    except Exception as error:
        counters.update(status="failed", error=type(error).__name__)
        raise
    finally:
        stopped.set()
        thread.join(timeout=1)
        progress()


# Keep the new generation inactive until preparation and all publication checks succeed.
def refresh_positive_ranking(
    settings: Settings,
    *,
    cancel: Callable[[], None] | None = None,
    on_progress: Callable[[Mapping[str, Any]], None] | None = None,
    herb_limit: int | None = None,
    start_model: Callable[[], None] = lambda: None,
    before_publish: Callable[[str, Snapshot | None], None] = lambda _run_id, _source: None,
) -> dict:
    # `start_model` runs only when the analysis finds relations to ask: with every answer cached the
    # run is prepared and published without the model. `before_publish` gets the prepared run while
    # the published ranking still stands (the condition scores, plan 2026-12-15, P4).
    hooks: dict[str, Any] = {} if cancel is None else {"cancel": cancel}
    analysis = run_positive_ranking(settings, analyze=True, **hooks)
    # The snapshot the analysis read serves the preparation, the publication and the scores (X12).
    source = analysis.pop("source", None)
    if source is not None:
        hooks["source"] = source
    options: dict[str, Any] = dict(hooks)
    if analysis.get("batches") == 0 and analysis.get("model_digest"):
        options["known_digest"] = hooks["known_digest"] = analysis["model_digest"]
    else:
        start_model()
    if on_progress is not None:
        options["on_progress"] = on_progress
    if herb_limit is not None:
        options["herb_limit"] = herb_limit
    prepared = run_positive_ranking(settings, **options)
    if prepared.get("status") == "warmed":
        return prepared
    before_publish(prepared["run_id"], source)
    published = run_positive_ranking(settings, publish=prepared["run_id"], **hooks)
    # Publication sends no classification requests; retain the preparation total in the summary.
    published["stage_seconds"] = {
        "first_analysis": analysis.get("stage_seconds", {}).get("analysis", 0.0),
        **prepared.get("stage_seconds", {}),
        **published.get("stage_seconds", {}),
    }
    published.update(
        requests=prepared["requests"],
        completed=prepared["completed"],
        ai_requests_sent_total=prepared["requests"],
    )
    published["warnings_only_ai_requests"] = prepared.get("warnings_only_ai_requests", 0)
    published["product_safety_ai_requests"] = prepared.get("product_safety_ai_requests", 0)
    published["ai_requests_sent_total"] += published["warnings_only_ai_requests"]
    emit_index_event({"stage": "positive_ranking_summary", **published})
    return published
