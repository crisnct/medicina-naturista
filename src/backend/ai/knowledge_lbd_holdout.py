"""The hidden-sources evaluation of level 4's discovery (plan 6.2): "one source left out".

Pure functions; no model and no database. Each book that alone supports at least
HOLDOUT_MIN_PAIRS uses is left out in turn (its documents leave every edge, every known link and
every co-mention), the discovery scores the rest, and the uses only that book states (and, for the
safety scopes, the warnings only it states) are looked for in every scope's ranking by every
measure: recall@50, recall@200 and the mean reciprocal rank, against what a random ranking of the
unknown pairs would find. Then HOLDOUT_SHARE of the pairs with several books are hidden at random
(their co-mentions too, or nothing hidden could be found). The winner of each scope is its best
measure on both sets together (pairs found at 200, then MRR), never a leaky one.
"""

from __future__ import annotations

import random
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.ai.knowledge_consolidation import POSITIVE_RELATIONS
from backend.ai.knowledge_lbd import (
    HYPOTHESIS_SCOPES,
    LEAKY_MEASURES,
    SAFETY_SCOPES,
    SCOPES,
    Known,
    LbdEdge,
    Pair,
    Scores,
    build_graph,
    harmonic,
    ranking,
    scope_measures,
    score,
)
from backend.ai.knowledge_rules import (
    HOLDOUT_MIN_PAIRS,
    HOLDOUT_SEED,
    HOLDOUT_SHARE,
    UNSAFE_RELATIONS,
)

TOP_K = (50, 200)


@dataclass(frozen=True)
class LbdInputs:
    """Everything the discovery reads: the usable edges, the known pairs, the level-3 themes of the
    conditions and the level-2 dossier vectors."""

    edges: tuple[LbdEdge, ...]
    known: Known
    themes: Mapping[str, str]
    dossiers: Mapping[str, np.ndarray]


@dataclass
class _Tally:
    hidden: int = 0
    known: int = 0
    reachable: int = 0
    candidates: int = 0
    runs: int = 0
    random: dict[str, float] = field(default_factory=dict)
    found: dict[str, dict[str, float]] = field(default_factory=dict)

    def add_random(self, name: str, value: float) -> None:
        self.random[name] = self.random.get(name, 0.0) + value

    def add(self, measure: str, name: str, value: float) -> None:
        counted = self.found.setdefault(measure, {})
        counted[name] = counted.get(name, 0.0) + value

    def summary(self) -> dict[str, Any]:
        def rates(counted: Mapping[str, float]) -> dict[str, float | None]:
            return {
                name: round(value / self.hidden, 5) if self.hidden else None
                for name, value in sorted(counted.items())
            }

        return {
            "hidden": self.hidden,
            "hidden_known": self.known,
            "hidden_reachable": self.reachable,
            "candidates_mean": round(self.candidates / self.runs) if self.runs else 0,
            "random": rates(self.random),
            "measures": {measure: rates(found) for measure, found in sorted(self.found.items())},
        }


def _uses(edges: Sequence[LbdEdge], relations: frozenset[str]) -> dict[Pair, set[str]]:
    found: dict[Pair, set[str]] = {}
    for edge in edges:
        if (
            edge.relation in relations
            and edge.src.startswith("herb:")
            and edge.dst.startswith("condition:")
        ):
            found.setdefault((edge.src, edge.dst), set()).update(edge.documents)
    return found


def _alone(uses: Mapping[Pair, set[str]]) -> dict[str, set[Pair]]:
    found: dict[str, set[Pair]] = {}
    for pair, documents in uses.items():
        if len(documents) == 1:
            found.setdefault(next(iter(documents)), set()).add(pair)
    return found


def _tally(
    tallies: dict[str, _Tally],
    scores: Scores,
    hidden: set[Pair],
    hidden_unsafe: set[Pair],
) -> None:
    graph = scores.graph
    size = len(graph.products) * len(graph.conditions)
    for scope in SCOPES:
        safety = scope in SAFETY_SCOPES
        wanted = hidden_unsafe if safety else hidden
        if not wanted:
            continue
        tally = tallies[scope]
        known = scores.warned if safety else scores.known
        pool = size - int(known.sum())
        tally.hidden += len(wanted)
        tally.runs += 1
        candidates = scores.candidates[scope]
        tally.candidates += int(candidates.sum())
        for k in TOP_K:
            tally.add_random(f"recall@{k}", len(wanted) * min(1.0, k / pool) if pool else 0.0)
        tally.add_random("mrr", len(wanted) * harmonic(pool))
        flats: list[int] = []
        for product, condition in wanted:
            row = graph.products.at.get(product)
            column = graph.conditions.at.get(condition)
            if row is None or column is None:
                continue
            if known[row, column]:
                tally.known += 1
                continue
            if candidates[row, column]:
                tally.reachable += 1
                flats.append(row * len(graph.conditions) + column)
        for measure in scope_measures(scope):
            order = ranking(scores, scope, measure)
            position = np.full(size, -1, dtype=np.int64)
            position[order] = np.arange(1, order.size + 1)
            ranks = position[flats] if flats else np.zeros(0, dtype=np.int64)
            for k in TOP_K:
                tally.add(measure, f"recall@{k}", float(((ranks > 0) & (ranks <= k)).sum()))
            tally.add(measure, "mrr", float((1.0 / ranks[ranks > 0]).sum()))


def _run(
    tallies: dict[str, _Tally],
    inputs: LbdInputs,
    edges: Sequence[LbdEdge],
    known: Known,
    hidden: set[Pair],
    hidden_unsafe: set[Pair],
) -> None:
    graph = build_graph(edges)
    scores = score(graph, known, inputs.themes, inputs.dossiers)
    _tally(tallies, scores, hidden, hidden_unsafe)


# Each scope's best measure over both hidden sets together (pairs found at 200, then the reciprocal
# ranks; a book left out finds a few pairs, so neither set decides alone), never a leaky one.
def _winners(*summaries: Mapping[str, Any]) -> dict[str, str]:
    totals: dict[str, dict[str, tuple[float, float]]] = {}
    for summary in summaries:
        for scope, figures in summary.items():
            hidden = figures["hidden"]
            for measure, rates in figures["measures"].items():
                if measure in LEAKY_MEASURES:
                    continue
                found, ranks = totals.setdefault(scope, {}).get(measure, (0.0, 0.0))
                totals[scope][measure] = (
                    found + (rates.get("recall@200") or 0.0) * hidden,
                    ranks + (rates.get("mrr") or 0.0) * hidden,
                )
    return {
        scope: max(sorted(measures), key=lambda name: measures[name])
        for scope, measures in totals.items()
    }


def holdout_evaluation(inputs: LbdInputs) -> dict[str, Any]:
    started = time.monotonic()
    helps = _uses(inputs.edges, POSITIVE_RELATIONS)
    unsafe = _uses(inputs.edges, UNSAFE_RELATIONS)
    alone, alone_unsafe = _alone(helps), _alone(unsafe)
    books = sorted(book for book, pairs in alone.items() if len(pairs) >= HOLDOUT_MIN_PAIRS)
    by_books = {scope: _Tally() for scope in SCOPES}
    for book in books:
        rest = [
            LbdEdge(edge.src, edge.relation, edge.dst, edge.documents - {book}, edge.fact_id)
            for edge in inputs.edges
            if edge.documents - {book}
        ]
        _run(
            by_books,
            inputs,
            rest,
            inputs.known.without(document=book),
            alone[book],
            alone_unsafe.get(book, set()),
        )
    chooser = random.Random(HOLDOUT_SEED)
    shared = sorted(pair for pair, documents in helps.items() if len(documents) > 1)
    shared_unsafe = sorted(pair for pair, documents in unsafe.items() if len(documents) > 1)
    chosen = set(chooser.sample(shared, int(len(shared) * HOLDOUT_SHARE)))
    chosen_unsafe = set(chooser.sample(shared_unsafe, int(len(shared_unsafe) * HOLDOUT_SHARE)))
    by_pairs = {scope: _Tally() for scope in SCOPES}
    if chosen or chosen_unsafe:
        rest = [
            edge
            for edge in inputs.edges
            if not (
                (edge.src, edge.dst) in chosen
                and edge.relation in POSITIVE_RELATIONS
                or (edge.src, edge.dst) in chosen_unsafe
                and edge.relation in UNSAFE_RELATIONS
            )
        ]
        _run(
            by_pairs,
            inputs,
            rest,
            inputs.known.without(pairs=frozenset(chosen | chosen_unsafe)),
            chosen,
            chosen_unsafe,
        )
    books_summary = {scope: tally.summary() for scope, tally in by_books.items() if tally.hidden}
    pairs_summary = {scope: tally.summary() for scope, tally in by_pairs.items() if tally.hidden}
    return {
        "top_k": list(TOP_K),
        "books": len(books),
        "by_books": books_summary,
        "by_shared_pairs": pairs_summary,
        "winners": _winners(books_summary, pairs_summary),
        "hypothesis_scopes": list(HYPOTHESIS_SCOPES),
        "safety_scopes": list(SAFETY_SCOPES),
        "seconds": round(time.monotonic() - started, 1),
    }
