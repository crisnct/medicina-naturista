"""The rules of level 5, mined from the level-3 graph (plan 5.2, D16): `helps(X, C) <= property(X, B)`.

Pure functions; no model and no database. A rule says that the products with a property or a
constituent B are, far more often than the products in general, said to help with a condition C
(`helps`); no rule says that products are unsafe (all ten judged were false, review N7). It is
counted, never guessed: in products, in distinct documents (a single book's list is not a rule) and
by its lift over the base rate of C (a condition every book names is not a rule either). The text
of a rule is written by the code. The hidden-pairs evaluation ("one source left out", plan 6.2)
measures whether the rules mined without a book find the uses only that book states. scipy is
imported where it is used: the web process imports this module (for the level's hash) and has no
scipy.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from backend.ai.knowledge_relations import BODY_RELATIONS, POSITIVE_RELATIONS

if TYPE_CHECKING:
    from scipy import sparse

# The relations an edge of the graph stands for in a rule.
# What a conclusion may name: a use names a condition.
TARGET_KINDS: Mapping[str, frozenset[str]] = {"helps": frozenset({"condition"})}
# What a body may be: a property or a constituent whose name does not start with a form of
# preparation or a part of the plant ("tinctura cardiotonica", "frunze"): those say how a product is
# taken, not what it has, and gave rules such as "the products that contain a mixture help with
# Bronsita". The forms link anything to anything in level 6 too (knowledge_lbd.EMPTY_LINK_TERMS).
BODY_KINDS = frozenset({"property", "constituent"})
PREPARATION_FORMS = frozenset(
    {
        "alifie",
        "amestec",
        "apa",
        "ceai",
        "ceaiul",
        "ceaiuri",
        "combinatie",
        "decoct",
        "extract",
        "formula",
        "infuzie",
        "macerat",
        "preparat",
        "pulbere",
        "reteta",
        "sirop",
        "tinctura",
        "tonicul",
        "unguent",
    }
)
PLANT_PARTS = frozenset({"flori", "fructe", "frunze", "radacina", "scoarta", "seminte"})
# The thresholds of a rule (plan 5.2, from the probe of A.10.1).
MIN_PRODUCTS = 5
MIN_DOCUMENTS = 5
MIN_LIFT = 3.0
# The false discovery rate of the rules (Benjamini-Hochberg over every body and conclusion with a
# product in common, review D11): "5 of 300" with a rare conclusion passes the lift by chance.
FDR_Q = 0.05
# The z of the 95% Wilson interval the rules are ranked by.
WILSON_Z = 1.96
# Bumped when the meaning of a rule changes, so the published level 5 shows as outdated. 2: the
# bodies' kinds and forms, the order by the lower bound of the confidence (plan 2026-12-12). 3: the
# warnings come from the facts, about typed names too (plan 2026-12-14). 4: the distinct documents
# are counted on the conclusion's side only (review P19). 5: no `unsafe` rules (review N7). 6: the
# false discovery rate (FDR_Q, review D11).
RULES_VERSION = 6
# The hidden-pairs evaluation: the top of the ranked predictions, the books left out (each alone
# supports at least this many uses), the share of the uses with several books hidden at random.
TOP_K = 200
HOLDOUT_MIN_PAIRS = 20
HOLDOUT_SHARE = 0.10
HOLDOUT_SEED = 20261201


@dataclass(frozen=True)
class RuleEdge:
    """An edge of the level-3 graph, or a warning of its facts, as the rules read it
    (KnowledgeRepository.product_edges): from a product, without conflict."""

    product: str
    relation: str
    target: str
    documents: frozenset[str]
    fact_id: int


@dataclass(frozen=True)
class Rule:
    conclusion: str
    body_relation: str
    body: str
    target: str
    # The products with the body and the conclusion (the rule's instances), sorted.
    products: tuple[str, ...]
    # The products with the body.
    body_products: int
    documents: int
    confidence: float
    # The lower bound of the confidence's 95% Wilson interval: what the rules are ranked by, since
    # 5 of 6 products say less than 40 of 60.
    confidence_low: float
    lift: float
    # AMIE's PCA confidence: only the products with some conclusion of this kind count against.
    pca_confidence: float
    # The products with the body and without the conclusion: what the rule predicts.
    predicted: tuple[str, ...]
    # The level-3 facts of the instances (their body and conclusion edges).
    facts: tuple[int, ...] = field(default=(), compare=False)
    # The hypergeometric p-value of the instances: drawing the body's products at random from the
    # products with a body, the chance of at least as many with the conclusion.
    p_value: float = field(default=1.0, compare=False)

    @property
    def key(self) -> str:
        return f"{self.conclusion}|{self.body_relation}|{self.body}|{self.target}"


def conclusion_of(relation: str) -> str | None:
    return "helps" if relation in POSITIVE_RELATIONS else None


def _kind(key: str) -> str:
    return key.split(":", 1)[0]


def is_body(key: str) -> bool:
    kind, _, name = key.partition(":")
    first = name.split(" ", 1)[0]
    return kind in BODY_KINDS and first not in PREPARATION_FORMS and first not in PLANT_PARTS


def wilson_low(hits: int, total: int) -> float:
    if total <= 0:
        return 0.0
    share, square = hits / total, WILSON_Z**2
    spread = WILSON_Z * math.sqrt(share * (1 - share) / total + square / (4 * total**2))
    return max(0.0, (share + square / (2 * total) - spread) / (1 + square / total))


# Whether the books against an edge weigh at least as much as those for it (plan N3): one denied
# claim no longer takes out an edge that better sources support.
def contradicted(against: Any, weight: Any, against_weight: Any) -> bool:
    return bool(against) and float(against_weight or 0) >= float(weight or 0)


# The edges a rule can use: from a product, a body (is_body) or a conclusion to its target kinds,
# never an edge that its sources contradict (`contradicted`).
def rule_edges(rows: Iterable[Sequence[Any]]) -> list[RuleEdge]:
    found: list[RuleEdge] = []
    for src, relation, dst, documents, fact_id, support, against, weight, against_weight in rows:
        if _kind(src) != "herb" or not support or fact_id is None or not documents:
            continue
        if contradicted(against, weight, against_weight):
            continue
        conclusion = conclusion_of(relation)
        if relation in BODY_RELATIONS:
            if not is_body(dst):
                continue
        elif conclusion is None or _kind(dst) not in TARGET_KINDS[conclusion]:
            continue
        found.append(RuleEdge(src, relation, dst, frozenset(documents), int(fact_id)))
    return found


@dataclass
class _Side:
    """One side of the rules (bodies or conclusions): its columns and, per cell, the documents
    and facts."""

    columns: dict[tuple[str, str], int] = field(default_factory=dict)
    cells: dict[tuple[int, int], tuple[set[str], set[int]]] = field(default_factory=dict)

    def add(self, row: int, column: tuple[str, str], edge: RuleEdge) -> None:
        index = self.columns.setdefault(column, len(self.columns))
        documents, facts = self.cells.setdefault((row, index), (set(), set()))
        documents |= edge.documents
        facts.add(edge.fact_id)

    def matrix(self, rows: int) -> sparse.csc_matrix:
        from scipy import sparse

        if not self.cells:
            return sparse.csc_matrix((rows, 0), dtype=np.int32)
        keys = list(self.cells)
        return sparse.csc_matrix(
            (
                np.ones(len(keys), dtype=np.int32),
                ([row for row, _ in keys], [column for _, column in keys]),
            ),
            shape=(rows, len(self.columns)),
        )


# The rows of each column, read from the matrix's own arrays: slicing a column at a time was most of
# the hidden-pairs evaluation, which mines the rules once per book.
def _column_rows(matrix: sparse.csc_matrix) -> list[set[int]]:
    return [set(rows.tolist()) for rows in np.split(matrix.indices, matrix.indptr[1:-1])]


# Every rule over the thresholds, the surest first (the lower bound of the confidence, then
# products, then the key).
def mine_rules(edges: Sequence[RuleEdge]) -> list[Rule]:
    products: dict[str, int] = {}
    bodies, heads = _Side(), _Side()
    for edge in edges:
        row = products.setdefault(edge.product, len(products))
        conclusion = conclusion_of(edge.relation)
        if edge.relation in BODY_RELATIONS:
            bodies.add(row, (edge.relation, edge.target), edge)
        elif conclusion is not None:
            heads.add(row, (conclusion, edge.target), edge)
    if not bodies.columns or not heads.columns:
        return []
    names = list(products)
    body_matrix = bodies.matrix(len(names))
    head_matrix = heads.matrix(len(names))
    # The base rate of a conclusion is counted over the products that have some body at all.
    universe = np.asarray(body_matrix.sum(axis=1)).ravel() > 0
    universe_size = int(universe.sum())
    head_size = np.asarray(head_matrix[universe].sum(axis=0)).ravel()
    head_base = head_size / max(universe_size, 1)
    body_size = np.asarray(body_matrix.sum(axis=0)).ravel()
    head_columns = list(heads.columns)
    kind_rows = {
        kind: np.asarray(
            head_matrix[
                :, [index for (conclusion, _), index in heads.columns.items() if conclusion == kind]
            ].sum(axis=1)
        ).ravel()
        > 0
        for kind in TARGET_KINDS
    }
    pca_size = {
        kind: np.asarray(body_matrix.T @ rows.astype(np.int32)).ravel()
        for kind, rows in kind_rows.items()
    }
    support = (body_matrix.T @ head_matrix).tocoo()
    body_columns = list(bodies.columns)
    body_rows, head_rows = _column_rows(body_matrix), _column_rows(head_matrix)
    rules: list[Rule] = []
    # Per rule, the products with its conclusion among those with a body: its p-value's draws.
    head_counts: list[int] = []
    # The products and lift thresholds over the whole matrix at once: the loop below then sees only
    # the pairs that pass them, not every pair with a product in common (review X11).
    confidences = support.data / body_size[support.row]
    bases = head_base[support.col]
    lifts = np.divide(confidences, bases, out=np.zeros_like(confidences), where=bases > 0)
    passing = (support.data >= MIN_PRODUCTS) & (lifts >= MIN_LIFT)
    for body_index, head_index, count, confidence, lift in zip(
        support.row[passing],
        support.col[passing],
        support.data[passing],
        confidences[passing],
        lifts[passing],
        strict=True,
    ):
        common = body_rows[body_index] & head_rows[head_index]
        # Counted on the conclusion's side only: five products one book says help with C are a
        # single book's list, whatever documents name their property (review P19).
        documents: set[str] = set()
        facts: set[int] = set()
        for row in common:
            for side, index in ((bodies, body_index), (heads, head_index)):
                cell_documents, cell_facts = side.cells[(row, index)]
                if side is heads:
                    documents |= cell_documents
                facts |= cell_facts
        if len(documents) < MIN_DOCUMENTS:
            continue
        body_relation, body = body_columns[body_index]
        conclusion, target = head_columns[head_index]
        denominator = pca_size[conclusion][body_index]
        rules.append(
            Rule(
                conclusion,
                body_relation,
                body,
                target,
                tuple(sorted(names[row] for row in common)),
                int(body_size[body_index]),
                len(documents),
                round(float(confidence), 4),
                round(wilson_low(int(count), int(body_size[body_index])), 4),
                round(float(lift), 3),
                round(float(count / denominator), 4) if denominator else 0.0,
                tuple(sorted(names[row] for row in body_rows[body_index] - common)),
                tuple(sorted(facts)),
            )
        )
        head_counts.append(int(head_size[head_index]))
    rules = significant(rules, head_counts, universe_size, int(support.nnz))
    rules.sort(key=lambda rule: (-rule.confidence_low, -len(rule.products), rule.key))
    return rules


# The rules that stay under the false discovery rate (Benjamini-Hochberg), each with its p-value:
# `tests` counts every body and conclusion with a product in common. A pair under the other
# thresholds is a test never kept, which only makes the cut stricter.
def significant(
    rules: Sequence[Rule], head_counts: Sequence[int], universe: int, tests: int
) -> list[Rule]:
    if not rules:
        return []
    from scipy.stats import hypergeom

    p_values = hypergeom.sf(
        [len(rule.products) - 1 for rule in rules],
        universe,
        head_counts,
        [rule.body_products for rule in rules],
    )
    ranked = sorted(
        (
            replace(rule, p_value=float(p_value))
            for rule, p_value in zip(rules, p_values, strict=True)
        ),
        key=lambda rule: (rule.p_value, rule.key),
    )
    kept = max(
        (rank for rank, rule in enumerate(ranked, start=1) if rule.p_value <= FDR_Q * rank / tests),
        default=0,
    )
    return ranked[:kept]


# The (body, condition) uses the graph itself states, from a property or a constituent and without
# conflict: a rule that concludes one only repeats it (trivial, review D11).
def stated_uses(rows: Iterable[Sequence[Any]]) -> set[tuple[str, str]]:
    return {
        (src, dst)
        for src, relation, dst, _, _, support, against, weight, against_weight in rows
        if relation in POSITIVE_RELATIONS
        and _kind(src) in BODY_KINDS
        and support
        and not contradicted(against, weight, against_weight)
    }


# The (product, condition) uses the `helps` rules predict, each scored by the surest rule that
# predicts it, best first.
def ranked_predictions(rules: Iterable[Rule]) -> list[tuple[str, str]]:
    scores: dict[tuple[str, str], tuple[float, int]] = {}
    for rule in rules:
        if rule.conclusion != "helps":
            continue
        for product in rule.predicted:
            pair = (product, rule.target)
            score = (rule.confidence_low, len(rule.products))
            if score > scores.get(pair, (0.0, 0)):
                scores[pair] = score
    return sorted(scores, key=lambda pair: (-scores[pair][0], -scores[pair][1], pair))


@dataclass(frozen=True)
class Holdout:
    """One hidden set: the uses hidden, those in the TOP_K predictions, those any rule predicts
    (touched), those the popularity baseline puts in its TOP_K and the rate a random ranking would
    find at TOP_K."""

    name: str
    hidden: int
    found: int
    random: float
    touched: int = 0
    popular: int = 0


# The popularity baseline (preferential attachment, review D11): the unknown pairs of a product with
# a body and a condition, by the product's known uses times the condition's known products, the
# first TOP_K (ties by name).
def _popular(
    products: Iterable[str], conditions: Iterable[str], known: set[tuple[str, str]]
) -> set[tuple[str, str]]:
    rows, columns = sorted(products), sorted(conditions)
    uses = Counter(product for product, _ in known)
    named = Counter(condition for _, condition in known)
    scores = np.outer(
        np.array([uses[row] for row in rows], dtype=np.float64),
        np.array([named[column] for column in columns], dtype=np.float64),
    )
    row_at = {row: index for index, row in enumerate(rows)}
    column_at = {column: index for index, column in enumerate(columns)}
    for product, condition in known:
        if product in row_at and condition in column_at:
            scores[row_at[product], column_at[condition]] = -1.0
    best = np.argsort(-scores, axis=None, kind="stable")[:TOP_K]
    return {
        (rows[index // len(columns)], columns[index % len(columns)])
        for index in best.tolist()
        if scores.flat[index] >= 0
    }


def _evaluate(name: str, edges: Sequence[RuleEdge], hidden: set[tuple[str, str]]) -> Holdout:
    ranked = ranked_predictions(mine_rules(edges))
    known = {(edge.product, edge.target) for edge in edges if edge.relation in POSITIVE_RELATIONS}
    products = {edge.product for edge in edges if edge.relation in BODY_RELATIONS}
    conditions = {target for _, target in known} | {target for _, target in hidden}
    pool = len(products) * len(conditions) - len(known)
    return Holdout(
        name,
        len(hidden),
        len(hidden & set(ranked[:TOP_K])),
        min(1.0, TOP_K / pool) if pool else 0.0,
        len(hidden & set(ranked)),
        len(hidden & _popular(products, conditions, known)),
    )


def _uses(edges: Iterable[RuleEdge]) -> dict[tuple[str, str], set[str]]:
    uses: dict[tuple[str, str], set[str]] = {}
    for edge in edges:
        if edge.relation in POSITIVE_RELATIONS:
            uses.setdefault((edge.product, edge.target), set()).update(edge.documents)
    return uses


# Recall@TOP_K of the `helps` predictions on hidden uses (plan 6.2): every book that alone supports
# at least HOLDOUT_MIN_PAIRS uses is left out in turn (its documents leave every edge; an edge left
# without documents leaves the graph) and its own uses are looked for in the rules mined from the
# rest; then HOLDOUT_SHARE of the uses with several books are removed at random. The random rate
# is what a random ranking of the unknown (product, condition) pairs would find; the popularity
# baseline, a harder one, ranks them by how known their product and condition are. The macro recall
# weighs every book alike: the pooled recall follows the large books (review D11).
def holdout_recall(edges: Sequence[RuleEdge]) -> dict[str, Any]:
    uses = _uses(edges)
    alone: dict[str, set[tuple[str, str]]] = {}
    for pair, documents in uses.items():
        if len(documents) == 1:
            alone.setdefault(next(iter(documents)), set()).add(pair)
    results: list[Holdout] = []
    for document in sorted(alone):
        hidden = alone[document]
        if len(hidden) < HOLDOUT_MIN_PAIRS:
            continue
        rest = [
            RuleEdge(edge.product, edge.relation, edge.target, edge.documents - {document}, 0)
            for edge in edges
            if edge.documents - {document}
        ]
        results.append(_evaluate(document, rest, hidden))
    shared = sorted(pair for pair, documents in uses.items() if len(documents) > 1)
    chosen = set(random.Random(HOLDOUT_SEED).sample(shared, int(len(shared) * HOLDOUT_SHARE)))
    shared_result = (
        _evaluate(
            "shared",
            [
                edge
                for edge in edges
                if not (
                    edge.relation in POSITIVE_RELATIONS and (edge.product, edge.target) in chosen
                )
            ],
            chosen,
        )
        if chosen
        else None
    )
    hidden_total = sum(result.hidden for result in results)
    found_total = sum(result.found for result in results)
    popular_total = sum(result.popular for result in results)
    summary: dict[str, Any] = {
        "top_k": TOP_K,
        "books": len(results),
        "books_hidden": hidden_total,
        "books_found": found_total,
        "books_recall": round(found_total / hidden_total, 4) if hidden_total else None,
        "books_recall_macro": (
            round(sum(result.found / result.hidden for result in results) / len(results), 4)
            if results
            else None
        ),
        "books_touched": sum(result.touched for result in results),
        "books_popular": round(popular_total / hidden_total, 4) if hidden_total else None,
        "books_precision": (round(found_total / (TOP_K * len(results)), 4) if results else None),
        # The books weighted by their hidden uses, like the recall.
        "books_random": (
            round(sum(result.random * result.hidden for result in results) / hidden_total, 4)
            if hidden_total
            else None
        ),
        "per_book": [
            {
                "document": result.name,
                "hidden": result.hidden,
                "found": result.found,
                "touched": result.touched,
                "popular": result.popular,
                "random": round(result.random, 4),
            }
            for result in results
        ],
    }
    if shared_result is not None:
        summary |= {
            "shared_hidden": shared_result.hidden,
            "shared_found": shared_result.found,
            "shared_recall": round(shared_result.found / shared_result.hidden, 4),
            "shared_random": round(shared_result.random, 4),
            "shared_touched": shared_result.touched,
            "shared_popular": round(shared_result.popular / shared_result.hidden, 4),
            "shared_precision": round(shared_result.found / TOP_K, 4),
        }
    return summary
