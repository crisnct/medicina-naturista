"""The hidden-sources evaluation of level 6's discovery (plan 6.2): "one source left out".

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
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.ai.knowledge_consolidation import POSITIVE_RELATIONS
from backend.ai.knowledge_lbd import (
    HYPOTHESIS_SCOPES,
    LEAKY_MEASURES,
    SAFETY_SCOPES,
    SCOPES,
    Graph,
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
    """Everything the discovery reads: the usable edges, the known pairs, the level-5 themes of the
    conditions and the level-4 dossier vectors; the usable warnings (`safety`) and the `form_of`
    edges (`forms`) as knowledge_lbd.build_graph takes them."""

    edges: tuple[LbdEdge, ...]
    known: Known
    themes: Mapping[str, str]
    dossiers: Mapping[str, np.ndarray]
    safety: tuple[LbdEdge, ...] = ()
    forms: tuple[LbdEdge, ...] = ()


@dataclass
class Tally:
    """What one scope found of the hidden pairs, summed over the hidden sets."""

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


# Count one hidden set into a tally: the pairs the rest already knows, those among the candidates
# and where each ranking (by name) puts them; the random rates over the unknown pairs.
def record(
    tally: Tally,
    scores: Scores,
    wanted: set[Pair],
    known: np.ndarray,
    candidates: np.ndarray,
    orders: Mapping[str, np.ndarray],
) -> None:
    graph = scores.graph
    size = len(graph.products) * len(graph.conditions)
    pool = size - int(known.sum())
    tally.hidden += len(wanted)
    tally.runs += 1
    tally.candidates += int(candidates.sum())
    for k in TOP_K:
        tally.add_random(f"recall@{k}", len(wanted) * min(1.0, k / pool) if pool else 0.0)
    tally.add_random("mrr", len(wanted) * harmonic(pool))
    flats = hidden_flats(scores, wanted, known, candidates, tally)
    for name, order in orders.items():
        position = np.full(size, -1, dtype=np.int64)
        position[order] = np.arange(1, order.size + 1)
        ranks = position[flats] if flats.size else np.zeros(0, dtype=np.int64)
        for k in TOP_K:
            tally.add(name, f"recall@{k}", float(((ranks > 0) & (ranks <= k)).sum()))
        tally.add(name, "mrr", float((1.0 / ranks[ranks > 0]).sum()))


# The flat indices of the hidden pairs among the candidates; with a tally, the known and reachable
# ones are counted into it.
def hidden_flats(
    scores: Scores,
    wanted: set[Pair],
    known: np.ndarray,
    candidates: np.ndarray,
    tally: Tally | None = None,
) -> np.ndarray:
    graph = scores.graph
    flats: list[int] = []
    for product, condition in sorted(wanted):
        row = graph.products.at.get(product)
        column = graph.conditions.at.get(condition)
        if row is None or column is None:
            continue
        if known[row, column]:
            if tally is not None:
                tally.known += 1
            continue
        if candidates[row, column]:
            if tally is not None:
                tally.reachable += 1
            flats.append(row * len(graph.conditions) + column)
    return np.array(flats, dtype=np.int64)


def _tally(tallies: dict[str, Tally], scores: Scores, holdout: Holdout) -> None:
    for scope in SCOPES:
        safety = scope in SAFETY_SCOPES
        wanted = holdout.hidden_unsafe if safety else holdout.hidden
        if wanted:
            record(
                tallies[scope],
                scores,
                wanted,
                scores.warned if safety else scores.known,
                scores.candidates[scope],
                {measure: ranking(scores, scope, measure) for measure in scope_measures(scope)},
            )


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


@dataclass(frozen=True)
class Holdout:
    """One hidden set: its name (a book, or `shared`), the rest of the graph and what it hides."""

    name: str
    edges: tuple[LbdEdge, ...]
    known: Known
    hidden: set[Pair]
    hidden_unsafe: set[Pair]
    safety: tuple[LbdEdge, ...] = ()

    @property
    def shared(self) -> bool:
        return self.name == SHARED

    def graph(self, inputs: LbdInputs) -> Graph:
        return build_graph(self.edges, self.safety, inputs.forms)

    def scores(self, inputs: LbdInputs) -> Scores:
        return score(self.graph(inputs), self.known, inputs.themes, inputs.dossiers)


SHARED = "shared"


# The edges without one book: an edge it alone supports leaves the graph.
def _without(edges: Sequence[LbdEdge], book: str) -> tuple[LbdEdge, ...]:
    return tuple(
        LbdEdge(edge.src, edge.relation, edge.dst, edge.documents - {book}, edge.fact_id)
        for edge in edges
        if edge.documents - {book}
    )


# Every book that alone states at least HOLDOUT_MIN_PAIRS uses, left out in turn, then the shared
# pairs hidden at random (the last one, named SHARED).
def holdouts(inputs: LbdInputs) -> Iterator[Holdout]:
    helps = _uses(inputs.edges, POSITIVE_RELATIONS)
    unsafe = _uses(inputs.safety, UNSAFE_RELATIONS)
    alone, alone_unsafe = _alone(helps), _alone(unsafe)
    for book in sorted(book for book, pairs in alone.items() if len(pairs) >= HOLDOUT_MIN_PAIRS):
        yield Holdout(
            book,
            _without(inputs.edges, book),
            inputs.known.without(document=book),
            alone[book],
            alone_unsafe.get(book, set()),
            _without(inputs.safety, book),
        )
    chooser = random.Random(HOLDOUT_SEED)
    shared = sorted(pair for pair, documents in helps.items() if len(documents) > 1)
    shared_unsafe = sorted(pair for pair, documents in unsafe.items() if len(documents) > 1)
    chosen = set(chooser.sample(shared, int(len(shared) * HOLDOUT_SHARE)))
    chosen_unsafe = set(chooser.sample(shared_unsafe, int(len(shared_unsafe) * HOLDOUT_SHARE)))
    if chosen or chosen_unsafe:
        yield Holdout(
            SHARED,
            tuple(
                edge
                for edge in inputs.edges
                if not ((edge.src, edge.dst) in chosen and edge.relation in POSITIVE_RELATIONS)
            ),
            inputs.known.without(pairs=frozenset(chosen | chosen_unsafe)),
            chosen,
            chosen_unsafe,
            tuple(
                edge
                for edge in inputs.safety
                if not ((edge.src, edge.dst) in chosen_unsafe and edge.relation in UNSAFE_RELATIONS)
            ),
        )


# Every scope and measure on every hidden set; `observe` sees each hidden set's scores as they are
# computed (the ranker collects its samples there, so the graphs are scored once).
def holdout_evaluation(
    inputs: LbdInputs, observe: Callable[[Holdout, Scores], None] | None = None
) -> dict[str, Any]:
    started = time.monotonic()
    by_books = {scope: Tally() for scope in SCOPES}
    by_pairs = {scope: Tally() for scope in SCOPES}
    books = 0
    for holdout in holdouts(inputs):
        scores = holdout.scores(inputs)
        books += not holdout.shared
        _tally(by_pairs if holdout.shared else by_books, scores, holdout)
        if observe is not None:
            observe(holdout, scores)
    books_summary = {scope: tally.summary() for scope, tally in by_books.items() if tally.hidden}
    pairs_summary = {scope: tally.summary() for scope, tally in by_pairs.items() if tally.hidden}
    return {
        "top_k": list(TOP_K),
        "books": books,
        "by_books": books_summary,
        "by_shared_pairs": pairs_summary,
        "winners": _winners(books_summary, pairs_summary),
        "hypothesis_scopes": list(HYPOTHESIS_SCOPES),
        "safety_scopes": list(SAFETY_SCOPES),
        "seconds": round(time.monotonic() - started, 1),
    }
