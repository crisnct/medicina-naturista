"""The hidden-sources evaluation of level 6's discovery (plan 6.2): "one source left out".

Pure functions; no model and no database. Each book that alone supports at least
HOLDOUT_MIN_PAIRS uses is left out in turn (its documents leave every edge, every known link and
every co-mention), the discovery scores the rest, and the uses only that book states are looked for
in every scope's ranking by every measure: recall@50, recall@200 and the mean reciprocal rank, against what a random ranking of the
unknown pairs would find. Then HOLDOUT_SHARE of the pairs with several books are hidden at random
(their co-mentions too, or nothing hidden could be found). The winner of each scope is its best
measure on both sets together (pairs found at 200, then MRR), never a leaky one.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.ai.knowledge_lbd import (
    HYPOTHESIS_SCOPES,
    LEAKY_MEASURES,
    MODEL,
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
from backend.ai.knowledge_relations import POSITIVE_RELATIONS
from backend.ai.knowledge_rules import (
    HOLDOUT_MIN_PAIRS,
    HOLDOUT_SEED,
    HOLDOUT_SHARE,
)

TOP_K = (50, 200)
# The bootstrap over the hidden pairs (plan 2026-12-15, D9): resamples, and its fixed seed.
BOOTSTRAP_SAMPLES = 1_000
BOOTSTRAP_SEED = 20261215
# The evaluation's code version, part of its key (plan 2026-12-15, X3): bump it when the hidden sets
# or how they are counted change, so a run does not reuse figures the code no longer makes.
EVALUATION_VERSION = 1


@dataclass(frozen=True)
class LbdInputs:
    """Everything the discovery reads: the usable edges, the known pairs, the level-5 themes of the
    conditions and the level-4 dossier vectors; the `form_of` edges (`forms`) as
    knowledge_lbd.build_graph takes them."""

    edges: tuple[LbdEdge, ...]
    known: Known
    themes: Mapping[str, str]
    dossiers: Mapping[str, np.ndarray]
    forms: tuple[LbdEdge, ...] = ()

    def key(self, method: str) -> str:
        """The hash of everything the hidden-sources evaluation reads, with `method` (the level's
        prompt hash: its scoring constants) and EVALUATION_VERSION: the same key, the same figures
        (plan 2026-12-15, X3)."""

        def edges(found: Iterable[LbdEdge]) -> list[list[Any]]:
            # A model edge adds its answers: the key of a run without any is unchanged.
            return sorted(
                [
                    edge.src,
                    edge.relation,
                    edge.dst,
                    sorted(edge.documents),
                    edge.fact_id,
                    *([edge.answers] if edge.origin == MODEL else []),
                ]
                for edge in found
            )

        def pairs(found: Mapping[Pair, frozenset[str]]) -> list[list[Any]]:
            return sorted([*pair, sorted(documents)] for pair, documents in found.items())

        digest = hashlib.sha256()
        digest.update(
            json.dumps(
                [
                    EVALUATION_VERSION,
                    method,
                    edges(self.edges),
                    edges(self.forms),
                    pairs(self.known.linked),
                    pairs(self.known.mentioned),
                    pairs(self.known.warned),
                    sorted(self.known.forms.items()),
                    sorted(self.themes.items()),
                ],
                ensure_ascii=False,
            ).encode("utf-8")
        )
        for name in sorted(self.dossiers):
            digest.update(name.encode("utf-8"))
            digest.update(np.ascontiguousarray(self.dossiers[name]).tobytes())
        return digest.hexdigest()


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


# The rank of every hidden pair (sorted) in `order`, from 1; 0 for one it never reaches (known, not
# a candidate or not in the graph): the hits per pair that the bootstrap resamples.
def hidden_ranks(
    scores: Scores,
    wanted: set[Pair],
    known: np.ndarray,
    candidates: np.ndarray,
    order: np.ndarray,
) -> np.ndarray:
    graph = scores.graph
    position = np.zeros(len(graph.products) * len(graph.conditions), dtype=np.int64)
    position[order] = np.arange(1, order.size + 1)
    found: list[int] = []
    for product, condition in sorted(wanted):
        row = graph.products.at.get(product)
        column = graph.conditions.at.get(condition)
        if row is None or column is None or known[row, column] or not candidates[row, column]:
            found.append(0)
        else:
            found.append(int(position[row * len(graph.conditions) + column]))
    return np.array(found, dtype=np.int64)


# The 95% bootstrap interval of the mean of `values`, one per hidden pair (its hit, 0 or 1; the
# difference of two rankings' hits on the same pairs gives the interval of their margin).
def bootstrap_interval(values: np.ndarray) -> list[float] | None:
    if values.size == 0:
        return None
    chooser = np.random.default_rng(BOOTSTRAP_SEED)
    drawn = chooser.integers(0, values.size, size=(BOOTSTRAP_SAMPLES, values.size))
    low, high = np.percentile(values[drawn].mean(axis=1), [2.5, 97.5])
    return [round(float(low), 5), round(float(high), 5)]


def _tally(tallies: dict[str, Tally], scores: Scores, holdout: Holdout) -> None:
    for scope in SCOPES:
        if holdout.hidden:
            record(
                tallies[scope],
                scores,
                holdout.hidden,
                scores.known,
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

    @property
    def shared(self) -> bool:
        return self.name == SHARED

    def graph(self, inputs: LbdInputs) -> Graph:
        return build_graph(self.edges, inputs.forms)

    def scores(self, inputs: LbdInputs) -> Scores:
        return score(self.graph(inputs), self.known, inputs.themes, inputs.dossiers)


SHARED = "shared"


# The edges without one book: an edge it alone supports leaves the graph.
def _without(edges: Sequence[LbdEdge], book: str) -> tuple[LbdEdge, ...]:
    # A model edge (level 8) rests on no book: it stays whichever book is left out.
    return tuple(
        edge
        if edge.origin == MODEL
        else LbdEdge(edge.src, edge.relation, edge.dst, edge.documents - {book}, edge.fact_id)
        for edge in edges
        if edge.origin == MODEL or edge.documents - {book}
    )


# Every book that alone states at least HOLDOUT_MIN_PAIRS uses, left out in turn, then the shared
# pairs hidden at random (the last one, named SHARED).
def holdouts(inputs: LbdInputs) -> Iterator[Holdout]:
    helps = _uses(inputs.edges, POSITIVE_RELATIONS)
    alone = _alone(helps)
    for book in sorted(book for book, pairs in alone.items() if len(pairs) >= HOLDOUT_MIN_PAIRS):
        yield Holdout(
            book,
            _without(inputs.edges, book),
            inputs.known.without(document=book),
            alone[book],
        )
    found = shared_holdout(inputs, helps)
    if found is not None:
        yield found


# HOLDOUT_SHARE of the pairs several books state, hidden at random; None when there are none.
def shared_holdout(
    inputs: LbdInputs, helps: Mapping[Pair, set[str]] | None = None
) -> Holdout | None:
    uses = _uses(inputs.edges, POSITIVE_RELATIONS) if helps is None else helps
    chooser = random.Random(HOLDOUT_SEED)
    shared = sorted(pair for pair, documents in uses.items() if len(documents) > 1)
    chosen = set(chooser.sample(shared, int(len(shared) * HOLDOUT_SHARE)))
    if not chosen:
        return None
    return Holdout(
        SHARED,
        tuple(
            edge
            for edge in inputs.edges
            if not ((edge.src, edge.dst) in chosen and edge.relation in POSITIVE_RELATIONS)
        ),
        inputs.known.without(pairs=frozenset(chosen)),
        chosen,
    )


# Every scope and measure on every hidden set; `observe` sees each hidden set's scores as they are
# computed (the ranker collects its samples there, so the graphs are scored once).
def holdout_evaluation(
    inputs: LbdInputs,
    observe: Callable[[Holdout, Scores], None] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """`progress` gets the hidden sets scored and their number, for the popup."""
    started = time.monotonic()
    by_books = {scope: Tally() for scope in SCOPES}
    by_pairs = {scope: Tally() for scope in SCOPES}
    books = 0
    hidden_sets = list(holdouts(inputs))
    for done, holdout in enumerate(hidden_sets):
        if progress is not None:
            progress(done, len(hidden_sets))
        scores = holdout.scores(inputs)
        books += not holdout.shared
        _tally(by_pairs if holdout.shared else by_books, scores, holdout)
        if observe is not None:
            observe(holdout, scores)
    if progress is not None:
        progress(len(hidden_sets), len(hidden_sets))
    books_summary = {scope: tally.summary() for scope, tally in by_books.items() if tally.hidden}
    pairs_summary = {scope: tally.summary() for scope, tally in by_pairs.items() if tally.hidden}
    return {
        "top_k": list(TOP_K),
        "books": books,
        "by_books": books_summary,
        "by_shared_pairs": pairs_summary,
        "winners": _winners(books_summary, pairs_summary),
        "hypothesis_scopes": list(HYPOTHESIS_SCOPES),
        "seconds": round(time.monotonic() - started, 1),
    }
