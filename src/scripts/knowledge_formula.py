"""The learning window's job 10: the search score formula's evaluation (plan 2026-11-27, 8.5 and
8.6, stage E13), run by `scripts.build_knowledge --level 10` on the host.

Two steps, each shown in the window: (1) the signals of the 120 labelled queries of tests/eval are
computed once, with a formula that names every signal (the ranks do not depend on the formula);
(2) the formula in force and the candidates (a grid, and the weights learned from the reports'
citations) are scored on those signals in memory and compared (ai/search_formula_learning.py). A
better formula is only proposed: one message for the admin's chat after every evaluation on all the
queries that finds one; the admin changes SEARCH_SCORE_FORMULA and restarts the app.
--sample N uses N of the queries and writes nothing (no run, no message); --size N uses the same N
queries and writes the run, but it is a probe and proposes nothing (2026-12-10: on 20 or 60 queries
the best of the grid is mostly chance); what it found stays in the run's counters.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from backend.ai import conditions
from backend.ai.index_state import index_reader
from backend.ai.search import ALL_SIGNALS, SearchSignals, rank
from backend.ai.search_formula_learning import (
    SUPERSET_FORMULA,
    TERMS,
    Figures,
    Outcome,
    Query,
    search_formula,
    signals_from_results,
)
from backend.ai.search_formula_repository import SearchFormulaRepository
from backend.config import Settings, configure_settings
from backend.core.language import Language, language_scope
from backend.core.learning import FORMULA_LEVEL
from scripts.evaluate_retrieval import CASES_PATH, load_cases, load_chunk_index, relevant_ids
from scripts.knowledge_signals import BuildStopped, StopSignal

# Every signal the formula can weigh, the level-7 questions (E) too.
FORMULA_SIGNALS = replace(ALL_SIGNALS, l5_questions=True)

logger = logging.getLogger("naturist.knowledge")

# The formula's job number in the learning queue (core.learning.FORMULA_LEVEL; it was 5 until the
# loop of free hypotheses took that number, then 9 until level 9 did).
LEVEL = FORMULA_LEVEL
# The labelled queries are Romanian: the formula is one for every language, and the ranks do not
# depend on the language of the report that cited a fragment.
QUERY_LANGUAGE: Language = "ro"
# A run's row is written at most this often (the window asks every few seconds).
PROGRESS_SECONDS = 1.5


class _Progress:
    """The running row of the run: step, counted units and the speed of the step; nothing when the
    run is a probe (--sample)."""

    def __init__(self, store: SearchFormulaRepository | None, run_id: int | None) -> None:
        self._store, self._run_id = store, run_id
        self._last = 0.0
        self._began = time.monotonic()
        self._phase = ""
        self._base = 0

    def step(self, phase: str, done: int, total: int | None) -> None:
        # A resumed step starts at the units its stopped run kept: the speed counts the new ones.
        if phase != self._phase:
            self._phase, self._began, self._base = phase, time.monotonic(), done
        now = time.monotonic()
        finished = total is not None and done >= total
        if self._store is None or self._run_id is None:
            return
        if now - self._last < PROGRESS_SECONDS and not finished and done:
            return
        self._last = now
        counted = done - self._base
        speed = {"seconds_per_unit": round((now - self._began) / counted, 3)} if counted else {}
        self._store.update_run(self._run_id, phase, done, total, speed)


# The signals of the labelled queries, searched with a formula that names every signal. The ranks
# of L, V and Q and the conditions P1, P2 are the search's own, with the signals it would use for
# that query (no P without a condition in the query, no Q without a published level 3).
def collect_queries(
    settings: Settings,
    stop: StopSignal,
    progress: _Progress,
    limit: int | None,
    collection: Collection | None = None,
    kept: Mapping[str, Any] | None = None,
) -> tuple[list[Query], bool]:
    cases = load_cases(CASES_PATH)
    if limit is not None:
        step = max(1, len(cases) // limit)
        cases = cases[::step][:limit]
    collection = collection if collection is not None else Collection()
    configure_settings(replace(settings, search_score_formula=SUPERSET_FORMULA))
    try:
        with language_scope(QUERY_LANGUAGE), index_reader() as (_, metadata):
            collection.key = _collection_key(limit, metadata.index_generation)
            # A stopped run's queries are taken only from the same queries on the same index.
            if kept is not None and kept.get("key") == collection.key:
                collection.restore(kept)
            index = load_chunk_index()
            rank("warmup", signals=FORMULA_SIGNALS)
            progress.step("collecting", len(collection.queries), len(cases))
            for position, case in enumerate(cases, start=1):
                if position <= len(collection.queries):
                    continue
                if stop.requested():
                    raise BuildStopped
                results = rank(case["query"], signals=FORMULA_SIGNALS)
                relevant = relevant_ids(case, index)
                signals, chunk_ids = signals_from_results(results)
                used = results[0]["signals"] if results else None
                collection.questions = collection.questions or (
                    isinstance(used, SearchSignals) and used.questions
                )
                collection.l5_questions = collection.l5_questions or (
                    isinstance(used, SearchSignals) and used.l5_questions
                )
                collection.queries.append(
                    Query(
                        signals,
                        np.isin(
                            chunk_ids, np.fromiter(relevant, dtype=np.int64, count=len(relevant))
                        ),
                        len(relevant),
                        bool(conditions.resolve_query(case["query"]).condition_names),
                    )
                )
                progress.step("collecting", position, len(cases))
    finally:
        configure_settings(settings)
    return collection.queries, collection.questions


# What a resumed evaluation must share with its stopped run: the dataset size, the labelled queries
# and the index generation (the signals are the search's, which another index would change).
def _collection_key(size: int | None, generation: str) -> dict[str, Any]:
    digest = hashlib.sha256(CASES_PATH.read_bytes()).hexdigest()
    return {"size": size, "cases_sha256": digest, "index_generation": generation}


class Collection:
    """The queries collected so far, kept in the run's row when the admin stops the evaluation so
    that the next start continues from them (an absent rank, infinite, is stored as null)."""

    def __init__(self) -> None:
        self.queries: list[Query] = []
        self.questions = False
        self.l5_questions = False
        self.key: dict[str, Any] | None = None

    def saved(self) -> dict[str, Any] | None:
        if self.key is None or not self.queries:
            return None
        return {
            "key": self.key,
            "questions": self.questions,
            "l5_questions": self.l5_questions,
            "queries": [
                {
                    "signals": [
                        [None if math.isinf(value) else value for value in row]
                        for row in query.signals.tolist()
                    ],
                    "relevant": [int(i) for i in np.flatnonzero(query.relevant)],
                    "relevant_total": query.relevant_total,
                    "has_condition": query.has_condition,
                }
                for query in self.queries
            ],
        }

    def restore(self, kept: Mapping[str, Any]) -> None:
        self.questions = bool(kept.get("questions"))
        self.l5_questions = bool(kept.get("l5_questions"))
        self.queries = []
        for item in kept.get("queries", []):
            # A collection kept before the level-7 rank (H) has one column less: H infinite.
            rows = [
                [math.inf if value is None else float(value) for value in row]
                + [math.inf] * (len(TERMS) - len(row))
                for row in item["signals"]
            ]
            signals = np.array(rows, dtype=np.float64).reshape(len(rows), len(TERMS))
            relevant = np.zeros(len(rows), dtype=bool)
            relevant[list(item["relevant"])] = True
            self.queries.append(
                Query(signals, relevant, int(item["relevant_total"]), bool(item["has_condition"]))
            )


def _percent(value: float) -> float:
    return round(100 * value, 1)


def _figures(figures: Figures) -> list[float]:
    return [
        round(figures.total, 4),
        round(figures.with_condition, 4),
        round(figures.without_condition, 4),
    ]


def _summary(
    settings: Settings,
    outcome: Outcome,
    queries: Sequence[Query],
    questions: bool,
    seconds: float,
    size: int | None = None,
    total: int | None = None,
) -> dict[str, Any]:
    # Only an evaluation on all the queries proposes: one on part of them is a probe, whose
    # candidate is kept under its own names so that nothing reads it as a proposal.
    probe = len(queries) < (total or 0)
    found = outcome.proposal
    proposal = None if probe else found
    result = "probe" if probe else "proposed" if proposal is not None else "not_better"
    return {
        "level": LEVEL,
        "outcome": result,
        "queries": len(queries),
        "dataset_size": size,
        "dataset_total": total,
        "questions": questions,
        "candidates": outcome.tried,
        "pairs": outcome.pairs,
        "current_formula": settings.search_score_formula,
        "current_k": settings.search_rrf_k,
        "ndcg_current": _figures(outcome.current),
        "proposed_formula": proposal.formula.text if proposal else None,
        "proposed_k": proposal.formula.k if proposal else None,
        "proposed_learned": proposal.learned if proposal else None,
        "ndcg_proposed": _figures(proposal.figures) if proposal else None,
        "probe_formula": found.formula.text if probe and found else None,
        "probe_k": found.formula.k if probe and found else None,
        "ndcg_probe": _figures(found.figures) if probe and found else None,
        # The cross-validation: the gain on the queries the choice did not see, and the best
        # candidate on all the queries when that gain did not confirm it.
        "ndcg_gain_unseen": (
            round(outcome.unseen_gain, 4) if outcome.unseen_gain is not None else None
        ),
        "unconfirmed_formula": outcome.unconfirmed.text if outcome.unconfirmed else None,
        "unconfirmed_k": outcome.unconfirmed.k if outcome.unconfirmed else None,
        "learned": {str(k): formula.text for k, formula in outcome.learned.items()},
        "seconds": round(seconds, 1),
    }


# The admin's message for a better formula, after every evaluation on all the queries that finds
# one, even the same formula found again; the run is the key, so one run never announces twice. A
# probe (an evaluation on part of the queries) announces nothing.
def _announce(
    store: SearchFormulaRepository, summary: dict[str, Any], outcome: Outcome, run_id: int
) -> None:
    proposal = outcome.proposal
    if proposal is None or summary["outcome"] != "proposed":
        return
    old, new = outcome.current, proposal.figures
    store.notify(
        "search_formula_better",
        {
            "current": summary["current_formula"],
            "current_k": summary["current_k"],
            "proposed": proposal.formula.text,
            "k": proposal.formula.k,
            "ndcg_old": _percent(old.total),
            "ndcg_new": _percent(new.total),
            "without_old": _percent(old.without_condition),
            "without_new": _percent(new.without_condition),
            "with_old": _percent(old.with_condition),
            "with_new": _percent(new.with_condition),
            "queries": summary["queries"],
            "total": summary["dataset_total"] or summary["queries"],
        },
        f"formula-run:{run_id}",
    )


def build_formula(
    settings: Settings, stop: StopSignal, sample: int | None = None, size: int | None = None
) -> dict[str, Any]:
    began = time.monotonic()
    write = sample is None
    total = len(load_cases(CASES_PATH))
    # A size of at least every query is a run on all of them.
    if size is not None and size >= total:
        size = None
    store = SearchFormulaRepository(settings.database_url)
    # The queries of the evaluation the admin stopped last; read before the new run starts.
    kept = store.stopped_collection() if write else None
    run_id = store.start_run() if write else None
    progress = _Progress(store if write else None, run_id)
    collection = Collection()
    try:
        queries, questions = collect_queries(
            settings, stop, progress, sample if sample is not None else size, collection, kept
        )

        def evaluating(done: int, total: int) -> None:
            progress.step("evaluating", done, total)

        def check() -> None:
            if stop.requested():
                raise BuildStopped

        outcome = search_formula(
            queries,
            settings.search_score_formula,
            settings.search_rrf_k,
            store.report_logs(),
            questions=questions,
            l5_questions=collection.l5_questions,
            progress=evaluating,
            check=check,
        )
        summary = _summary(
            settings,
            outcome,
            queries,
            questions,
            time.monotonic() - began,
            size if write else None,
            total,
        )
        if run_id is not None:
            store.finish_run(run_id, "ready", summary)
            _announce(store, summary, outcome, run_id)
        return summary
    except BuildStopped:
        if run_id is not None:
            saved = collection.saved()
            store.finish_run(
                run_id,
                "stopped",
                {
                    "dataset_size": size,
                    "dataset_total": total,
                    **({"collection": saved} if saved is not None else {}),
                },
            )
        raise
    except Exception as exc:
        if run_id is not None:
            store.finish_run(run_id, "failed", {"error": type(exc).__name__})
        raise
    finally:
        store.close()
