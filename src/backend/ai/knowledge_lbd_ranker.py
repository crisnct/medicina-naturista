"""The learned ranker of the links (plan 6.3, E11b): a logistic regression over explicit measures,
measured by scripts.evaluate_lbd only; the links rank by the KGE alone (decided 2026-12-07).

Pure functions; no model of language and no database. A candidate (a pair of P, K, S or N, or one
the themes' rules predict) is described by the measures of knowledge_lbd: the link terms of each
pattern, Adamic-Adar, AMW, the theme context, the profile cosine, the rules' lift and count, and
the popularity of the pair's ends in the graph (GRAPH_FEATURES). The
labels come from the hidden sets of knowledge_lbd_holdout: a hidden use the discovery reached is
positive, NEGATIVES candidates drawn at random from the same hidden set are negative. The ranker is
evaluated book by book (trained on the other books), then on the shared pairs (trained on every
book), against every single measure ranking the same candidates. A score is a sum of per-measure
contributions, so every rank can be explained. The dossier cosine is left out: the dossiers were
embedded with the hidden books. scikit-learn is imported where it is used, as in the dossiers' build.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.ai.knowledge_lbd import Scores
from backend.ai.knowledge_lbd_holdout import (
    Holdout,
    LbdInputs,
    Tally,
    hidden_flats,
    holdout_evaluation,
    holdouts,
    record,
)

# (name, scope, measure, logarithm): counts and lifts enter as log(1 + x).
FEATURES: tuple[tuple[str, str, str, bool], ...] = (
    ("ltc_p", "P", "ltc", True),
    ("ltc_k", "K", "ltc", True),
    ("ltc_s", "S", "ltc", True),
    ("ltc_n", "N", "ltc", True),
    ("adamic_adar", "all", "adamic_adar", True),
    ("amw", "all", "amw", False),
    ("context", "all", "context", False),
    ("profile_cosine", "all", "profile_cosine", False),
    ("rule_lift", "R", "rule_lift", True),
    ("rule_count", "R", "ltc", True),
)
# The popularity of the pair's ends in the graph (preferential attachment, the classic baseline of
# link prediction): the conditions the product helps with, its terms, the products of the condition.
GRAPH_FEATURES = ("product_uses", "product_terms", "condition_products")
FEATURE_NAMES = tuple(name for name, *_ in FEATURES) + GRAPH_FEATURES
# The candidates drawn as negatives from each hidden set, at random with a fixed seed. Half of them
# drawn among the 5,000 best by Adamic-Adar turned its coefficient negative and the ranker found
# nothing on the shared pairs (2026-12-01): a pointwise model needs the candidates as they come.
NEGATIVES = 2_000
RANKER_SEED = 20261201
# The inverse strength of the L2 penalty; the classes are weighted, positives being ~2% of a sample.
REGULARIZATION = 1.0
# The name of the ranker's ranking in the tallies, next to the single measures (FEATURE_NAMES).
RANKER = "ranker"


# What the ranker ranks: the pairs of P, K, S or N and those the themes' rules predict.
def candidate_mask(scores: Scores) -> np.ndarray:
    return scores.candidates["all"] | scores.candidates["R"]


def features(scores: Scores, flats: np.ndarray) -> np.ndarray:
    columns = []
    for _, scope, measure, logarithm in FEATURES:
        values = scores.measures[scope][measure].ravel()[flats].astype(np.float64)
        columns.append(np.log1p(np.maximum(values, 0.0)) if logarithm else values)
    graph = scores.graph
    rows, cells = np.divmod(flats, len(graph.conditions))
    treats = graph.matrices["treats"] > 0
    terms = (graph.matrices["property"] > 0).maximum(graph.matrices["contains"] > 0)
    for counted, index in (
        (np.asarray(treats.sum(axis=1)).ravel(), rows),
        (np.asarray(terms.sum(axis=1)).ravel(), rows),
        (np.asarray(treats.sum(axis=0)).ravel(), cells),
    ):
        columns.append(np.log1p(counted[index].astype(np.float64)))
    return np.stack(columns, axis=1)


@dataclass(frozen=True)
class Ranker:
    """A fitted logistic regression on standardized features: score = intercept + sum of
    coefficient x (value - mean) / scale, one term per feature."""

    mean: np.ndarray
    scale: np.ndarray
    coefficients: np.ndarray
    intercept: float
    positives: int
    negatives: int

    def score(self, values: np.ndarray) -> np.ndarray:
        return ((values - self.mean) / self.scale) @ self.coefficients + self.intercept

    def contributions(self, values: np.ndarray) -> dict[str, float]:
        terms = (values - self.mean) / self.scale * self.coefficients
        return {
            name: round(float(term), 3) for name, term in zip(FEATURE_NAMES, terms, strict=True)
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "coefficients": {
                name: round(float(value), 4)
                for name, value in zip(FEATURE_NAMES, self.coefficients, strict=True)
            },
            "intercept": round(self.intercept, 4),
            "positives": self.positives,
            "negatives": self.negatives,
        }


def train(values: np.ndarray, labels: np.ndarray) -> Ranker:
    from sklearn.linear_model import LogisticRegression

    mean = values.mean(axis=0)
    scale = values.std(axis=0)
    scale[scale == 0] = 1.0
    model = LogisticRegression(C=REGULARIZATION, class_weight="balanced", max_iter=2_000)
    model.fit((values - mean) / scale, labels)
    return Ranker(
        mean,
        scale,
        model.coef_[0].astype(np.float64),
        float(model.intercept_[0]),
        int(labels.sum()),
        int(labels.size - labels.sum()),
    )


# The candidates as flat indices, best first by the ranker (then by the index: deterministic).
def ranked(scores: Scores, ranker: Ranker) -> np.ndarray:
    flats = np.flatnonzero(candidate_mask(scores))
    order = np.lexsort((flats, -ranker.score(features(scores, flats))))
    return flats[order]


# The candidates by one feature alone, best first, ties by the index.
def _by_feature(flats: np.ndarray, values: np.ndarray, column: int) -> np.ndarray:
    return flats[np.lexsort((flats, -values[:, column]))]


@dataclass
class _Sample:
    values: np.ndarray
    labels: np.ndarray


# One hidden set's training rows: its reachable hidden uses (positive) and NEGATIVES other
# candidates at random (negative).
def _sample(holdout: Holdout, scores: Scores) -> _Sample:
    mask = candidate_mask(scores)
    positives = hidden_flats(scores, holdout.hidden, scores.known, mask)
    others = np.setdiff1d(np.flatnonzero(mask), positives, assume_unique=True)
    generator = np.random.default_rng([RANKER_SEED, len(holdout.name), sum(map(ord, holdout.name))])
    negatives = generator.choice(others, size=min(NEGATIVES, others.size), replace=False)
    flats = np.concatenate([positives, np.sort(negatives)])
    labels = np.concatenate([np.ones(positives.size), np.zeros(negatives.size)])
    return _Sample(features(scores, flats), labels)


def _stacked(samples: Sequence[_Sample]) -> tuple[np.ndarray, np.ndarray]:
    return (
        np.concatenate([sample.values for sample in samples]),
        np.concatenate([sample.labels for sample in samples]),
    )


def _tally(tally: Tally, holdout: Holdout, scores: Scores, ranker: Ranker) -> None:
    mask = candidate_mask(scores)
    flats = np.flatnonzero(mask)
    values = features(scores, flats)
    orders = {RANKER: ranked(scores, ranker)}
    for column, name in enumerate(FEATURE_NAMES):
        orders[name] = _by_feature(flats, values, column)
    record(tally, scores, holdout.hidden, scores.known, mask, orders)


@dataclass
class RankerEvaluation:
    """The figures of the hidden-sources evaluation, the ranker's, and the ranker trained on every
    book (for the review of scripts.evaluate_lbd only: the links rank by the KGE alone since
    2026-12-07)."""

    evaluation: dict[str, Any]
    ranker: dict[str, Any]
    model: Ranker | None = field(default=None)


def _gain(summary: Mapping[str, Any]) -> dict[str, Any]:
    measures = summary["measures"]
    singles = {name: rates for name, rates in measures.items() if name != RANKER}
    best = max(
        sorted(singles),
        key=lambda name: (singles[name].get("recall@200") or 0, singles[name].get("mrr") or 0),
    )
    return {
        "best_single": best,
        "best_single_recall@200": singles[best].get("recall@200"),
        "ranker_recall@200": measures[RANKER].get("recall@200"),
        "best_single_mrr": singles[best].get("mrr"),
        "ranker_mrr": measures[RANKER].get("mrr"),
    }


# The hidden-sources evaluation of knowledge_lbd_holdout, with the ranker's: the samples come from
# its pass over the hidden sets; then each book is scored again and ranked by the ranker trained on
# the other books, and the shared pairs by the one trained on every book.
def ranker_evaluation(inputs: LbdInputs) -> RankerEvaluation:
    samples: dict[str, _Sample] = {}

    def observe(holdout: Holdout, scores: Scores) -> None:
        if not holdout.shared:
            samples[holdout.name] = _sample(holdout, scores)

    evaluation = holdout_evaluation(inputs, observe)
    started = time.monotonic()
    usable = {name: sample for name, sample in samples.items() if sample.labels.any()}
    if len(usable) < 2:
        return RankerEvaluation(evaluation, {"skipped": "too few hidden uses reached"})
    by_books, by_pairs = Tally(), Tally()
    model = train(*_stacked(list(usable.values())))
    for holdout in holdouts(inputs):
        scores = holdout.scores(inputs)
        if holdout.shared:
            _tally(by_pairs, holdout, scores, model)
            continue
        others = [sample for name, sample in usable.items() if name != holdout.name]
        _tally(by_books, holdout, scores, train(*_stacked(others)))
    summary: dict[str, Any] = {
        "features": list(FEATURE_NAMES),
        "negatives_per_set": NEGATIVES,
        "model": model.as_dict(),
        "by_books": by_books.summary(),
        "seconds": round(time.monotonic() - started, 1),
    }
    summary["gain_books"] = _gain(summary["by_books"])
    if by_pairs.hidden:
        summary["by_shared_pairs"] = by_pairs.summary()
        summary["gain_shared_pairs"] = _gain(summary["by_shared_pairs"])
    return RankerEvaluation(evaluation, summary, model)
