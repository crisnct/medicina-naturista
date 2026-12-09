"""Level 6 of the multilevel knowledge: hypotheses, connections, precautions, safety conflicts and
research gaps, deduced from the published levels (plan 6, stage E11c).

Started by scripts.build_knowledge --level 6 (from the learning popup through the LLM host agent).
It reads the graph of the level 3 that the published level 5 was built on, validates every edge
against its passages (knowledge_l4_validation, plan 6.5: no model, the last word), runs the
literature-based discovery on the edges that pass, measures it on hidden sources (the figures go
into the counters), trains the learned link prediction that ranks the candidates (KGE on the GPU,
knowledge_kge: the host agent stops Ollama first, and the admin is asked when the GPU memory is still
short), and lets KNOWLEDGE_L6_MODEL write the hypotheses and connections of the best untried
candidates (several samples each, then Chain-of-Verification as a signal; knowledge_l4). The model's
server starts only after the KGE training.
The items of the published level 6 are carried: re-derived on the new graph, searched again in the
level-0 windows (check 6: supported, contradicted or no evidence) and kept up to a cap, the oldest
without evidence leaving first. The precautions, safety conflicts and gaps are worded by the code
at every run. The items are embedded, near duplicates removed and the language's run published
atomically. A stopped run continues on the next start with the units it has not written. A sample
run (--sample N: N candidates for the model) writes an unpublished run and a review file with the
edges the validation rejected, the statements and the precautions to judge (the gates of E11c).
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter, deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from itertools import zip_longest
from pathlib import Path, PurePosixPath
from typing import Any

from backend.ai import knowledge_kge as kge
from backend.ai.herb_product_safety_repository import active_product_safety_run
from backend.ai.herb_repository import read_herbs
from backend.ai.herb_safety import product_safety_messages
from backend.ai.index_state import index_reader
from backend.ai.knowledge_dossier_body import render_text
from backend.ai.knowledge_facts import CatalogLinker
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
    SAFETY_KINDS,
    SAMPLES,
    VERIFICATION,
    VERIFY_MAX_OUTPUT_TOKENS,
    Agreement,
    CandidateInput,
    Chosen,
    Derived,
    Evidence,
    KgeExplanation,
    Sample,
    agreement,
    answer_schema,
    candidate_input,
    choose,
    chosen_pair,
    confirmations,
    derived_attributes,
    derived_input_sha,
    gap_items,
    general_terms,
    generation_sha256,
    item_input_sha,
    model_item_attributes,
    pair_windows,
    parse_sample,
    parse_verification,
    path_precautions,
    plain,
    prompt_sha256,
    request_key,
    sample_of,
    system_prompt,
    unit_key,
    user_message,
    verify_message,
    verify_prompt,
    verify_schema,
    warning_conflicts,
    weak_pairs,
)
from backend.ai.knowledge_l4_tuning import Arm, Bandit, arms_for
from backend.ai.knowledge_l4_validation import (
    Confirmation,
    EdgeVerdict,
    Names,
    Passage,
    check_edges,
    in_sentence,
    verification_status,
)
from backend.ai.knowledge_lbd import (
    RANKING_MEASURES,
    SCOPES,
    Known,
    LbdEdge,
    build_graph,
    co_mentions,
    known_pairs,
    lbd_edges,
    places,
    score,
    with_kge,
)
from backend.ai.knowledge_lbd_holdout import LbdInputs, holdout_evaluation
from backend.ai.knowledge_repository import Fragment, KnowledgeRepository, NewItem
from backend.config import Settings
from backend.core.language import Language
from backend.core.learning import (
    DOSSIERS_LEVEL,
    LINKS_LEVEL,
    RECENT_UNITS,
    SPEED_SAMPLE_UNITS,
    THEMES_LEVEL,
    KnowledgeRun,
    blended_speed,
    dataset_counters,
    dataset_size,
    update_speed,
)
from scripts.build_knowledge import (
    PROGRESS_SECONDS,
    RETRY_FILE_NAME,
    BuildStopped,
    KnowledgeModel,
    RetrySignal,
    StopSignal,
    embed_items,
)
from scripts.knowledge_l4_tuning import Collector, Tuner, candidate_inputs, current_variant, tune

logger = logging.getLogger("naturist.knowledge")

LEVEL = LINKS_LEVEL
# The share of connections in a `--sample N` run (a real run explores every one left).
SAMPLE_CONNECTIONS = 10
SAMPLE_SEED = 20261202
REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-l4-sample"
PREPARING_SECONDS = 3.0
# What a sample run lists for the admin's verdict (plan 9.3, the gates of E11c).
EDGES_REVIEWED = 30
PRECAUTIONS_REVIEWED = 30
# The steps of the discovery, in order (the popup shows them while no candidate is counted).
STEPS = ("graph", "validation", "evaluation", "kge", "candidates")
# How long a run waits for the admin's answer when the GPU memory is short for the KGE training
# (the learning window asks: retry or give up); then it stops with KNOWLEDGE_KGE_MEMORY_INSUFFICIENT.
KGE_MEMORY_WAIT_SECONDS = 30 * 60
KGE_MEMORY_POLL_SECONDS = 1.0
# The rejected candidates a run remembers as tried, at most (the oldest leave first).
MAX_TRIED = 5_000


def _document(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).stem


@dataclass
class Plan:
    """One candidate the model writes: its input, message, the keys of its samples."""

    candidate: CandidateInput
    message: str
    keys: tuple[str, ...]
    arm: Arm = Arm("free", 1.0)
    samples: list[Sample] = field(default_factory=list)
    agreed: Agreement | None = None
    verification: dict[str, Any] = field(default_factory=dict)


@dataclass
class Carried:
    """An item of the published level 6 re-derived on the new graph."""

    kind: str
    body: str
    attributes: dict[str, Any]
    chosen: Chosen
    status: str
    previous_status: str | None


@dataclass
class Inputs:
    """What the run reads once: the validated graph and its scores, the facts' passages and texts,
    the themes, dossiers, rules and warnings, the level-0 fragments."""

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
    warnings: dict[str, list[tuple[str, str, str]]]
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


@dataclass
class LevelFourBuild:
    repository: KnowledgeRepository
    model: KnowledgeModel
    language: Language
    run_id: int
    inputs: Inputs
    counters: dict[str, Any]
    units_done: int
    units_total: int
    generation_sha: str
    # The strategy section of the prompt this run asks with (None: the default one) and the
    # bandit that learns which hint and temperature give valid answers (plan 6.4).
    strategy: str | None = None
    bandit: Bandit = field(default_factory=Bandit)
    review: list[tuple[Plan, int | None]] | None = None
    stop: StopSignal | None = None
    stopping: bool = False
    _speed_mark: tuple[float, int] | None = field(init=False, default=None)
    _model_units: int = field(init=False, default=0)
    _cached_units: int = field(init=False, default=0)
    _cached_seconds: float = field(init=False, default=0.0)
    _recent: deque[bool] = field(init=False, default_factory=lambda: deque(maxlen=RECENT_UNITS))
    rejected: list[str] = field(init=False, default_factory=list)
    # Check 6: the windows of level 0 that confirm or contradict each pair (set by the run).
    confirmations: dict[tuple[str, str], list[Confirmation]] = field(default_factory=dict)

    def _add(self, name: str, value: int = 1) -> None:
        self.counters[name] = int(self.counters.get(name, 0)) + value

    def _stop_requested(self) -> bool:
        if self.stopping or self.stop is None or not self.stop.requested():
            return self.stopping
        self.stopping = True
        logger.info(
            "knowledge_stop_requested language=%s level=%s run=%s candidates=%s/%s",
            self.language,
            LEVEL,
            self.run_id,
            self.units_done,
            self.units_total,
        )
        self.repository.set_status(self.run_id, "stopping", self.counters)
        return True

    # Every sample (a cached one as it is), then the verification of the chosen one; returns the
    # raw answers by key, which the main thread caches. Runs in a worker thread when it asks the
    # model; it never touches the database.
    def _ask(self, plan: Plan, cached: Mapping[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        language = self.language
        answers = {key: cached[key] for key in plan.keys if key in cached}
        missing = [key for key in plan.keys if key not in cached]
        if missing:
            fresh = self.model.complete_many(
                system_prompt(language, self.strategy),
                plan.message,
                answer_schema(),
                MAX_OUTPUT_TOKENS,
                replace(GENERATION, temperature=plan.arm.temperature),
                len(missing),
            )
            for key, answer in zip(missing, fresh, strict=True):
                answers[key] = {"content": answer.content, "truncated": answer.truncated}
        plan.samples = [self._parse(answers[key], plan.candidate) for key in plan.keys]
        plan.agreed = agreement(plan.samples)
        chosen = plan.agreed.chosen
        if chosen is not None:
            message = verify_message(plan.candidate, chosen)
            key = request_key(message, -1, self.generation_sha, self.model.choice)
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
            bool(output.get("truncated")),
        )

    def _speeds(self, asked: bool, began: float | None) -> None:
        self._recent.append(not asked)
        if asked:
            self._model_units += 1
            if self._speed_mark is not None:
                started, done = self._speed_mark
                units = self._model_units - done
                if units >= SPEED_SAMPLE_UNITS:
                    now = time.monotonic()
                    previous = self.counters.get("seconds_per_unit")
                    self.counters["seconds_per_unit"] = round(
                        update_speed(
                            float(previous) if isinstance(previous, (int, float)) else None,
                            (now - started) / units,
                        ),
                        3,
                    )
                    self._speed_mark = (now, self._model_units)
        elif began is not None:
            self._cached_units += 1
            self._cached_seconds += time.monotonic() - began
        speed = self.counters.get("seconds_per_unit")
        cached = self._cached_seconds / self._cached_units if self._cached_units else 0.0
        blended = blended_speed(
            self._recent, cached, float(speed) if isinstance(speed, (int, float)) else None
        )
        if blended is not None:
            self.counters["seconds_per_fragment"] = round(blended, 3)

    def _finish(self, plan: Plan, asked: bool, began: float | None = None) -> None:
        candidate = plan.candidate
        self.units_done += 1
        self._speeds(asked, began)
        for sample in plan.samples:
            self._add("samples")
            self._add("samples_valid" if sample.valid else f"samples_failed_{sample.failure}")
        agreed = plan.agreed or agreement(plan.samples)
        self.bandit.update(
            plan.arm, sum(1 for sample in plan.samples if sample.valid), len(plan.samples)
        )
        self.counters["bandit"] = self.bandit.state
        self.counters["usage"] = dict(self.model.usage)
        if agreed.chosen is None:
            self._add("candidates_rejected")
            self.rejected.append(candidate.unit)
            self.repository.progress(self.run_id, self.units_done, self.counters)
            if self.review is not None:
                self.review.append((plan, None))
            return
        if plan.verification.get("unsupported"):
            self._add("cove_unsupported")
        attributes = model_item_attributes(candidate, agreed.chosen, agreed, plan.verification)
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
            self._fragments(found),
            self.units_done,
            self.counters,
            verification=status,
        )
        self._add(f"written_{candidate.kind}")
        if self.review is not None:
            self.review.append((plan, item_id))

    def _fragments(self, found: Sequence[Confirmation]) -> list[Fragment]:
        fragments = self.inputs.fragments
        return [
            fragments[sha]
            for sha in dict.fromkeys(item.text_sha256 for item in found)
            if sha in fragments
        ]

    def write(self, plans: Sequence[Plan]) -> None:
        started = time.monotonic()
        reported = started
        cached = self.repository.cached_outputs(
            [key for plan in plans for key in plan.keys], self.generation_sha, self.model.choice
        )
        # A plan whose samples are all cached needs the model only for its verification, whose
        # key depends on the chosen sample: read once here (None when no sample passed).
        verify_keys: dict[int, str | None] = {}
        for plan in plans:
            if all(key in cached for key in plan.keys):
                chosen = agreement(
                    [self._parse(cached[key], plan.candidate) for key in plan.keys]
                ).chosen
                verify_keys[id(plan)] = (
                    None
                    if chosen is None
                    else request_key(
                        verify_message(plan.candidate, chosen),
                        -1,
                        self.generation_sha,
                        self.model.choice,
                    )
                )
        cached.update(
            self.repository.cached_outputs(
                [key for key in verify_keys.values() if key],
                self.generation_sha,
                self.model.choice,
            )
        )
        self._add("requests", len(plans) * SAMPLES)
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
                    if self._speed_mark is None:
                        server.enter_context(self.model.serving(self.stop))
                        self._speed_mark = (time.monotonic(), self._model_units)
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
    # The KGE ranking of `all` is measured by scripts.evaluate_lbd --kge (a training per hidden set,
    # ~2 hours); a run shows Adamic-Adar there, the path measure it replaced, for reference.
    def compact(summary: Mapping[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for scope, figures in summary.items():
            measure = RANKING_MEASURES.get(scope)
            if measure is not None and measure not in figures["measures"]:
                measure = "adamic_adar" if "adamic_adar" in figures["measures"] else None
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
    facts = repository.condition_facts(l1_run_id)
    herbs, conditions = repository.catalog_entries()
    linker = CatalogLinker.build(herbs, conditions)
    names = Names(linker.terms)
    mentioned = co_mentions(
        (
            (fragment.text, {location.source_relative_path for location in fragment.locations})
            for fragment in fragments
        ),
        lambda text: linker.terms_in(text).keys(),
    )
    known = known_pairs(rows, facts, mentioned)
    themes: dict[str, str] = {}
    theme_items: dict[str, tuple[int, str]] = {}
    for item_id, title, keys in repository.theme_items(l3_run_id):
        for key in keys:
            themes[key] = str(item_id)
            theme_items[key] = (item_id, title)
    counters["seconds_graph"] = round(time.monotonic() - started, 1)
    step("validation")(0, 0)
    began = time.monotonic()
    edges = tuple(lbd_edges(rows))
    texts = {fragment.text_sha256: fragment.text for fragment in fragments}
    passages = {
        fact_id: [in_sentence(passage, texts.get(passage.fragment)) for passage in found]
        for fact_id, found in repository.fact_passages(
            [edge.fact_id for edge in edges], language
        ).items()
    }
    verdicts = check_edges(
        ((edge.src, edge.relation, edge.dst, edge.fact_id) for edge in edges), passages, names
    )
    reasons = Counter(reason for verdict in verdicts.values() for reason in verdict.reasons())
    usable = sum(1 for verdict in verdicts.values() if verdict.usable)
    counters["validation"] = {
        "edges": len(edges),
        "usable": usable,
        "usable_unanchored": sum(
            1 for verdict in verdicts.values() if verdict.usable and not verdict.anchored
        ),
        "rejected_share": round(1 - usable / len(edges), 4) if edges else 0.0,
        "reasons": dict(reasons),
        "causes_direction": dict(
            Counter(verdicts[edge.fact_id].direction for edge in edges if edge.relation == "causes")
        ),
    }
    counters["seconds_validation"] = round(time.monotonic() - began, 1)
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
        product_warnings(settings),
    )


# The items of the published level 6 the new run keeps: re-derived on the validated graph (6.5,
# check 1: a mechanism edge gone or rejected drops the item), their status from the facts and the
# windows (check 6), the decided ones first, then the robust. At most `limit` hypotheses; the
# connections have no limit (2026-12-07).
def carry(
    repository: KnowledgeRepository,
    active_run_id: int | None,
    scores: Any,
    known: Known,
    rows_by_pair: Mapping[tuple[str, str], set[str]],
    limit: int,
    counters: dict[str, Any],
    evidence: Evidence,
) -> list[Carried]:
    if active_run_id is None or limit <= 0:
        return []
    graph = scores.graph
    edge_keys = {(edge.src, edge.relation, edge.dst): edge for edge in graph.edges}
    found: list[Carried] = []
    for _item_id, kind, body, attributes, status in repository.run_items(
        active_run_id, MODEL_KINDS
    ):
        product, condition = attributes.get("a_key"), attributes.get("c_key")
        if not isinstance(product, str) or not isinstance(condition, str):
            continue
        chosen = chosen_pair(scores, kind, product, condition, "all", evidence)
        mechanism = attributes.get("mechanism") or []
        # The analogy and rule links of a mechanism are no edges; every edge must still be valid.
        current = [
            edge_keys.get((src, relation, dst))
            for src, relation, dst, fact_id, *_ in mechanism
            if fact_id is not None
        ]
        if chosen is None or any(edge is None for edge in current):
            counters["carried_dropped"] = int(counters.get("carried_dropped", 0)) + 1
            continue
        attributes = dict(attributes)
        remapped = iter(current)
        attributes["mechanism"] = [
            [src, relation, dst, None] if fact_id is None else _edge_row(next(remapped))
            for src, relation, dst, fact_id, *_ in mechanism
        ]
        relations = rows_by_pair.get((product, condition), set())
        decided = None
        if kind == "hypothesis" and (product, condition) in known.linked:
            decided = (
                "supported"
                if relations & {"helps", "treats", "prevents"}
                else "contradicted"
                if relations & {"contraindicated", "caution", "side_effect"}
                else None
            )
        found.append(Carried(kind, body, attributes, chosen, decided or "no_evidence", status))
    found.sort(
        key=lambda item: (
            item.status == "no_evidence",
            not item.chosen.robust,
            -int(item.attributes.get("plausibility") or 0),
        )
    )
    kept: list[Carried] = []
    hypotheses = 0
    for item in found:
        if item.kind == "connection" or hypotheses < limit:
            kept.append(item)
            hypotheses += item.kind != "connection"
    counters["carried_over_cap"] = len(found) - len(kept)
    return kept


def _edge_row(edge: LbdEdge | None) -> list[Any]:
    assert edge is not None
    return [edge.src, edge.relation, edge.dst, edge.fact_id]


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
        links = {link.number: link for link in candidate.links}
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
            f"{agreed.samples} ({agreed.valid} valid); plausibility {chosen.plausibility}; "
            f"Chain-of-Verification {json.dumps(plan.verification, ensure_ascii=False)}",
            f"- falsifier: {chosen.falsifier or '-'}",
        ]
        lines.append("- mechanism:")
        lines += _edge_lines(
            [
                [links[n].src, links[n].relation, links[n].dst, links[n].fact_id]
                for n in chosen.mechanism
            ],
            inputs.passages,
            bodies,
        )
        failures = Counter(sample.failure for sample in plan.samples if not sample.valid)
        if failures:
            lines.append(f"- samples rejected: {dict(failures)}")
        lines.append("")
    by_source: dict[str, list[Derived]] = {}
    for item in derived:
        if item.kind in SAFETY_KINDS:
            by_source.setdefault(str(item.attributes.get("source")), []).append(item)
    precautions = [
        item for group in zip_longest(*by_source.values()) for item in group if item is not None
    ][:PRECAUTIONS_REVIEWED]
    lines += [f"## {len(precautions)} precautions: useful, trivial or false?", ""]
    for number, item in enumerate(precautions, start=1):
        lines += [
            f"### W{number}. [{item.kind}, {item.attributes.get('source')}"
            f"{', report' if item.attributes.get('report') else ''}] {item.body}",
            "",
            "[ ] useful [ ] trivial [ ] false",
            "",
        ]
        lines += _edge_lines(item.attributes.get("edges") or [], inputs.passages, bodies)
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
) -> kge.KgeScores:
    started = time.monotonic()
    data = kge.kge_input(graph, known.mentioned)
    problem = kge.environment_problem()
    if problem is not None:
        raise kge.KgeUnavailable(problem)
    found = kge.cached(data.key())
    vram: float | None = None
    if found is None:
        was_running, vram = free_gpu_for_kge(model, counters, publish, stop)
        try:
            found = kge.train(data, progress, stopped)
        finally:
            if was_running:
                try:
                    model.host_agent("POST", "/ollama/start")
                except RuntimeError as exc:
                    logger.warning("kge_ollama_restart_failed error=%s", str(exc).split(":")[0])
    start = found.report.get("start") or {}
    done = found.report.get("done") or {}
    counters["kge"] = {
        "cached": found.cached,
        "seconds": round(time.monotonic() - started, 1),
        "training_seconds": done.get("seconds"),
        "triples": start.get("triples"),
        "entities": start.get("entities"),
        "device": start.get("device"),
        "vram_free_gb": vram if vram is not None else start.get("vram_free_gb"),
        "vram_peak_gb": done.get("vram_peak_gb"),
    }
    return found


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
) -> dict[str, Any]:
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
        if run is not None and any(
            run.counters.get(name) != value for name, value in generations.items()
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
    counters.update(generations, embedding_model=snapshot.model_name, phase="discovering")
    # The strategy section of the prompt (plan 6.4): the active variant, or the one a resumed run
    # started with, so its answers in the cache stay the ones it asks for.
    variant = current_variant(repository, language)
    if run is not None and isinstance(counters.get("prompt_variant"), int):
        variant = repository.variant(int(counters["prompt_variant"])) or variant
    counters["prompt_variant"] = variant.variant_id
    strategy = variant.strategy
    generation_sha = generation_sha256(language, strategy)
    # The bandit starts from the published run's state and keeps the same start when resumed, so
    # a candidate gets the same arm.
    if "bandit_start" not in counters:
        counters["bandit_start"] = (
            dict(active.counters.get("bandit") or {}) if active is not None else {}
        )
    bandit_start = Bandit.from_counters(counters["bandit_start"])
    bandit = Bandit.from_counters(counters.get("bandit") or counters["bandit_start"])
    repository.set_status(run_id, "running", counters)
    model = KnowledgeModel(settings, choice)
    reported = 0.0
    build: LevelFourBuild | None = None
    derived: list[Derived] = []

    def prepared(name: str, done: int = 0, total: int = 0) -> None:
        nonlocal reported
        now = time.monotonic()
        if (
            name == counters.get("preparing_step")
            and done < total
            and now - reported < PREPARING_SECONDS
        ):
            return
        reported = now
        counters.update(preparing_step=name, preparing_done=done, preparing_total=total)
        repository.set_status(run_id, "running", counters)

    def step(name: str) -> Callable[[int, int], None]:
        return lambda done, total: prepared(name, done, total)

    def stopped() -> None:
        if stop is not None and stop.requested():
            raise BuildStopped()

    try:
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
        lbd_inputs = LbdInputs(valid, inputs.known, inputs.themes, inputs.dossier_vectors)
        graph = build_graph(valid)
        inputs.undecided = frozenset(
            edge.fact_id for edge in valid if inputs.verdicts[edge.fact_id].direction == "undecided"
        )
        evidence = Evidence(
            frozenset(edge.fact_id for edge in valid if not inputs.verdicts[edge.fact_id].anchored),
            general_terms(graph),
        )
        prepared("evaluation")
        # The books left out in turn also give the labeled candidates the prompt tuning scores
        # variants on (plan 6.4); a sample run does not tune.
        collector = (
            Collector(
                inputs.known,
                evidence,
                lambda chosen, held: candidate_inputs(
                    repository, inputs, l2_run_id, language, evidence, chosen, held
                ),
            )
            if sample is None
            else None
        )
        evaluation = holdout_evaluation(
            lbd_inputs, collector.observe if collector is not None else None
        )
        counters["evaluation"] = evaluation_counters(evaluation)
        stopped()
        prepared("kge")
        learned = kge_scores(
            graph,
            inputs.known,
            model,
            counters,
            lambda: repository.set_status(run_id, "running", counters),
            step("kge"),
            stopped,
            stop,
        )
        stopped()
        prepared("candidates")
        scores = with_kge(
            score(graph, inputs.known, inputs.themes, inputs.dossier_vectors), learned.scores
        )
        inputs.scores = scores
        counters["lbd"] = {
            "products": len(graph.products),
            "conditions": len(graph.conditions),
            "nodes": len(graph.nodes),
            "candidates": {scope: int(scores.candidates[scope].sum()) for scope in SCOPES},
            "known_any": len(set(inputs.known.linked) | set(inputs.known.mentioned)),
            "general_terms": len(evidence.general),
        }
        # Every relation level 3 states between a product and a condition, conflicts included.
        rows_by_pair: dict[tuple[str, str], set[str]] = {}
        for src, relation, dst, *_ in repository.graph_edges(l1_run_id, "herb:%"):
            if str(dst).startswith("condition:"):
                rows_by_pair.setdefault((str(src), str(dst)), set()).add(str(relation))
        previous_tried = (
            [str(unit) for unit in active.counters.get("tried", [])]
            if active is not None and sample is None
            else []
        )
        new_total = sample if sample is not None else NEW_HYPOTHESES + NEW_RULE_HYPOTHESES
        carried = (
            carry(
                repository,
                active.run_id if active is not None else None,
                scores,
                inputs.known,
                rows_by_pair,
                MODEL_ITEMS_MAX - new_total,
                counters,
                evidence,
            )
            if sample is None
            else []
        )
        exclude = set(previous_tried) | {
            unit_key(item.kind, item.chosen.product, item.chosen.condition) for item in carried
        }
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
        chosen = choose(scores, "all", "hypothesis", exclude, hypotheses, evidence)
        exclude |= {item.unit for item in chosen}
        chosen += choose(scores, "R", "hypothesis", exclude, rule_hypotheses, evidence)
        if sample is None and size is not None:
            connections = max(0, size - len(chosen))
        chosen += weak_pairs(scores, exclude, connections, evidence)
        if sample is None:
            counters["dataset_total"] = (
                len(chosen) if size is None else full_total(active, len(chosen))
            )
        counters["chosen"] = dict(Counter(item.kind for item in chosen))
        counters["chosen_robust"] = sum(1 for item in chosen if item.robust)
        # Each pair's place in the KGE ranking and its neighbours in the KGE space (knowledge_kge).
        cosine = learned.product_cosine()
        kge_ranks = kge.ranks(scores.measures["all"]["kge"], scores.candidates["all"])
        adamic_adar_ranks = places(scores, "all", "adamic_adar")
        explained: dict[str, KgeExplanation] = {}
        for picked in chosen:
            row, column = graph.products.at[picked.product], graph.conditions.at[picked.condition]
            explained[picked.unit] = KgeExplanation(
                float(scores.measures["all"]["kge"][row, column]),
                int(kge_ranks[row, column]),
                tuple(
                    kge.neighbours(
                        graph, cosine, picked.product, picked.condition, evidence.anchored
                    )
                ),
                int(adamic_adar_ranks[row, column]),
            )
        counters["chosen_kge_top"] = sum(
            1 for found in explained.values() if 0 < found.rank <= kge.CONVERGENCE_TOP
        )
        counters["chosen_both_top"] = sum(
            1
            for found in explained.values()
            if 0 < found.rank <= kge.CONVERGENCE_TOP
            and 0 < found.adamic_adar_rank <= ADAMIC_ADAR_TOP
        )
        # The texts of the facts and the dossiers the model is given.
        fact_ids = {
            edge.fact_id
            for item in [*chosen, *(entry.chosen for entry in carried)]
            for edge in item.edges()
        } | {near.edge.fact_id for found in explained.values() for near in found.neighbours}
        through = {
            edge.fact_id
            for item in chosen
            for path in item.paths
            for other in path.through
            for edge in [
                *graph.by_pair.get((other, path.term), ()),
                *graph.by_pair.get((other, item.condition), ()),
            ]
        }
        bodies = repository.item_bodies(sorted(fact_ids | through))
        keys = sorted({key for item in chosen for key in (item.product, item.condition)})
        dossiers = {
            key: (item_id, render_text(body, language, with_places=False)[:600])
            for key, (item_id, body) in repository.dossier_items(l2_run_id, keys).items()
        }
        carried_dossiers = repository.dossier_items(
            l2_run_id,
            sorted(
                {key for entry in carried for key in (entry.chosen.product, entry.chosen.condition)}
            ),
        )
        inputs_of = [
            candidate_input(
                item,
                graph,
                inputs.passages,
                bodies,
                inputs.undecided,
                inputs.theme_items.get(item.condition),
                dossiers,
                inputs.rule_ids,
                inputs.linker,
                language,
                evidence,
                explained.get(item.unit),
            )
            for item in chosen
        ]
        # Check 6: the windows of level 0 naming each pair (a connection's own book does not count).
        wanted = {(item.product, item.condition) for item in chosen} | {
            (entry.chosen.product, entry.chosen.condition) for entry in carried
        }
        windows = pair_windows(
            ((fragment.text_sha256, fragment.text) for fragment in snapshot.fragments),
            lambda text: inputs.linker.terms_in(text).keys(),
            wanted,
        )
        own_books = {
            (item.product, item.condition): {doc for edge in item.direct for doc in edge.documents}
            for item in [*chosen, *(entry.chosen for entry in carried)]
        }
        confirmed: dict[tuple[str, str], list[Confirmation]] = {}
        for pair, named in windows.items():
            books = own_books.get(pair, set())
            kept = [
                window
                for window in named
                if not books
                or {
                    location.source_relative_path
                    for location in inputs.fragments[window[0]].locations
                }
                - books
            ]
            confirmed[pair] = confirmations(kept, pair[1], inputs.names)
        written = repository.run_units(run_id)
        plans = []
        for candidate in inputs_of:
            arm = bandit_start.draw(arms_for(candidate), f"{run_id}:{candidate.unit}")
            message = user_message(candidate, arm.text)
            # The temperature is not in the message, so the arm is in the key of its answers.
            keyed = f"{message}\n#arm={arm.label}"
            plans.append(
                Plan(
                    candidate,
                    message,
                    tuple(
                        request_key(keyed, number, generation_sha, choice)
                        for number in range(SAMPLES)
                    ),
                    arm,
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
            strategy,
            bandit,
            [] if sample is not None else None,
            stop,
        )
        build.confirmations = confirmed
        build.write(todo)
        counters["phase"] = "deriving"
        repository.progress(run_id, build.units_done, counters)
        changes: Counter[str] = Counter()
        for entry in carried:
            unit = unit_key(entry.kind, entry.chosen.product, entry.chosen.condition)
            if unit in written:
                continue
            pair = (entry.chosen.product, entry.chosen.condition)
            found = confirmed.get(pair, [])
            status = entry.status if entry.status != "no_evidence" else verification_status(found)
            if entry.previous_status != status:
                changes[f"{entry.previous_status}->{status}"] += 1
            attributes = dict(entry.attributes)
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
                build._fragments(found),
                build.units_done,
                counters,
                verification=status,
            )
            counters[f"carried_{entry.kind}"] = int(counters.get(f"carried_{entry.kind}", 0)) + 1
        counters["status_changes"] = dict(changes)
        counters["confirmed_later"] = sum(
            count for change, count in changes.items() if change.endswith("->supported")
        )
        derived = [
            *path_precautions(scores, inputs.linker, language, evidence=evidence),
            *warning_conflicts(graph, inputs.warnings, inputs.linker, language, evidence=evidence),
            *gap_items(graph, inputs.linker, language),
        ]
        seen: set[str] = set()
        for item in derived:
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
            counters["tried"] = sorted(set(previous_tried) | set(build.rejected))[-MAX_TRIED:]
        counters["phase"] = "embedding"
        repository.progress(run_id, build.units_done, counters)
        embed_items(
            repository, run_id, language, snapshot, counters, build.units_done, stop, level=LEVEL
        )
        duplicates = repository.near_duplicates(run_id, MODEL_KINDS, DEDUP_COSINE)
        counters["duplicates_removed"] = repository.delete_items(duplicates)
        counters["items"] = repository.item_counts(run_id)
        if collector is not None:
            counters["phase"] = "tuning"
            repository.progress(run_id, build.units_done, counters)

            def tuning_step(name: str) -> None:
                counters["tuning_step"] = name
                repository.progress(run_id, build.units_done, counters)

            try:
                counters["tuning"] = tune(
                    Tuner(
                        repository,
                        model,
                        language,
                        inputs.linker,
                        inputs.names,
                        stop,
                        tuning_step,
                    ),
                    collector.items,
                )
            except (KeyboardInterrupt, BuildStopped):
                raise
            except Exception as exc:
                # The run is complete without the adjustment; the log has the reason.
                logger.warning("knowledge_tuning_failed type=%s", type(exc).__name__, exc_info=True)
                counters["tuning_error"] = type(exc).__name__
            counters.pop("tuning_step", None)
        counters.pop("phase", None)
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
