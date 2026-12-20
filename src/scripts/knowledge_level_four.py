"""Level 6 of the multilevel knowledge: hypotheses, connections and research gaps, deduced from the
published levels (plan 6, stage E11c). Its precautions and safety conflicts were removed with the
negative output of levels 3-7 (plan 2026-12-15, N8): the warnings are filters only.

Started by scripts.build_knowledge --level 6 (from the learning popup through the LLM host agent).
It reads the graph of the level 3 that the published level 5 was built on, validates every edge
against its passages (knowledge_l4_validation, plan 6.5: no model, the last word), runs the
literature-based discovery on the edges that pass, measures it on hidden sources (the figures go
into the counters), trains the learned link prediction that ranks the candidates (KGE on the GPU,
knowledge_kge: the host agent stops Ollama first, and the admin is asked when the GPU memory is still
short), and lets KNOWLEDGE_L6_MODEL write the hypotheses and connections of the best untried
candidates (two samples each, two more when the first do not agree, then Chain-of-Verification for the
hypotheses as a signal; knowledge_l4). The model's server starts only after the KGE training.
The items of the published level 6 are carried: their chains checked again on the new graph by the
rules of a new sample, searched again in the level-0 windows (check 6: supported, contradicted or no
evidence) and kept up to a cap, the weakest without evidence leaving first. The gaps are worded by
the code at every run. The items are embedded, near duplicates removed and the language's run published
atomically. A stopped run continues on the next start with the units it has not written and the
hidden-sources figures it already has. A sample
run (--sample N: N candidates for the model) writes an unpublished run and a review file with the
edges the validation rejected, the statements and the gaps to judge (the gates of E11c).
"""

from __future__ import annotations

import copy
import json
import logging
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from backend.ai import knowledge_kge as kge
from backend.ai.herb_caution_repository import active_caution_run
from backend.ai.herb_product_safety_repository import active_product_safety_run
from backend.ai.herb_repository import read_herbs
from backend.ai.herb_run_cache import active_run
from backend.ai.herb_safety import product_safety_messages
from backend.ai.index_state import index_reader
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_dossier_body import SAFETY_PARTS, render_text
from backend.ai.knowledge_l4 import (
    ADAMIC_ADAR_TOP,
    DEDUP_COSINE,
    GENERATION,
    MAX_OUTPUT_TOKENS,
    MODEL_ITEMS_MAX,
    MODEL_KINDS,
    NEW_CONNECTIONS,
    NEW_HYPOTHESES,
    NEW_RULE_HYPOTHESES,
    POOL,
    SAMPLES,
    VERIFICATION,
    VERIFIED_KINDS,
    VERIFY_MAX_OUTPUT_TOKENS,
    Agreement,
    CandidateInput,
    Counting,
    KgeExplanation,
    Sample,
    agreement,
    answer_schema,
    candidate_input,
    choose,
    convergence,
    evaluation_sha256,
    generation_sha256,
    item_input_sha,
    lbd_attributes,
    mechanism_attributes,
    model_item_attributes,
    pair_confirmations,
    pair_windows,
    parse_sample,
    parse_verification,
    picked_chains,
    plain,
    prompt_sha256,
    request_key,
    sample_of,
    sample_steps,
    settled,
    system_prompt,
    unit_key,
    user_message,
    verify_message,
    verify_prompt,
    verify_schema,
    weak_pairs,
    weak_ranked,
    words_of,
)
from backend.ai.knowledge_l4_chains import Evidence, general_terms
from backend.ai.knowledge_l4_derived import (
    Derived,
    against_pairs,
    connection_sample,
    derived_attributes,
    derived_input_sha,
    gap_items,
)
from backend.ai.knowledge_l4_research import picked, research
from backend.ai.knowledge_l4_validation import (
    CAUSE_RELATIONS,
    Confirmation,
    EdgeVerdict,
    Names,
    Passage,
    check_edges,
    in_sentence,
    verification_status,
)
from backend.ai.knowledge_lbd import (
    KGE_MEASURE,
    RANKING_MEASURES,
    SCOPES,
    Known,
    LbdEdge,
    NamedWindow,
    Scores,
    build_graph,
    co_mentions,
    form_edges,
    known_pairs,
    lbd_edges,
    places,
    ranking,
    score,
    with_kge,
)
from backend.ai.knowledge_lbd_holdout import (
    Holdout,
    LbdInputs,
    Tally,
    bootstrap_interval,
    hidden_ranks,
    holdout_evaluation,
    record,
    shared_holdout,
)
from backend.ai.knowledge_model_edges import read_model_edges
from backend.ai.knowledge_repository import Fragment, KnowledgeRepository, NewItem
from backend.config import Settings
from backend.core.errors import ApplicationError
from backend.core.language import Language
from backend.core.learning import (
    DOSSIERS_LEVEL,
    LINKS_LEVEL,
    THEMES_LEVEL,
    KnowledgeRun,
    dataset_counters,
    dataset_size,
)
from scripts.build_knowledge import PROGRESS_SECONDS, embed_items
from scripts.knowledge_level_four_carry import Carried, carry
from scripts.knowledge_level_run import (
    Preparing,
    StoppableBuild,
    UnitSpeed,
    cached_named_windows,
)
from scripts.knowledge_model import KnowledgeModel
from scripts.knowledge_signals import (
    RETRY_FILE_NAME,
    BuildStopped,
    RetrySignal,
    StopSignal,
    StopWatch,
)

logger = logging.getLogger("naturist.knowledge")

LEVEL = LINKS_LEVEL
# The share of connections in a `--sample N` run (a real run explores every one left), against
# NEW_HYPOTHESES and NEW_RULE_HYPOTHESES: one in six, as before D7.
SAMPLE_CONNECTIONS = 80
SAMPLE_SEED = 20261202
REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-l4-sample"
EVALUATION_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-l4-evaluation"
PREPARING_SECONDS = 3.0
# What a sample run lists for the admin's verdict (plan 9.3, the gates of E11c).
EDGES_REVIEWED = 30
# The steps of the discovery, in order (the popup shows them while no candidate is counted).
STEPS = ("graph", "validation", "evaluation", "kge", "candidates")
# How long a run waits for the admin's answer when the GPU memory is short for the KGE training
# (the learning window asks: retry or give up); then it stops with KNOWLEDGE_KGE_MEMORY_INSUFFICIENT.
KGE_MEMORY_WAIT_SECONDS = 30 * 60
KGE_MEMORY_POLL_SECONDS = 1.0
# The rejected candidates a run remembers as tried, in the order they were rejected, at most (the
# oldest leave first); they hold only while the model is asked the same way.
MAX_TRIED = 5_000


def _document(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).stem


@dataclass
class Plan:
    """One candidate the model writes: its input, message, the keys of its samples."""

    candidate: CandidateInput
    message: str
    keys: tuple[str, ...]
    samples: list[Sample] = field(default_factory=list)
    agreed: Agreement | None = None
    verification: dict[str, Any] = field(default_factory=dict)


@dataclass
class Inputs:
    """What the run reads once: the validated graph and its scores, the facts' passages and texts,
    the themes, dossiers, rules and warnings, the level-0 fragments and their windows that name a
    product and a condition."""

    linker: CatalogLinker
    names: Names
    edges: tuple[LbdEdge, ...]
    verdicts: dict[int, EdgeVerdict]
    passages: dict[int, list[Passage]]
    known: Known
    themes: dict[str, str]
    theme_items: dict[str, tuple[int, str]]
    dossier_vectors: dict[str, Any]
    fragments: dict[str, Fragment]
    rule_ids: dict[str, int]
    windows: list[NamedWindow]
    # The words of the corpus (knowledge_l4.words_of).
    vocabulary: frozenset[str]
    # The `form_of` edges, apart from the edges (knowledge_lbd.build_graph).
    forms: tuple[LbdEdge, ...] = ()
    # Level 8's model edges (plan 2026-12-18): joined to the validated edges in the graph of the
    # run, never validated, never known pairs.
    model: tuple[LbdEdge, ...] = ()
    scores: Any = None
    undecided: frozenset[int] = frozenset()


# The published safety messages of every catalog product, by key, as (kind, text, origin): the
# model's knowledge or a documentary source's, labelled by origin (plan 6.1: the only exception to
# the closed world, read, never generated). None when not published.
def product_warnings(settings: Settings) -> dict[str, list[tuple[str, str, str]]]:
    with index_reader() as (connection, _):
        run_id, _status = active_product_safety_run(connection, settings)
        if run_id is None:
            return {}
        herbs = read_herbs(connection)
        messages = product_safety_messages(connection, run_id, [herb.id for herb in herbs])
    return {
        f"herb:{herb.ro}": list(messages.get(herb.id, [])) for herb in herbs if herb.id in messages
    }


# The (product, condition) pairs the published level 1 prohibits (the sources' prohibitions, as the
# chat attaches them to a dossier), which level 3 no longer extracts as facts (plan 2026-12-15, N10).
# Empty when level 1 or its cautions are not published.
def prohibited_pairs(settings: Settings) -> set[tuple[str, str]]:
    with index_reader() as (connection, _):
        try:
            positive = active_run(connection, settings)
        except ApplicationError as exc:
            logger.warning("knowledge_prohibitions_unavailable code=%s", exc.code)
            return set()
        caution, _status = active_caution_run(connection, positive)
        if caution is None:
            logger.warning("knowledge_prohibitions_unavailable code=no_caution_run")
            return set()
        herbs = {herb.id: herb.ro for herb in read_herbs(connection)}
        rows = connection.execute(
            "SELECT p.herb_id, mc.name FROM herb_caution_pairs p "
            "JOIN medical_conditions mc ON mc.id = p.medical_condition_id "
            "WHERE p.run_id = %s AND p.prohibition_count > 0",
            (caution,),
        ).fetchall()
    return {
        (f"herb:{herbs[herb_id]}", f"condition:{name}")
        for herb_id, name in rows
        if herb_id in herbs
    }


# What the published levels 1 and 2 warn about: the prohibited pairs and those a product's safety
# message speaks against (plan N10).
def warned_by_levels(
    settings: Settings,
    warnings: Mapping[str, Sequence[tuple[str, str, str]]],
    linker: CatalogLinker,
) -> set[tuple[str, str]]:
    return prohibited_pairs(settings) | against_pairs(warnings, linker)


@dataclass
class LevelFourBuild(StoppableBuild):
    LEVEL = LEVEL
    UNITS = "candidates"
    repository: KnowledgeRepository
    model: KnowledgeModel
    language: Language
    run_id: int
    inputs: Inputs
    counters: dict[str, Any]
    units_done: int
    units_total: int
    generation_sha: str
    review: list[tuple[Plan, int | None]] | None = None
    stop: StopSignal | None = None
    stopping: bool = False
    _speed: UnitSpeed = field(init=False)
    rejected: list[str] = field(init=False, default_factory=list)
    # What the run's earlier sessions used (a resumed run counts on).
    _used_before: dict[str, int] = field(init=False)
    # Check 6: the windows of level 0 that confirm or contradict each pair (set by the run).
    confirmations: dict[tuple[str, str], list[Confirmation]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._used_before = dict(self.counters.get("usage") or {})
        self._speed = UnitSpeed(self.counters)

    def _add(self, name: str, value: int = 1) -> None:
        self.counters[name] = int(self.counters.get(name, 0)) + value

    def _usage(self) -> dict[str, int]:
        return {
            name: int(self._used_before.get(name, 0)) + value
            for name, value in self.model.usage.items()
        }

    # The plan's samples as far as the answers go, and the keys still to ask: the first
    # FIRST_SAMPLES (one with a single chain, X2), then the rest unless the first settle it (plan
    # 2026-12-12, P1).
    def _samples(
        self, plan: Plan, answers: Mapping[str, dict[str, Any]]
    ) -> tuple[list[Sample], list[str]]:
        chains = len(plan.candidate.chains)
        for size in sample_steps(chains):
            keys = plan.keys[:size]
            missing = [key for key in keys if key not in answers]
            if missing:
                return [], missing
            samples = [self._parse(answers[key], plan.candidate) for key in keys]
            if settled(samples, chains):
                break
        return samples, []

    # The message and the key of the representative sample's verification; None when there is none
    # to ask (no valid sample, or a kind that is not verified).
    def _verification(self, plan: Plan, samples: Sequence[Sample]) -> tuple[str, str] | None:
        chosen = agreement(samples).chosen
        if chosen is None or plan.candidate.kind not in VERIFIED_KINDS:
            return None
        message = verify_message(plan.candidate, chosen)
        return message, request_key(message, -1, self.generation_sha, self.model.choice)

    # The samples (a cached one as it is), then the verification of the chosen one; returns the raw
    # answers by key, which the main thread caches. Runs in a worker thread when it asks the model;
    # it never touches the database.
    def _ask(self, plan: Plan, cached: Mapping[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        language = self.language
        answers = {key: cached[key] for key in plan.keys if key in cached}
        samples, missing = self._samples(plan, answers)
        while missing:
            fresh = self.model.complete_many(
                system_prompt(language),
                plan.message,
                answer_schema(len(plan.candidate.chains)),
                MAX_OUTPUT_TOKENS,
                GENERATION,
                len(missing),
            )
            for key, answer in zip(missing, fresh, strict=True):
                answers[key] = {"content": answer.content, "truncated": answer.truncated}
            samples, missing = self._samples(plan, answers)
        plan.samples = samples
        plan.agreed = agreement(samples)
        verification = self._verification(plan, samples)
        if verification is not None:
            message, key = verification
            output = cached.get(key)
            if output is None:
                answer = self.model.complete(
                    verify_prompt(language),
                    message,
                    verify_schema(),
                    VERIFY_MAX_OUTPUT_TOKENS,
                    VERIFICATION,
                )
                output = {"content": answer.content, "truncated": answer.truncated}
            answers[key] = output
            plan.verification = parse_verification(
                str(output.get("content") or ""), bool(output.get("truncated"))
            )
        return answers

    def _parse(self, output: Mapping[str, Any], candidate: CandidateInput) -> Sample:
        if not isinstance(output.get("content"), str):
            return Sample(failure="invalid_json")
        return parse_sample(
            str(output["content"]),
            candidate,
            self.inputs.linker,
            self.inputs.names,
            self.language,
            self.inputs.vocabulary,
            bool(output.get("truncated")),
        )

    def _finish(self, plan: Plan, asked: bool, began: float | None = None) -> None:
        candidate = plan.candidate
        self.units_done += 1
        if not asked and began is not None:
            self._speed.cached(began)
        self._speed.unit(asked)
        agreed = plan.agreed or agreement(plan.samples)
        # A rejected candidate leaves no item, so a resumed run meets it again in the cache: it was
        # counted when the model answered.
        counted = not asked and agreed.chosen is None and bool(self.counters.get("resumed"))
        if not counted:
            for sample in plan.samples:
                self._add("samples")
                self._add("samples_valid" if sample.valid else f"samples_failed_{sample.failure}")
            if len(plan.samples) < SAMPLES:
                self._add("candidates_settled_first")
        self.counters["usage"] = self._usage()
        if agreed.chosen is None:
            if not counted:
                self._add("candidates_rejected")
            self.rejected.append(candidate.unit)
            self.repository.progress(self.run_id, self.units_done, self.counters)
            if self.review is not None:
                self.review.append((plan, None))
            return
        if plan.verification.get("unsupported"):
            self._add("cove_unsupported")
        self._write_item(plan, agreed)

    # A connection worded by the code, no model asked (plan 2026-12-15, X1).
    def _worded(self, plan: Plan) -> None:
        sample = connection_sample(plan.candidate, self.inputs.linker, self.language)
        plan.agreed = Agreement(sample, 0, 0, 0)
        self.units_done += 1
        self._speed.unit(False)
        self._add("connections_worded")
        self._write_item(plan, plan.agreed)

    def _write_item(self, plan: Plan, agreed: Agreement) -> None:
        candidate = plan.candidate
        assert agreed.chosen is not None
        attributes = model_item_attributes(candidate, agreed.chosen, agreed, plan.verification)
        if not agreed.samples:
            # No model answered: no agreement to show, the code worded it.
            attributes.pop("agreement", None)
            attributes["worded"] = "code"
        found = self.confirmations.get((candidate.product, candidate.condition), [])
        status = verification_status(found)
        attributes["confirmation"] = [
            {
                "verdict": item.verdict,
                "text_sha256": item.text_sha256,
                "span": [item.start, item.end],
            }
            for item in found
        ]
        self._add(f"status_{status}")
        item_id = self.repository.write_derived(
            self.run_id,
            self.language,
            NewItem(
                candidate.kind,
                agreed.chosen.statement,
                candidate.condition,
                attributes,
                item_input_sha(candidate, plan.message, self.generation_sha),
            ),
            candidate.fact_ids,
            {
                DOSSIERS_LEVEL: list(candidate.dossier_ids),
                THEMES_LEVEL: [
                    *([candidate.theme_id] if candidate.theme_id else []),
                    *candidate.rule_ids,
                ],
            },
            self._fragments([*(item.text_sha256 for item in found), *candidate.research_fragments]),
            self.units_done,
            self.counters,
            verification=status,
        )
        self._add(f"written_{candidate.kind}")
        if self.review is not None:
            self.review.append((plan, item_id))

    def _fragments(self, shas: Iterable[str]) -> list[Fragment]:
        fragments = self.inputs.fragments
        return [fragments[sha] for sha in dict.fromkeys(shas) if sha in fragments]

    def write(self, plans: Sequence[Plan]) -> None:
        started = time.monotonic()
        reported = started
        # The connections are worded by the code; only the hypotheses go to the model (X1).
        for plan in plans:
            if plan.candidate.kind == "connection":
                if self._stop_requested():
                    break
                self._worded(plan)
        plans = [plan for plan in plans if plan.candidate.kind != "connection"]
        cached = self.repository.cached_outputs(
            [key for plan in plans for key in plan.keys], self.generation_sha, self.model.choice
        )
        # A plan whose samples are cached needs the model only for its verification, whose key
        # depends on the chosen sample: read once here (None when nothing is verified).
        verify_keys: dict[int, str | None] = {}
        for plan in plans:
            samples, missing = self._samples(plan, cached)
            if not missing:
                verification = self._verification(plan, samples)
                verify_keys[id(plan)] = verification[1] if verification is not None else None
        cached.update(
            self.repository.cached_outputs(
                [key for key in verify_keys.values() if key],
                self.generation_sha,
                self.model.choice,
            )
        )
        self._add("cache_hits", sum(1 for plan in plans for key in plan.keys if key in cached))
        pending: dict[Future[dict[str, dict[str, Any]]], Plan] = {}
        pool = ThreadPoolExecutor(self.model.parallel)
        server = ExitStack()
        try:
            with server:
                for plan in plans:
                    if self._stop_requested():
                        break
                    if id(plan) in verify_keys and (
                        verify_keys[id(plan)] is None or verify_keys[id(plan)] in cached
                    ):
                        began = time.monotonic()
                        self._ask(plan, cached)
                        self._finish(plan, False, began)
                        continue
                    if not self._speed.started:
                        server.enter_context(self.model.serving(self.stop))
                        self._speed.start()
                    pending[pool.submit(self._ask, plan, cached)] = plan
                    while len(pending) >= self.model.parallel:
                        reported = self._drain(pending, reported, cached)
                while pending:
                    if self._stop_requested():
                        for future in list(pending):
                            if future.cancel():
                                pending.pop(future)
                    if pending:
                        reported = self._drain(pending, reported, cached)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        self.counters["generation_seconds"] = round(
            float(self.counters.get("generation_seconds", 0)) + time.monotonic() - started, 1
        )
        if self.stopping:
            raise BuildStopped()

    def _drain(
        self,
        pending: dict[Future[dict[str, dict[str, Any]]], Plan],
        reported: float,
        cached: Mapping[str, dict[str, Any]],
    ) -> float:
        done, _ = wait(list(pending), return_when=FIRST_COMPLETED)
        for future in done:
            plan = pending.pop(future)
            answers = future.result()
            for key, output in answers.items():
                if key not in cached:
                    self.repository.store_output(
                        key, self.generation_sha, self.model.choice, output
                    )
            self._finish(plan, True)
        self._stop_requested()
        if time.monotonic() - reported >= PROGRESS_SECONDS:
            logger.info(
                "knowledge_progress language=%s level=%s run=%s candidates=%s/%s requests=%s",
                self.language,
                LEVEL,
                self.run_id,
                self.units_done,
                self.units_total,
                self.model.usage["requests"],
            )
            return time.monotonic()
        return reported


# The figures of the hidden-sources evaluation on the validated graph (plan 6.2: they belong to the
# run's report): per scope, its ranking measure against a random ranking.
def evaluation_counters(evaluation: Mapping[str, Any]) -> dict[str, Any]:
    # The KGE ranking of `all` has no figures here: the run measures it on the shared pairs hidden
    # (kge_check, a training of its own), every hidden set needs scripts.evaluate_lbd --kge (~2 hours).
    def compact(summary: Mapping[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for scope, figures in summary.items():
            measure = RANKING_MEASURES.get(scope)
            rates = figures["measures"].get(measure, {}) if measure else {}
            found[scope] = {
                "hidden": figures["hidden"],
                "reachable": figures["hidden_reachable"],
                "measure": measure,
                "recall@200": rates.get("recall@200"),
                "mrr": rates.get("mrr"),
                "random_recall@200": figures["random"].get("recall@200"),
            }
        return found

    return {
        "books": evaluation["books"],
        "by_books": compact(evaluation["by_books"]),
        "by_shared_pairs": compact(evaluation["by_shared_pairs"]),
        "winners": evaluation["winners"],
        "seconds": evaluation["seconds"],
    }


# The KGE ranking of `all` on the shared pairs hidden, from its own training (plan 2026-12-15, D9):
# found at 200 with its bootstrap interval over the hidden pairs, and the reciprocal ranks.
def kge_check(holdout: Holdout, scores: Scores, trained: kge.KgeScores) -> dict[str, Any]:
    with_kge(scores, trained.scores)
    order = ranking(scores, "all", "kge")
    tally = Tally()
    record(tally, scores, holdout.hidden, scores.known, scores.candidates["all"], {"kge": order})
    rates = tally.summary()["measures"]["kge"]
    ranks = hidden_ranks(scores, holdout.hidden, scores.known, scores.candidates["all"], order)
    return {
        "recall@200": rates.get("recall@200"),
        "recall@200_interval": bootstrap_interval(((ranks > 0) & (ranks <= 200)).astype(float)),
        "mrr": rates.get("mrr"),
        "cached": trained.cached,
    }


def read_inputs(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    l1_run_id: int,
    l2_run_id: int,
    l3_run_id: int,
    fragments: Sequence[Fragment],
    counters: dict[str, Any],
    step: Callable[[str], Callable[[int, int], None]],
) -> Inputs:
    started = time.monotonic()
    step("graph")(0, 0)
    rows = repository.graph_edges(l1_run_id)
    # The warnings are facts without an edge (plan 2026-12-14, 4.5), validated like the edges.
    warned = repository.safety_facts(l1_run_id)
    facts = repository.condition_facts(l1_run_id)
    herbs, conditions = repository.catalog_entries()
    linker = CatalogLinker.build(herbs, conditions)
    names = Names(linker.terms)
    windows = cached_named_windows(fragments, linker, step("graph"))
    warnings = product_warnings(settings)
    by_levels = warned_by_levels(settings, warnings, linker)
    counters["warned_by_levels"] = len(by_levels)
    known = known_pairs([*rows, *warned], facts, co_mentions(windows), by_levels)
    themes: dict[str, str] = {}
    theme_items: dict[str, tuple[int, str]] = {}
    for item_id, title, keys in repository.theme_items(l3_run_id):
        for key in keys:
            themes[key] = str(item_id)
            theme_items[key] = (item_id, title)
    counters["seconds_graph"] = round(time.monotonic() - started, 1)
    step("validation")(0, 0)
    began = time.monotonic()
    # The level-3 warnings are filters only (the known pairs, N10): no part of the graph (N8).
    edges = tuple(lbd_edges(rows))
    read = edges
    texts = {fragment.text_sha256: fragment.text for fragment in fragments}
    passages = {
        fact_id: [in_sentence(passage, texts.get(passage.fragment)) for passage in found]
        for fact_id, found in repository.fact_passages(
            [edge.fact_id for edge in read], language
        ).items()
    }
    verdicts = check_edges(
        ((edge.src, edge.relation, edge.dst, edge.fact_id) for edge in read),
        passages,
        names,
        linker.categories,
        step("validation"),
    )
    reasons = Counter(reason for verdict in verdicts.values() for reason in verdict.reasons())
    usable = sum(1 for verdict in verdicts.values() if verdict.usable)
    counters["validation"] = {
        "edges": len(edges),
        "usable": usable,
        "usable_unanchored": sum(
            1 for verdict in verdicts.values() if verdict.usable and not verdict.anchored
        ),
        "rejected_share": round(1 - usable / len(read), 4) if read else 0.0,
        "reasons": dict(reasons),
        "causes_direction": dict(
            Counter(
                verdicts[edge.fact_id].direction
                for edge in edges
                if edge.relation in CAUSE_RELATIONS
            )
        ),
    }
    counters["seconds_validation"] = round(time.monotonic() - began, 1)
    # The model edges follow the validation: they have no passages to check (plan 2026-12-18, E2),
    # and the facts the sources state keep their place when both say the same.
    stated = tuple(edge for edge in edges if verdicts[edge.fact_id].usable)
    model = read_model_edges(repository, language, stated)
    counters.update(model.counters())
    return Inputs(
        linker,
        names,
        edges,
        verdicts,
        passages,
        known,
        themes,
        theme_items,
        repository.dossier_vectors(l2_run_id),
        {fragment.text_sha256: fragment for fragment in fragments},
        repository.rule_items(l3_run_id),
        windows,
        frozenset(word for text in texts.values() for word in words_of(text)),
        tuple(form_edges(rows)),
        model.edges,
    )


def _edge_lines(
    edges: Sequence[Sequence[Any]],
    passages: Mapping[int, Sequence[Passage]],
    bodies: Mapping[int, str],
) -> list[str]:
    lines: list[str] = []
    for src, relation, dst, fact_id, *_ in edges:
        name = f"{str(src).split(':', 1)[-1]} --{relation}--> {str(dst).split(':', 1)[-1]}"
        lines.append(f"  - {name}: „{bodies.get(int(fact_id), '?')}”" if fact_id else f"  - {name}")
        for passage in (passages.get(int(fact_id)) or [])[:1] if fact_id else []:
            lines.append(
                f"    - passage: „{passage.text[:300]}” (section: {passage.heading[:120]})"
            )
    return lines


# The report of the hidden-sources evaluation of a finished run, to review (git-ignored aiWork/): the
# figures of every scope and, when the run trained it, the KGE's on the shared pairs hidden. Its path
# is in the run's counters (`evaluation_file`), which the learning card shows under the status.
def write_evaluation_report(language: Language, run_id: int, counters: Mapping[str, Any]) -> Path:
    EVALUATION_DIR.mkdir(parents=True, exist_ok=True)
    path = EVALUATION_DIR / f"{language}-run{run_id}.md"
    evaluation = counters["evaluation"]

    def number(value: Any) -> str:
        return "-" if value is None else f"{value:.4f}" if isinstance(value, float) else str(value)

    lines = [
        f"# Level 6 evaluation, {language} run {run_id}",
        "",
        f"Ranking of `all`: {counters.get('ranking', KGE_MEASURE)}. Books left out: "
        f"{evaluation.get('books')}. Seconds: {evaluation.get('seconds')}."
        + (" Figures taken from an earlier run." if counters.get("evaluation_reused") else ""),
        "",
        "The figures are the share of the hidden pairs found in the top 200 of each scope's ranking "
        "against a random ranking. `reachable` counts the hidden pairs a scope has a path for. The "
        "KGE of `all` has no figure in the tables: it is measured on the shared pairs below.",
    ]
    for title, name in (("Hidden books", "by_books"), ("Shared pairs hidden", "by_shared_pairs")):
        lines += [
            "",
            f"## {title}",
            "",
            "| scope | measure | hidden | reachable | recall@200 | random@200 | mrr |",
            "|---|---|---|---|---|---|---|",
        ]
        for scope, figures in sorted(evaluation.get(name, {}).items()):
            lines.append(
                f"| {scope} | {figures.get('measure')} | {number(figures.get('hidden'))} "
                f"| {number(figures.get('reachable'))} | {number(figures.get('recall@200'))} "
                f"| {number(figures.get('random_recall@200'))} | {number(figures.get('mrr'))} |"
            )
    shared = evaluation.get("kge_shared")
    if isinstance(shared, Mapping):
        interval = shared.get("recall@200_interval")
        lines += [
            "",
            "## KGE on the shared pairs hidden",
            "",
            f"recall@200 {number(shared.get('recall@200'))}, interval {interval}, "
            f"mrr {number(shared.get('mrr'))}, training from the cache: {shared.get('cached')}.",
        ]
    lines += [
        "",
        "## Winners by scope",
        "",
        json.dumps(evaluation.get("winners", {}), sort_keys=True),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# The review file of a sample run (git-ignored aiWork/): the figures, the edges the validation
# rejected (checks 2-3) at random, the statements, the precautions and the gaps to judge, and the
# candidates no sample of which passed the checks.
def write_review(
    repository: KnowledgeRepository,
    language: Language,
    run_id: int,
    counters: Mapping[str, Any],
    inputs: Inputs,
    plans: Sequence[tuple[Plan, int | None]],
    derived: Sequence[Derived],
) -> Path:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = REVIEW_DIR / f"{language}-run{run_id}.md"
    rejected = [
        edge
        for edge in inputs.edges
        if not inputs.verdicts[edge.fact_id].usable
        and {"not_anchored", "reversed"} & set(inputs.verdicts[edge.fact_id].reasons())
    ]
    edges = sample_of(rejected, EDGES_REVIEWED, SAMPLE_SEED)
    fact_ids = {edge.fact_id for edge in edges}
    for plan, _ in plans:
        fact_ids |= set(plan.candidate.fact_ids)
    for item in derived:
        fact_ids |= set(item.facts)
    bodies = repository.item_bodies(sorted(fact_ids))
    lines = [
        f"# L4 sample (E11c), {language}, run {run_id}",
        "",
        "```json",
        json.dumps(counters, ensure_ascii=False, indent=1, sort_keys=True),
        "```",
        "",
        f"## {len(edges)} edges the validation rejected (checks 2-3), at random: correctly rejected?",
        "",
    ]
    for number, edge in enumerate(edges, start=1):
        verdict = inputs.verdicts[edge.fact_id]
        documents = ", ".join(sorted(_document(document) for document in edge.documents)[:3])
        lines += [
            f"### E{number}. {edge.src.split(':', 1)[-1]} --{edge.relation}--> "
            f"{edge.dst.split(':', 1)[-1]} ({', '.join(verdict.reasons())}"
            + (f", direction {verdict.direction}" if verdict.direction else "")
            + ")",
            "",
            "[ ] correctly rejected [ ] wrongly rejected",
            "",
            f"- fact: „{bodies.get(edge.fact_id, '?')}” ({documents})",
        ]
        for passage in inputs.passages.get(edge.fact_id, [])[:3]:
            lines.append(f"- passage: „{passage.text}” (section: {passage.heading})")
        lines.append("")
    written = [(plan, item_id) for plan, item_id in plans if item_id is not None]
    lines += [
        f"## {len(written)} statements: useful, trivial, false or outside the inputs?",
        "",
    ]
    for number, (plan, _) in enumerate(written, start=1):
        candidate = plan.candidate
        agreed = plan.agreed
        chosen = agreed.chosen if agreed else None
        assert chosen is not None and agreed is not None
        lines += [
            f"### H{number}. [{candidate.kind}] {candidate.product.split(':', 1)[-1]} → "
            f"{candidate.condition.split(':', 1)[-1]}",
            "",
            "[ ] useful [ ] trivial [ ] false [ ] outside the inputs",
            "",
            f"**{chosen.statement}**",
            "",
            f"- found by {', '.join(candidate.scopes)}; robust {candidate.robust}; "
            f"undecided directions {candidate.undecided}; agreement {agreed.agreeing}/"
            f"{agreed.samples} ({agreed.valid} valid); "
            f"Chain-of-Verification {json.dumps(plan.verification, ensure_ascii=False)}",
            f"- falsifier: {chosen.falsifier or '-'}",
        ]
        for chain in picked_chains(candidate, chosen):
            alone = "" if chain.specific else ", common term"
            lines.append(f"- chain {chain.pattern} ({chain.term.split(':', 1)[-1]}{alone}):")
            lines += _edge_lines([link.edge() for link in chain.links], inputs.passages, bodies)
        failures = Counter(sample.failure for sample in plan.samples if not sample.valid)
        if failures:
            lines.append(f"- samples rejected: {dict(failures)}")
        lines.append("")
    gaps = [item for item in derived if item.kind == "research_gap"]
    lines += [f"## {len(gaps)} research gaps", ""]
    lines += [f"- [ ] useful [ ] trivial [ ] false: {item.body}" for item in gaps]
    failed = [plan for plan, item_id in plans if item_id is None]
    lines += ["", f"## {len(failed)} candidates without a valid sample", ""]
    for plan in failed:
        failures = Counter(sample.failure for sample in plan.samples)
        lines.append(f"- {plan.candidate.unit}: {dict(failures)}")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) else None


# The GPU memory for the KGE training (plan 6.6.4, decided 2026-12-07): the host agent stops Ollama,
# then measures the free VRAM; while it is short of kge.VRAM_NEEDED_GB the learning window asks the
# admin (counters `kge_memory`), who closes what holds the GPU and answers retry (the retry file)
# or gives up (the stop). Nothing but Ollama is stopped here. Without a stop file there is nobody
# to ask, and an unanswered question ends the run after KGE_MEMORY_WAIT_SECONDS. Returns whether
# Ollama ran (it is started again after the training) and the free VRAM measured.
def free_gpu_for_kge(
    model: KnowledgeModel,
    counters: dict[str, Any],
    publish: Callable[[], None],
    stop: StopSignal | None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, float]:
    was_running = bool(model.host_agent("POST", "/ollama/stop").get("wasRunning"))
    retry = RetrySignal(stop.path.with_name(RETRY_FILE_NAME)) if stop is not None else None
    asked = clock()
    while True:
        status = model.host_agent("GET", "/status")
        vram, ram = _number(status.get("vramFreeGb")), _number(status.get("ramAvailableGb"))
        if vram is None:
            raise RuntimeError(
                "KNOWLEDGE_KGE_MEMORY_INSUFFICIENT: the free GPU memory cannot be measured "
                "(nvidia-smi on the host)"
            )
        if vram >= kge.VRAM_NEEDED_GB:
            if counters.pop("kge_memory", None) is not None:
                publish()
            logger.info("kge_memory_free vram_free_gb=%s ollama_was_running=%s", vram, was_running)
            return was_running, vram
        logger.warning("kge_memory_short vram_free_gb=%s needed_gb=%s", vram, kge.VRAM_NEEDED_GB)
        if stop is None or retry is None:
            raise RuntimeError(
                f"KNOWLEDGE_KGE_MEMORY_INSUFFICIENT: {vram} GB of VRAM free, "
                f"{kge.VRAM_NEEDED_GB} GB needed"
            )
        counters["kge_memory"] = {
            "vramFreeGb": vram,
            "vramNeededGb": kge.VRAM_NEEDED_GB,
            "ramAvailableGb": ram,
        }
        publish()
        while not retry.take():
            if stop.requested():
                raise BuildStopped()
            if clock() - asked >= KGE_MEMORY_WAIT_SECONDS:
                raise RuntimeError(
                    f"KNOWLEDGE_KGE_MEMORY_INSUFFICIENT: {vram} GB of VRAM free, "
                    f"{kge.VRAM_NEEDED_GB} GB needed; no answer in "
                    f"{KGE_MEMORY_WAIT_SECONDS // 60} minutes"
                )
            sleep(KGE_MEMORY_POLL_SECONDS)


# What a carried item's figures are on the new graph (plan 2026-12-15, P25): its LBD scope, measures
# and terms, its KGE place and what found it, and whether its pair is still new.
def refreshed_attributes(
    entry: Carried, explanation: KgeExplanation, known: set[tuple[str, str]]
) -> dict[str, Any]:
    chosen = entry.chosen
    found = CandidateInput(
        entry.kind,
        chosen.product,
        chosen.condition,
        chosen.scopes,
        chosen.measures,
        tuple(entry.chains),
        (),
        chosen.robust,
        0,
        kge=explanation.attributes(),
    )
    mode = "open" if entry.kind == "hypothesis" else "closed"
    return {
        "lbd": {
            **lbd_attributes(found, mode),
            "novel": entry.kind == "hypothesis" and (chosen.product, chosen.condition) not in known,
        },
        "convergence": convergence(found),
        "kge": explanation.attributes(),
    }


# The research in the sources for the new hypotheses (plan 2026-12-15, D6): the passages of level 0
# naming the product and a link term, or a link term and the condition, of one of its chains.
def with_research(
    candidates: Sequence[CandidateInput],
    inputs: Inputs,
    counters: dict[str, Any],
    count: Counting | None = None,
) -> list[CandidateInput]:
    started = time.monotonic()
    pairs_of: dict[str, list[tuple[str, str]]] = {}
    cited: dict[tuple[str, str], set[str]] = {}
    for candidate in candidates:
        if candidate.kind != "hypothesis":
            continue
        pairs: list[tuple[str, str]] = []
        for chain in candidate.chains:
            term = chain.term
            if not term or term in (candidate.product, candidate.condition):
                continue
            shas = {
                passage.fragment
                for link in chain.links
                if link.fact_id is not None
                for passage in inputs.passages.get(link.fact_id, ())
            }
            for pair in ((candidate.product, term), (term, candidate.condition)):
                pairs.append(pair)
                cited.setdefault(pair, set()).update(shas)
        pairs_of[candidate.unit] = pairs
    wanted = {pair for pairs in pairs_of.values() for pair in pairs}
    found = research(
        inputs.fragments.values(),
        wanted,
        inputs.names,
        {pair: frozenset(shas) for pair, shas in cited.items()},
        count.progress("research") if count is not None else None,
    )
    if count is not None:
        count.close("research")
    done = [
        replace(candidate, research=picked(pairs_of[candidate.unit], found))
        if candidate.unit in pairs_of
        else candidate
        for candidate in candidates
    ]
    counters["research"] = {
        "pairs": len(wanted),
        "pairs_found": sum(1 for items in found.values() if items),
        "hypotheses_with_passages": sum(1 for candidate in done if candidate.research),
        "passages": sum(len(candidate.research) for candidate in done),
        "seconds": round(time.monotonic() - started, 1),
    }
    return done


# The cache key of a level-6 run's KGE training (None for a run before 2026-12-16).
def published_kge_key(run: KnowledgeRun | None) -> str | None:
    found = (run.counters.get("kge") or {}).get("key") if run is not None else None
    return str(found) if found else None


# The KGE scores of the run's graph (knowledge_kge): from the cache when the same graph was trained
# on, else a training on the GPU after free_gpu_for_kge, with its progress as the step's epochs.
def kge_scores(
    graph: Any,
    known: Known,
    model: KnowledgeModel,
    counters: dict[str, Any],
    publish: Callable[[], None],
    progress: Callable[[int, int], None],
    stopped: Callable[[], None],
    stop: StopSignal | None,
    pinned: str | None = None,
    check: kge.KgeInput | None = None,
) -> tuple[kge.KgeScores, kge.KgeScores | None]:
    """The run's KGE scores, and those of `check` (the shared pairs hidden, kge_check) trained in
    the same window of free GPU memory, both from the cache when they were trained already."""
    started = time.monotonic()
    data = kge.kge_input(graph, known.mentioned)
    key = data.key()
    problem = kge.environment_problem()
    if problem is not None:
        raise kge.KgeUnavailable(problem)
    found = kge.cached(key)
    checked = kge.cached(check.key()) if check is not None else None
    vram: float | None = None
    kept = [pinned] if pinned else []
    if found is None or (check is not None and checked is None):
        was_running, vram = free_gpu_for_kge(model, counters, publish, stop)
        try:
            if found is None:
                found = kge.train(data, progress, stopped, pinned=kept)
            if check is not None and checked is None:
                checked = kge.train(check, progress, stopped, pinned=[key, *kept])
        finally:
            if was_running:
                try:
                    model.host_agent("POST", "/ollama/start")
                except RuntimeError as exc:
                    logger.warning("kge_ollama_restart_failed error=%s", str(exc).split(":")[0])
    start = found.report.get("start") or {}
    done = found.report.get("done") or {}
    # The training's cache key: level 7 reads the published run's scores by it (plan P24).
    counters["kge"] = {
        "key": key,
        "cached": found.cached,
        "seconds": round(time.monotonic() - started, 1),
        "training_seconds": done.get("seconds"),
        "triples": start.get("triples"),
        "entities": start.get("entities"),
        "device": start.get("device"),
        "vram_free_gb": vram if vram is not None else start.get("vram_free_gb"),
        "vram_peak_gb": done.get("vram_peak_gb"),
    }
    return found, checked


# The candidates of a run on all the data, for a run on part of it (whose own choice stops at N):
# those of the published run on all of it, else what this run chose.
def full_total(active: KnowledgeRun | None, chosen: int) -> int:
    if active is None:
        return chosen
    total = active.counters.get("dataset_total")
    if isinstance(total, int):
        return max(total, chosen)
    if dataset_size(active.counters) is None and active.units_total:
        return max(active.units_total, chosen)
    return chosen


def build_level_four(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    sample: int | None,
    stop: StopSignal | None = None,
    size: int | None = None,
    ranking_measure: str = KGE_MEASURE,
) -> dict[str, Any]:
    # `ranking_measure` is the admin's choice at the start: the KGE (trained on the GPU) or
    # "adamic_adar" (no training; the pairs have no KGE neighbours).
    use_kge = ranking_measure == KGE_MEASURE
    choice = settings.knowledge_l6_model
    prompt_sha = prompt_sha256(language)
    level_three = repository.active_run(language, THEMES_LEVEL)
    if level_three is None:
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: level 5 of {language} is not published"
        )
    lower = [level_three.counters.get(name) for name in ("l1_run_id", "l2_run_id")]
    if not all(isinstance(value, int) or str(value).isdigit() for value in lower):
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: level 5 of {language} names no level 3 or 4 run"
        )
    l1_run_id, l2_run_id = (int(str(value)) for value in lower)
    snapshot = repository.index_snapshot(language)
    generations = {
        "l1_run_id": l1_run_id,
        "l2_run_id": l2_run_id,
        "l3_run_id": level_three.run_id,
        "index_generation": snapshot.index_generation,
    }
    active = repository.active_run(language, LEVEL)
    run = None
    if sample is not None:
        repository.delete_sample_runs(language, LEVEL)
    else:
        run = repository.resumable_run(language, LEVEL, choice, prompt_sha, size)
        # A run goes on only with the ranking it started with (a run before the choice used the KGE).
        if run is not None and (
            run.counters.get("ranking", KGE_MEASURE) != ranking_measure
            or any(run.counters.get(name) != value for name, value in generations.items())
        ):
            logger.info(
                "knowledge_not_resumed language=%s run=%s (other inputs)", language, run.run_id
            )
            run = None
    if run is None:
        counters: dict[str, Any] = (
            {"sample": sample} if sample is not None else dataset_counters(size)
        )
        speed = repository.previous_speed(LEVEL, choice)
        if speed is not None:
            counters["seconds_per_unit"] = speed
        run_id = repository.create_run(language, LEVEL, choice, prompt_sha, counters)
        repository.start_run(run_id, 0, 0)
    else:
        run_id, counters = run.run_id, run.counters
        counters["resumed"] = int(counters.get("resumed", 0)) + 1
        logger.info("knowledge_resume language=%s run=%s status=%s", language, run_id, run.status)
    counters.update(
        generations,
        embedding_model=snapshot.model_name,
        phase="discovering",
        ranking=ranking_measure,
    )
    if not use_kge:
        counters.pop("kge", None)
    generation_sha = generation_sha256(language)
    repository.set_status(run_id, "running", counters)
    model = KnowledgeModel(settings, choice)
    build: LevelFourBuild | None = None
    derived: list[Derived] = []
    # The step the run is at, for the popup while no candidate is counted yet.
    prepared = Preparing(repository, run_id, counters, PREPARING_SECONDS)
    step = prepared.step

    def stopped() -> None:
        if stop is not None and stop.requested():
            raise BuildStopped()

    # The preparation's steps stop at once (StopWatch); the KGE training ends its worker itself
    # and the generation finishes its requests in flight, so the watch is off for them.
    watch = StopWatch(stop)
    try:
        watch.start()
        started = time.monotonic()
        inputs = read_inputs(
            repository,
            settings,
            language,
            l1_run_id,
            l2_run_id,
            level_three.run_id,
            snapshot.fragments,
            counters,
            step,
        )
        stopped()
        valid = tuple(edge for edge in inputs.edges if inputs.verdicts[edge.fact_id].usable)
        lbd_inputs = LbdInputs(
            valid, inputs.known, inputs.themes, inputs.dossier_vectors, inputs.forms
        )
        graph = build_graph((*valid, *inputs.model), inputs.forms)
        inputs.undecided = frozenset(
            edge.fact_id for edge in valid if inputs.verdicts[edge.fact_id].direction == "undecided"
        )
        evidence = Evidence(
            frozenset(edge.fact_id for edge in valid if not inputs.verdicts[edge.fact_id].anchored),
            general_terms(graph),
        )
        # A resumed run has the figures of the same graph already; a new run takes those of the
        # published run when it read the same inputs with the same code (plan 2026-12-15, X3).
        # The key leaves the KGE method out (evaluation_sha256); the KGE figures of the evaluation
        # (`kge_shared`) carry the method they were measured with in `kge_method`.
        evaluation_key = lbd_inputs.key(evaluation_sha256(language))
        if counters.get("evaluation_key") != evaluation_key:
            counters.pop("evaluation", None)
            counters.pop("kge_method", None)
        if "evaluation" not in counters:
            published = active.counters if active is not None else {}
            if published.get("evaluation_key") == evaluation_key and "evaluation" in published:
                counters["evaluation"] = copy.deepcopy(published["evaluation"])
                if published.get("kge_method") == kge.method_sha256():
                    counters["kge_method"] = published["kge_method"]
                else:
                    counters["evaluation"].pop("kge_shared", None)
                counters["evaluation_reused"] = active.run_id if active is not None else None
            else:
                prepared("evaluation")
                counters["evaluation"] = evaluation_counters(
                    holdout_evaluation(lbd_inputs, progress=step("evaluation"))
                )
                counters.pop("evaluation_reused", None)
            counters["evaluation_key"] = evaluation_key
            stopped()
        # Ranked by Adamic-Adar (the admin's choice at the start) nothing is trained.
        learned: kge.KgeScores | None = None
        if use_kge:
            prepared("kge")
            # The KGE of `all` on the shared pairs hidden (D9), once per run: a resumed run has it.
            shared = None if "kge_shared" in counters["evaluation"] else shared_holdout(lbd_inputs)
            check = (shared, shared.scores(lbd_inputs)) if shared is not None else None
            watch.end()
            learned, checked = kge_scores(
                graph,
                inputs.known,
                model,
                counters,
                lambda: repository.set_status(run_id, "running", counters),
                step("kge"),
                stopped,
                stop,
                published_kge_key(active),
                kge.kge_input(check[1].graph, check[0].known.mentioned) if check else None,
            )
            if check is not None and checked is not None:
                counters["evaluation"]["kge_shared"] = kge_check(*check, checked)
                counters["kge_method"] = kge.method_sha256()
            stopped()
            watch.start()
        prepared("candidates")
        # The pairs checked again (published), walked (new) and explained, as "done / total".
        count = Counting(step("candidates"))
        # The seconds of each part of this step, in the counters (what to speed up next).
        parts: dict[str, float] = {}
        part_started = time.monotonic()

        def took(part: str) -> None:
            nonlocal part_started
            now = time.monotonic()
            parts[part] = round(now - part_started, 1)
            part_started = now

        scores = score(graph, inputs.known, inputs.themes, inputs.dossier_vectors)
        if learned is not None:
            with_kge(scores, learned.scores)
        else:
            scores.ranked_by = ranking_measure
        inputs.scores = scores
        took("scores")
        counters["lbd"] = {
            "products": len(graph.products),
            "conditions": len(graph.conditions),
            "nodes": len(graph.nodes),
            "candidates": {scope: int(scores.candidates[scope].sum()) for scope in SCOPES},
            "known_any": len(inputs.known.pairs()),
            "general_terms": len(evidence.general),
        }
        # Every relation level 3 states between a product and a condition, conflicts included.
        product_rows = repository.product_edges(l1_run_id)
        count.expect(len(product_rows))
        rows_by_pair: dict[tuple[str, str], set[str]] = {}
        for src, relation, dst, *_ in product_rows:
            count.tick()
            if str(dst).startswith("condition:"):
                rows_by_pair.setdefault((str(src), str(dst)), set()).add(str(relation))
        previous_tried = (
            [str(unit) for unit in active.counters.get("tried", [])]
            if active is not None
            and sample is None
            and active.counters.get("tried_generation") == generation_sha
            else []
        )
        new_total = sample if sample is not None else NEW_HYPOTHESES + NEW_RULE_HYPOTHESES
        cosine = learned.product_cosine() if learned is not None else None
        connections: int | None
        if sample is not None:
            share = (NEW_HYPOTHESES, NEW_RULE_HYPOTHESES, SAMPLE_CONNECTIONS)
            whole = sum(share)
            hypotheses = max(1, round(sample * share[0] / whole))
            connections = max(0, round(sample * share[2] / whole))
            rule_hypotheses = max(0, sample - hypotheses - connections)
        elif size is not None:
            # A run on part of the data (--size): the hypotheses of a full run first, then the
            # connections in their order (the best pair of every product by KGE, then the second
            # best...) up to N candidates in all.
            hypotheses = min(NEW_HYPOTHESES, size)
            rule_hypotheses = min(NEW_RULE_HYPOTHESES, size - hypotheses)
            connections = None
        else:
            hypotheses, rule_hypotheses, connections = (
                NEW_HYPOTHESES,
                NEW_RULE_HYPOTHESES,
                NEW_CONNECTIONS,
            )
        # What the selection walks is known before it walks: the published items carried again,
        # at most POOL candidates of each scope and the pairs of the connections. The total then
        # grows once more, after the selection, by the parts that depend on what it chose.
        carry_limit = MODEL_ITEMS_MAX - new_total
        published_items = (
            repository.run_items(active.run_id, MODEL_KINDS)
            if sample is None and active is not None and carry_limit > 0
            else []
        )
        ranked = weak_ranked(scores, evidence)
        count.reserve("carry", len(published_items))
        count.reserve("choose-all", POOL if hypotheses > 0 else 0)
        count.reserve("choose-R", POOL if rule_hypotheses > 0 else 0)
        count.reserve("connections", len(ranked) if connections is None or connections > 0 else 0)
        carried, left_out = (
            carry(
                repository,
                active.run_id if active is not None else None,
                inputs,
                cosine,
                language,
                rows_by_pair,
                carry_limit,
                counters,
                evidence,
                count,
                published_items,
            )
            if sample is None
            else ([], [])
        )
        # The published hypotheses left out (contradicted or over the cap) count as tried: they
        # would come back from the cache as new ones.
        capped = [
            unit_key(item.kind, item.chosen.product, item.chosen.condition) for item in left_out
        ]
        exclude = (
            set(previous_tried)
            | set(capped)
            | {unit_key(item.kind, item.chosen.product, item.chosen.condition) for item in carried}
        )
        # The carried hypotheses count in the caps per product and per condition.
        taken = [item.chosen for item in carried if item.kind == "hypothesis"]
        took("carry")
        chosen = choose(scores, "all", "hypothesis", exclude, hypotheses, evidence, taken, count)
        exclude |= {item.unit for item in chosen}
        chosen += choose(
            scores, "R", "hypothesis", exclude, rule_hypotheses, evidence, [*taken, *chosen], count
        )
        took("hypotheses")
        if sample is None and size is not None:
            connections = max(0, size - len(chosen))
        chosen += weak_pairs(scores, exclude, connections, evidence, count, ranked)
        took("connections")
        # The parts after the selection, reserved at once now that the chosen are known (the
        # windows a pair keeps are at most all of them; their real number corrects it).
        count.reserve("explain", len(chosen) + len(carried))
        count.reserve("inputs", len(chosen))
        count.reserve("research", len(inputs.fragments))
        count.reserve("pair_windows", len(inputs.windows))
        count.reserve("confirmations", len(inputs.windows))
        count.reserve("messages", len(chosen))
        if sample is None:
            counters["dataset_total"] = (
                len(chosen) if size is None else full_total(active, len(chosen))
            )
        counters["chosen"] = dict(Counter(item.kind for item in chosen))
        counters["chosen_robust"] = sum(1 for item in chosen if item.robust)
        # Each pair's place in the KGE ranking and its neighbours in the KGE space (knowledge_kge).
        # Without the KGE the pair has no KGE score or place (0), as one that is not a candidate.
        kge_ranks = (
            kge.ranks(scores.measures["all"]["kge"], scores.candidates["all"])
            if use_kge
            else np.zeros(scores.candidates["all"].shape, dtype=np.int64)
        )
        adamic_adar_ranks = places(scores, "all", "adamic_adar")
        explained: dict[str, KgeExplanation] = {}
        # The carried items get theirs again too: their saved figures are of an older graph (P25).
        to_explain = [*chosen, *(entry.chosen for entry in carried)]
        count.expect(len(to_explain), "explain")
        for picked in to_explain:
            count.tick()
            row, column = graph.products.at[picked.product], graph.conditions.at[picked.condition]
            explained[picked.unit] = KgeExplanation(
                float(scores.measures["all"][KGE_MEASURE][row, column]) if use_kge else 0.0,
                int(kge_ranks[row, column]),
                tuple(
                    kge.neighbours(
                        graph, cosine, picked.product, picked.condition, evidence.anchored
                    )
                ),
                int(adamic_adar_ranks[row, column]),
            )
        picked_explained = [explained[item.unit] for item in chosen]
        took("explain")
        counters["chosen_kge_top"] = sum(
            1 for found in picked_explained if 0 < found.rank <= kge.CONVERGENCE_TOP
        )
        counters["chosen_both_top"] = sum(
            1
            for found in picked_explained
            if 0 < found.rank <= kge.CONVERGENCE_TOP
            and 0 < found.adamic_adar_rank <= ADAMIC_ADAR_TOP
        )
        # The texts of the facts and the dossiers the model is given, the dossiers without their
        # warnings (plan P36: the safety messages are never given to a model).
        fact_ids = {fact_id for item in chosen for fact_id in item.shown_facts()} | {
            near.edge.fact_id for found in picked_explained for near in found.neighbours
        }
        bodies = repository.item_bodies(sorted(fact_ids))
        keys = sorted({key for item in chosen for key in (item.product, item.condition)})
        dossiers = {
            key: (
                item_id,
                render_text(body, language, with_places=False, exclude=SAFETY_PARTS)[:600],
            )
            for key, (item_id, body) in repository.dossier_items(l2_run_id, keys).items()
        }
        carried_dossiers = repository.dossier_items(
            l2_run_id,
            sorted(
                {key for entry in carried for key in (entry.chosen.product, entry.chosen.condition)}
            ),
        )
        count.expect(len(chosen), "inputs")
        inputs_of = []
        for chosen_item in chosen:
            count.tick()
            inputs_of.append(
                candidate_input(
                    chosen_item,
                    inputs.passages,
                    bodies,
                    inputs.undecided,
                    inputs.theme_items.get(chosen_item.condition),
                    dossiers,
                    inputs.rule_ids,
                    inputs.linker,
                    language,
                    explained.get(chosen_item.unit),
                )
            )
        took("inputs")
        inputs_of = with_research(inputs_of, inputs, counters, count)
        took("research")
        # A candidate with one chain leaves the model no choice, so its samples always agree.
        counters["chosen_single_chain"] = sum(1 for item in inputs_of if len(item.chains) == 1)
        # Check 6: the windows of level 0 naming each pair (a connection's own book does not count).
        wanted = {(item.product, item.condition) for item in chosen} | {
            (entry.chosen.product, entry.chosen.condition) for entry in carried
        }
        windows = pair_windows(inputs.windows, wanted, count.progress("pair_windows"))
        own_books = {
            (item.product, item.condition): {doc for edge in item.direct for doc in edge.documents}
            for item in [*chosen, *(entry.chosen for entry in carried)]
        }
        kept: dict[tuple[str, str], list[NamedWindow]] = {}
        for pair, named in windows.items():
            books = own_books.get(pair, set())
            kept[pair] = [window for window in named if not books or window.documents - books]
        confirmed = pair_confirmations(kept, inputs.names, count.progress("confirmations"))
        count.close("pair_windows")
        count.close("confirmations")
        took("windows")
        counters["candidates_seconds"] = parts
        written = repository.run_units(run_id)
        plans = []
        count.expect(len(inputs_of), "messages")
        for candidate in inputs_of:
            count.tick()
            message = user_message(candidate)
            plans.append(
                Plan(
                    candidate,
                    message,
                    tuple(
                        request_key(message, number, generation_sha, choice)
                        for number in range(SAMPLES)
                    ),
                )
            )
        todo = [plan for plan in plans if plan.candidate.unit not in written]
        units_done = len(plans) - len(todo)
        for name in ("preparing_step", "preparing_done", "preparing_total"):
            counters.pop(name, None)
        counters["phase"] = "generating"
        counters["preparing_seconds"] = round(time.monotonic() - started, 1)
        repository.start_run(run_id, len(plans), units_done)
        repository.progress(run_id, units_done, counters)
        logger.info(
            "knowledge_start language=%s level=%s run=%s model=%s candidates=%s todo=%s carried=%s",
            language,
            LEVEL,
            run_id,
            choice,
            len(plans),
            len(todo),
            len(carried),
        )
        build = LevelFourBuild(
            repository,
            model,
            language,
            run_id,
            inputs,
            counters,
            units_done,
            len(plans),
            generation_sha,
            [] if sample is not None else None,
            stop,
        )
        build.confirmations = confirmed
        watch.end()
        build.write(todo)
        counters["phase"] = "deriving"
        repository.progress(run_id, build.units_done, counters)
        changes: Counter[str] = Counter()
        known_now = inputs.known.pairs() if carried else set()
        derived = gap_items(graph, inputs.linker, language)
        # The items written in this phase (the carried ones, then the gaps), for the popup.
        deriving = len(carried) + len(derived)
        derived_done = 0
        for entry in carried:
            prepared("deriving", derived_done, deriving)
            derived_done += 1
            unit = unit_key(entry.kind, entry.chosen.product, entry.chosen.condition)
            if unit in written:
                continue
            pair = (entry.chosen.product, entry.chosen.condition)
            found = confirmed.get(pair, [])
            status = entry.status if entry.status != "no_evidence" else verification_status(found)
            # A hypothesis the windows now contradict is not carried either (P25).
            if entry.kind == "hypothesis" and status == "contradicted":
                counters["carried_contradicted"] = int(counters.get("carried_contradicted", 0)) + 1
                capped.append(unit)
                continue
            if entry.previous_status != status:
                changes[f"{entry.previous_status}->{status}"] += 1
            attributes = {
                **entry.attributes,
                **mechanism_attributes(entry.chains),
                **refreshed_attributes(entry, explained[unit], known_now),
            }
            attributes["confirmation"] = [
                {
                    "verdict": item.verdict,
                    "text_sha256": item.text_sha256,
                    "span": [item.start, item.end],
                }
                for item in found
            ]
            attributes["validation"] = {
                **dict(attributes.get("validation") or {}),
                "robust": entry.chosen.robust,
                "specific": any(chain.specific for chain in entry.chains),
            }
            ids = carried_dossiers
            theme = inputs.theme_items.get(entry.chosen.condition)
            repository.write_derived(
                run_id,
                language,
                NewItem(
                    entry.kind,
                    entry.body,
                    entry.chosen.condition,
                    attributes,
                    derived_input_sha(
                        Derived(
                            entry.kind,
                            entry.chosen.product,
                            entry.chosen.condition,
                            entry.body,
                            {},
                            tuple(edge.fact_id for edge in entry.chosen.edges()),
                        )
                    ),
                ),
                list(dict.fromkeys(edge.fact_id for edge in entry.chosen.edges())),
                {
                    DOSSIERS_LEVEL: [
                        ids[key][0]
                        for key in (entry.chosen.product, entry.chosen.condition)
                        if key in ids
                    ],
                    THEMES_LEVEL: [
                        *([theme[0]] if theme else []),
                        *(
                            inputs.rule_ids[rule.key]
                            for rule in entry.chosen.rules
                            if rule.key in inputs.rule_ids
                        ),
                    ],
                },
                build._fragments(item.text_sha256 for item in found),
                build.units_done,
                counters,
                verification=status,
            )
            counters[f"carried_{entry.kind}"] = int(counters.get(f"carried_{entry.kind}", 0)) + 1
        counters["status_changes"] = dict(changes)
        counters["confirmed_later"] = sum(
            count for change, count in changes.items() if change.endswith("->supported")
        )
        seen: set[str] = set()
        for item in derived:
            prepared("deriving", derived_done, deriving)
            derived_done += 1
            if item.unit in seen or item.unit in written:
                continue
            seen.add(item.unit)
            attributes = derived_attributes(item)
            if item.kind == "research_gap":
                attributes["text"] = plain(item.body, language)
            repository.write_derived(
                run_id,
                language,
                NewItem(
                    item.kind,
                    item.body,
                    item.condition,
                    attributes,
                    derived_input_sha(item),
                ),
                list(item.facts),
                {THEMES_LEVEL: list(item.rule_ids)},
                (),
                build.units_done,
                counters,
                origin=item.origin,
                verification="unverified",
            )
            counters[f"derived_{item.kind}"] = int(counters.get(f"derived_{item.kind}", 0)) + 1
        if sample is None:
            tried = dict.fromkeys([*previous_tried, *capped, *build.rejected])
            counters["tried"] = list(tried)[-MAX_TRIED:]
            counters["tried_generation"] = generation_sha
        for name in ("preparing_step", "preparing_done", "preparing_total"):
            counters.pop(name, None)
        counters["phase"] = "embedding"
        repository.progress(run_id, build.units_done, counters)
        embed_items(
            repository, run_id, language, snapshot, counters, build.units_done, stop, level=LEVEL
        )
        duplicates = repository.near_duplicates(run_id, MODEL_KINDS, DEDUP_COSINE)
        counters["duplicates_removed"] = repository.delete_items(duplicates)
        counters["items"] = repository.item_counts(run_id)
        counters.pop("phase", None)
        if "evaluation" in counters:
            counters["evaluation_file"] = str(write_evaluation_report(language, run_id, counters))
        repository.set_status(run_id, "ready", counters)
        if sample is None:
            repository.publish(run_id, language, LEVEL)
    except (KeyboardInterrupt, BuildStopped):
        repository.set_status(run_id, "paused", counters)
        raise
    except BaseException:
        repository.set_status(run_id, "failed", counters)
        raise
    finally:
        watch.end()
        model.close()
    summary: dict[str, Any] = {
        "language": language,
        "level": LEVEL,
        "run_id": run_id,
        "published": sample is None,
        **{name: value for name, value in counters.items() if name != "tried"},
    }
    if build is not None and build.review is not None:
        summary["review_file"] = str(
            write_review(repository, language, run_id, counters, inputs, build.review, derived)
        )
    return summary
