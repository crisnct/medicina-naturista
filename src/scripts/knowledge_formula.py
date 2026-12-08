"""Level 5 of the learning window: the search score formula's evaluation (plan 2026-11-27, 8.5 and
8.6, stage E13), run by `scripts.build_knowledge --level 5` on the host.

Two steps, each shown in the window: (1) the signals of the 120 labelled queries of tests/eval are
computed once, with a formula that names every signal (the ranks do not depend on the formula);
(2) the formula in force and the candidates (a grid, and the weights learned from the reports'
citations) are scored on those signals in memory and compared (ai/search_formula_learning.py). A
better formula is only proposed: one message for the admin's chat, once per formula; the admin
changes SEARCH_SCORE_FORMULA and restarts the app.
--sample N uses N of the queries and writes nothing (no run, no message); --size N uses the same N
queries and writes the run and the message like a run on all of them (plan 2026-12-08, D4).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from backend.ai import conditions
from backend.ai.index_state import index_reader
from backend.ai.search import ALL_SIGNALS, SearchSignals, rank
from backend.ai.search_formula_learning import (
    SUPERSET_FORMULA,
    Figures,
    Outcome,
    Query,
    search_formula,
    signals_from_results,
)
from backend.ai.search_formula_repository import SearchFormulaRepository
from backend.config import Settings, configure_settings
from backend.core.language import Language, language_scope
from scripts.build_knowledge import BuildStopped, StopSignal
from scripts.evaluate_retrieval import CASES_PATH, load_cases, load_chunk_index, relevant_ids

logger = logging.getLogger("naturist.knowledge")

LEVEL = 5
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

    def step(self, phase: str, done: int, total: int | None) -> None:
        if phase != self._phase:
            self._phase, self._began = phase, time.monotonic()
        now = time.monotonic()
        finished = total is not None and done >= total
        if self._store is None or self._run_id is None:
            return
        if now - self._last < PROGRESS_SECONDS and not finished and done:
            return
        self._last = now
        speed = {"seconds_per_unit": round((now - self._began) / done, 3)} if done else {}
        self._store.update_run(self._run_id, phase, done, total, speed)


# The signals of the labelled queries, searched with a formula that names every signal. The ranks
# of L, V and Q and the conditions P1, P2 are the search's own, with the signals it would use for
# that query (no P without a condition in the query, no Q without a published level 1).
def collect_queries(
    settings: Settings, stop: StopSignal, progress: _Progress, limit: int | None
) -> tuple[list[Query], bool]:
    cases = load_cases(CASES_PATH)
    if limit is not None:
        step = max(1, len(cases) // limit)
        cases = cases[::step][:limit]
    queries: list[Query] = []
    questions = False
    configure_settings(replace(settings, search_score_formula=SUPERSET_FORMULA))
    try:
        with language_scope(QUERY_LANGUAGE), index_reader():
            index = load_chunk_index()
            rank("warmup", signals=ALL_SIGNALS)
            progress.step("collecting", 0, len(cases))
            for position, case in enumerate(cases, start=1):
                if stop.requested():
                    raise BuildStopped
                results = rank(case["query"], signals=ALL_SIGNALS)
                relevant = relevant_ids(case, index)
                signals, chunk_ids = signals_from_results(results)
                used = results[0]["signals"] if results else None
                questions = questions or (isinstance(used, SearchSignals) and used.questions)
                queries.append(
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
    return queries, questions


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
    proposal = outcome.proposal
    return {
        "level": LEVEL,
        "outcome": "proposed" if proposal is not None else "not_better",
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
        "learned": {str(k): formula.text for k, formula in outcome.learned.items()},
        "seconds": round(seconds, 1),
    }


# The admin's message for a better formula, once per formula and K (the key), never again after the
# admin saw it. A formula chosen on part of the queries has a key of its own per size, so the same
# formula found again on all of them is announced again.
def _announce(store: SearchFormulaRepository, summary: dict[str, Any], outcome: Outcome) -> None:
    proposal = outcome.proposal
    if proposal is None:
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
        f"formula:{proposal.formula.key}"
        + ("" if summary["dataset_size"] is None else f":{summary['dataset_size']}"),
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
    run_id = store.start_run() if write else None
    progress = _Progress(store if write else None, run_id)
    try:
        queries, questions = collect_queries(
            settings, stop, progress, sample if sample is not None else size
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
            _announce(store, summary, outcome)
        return summary
    except BuildStopped:
        if run_id is not None:
            store.finish_run(run_id, "stopped", {})
        raise
    except Exception as exc:
        if run_id is not None:
            store.finish_run(run_id, "failed", {"error": type(exc).__name__})
        raise
    finally:
        store.close()
