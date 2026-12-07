"""Learning a better search score formula (plan 2026-11-27, 8.5 and 8.6, stage E13), with no I/O.

The score of a fragment is the operator's formula over P1, P2 and the ranks L, V, Q (core/score_formula).
The signals of a query's candidates are computed once (the caller's search); every candidate formula
is then scored on them in memory:

- the grid: weights from a small set for each term, with K from a small set;
- the learned one: weights fitted by a logistic regression over pairs (a fragment a report cited
  against one its model got and left out) from the citation log, rounded to halves (plan 8.6).

A candidate is better than the formula in force only when all of these hold (the constants below):
nDCG@10 on the labelled queries gains MIN_GAIN, no subgroup (queries with or without a condition)
loses more than MAX_SUBGROUP_LOSS and, once enough reports were rated, the admin's feedback measure
is not worse. The application only proposes it: the admin changes SEARCH_SCORE_FORMULA.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from backend.core.score_formula import compile_search_formula, compile_search_formula_arrays

# The columns of a candidate's signals, in the order of the formula's variables.
TERMS = ("P1", "P2", "L", "V", "Q")
_TERM_TEXT = ("P1", "P2", "(K+1)/(K+L)", "(K+1)/(K+V)", "(K+1)/(K+Q)")
# Weights tried for each term and the RRF constants tried (plan 8.5, step 3).
WEIGHT_GRID = (0.0, 0.5, 1.0, 2.0, 4.0)
K_GRID = (5, 10, 20)
# A formula naming every signal: one search with it returns every fragment any signal reaches, with
# the ranks that do not depend on the formula (they depend on the signals and the cosines only).
SUPERSET_FORMULA = "P1+P2+(K+1)/(K+L)+(K+1)/(K+V)+(K+1)/(K+Q)"
NDCG_DEPTH = 10
# "Better" (plan 8.5, step 5): nDCG@10 gain over the formula in force, the largest loss on a
# subgroup, and the number of rated reports from which the feedback measure counts.
MIN_GAIN = 0.01
MAX_SUBGROUP_LOSS = 0.01
MIN_REPORTS = 20
# A report rated at least this high has its cited fragments as positives; one rated at most
# NEGATIVE_MAX_SCORE whose comment says the fragments were irrelevant has them as weak negatives.
POSITIVE_MIN_SCORE = 7
NEGATIVE_MAX_SCORE = 3
NEGATIVE_CATEGORY = "irrelevant_fragments"
# Candidates the feedback measure is computed for, best nDCG first, before the search gives up.
FEEDBACK_CHECKED = 300
# The learned weights: pairs from one report, the fit and the rounding.
MAX_PAIRS_PER_REPORT = 2_000
RIDGE = 0.01
FIT_ITERATIONS = 600
LEARNED_MAX_WEIGHT = 4.0
LEARNED_STEP = 0.5
# Weight of a report's pairs by its rating: a good report is trusted more than an unrated one, and
# a report rated 3 or less is not used (its citations are what the admin criticised).
RATED_WEIGHT = 1.0
UNRATED_WEIGHT = 0.5

COMMENT_CATEGORIES = (
    "irrelevant_fragments",
    "missing_information",
    "wrong_condition",
    "warnings",
    "structure_style",
    "other",
)
COMMENT_PROMPT_PATH = (
    Path(__file__).resolve().parent / "prompts" / "search_formula_comment_system.md"
)
COMMENT_MAX_TOKENS = 200


@dataclass(frozen=True)
class Formula:
    """The weights of P1, P2, L, V and Q (each rank term is (K+1)/(K+rank)) and the constant K."""

    weights: tuple[float, float, float, float, float]
    k: int

    @property
    def text(self) -> str:
        terms = [
            name if weight == 1 else f"{weight:g}*{name}"
            for weight, name in zip(self.weights, _TERM_TEXT, strict=True)
            if weight != 0
        ]
        return "+".join(terms)

    @property
    def terms(self) -> int:
        return sum(weight != 0 for weight in self.weights)

    @property
    def key(self) -> str:
        return hashlib.sha256(f"{self.text}|{self.k}".encode()).hexdigest()[:16]

    # The grammar's own checks (nonnegative, highest at the perfect fragment), so a proposal can
    # always be written to SEARCH_SCORE_FORMULA.
    def valid(self) -> bool:
        if not any(self.weights):
            return False
        try:
            compile_search_formula(self.text, self.k)
        except ValueError:
            return False
        return True


@dataclass(frozen=True)
class Query:
    """One labelled query's candidates: signals (N, 5) in the order of TERMS, sorted by chunk id
    (the tie order of the search), the relevant ones and how many fragments the labels name."""

    signals: np.ndarray
    relevant: np.ndarray
    relevant_total: int
    has_condition: bool


@dataclass(frozen=True)
class ReportLog:
    """The citation log of one report: its candidates' signals, which the model got and which it
    cited, and the admin's rating and comment categories (None, empty without a rating)."""

    signals: np.ndarray
    sent: np.ndarray
    cited: np.ndarray
    rating: int | None = None
    categories: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Figures:
    """Mean nDCG@10 over all queries, over those with a condition and over those without."""

    total: float
    with_condition: float
    without_condition: float


@dataclass(frozen=True)
class FeedbackFigures:
    """How high the reports' cited fragments rank, how many weak negatives still rank high, and
    how many reports counted. `value` is what a formula is compared by."""

    positive: float
    negative: float
    reports: int

    @property
    def value(self) -> float:
        return self.positive - self.negative


@dataclass(frozen=True)
class Proposal:
    formula: Formula
    figures: Figures
    feedback: FeedbackFigures | None
    learned: bool


@dataclass(frozen=True)
class Outcome:
    current: Figures
    current_feedback: FeedbackFigures | None
    proposal: Proposal | None
    tried: int
    # Reports with a rating, those whose citations fed the feedback measure, the pairs the
    # learned weights were fitted on and the learned formula of each K (empty without enough data).
    reports_rated: int
    reports_counted: int
    pairs: int
    learned: Mapping[int, Formula] = field(default_factory=dict)


def _discounts(depth: int = NDCG_DEPTH) -> np.ndarray:
    return 1.0 / np.log2(np.arange(depth) + 2.0)


def _ideal(relevant_total: int, depth: int = NDCG_DEPTH) -> float:
    return float(_discounts(depth)[: min(depth, relevant_total)].sum())


# The signals of a search's results as a matrix in the order of TERMS, sorted by chunk id. A rank
# the search did not give (signal off, no match, below the minimum) is infinite; P1 and P2 are 0
# when the conditions signal was off.
def signals_from_results(results: Sequence[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
    ordered = sorted(results, key=lambda item: int(item["chunk_id"]))
    rows = np.empty((len(ordered), len(TERMS)), dtype=np.float64)
    for index, item in enumerate(ordered):
        rows[index] = (
            float(bool(item["condition_in_title"])),
            float(bool(item["condition_in_text"])),
            _rank(item["lexical_rank"]),
            _rank(item["semantic_rank"]),
            _rank(item["question_rank"]),
        )
    return rows, np.array([int(item["chunk_id"]) for item in ordered], dtype=np.int64)


def _rank(value: object) -> float:
    return math.inf if value is None else float(value)  # type: ignore[arg-type]


def contributions(signals: np.ndarray, k: int) -> np.ndarray:
    """P1, P2 and the three RRF terms (K+1)/(K+rank): 0 for an infinite rank."""
    result = np.empty_like(signals)
    result[:, :2] = signals[:, :2]
    result[:, 2:] = (k + 1.0) / (k + signals[:, 2:])
    return result


# --- Measuring a formula --------------------------------------------------------------------

ScoreFunction = Callable[[np.ndarray], np.ndarray]


def scorer(formula: Formula) -> ScoreFunction:
    weights = np.array(formula.weights)
    return lambda signals: contributions(signals, formula.k) @ weights


# Any formula the grammar accepts (the one in force), over the same signals.
def source_scorer(source: str, k: int) -> ScoreFunction:
    evaluate = compile_search_formula_arrays(source, k)

    def score(signals: np.ndarray) -> np.ndarray:
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.asarray(evaluate(*signals.T), dtype=np.float64)

    return score


# The indices of the best `depth` positive scores, best first, ties by index (the search's tie
# order is the chunk id, and the rows are sorted by it).
def top_order(column: np.ndarray, depth: int = NDCG_DEPTH) -> np.ndarray:
    count = column.size
    threshold = np.partition(column, count - depth)[count - depth] if count > depth else -math.inf
    pool = np.flatnonzero((column >= threshold) & (column > 0))
    return pool[np.argsort(-column[pool], kind="stable")][:depth]


# nDCG@10 (binary gains) of each column of `scores` (N, G) for one query: the fragments the labels
# name that the score put among the best ten, against the ideal ranking of all of them.
def ndcg_columns(scores: np.ndarray, query: Query, depth: int = NDCG_DEPTH) -> np.ndarray:
    count, columns = scores.shape
    ideal = _ideal(query.relevant_total, depth)
    result = np.zeros(columns)
    if ideal == 0 or count == 0:
        return result
    discount = _discounts(depth)
    gains = query.relevant.astype(np.float64)
    thresholds = (
        np.partition(scores, count - depth, axis=0)[count - depth]
        if count > depth
        else np.full(columns, -math.inf)
    )
    for column in range(columns):
        values = scores[:, column]
        pool = np.flatnonzero((values >= thresholds[column]) & (values > 0))
        order = pool[np.argsort(-values[pool], kind="stable")][:depth]
        result[column] = float(discount[: order.size] @ gains[order]) / ideal
    return result


def figures(per_query: np.ndarray, queries: Sequence[Query]) -> Figures:
    """Means of the per-query nDCG (columns of one formula) for all, with and without a condition."""
    values = np.asarray(per_query, dtype=np.float64)
    with_condition = np.array([query.has_condition for query in queries])

    def mean(mask: np.ndarray) -> float:
        return float(values[mask].mean()) if mask.any() else 0.0

    return Figures(
        mean(np.ones(len(queries), dtype=bool)), mean(with_condition), mean(~with_condition)
    )


def evaluate_source(source: str, k: int, queries: Sequence[Query]) -> Figures:
    score = source_scorer(source, k)
    per_query = np.array(
        [ndcg_columns(score(query.signals)[:, None], query)[0] for query in queries]
    )
    return figures(per_query, queries)


# The reports whose rating and citations can judge a formula: how a formula ranks the fragments
# the good reports cited (nDCG@10 among the report's candidates, weighted by how good the report
# was) and how many of the weak negatives it still puts among the best ten.
def feedback_figures(logs: Sequence[ReportLog], score: ScoreFunction) -> FeedbackFigures:
    discount = _discounts()
    positive = positive_weight = negative = negative_weight = 0.0
    counted = 0
    for log in logs:
        if log.rating is None or not log.cited.any():
            continue
        cited = int(log.cited.sum())
        if log.rating >= POSITIVE_MIN_SCORE:
            weight = (log.rating - (POSITIVE_MIN_SCORE - 1)) / (11 - POSITIVE_MIN_SCORE)
            order = top_order(score(log.signals))
            gain = float(discount[: order.size] @ log.cited[order].astype(np.float64))
            positive += weight * gain / _ideal(cited)
            positive_weight += weight
        elif log.rating <= NEGATIVE_MAX_SCORE and NEGATIVE_CATEGORY in log.categories:
            weight = (NEGATIVE_MAX_SCORE + 1 - log.rating) / (NEGATIVE_MAX_SCORE + 1)
            order = top_order(score(log.signals))
            negative += weight * float(log.cited[order].sum()) / min(NDCG_DEPTH, cited)
            negative_weight += weight
        else:
            continue
        counted += 1
    return FeedbackFigures(
        positive / positive_weight if positive_weight else 0.0,
        negative / negative_weight if negative_weight else 0.0,
        counted,
    )


# --- The candidates --------------------------------------------------------------------------


# Every weight vector of the grid, one per direction (a formula times a constant ranks alike), the
# simplest representative: whole numbers first, then the smallest. Without the questions signal Q
# has no weight.
def grid_weights(questions: bool) -> list[tuple[float, ...]]:
    best: dict[tuple[float, ...], tuple[tuple[int, float], tuple[float, ...]]] = {}
    for weights in itertools.product(WEIGHT_GRID, repeat=len(TERMS)):
        if not any(weights) or (not questions and weights[4] != 0):
            continue
        top = max(weights)
        direction = tuple(round(weight / top, 6) for weight in weights)
        fractional = sum(weight != int(weight) for weight in weights)
        rank = (fractional, top)
        if direction not in best or rank < best[direction][0]:
            best[direction] = (rank, weights)
    return sorted(weights for _, weights in best.values())


def _formula(weights: Sequence[float], k: int) -> Formula:
    a, b, c, d, e = weights
    return Formula((a, b, c, d, e), k)


# The pairs of a report: each fragment the report cited against each one its model got and left
# out, as the difference of their contributions. Each report weighs the same however many pairs it
# has, and a report is weighed by its rating.
def _pairs(logs: Sequence[ReportLog], k: int) -> tuple[np.ndarray, np.ndarray, int]:
    differences: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    reports = 0
    for log in logs:
        if log.rating is not None and log.rating <= NEGATIVE_MAX_SCORE:
            continue
        cited = np.flatnonzero(log.cited)
        left_out = np.flatnonzero(log.sent & ~log.cited)
        if cited.size == 0 or left_out.size == 0:
            continue
        features = contributions(log.signals, k)
        diff = (features[cited][:, None, :] - features[left_out][None, :, :]).reshape(
            -1, len(TERMS)
        )
        if diff.shape[0] > MAX_PAIRS_PER_REPORT:
            step = math.ceil(diff.shape[0] / MAX_PAIRS_PER_REPORT)
            diff = diff[::step]
        trust = (
            RATED_WEIGHT
            if log.rating is not None and log.rating >= POSITIVE_MIN_SCORE
            else UNRATED_WEIGHT
        )
        differences.append(diff)
        weights.append(np.full(diff.shape[0], trust / diff.shape[0]))
        reports += 1
    if not differences:
        return np.empty((0, len(TERMS))), np.empty(0), 0
    return np.vstack(differences), np.concatenate(weights), reports


# Logistic regression on pairs, P(a above b) = sigmoid(w . (a - b)), weights kept nonnegative (the
# grammar needs it) by projected, accelerated gradient steps. Returns None when no weight is
# positive.
def fit_pairs(differences: np.ndarray, weights: np.ndarray) -> np.ndarray | None:
    if differences.shape[0] == 0:
        return None
    total = float(weights.sum())
    norm = float((differences * differences).sum(axis=1).max())
    step = 1.0 / (0.25 * norm * total + 2 * RIDGE * total + 1e-12)
    current = np.zeros(differences.shape[1])
    previous = current.copy()
    for iteration in range(FIT_ITERATIONS):
        lookahead = current + (iteration / (iteration + 3.0)) * (current - previous)
        margins = differences @ lookahead
        gradient = -(
            differences * (weights / (1.0 + np.exp(np.clip(margins, -50, 50))))[:, None]
        ).sum(axis=0)
        gradient += 2 * RIDGE * total * lookahead
        previous = current
        current = np.maximum(0.0, lookahead - step * gradient)
    return current if current.max() > 0 else None


# The fitted weights as a formula: scaled so the largest is LEARNED_MAX_WEIGHT and rounded to
# halves (plan 8.5, step 3); None when nothing is left or the grammar refuses it.
def learned_formula(logs: Sequence[ReportLog], k: int) -> tuple[Formula | None, int]:
    differences, weights, reports = _pairs(logs, k)
    if reports < MIN_REPORTS:
        return None, differences.shape[0]
    fitted = fit_pairs(differences, weights)
    if fitted is None:
        return None, differences.shape[0]
    scaled = np.round(fitted / fitted.max() * LEARNED_MAX_WEIGHT / LEARNED_STEP) * LEARNED_STEP
    formula = _formula([float(value) for value in scaled], k)
    return (formula if formula.valid() else None), differences.shape[0]


# --- The search ------------------------------------------------------------------------------


def _passes(candidate: Figures, current: Figures, queries: Sequence[Query]) -> bool:
    if candidate.total < current.total + MIN_GAIN - 1e-12:
        return False
    if any(query.has_condition for query in queries) and (
        candidate.with_condition < current.with_condition - MAX_SUBGROUP_LOSS
    ):
        return False
    return not (
        any(not query.has_condition for query in queries)
        and candidate.without_condition < current.without_condition - MAX_SUBGROUP_LOSS
    )


# The best formula that is better than the one in force, or none. `progress(done, total)` is told
# after each (K, query) step and `check()` may raise to stop the search (the build's stop file).
def search_formula(
    queries: Sequence[Query],
    current_source: str,
    current_k: int,
    logs: Sequence[ReportLog],
    *,
    questions: bool,
    progress: Callable[[int, int], None] | None = None,
    check: Callable[[], None] | None = None,
    block: int = 256,
) -> Outcome:
    current = evaluate_source(current_source, current_k, queries)
    rated = [log for log in logs if log.rating is not None]
    usable = len(rated) >= MIN_REPORTS
    current_feedback = (
        feedback_figures(rated, source_scorer(current_source, current_k)) if usable else None
    )
    if current_feedback is not None and current_feedback.reports == 0:
        current_feedback = None
    grid = grid_weights(questions)
    candidates: list[tuple[Formula, bool]] = []
    learned: dict[int, Formula] = {}
    pairs = 0
    for k in K_GRID:
        formulas = [(_formula(weights, k), False) for weights in grid]
        found, pairs_k = learned_formula(logs, k)
        pairs = max(pairs, pairs_k)
        if found is not None and (questions or found.weights[4] == 0):
            learned[k] = found
            if all(found.weights != formula.weights for formula, _ in formulas):
                formulas.append((found, True))
            else:
                formulas = [
                    (formula, formula.weights == found.weights or flag)
                    for formula, flag in formulas
                ]
        candidates.extend(formulas)
    steps = len(K_GRID) * len(queries)
    done = 0
    totals = np.zeros((len(queries), len(candidates)))
    for k in K_GRID:
        indices = [index for index, (formula, _) in enumerate(candidates) if formula.k == k]
        matrix = np.array([candidates[index][0].weights for index in indices]).T
        for position, query in enumerate(queries):
            if check is not None:
                check()
            features = contributions(query.signals, k)
            scores = features @ matrix
            for start in range(0, len(indices), block):
                part = slice(start, start + block)
                totals[position, indices[part]] = ndcg_columns(scores[:, part], query)
            done += 1
            if progress is not None:
                progress(done, steps)
    per_candidate = [figures(totals[:, index], queries) for index in range(len(candidates))]
    order = sorted(
        (index for index, item in enumerate(per_candidate) if _passes(item, current, queries)),
        key=lambda index: (
            -per_candidate[index].total,
            candidates[index][0].terms,
            candidates[index][0].text,
            candidates[index][0].k,
        ),
    )
    proposal: Proposal | None = None
    for index in order[:FEEDBACK_CHECKED]:
        formula, from_logs = candidates[index]
        feedback = (
            feedback_figures(rated, scorer(formula)) if current_feedback is not None else None
        )
        if (
            feedback is not None
            and current_feedback is not None
            and feedback.value < current_feedback.value - 1e-9
        ):
            continue
        proposal = Proposal(formula, per_candidate[index], feedback, from_logs)
        break
    return Outcome(
        current,
        current_feedback,
        proposal,
        len(candidates),
        len(rated),
        current_feedback.reports if current_feedback is not None else 0,
        pairs,
        learned,
    )


# --- The admin's comments --------------------------------------------------------------------


def comment_prompt() -> str:
    return COMMENT_PROMPT_PATH.read_text(encoding="utf-8").strip()


def comment_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "categories": {
                "type": "array",
                "items": {"type": "string", "enum": list(COMMENT_CATEGORIES)},
                "maxItems": len(COMMENT_CATEGORIES),
            }
        },
        "required": ["categories"],
        "additionalProperties": False,
    }


# The categories of a model's answer, in the fixed order; None when it is not the schema's JSON.
# A comment with text that matched no category is "other", never silently uncategorised.
def parse_categories(content: str) -> tuple[str, ...] | None:
    try:
        data = json.loads(content)
    except ValueError:
        return None
    items = data.get("categories") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    chosen = {item for item in items if isinstance(item, str)} & set(COMMENT_CATEGORIES)
    return tuple(name for name in COMMENT_CATEGORIES if name in chosen) or ("other",)
