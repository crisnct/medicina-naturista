"""Literature-based discovery for the links (plan 6.2, D14): the A-B-C paths of the facts' graph.

Pure functions; no model and no database. A candidate is a product A and a condition C that no
fact joins and no index window names together (the novelty filter), reached through
link terms B by one of the closed patterns (P property, K constituent, S symptom, M mechanism: the
same effect on a process or a microbe, N analog, W safety) or predicted by the themes' rules (R, RW); a gap (G) is a condition whose
documented terms no product linked to it has. Every measure is counted at once over the products x conditions
matrix with sparse products, so a whole graph scores in seconds. scipy is imported where it is
used, as in knowledge_rules.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import (
    UNLINKED_KINDS,
    body_pattern,
    document_trust,
    is_unlinked,
)
from backend.ai.knowledge_facts import split_windows
from backend.ai.knowledge_link_validation import MIN_SHORT_FORM, TokenIndex, normalized
from backend.ai.knowledge_relations import POSITIVE_RELATIONS, SAFETY_RELATIONS
from backend.ai.knowledge_rules import (
    PREPARATION_FORMS,
    Rule,
    contradicted,
    mine_rules,
    rule_edges,
)
from backend.ai.knowledge_text import MIN_WORD_LETTERS, PREFIX_LETTERS, root_key

if TYPE_CHECKING:
    from scipy import sparse

    from backend.ai.knowledge_repository import Fragment

Pair = tuple[str, str]

# The properties that harm: never the link term of a chain, of a rule or of an analogy's wording,
# and never a term an analogy or the KGE space may learn from. Shared with a product that helps,
# they read as a reason to use a dangerous plant ("Cucuta ar putea ajuta la Amigdalita deoarece
# plantele toxice ...", run 148; the user's decision of 2026-12-14). The facts no longer make these,
# nor `citotoxic`, `narcotic` and `emetic`, property edges (plan 2026-12-15, N2); the list still
# guards facts published before that.
HARMFUL_TERMS = frozenset(
    (
        "abortiv",
        "alergeni",
        "cancerigen",
        "deprimant cardiaca",
        "fotosensibilizant",
        "genotoxica",
        "hepatotoxica",
        "iritant",
        "otravitoare",
        "toxic",
    )
)
# Matched by root, so the gender and the number of the vocabulary's own wording ("hepatotoxic",
# "otravitor", "alergen") do not let a term through (plan 2026-12-15, P21).
HARMFUL_ROOTS = frozenset(root_key(name) for name in HARMFUL_TERMS)


# Whether a node is one of the harmful properties, whatever its kind and its wording.
def harmful(key: str) -> bool:
    return root_key(key.split(":", 1)[-1]) in HARMFUL_ROOTS


# The scopes ranked for hypotheses (`helps`); `all` is P, K, S, N and M together, R the predictions
# of the themes' rules. The precaution scopes W and RW were removed with the negative output of
# the levels built from the corpus (plan 2026-12-15, N8).
LINK_PATTERNS = ("P", "K", "S", "N", "M")
HYPOTHESIS_SCOPES = (*LINK_PATTERNS, "R", "all")
SCOPES = HYPOTHESIS_SCOPES
PATH_MEASURES = ("ltc", "amw", "adamic_adar", "profile_cosine", "dossier_cosine", "context")
MEASURES = PATH_MEASURES + ("rule_lift",)
# The rules' scopes have no link terms of their own: their `ltc` counts the rules.
RULE_MEASURES = ("rule_lift", "ltc", "profile_cosine", "dossier_cosine", "context")
# The dossier vectors are embedded from all the dossiers, the hidden sources included, so their
# figures on hidden pairs are optimistic and they never win the evaluation.
LEAKY_MEASURES = frozenset({"dossier_cosine"})
# The measure each scope is ranked by: the winner of the hidden-sources evaluation on Romanian
# (plan 6.2; scripts.evaluate_lbd on facts run 29, 2026-12-01, both hidden sets together).
# `all`, the ranking of the links, is the learned link prediction (KGE, knowledge_kge) by the
# admin's choice (2026-12-07, D21), in place of Adamic-Adar: on facts run 52 it found 64 hidden pairs
# at 200 on validation against 45, 17 against 16 on the books and 21 against 16 on the shared pairs,
# and 19 of its 30 best discoveries were useful against 12. Its matrix is not computed here (a
# training on the GPU): the links run adds it as the measure `kge` of `all` (with_kge), and the
# hidden-sources evaluation of a run measures the path measures only (scripts.evaluate_lbd --kge
# trains on every hidden set).
KGE_MEASURE = "kge"
RANKING_MEASURES: Mapping[str, str] = {
    "P": "ltc",
    "K": "ltc",
    "S": "profile_cosine",
    "N": "profile_cosine",
    # Not measured yet: the links counted, as the other two patterns through a shared term.
    "M": "ltc",
    "R": "context",
    "all": KGE_MEASURE,
}
# Terms that link anything to anything (plan 6.2; the path measures weigh the rest down), and the
# forms of preparation ("tinctura"), normalized.
EMPTY_LINK_TERMS = PREPARATION_FORMS | {
    "sanatate",
    "organism",
    "corp",
    "boala",
    "boli",
    "afectiuni",
}
# An edge's weight is the trust of its distinct documents (Surse sigure 1.0, partial 0.6, unknown
# 0.3), rounded to halves and capped: the sum of minimum weights (AMW) is then a handful of sparse
# products, one per level.
WEIGHT_STEP = 0.5
MAX_WEIGHT = 5.0
# Pattern N: the analogs of a product, by the cosine of their property and constituent profiles,
# with at least two shared terms (one shared term is a single property, not an analogy). At 0.5
# run 29 had 26 analogs and N reached 2 hidden pairs; at 0.35, 492 analogs and 38.
MIN_ANALOG_COSINE = 0.35
MIN_ANALOG_SHARED = 2
ANALOGS = 10
ANALOG_STEP = 0.1
# Pattern G: a condition with at least GAP_MIN_TERMS documented terms, of which the GAP_TERMS
# strongest are its main ones.
GAP_MIN_TERMS = 3
GAP_TERMS = 5
# Only a property or a constituent is a documented term of a gap: the unlinked `term:` nodes are
# foods and fragments of phrases ("galben", "carne de pui"; plan 2026-12-12, L).
GAP_KINDS = frozenset({"property", "constituent"})
# The relations of pattern M: what a product does to a process or to a microbe. `acts_on` says no
# direction and links every product of an organ to every condition of it, so it is never one (A7).
EFFECT_RELATIONS = frozenset({"stimulates", "inhibits", "acts_against"})
SYMPTOM_OF, FORM_OF = "symptom_of", "form_of"
RAISES, LOWERS = "raises", "lowers"
# The use that moves a process the other way than the condition does (plan 2026-12-15, D8): a chain
# of a candidate the other patterns find, with the direction `acts_on` never had (see pattern_parts).
OPPOSITE_MOVES: Mapping[str, str] = {"inhibits": RAISES, "stimulates": LOWERS}
# The paths shown for one candidate, strongest first.
MAX_PATHS = 8


def _kind(key: str) -> str:
    return key.split(":", 1)[0]


def _empty(key: str) -> bool:
    return is_unlinked(key) and key.split(":", 1)[1] in EMPTY_LINK_TERMS


def _level(weight: float) -> float:
    return min(MAX_WEIGHT, max(WEIGHT_STEP, round(weight / WEIGHT_STEP) * WEIGHT_STEP))


CORPUS, MODEL = "corpus", "model"
# The weight of a model edge is MODEL_ANSWER_WEIGHT per answer that named it, in the steps of
# WEIGHT_STEP, at most 1.0 (plan 2026-12-18, M1). The substances ask once now (the user, 2026-12-18), so
# its one answer weighs 1.0, as "2 of 2" did; a run made with two answers weighs the same. An edge
# the books state weighs up to MAX_WEIGHT, so a model edge never beats one the books support.
MODEL_ANSWER_WEIGHT = 1.0


@dataclass(frozen=True)
class LbdEdge:
    """An edge of the facts' graph without conflict, with the documents of its fact. A `model`
    edge is the product's composition as the substances' model gave it (plan 2026-12-18): it has no fact
    and no document, `answers` (1 or 2) counts the answers that named it, and it is no evidence."""

    src: str
    relation: str
    dst: str
    documents: frozenset[str]
    fact_id: int
    origin: str = CORPUS
    answers: int = 0

    @property
    def weight(self) -> float:
        if self.origin == MODEL:
            return _level(min(1.0, MODEL_ANSWER_WEIGHT * self.answers))
        return _level(sum(document_trust(document) for document in self.documents))


# The edges a path may use: supported, not `contradicted`, between two nodes, no empty link term.
def lbd_edges(rows: Iterable[Sequence[Any]]) -> list[LbdEdge]:
    found: list[LbdEdge] = []
    for src, relation, dst, documents, fact_id, support, against, weight, against_weight in rows:
        if not support or fact_id is None or not documents or src == dst:
            continue
        if contradicted(against, weight, against_weight):
            continue
        if _empty(str(src)) or _empty(str(dst)):
            continue
        found.append(LbdEdge(str(src), str(relation), str(dst), frozenset(documents), int(fact_id)))
    return found


# The edges the substances wrote from their model's knowledge (src, relation, dst, answers), as model edges
# (plan 2026-12-18, E1): without the empty link terms, and without those the books already state
# between the same two nodes (M3: the fact with passages is the better proof and keeps its weight).
def model_edges(rows: Iterable[Sequence[Any]], corpus: Iterable[LbdEdge]) -> list[LbdEdge]:
    stated = {(edge.src, edge.relation, edge.dst) for edge in corpus}
    found: dict[tuple[str, str, str], LbdEdge] = {}
    for src, relation, dst, answers in rows:
        key = (str(src), str(relation), str(dst))
        if not answers or src == dst or key in stated or _empty(key[0]) or _empty(key[2]):
            continue
        count = int(answers)
        if key not in found or found[key].answers < count:
            found[key] = LbdEdge(*key, frozenset(), 0, MODEL, count)
    return sorted(found.values(), key=lambda edge: (edge.src, edge.relation, edge.dst))


# The `form_of` edges: from the names alone, with no fact or document (fact id 0), so they are never
# a link of a path nor evidence; the learned link prediction reads them.
def form_edges(rows: Iterable[Sequence[Any]]) -> list[LbdEdge]:
    return [
        LbdEdge(str(src), FORM_OF, str(dst), frozenset(), 0)
        for src, relation, dst, *_ in rows
        if relation == FORM_OF
    ]


def product_condition_pair(keys: Iterable[str | None]) -> Pair | None:
    present = [key for key in keys if key]
    product = next((key for key in present if _kind(key) == "herb"), None)
    condition = next((key for key in present if _kind(key) == "condition"), None)
    return (product, condition) if product and condition else None


@dataclass(frozen=True)
class NamedWindow:
    """An index window that names a product and a condition, itself or with its fragment's
    section path: its fragment, its span and text, the catalog products and conditions its text
    names, the fragment's documents and the catalog keys its section path names."""

    fragment: str
    start: int
    end: int
    text: str
    products: frozenset[str]
    conditions: frozenset[str]
    documents: frozenset[str]
    titled: frozenset[str] = frozenset()


# The first letters a name's word is looked up by: every word the validation's prefix match takes
# for it ("gutei" for "guta", "boli" for "bolile") starts with them.
def _start(word: str) -> str:
    return word[:MIN_SHORT_FORM]


class _PrefixNames:
    """The catalog names found in a text by their words' first letters, as the validation finds them
    (knowledge_link_validation.mentions: "gutei", "bronsitei"). The acronyms, and the names of only
    short words ("mar" would be found in "mare"), are left to the linker's exact match."""

    def __init__(self, linker: CatalogLinker) -> None:
        self._by_start: dict[str, list[tuple[str, tuple[str, ...], tuple[str, ...]]]] = {}
        for term, key in linker.terms.items():
            if term in linker.acronyms:
                continue
            words = tuple(term.split())
            significant = [word for word in words if len(word) >= MIN_WORD_LETTERS]
            if all(len(word) < PREFIX_LETTERS for word in significant):
                continue
            starts = tuple(_start(word) for word in significant)
            self._by_start.setdefault(starts[0], []).append((key, words, starts))

    def keys_in(self, text: str) -> set[str]:
        tokens = text.split()
        starts = {token[:size] for token in tokens for size in (MIN_WORD_LETTERS, MIN_SHORT_FORM)}
        # The text's words are read once for all the names tried (mentions() reads it per name).
        index = TokenIndex(text)
        found: set[str] = set()
        for start in starts:
            for key, words, wanted in self._by_start.get(start, ()):
                if key not in found and starts.issuperset(wanted) and index.mentions(words):
                    found.add(key)
        return found


# The index windows (those of the facts, so a pair is named where the facts could have read it) that
# name a product and a condition, themselves or with the section path. A name is found as the linker
# writes it or in an inflection (_PrefixNames). Linking the catalog names is the slow part, so a run
# reads the windows once. `progress` gets the fragments read and their number, for the popup.
def named_windows(
    fragments: Sequence[Fragment],
    linker: CatalogLinker,
    progress: Callable[[int, int], None] | None = None,
) -> list[NamedWindow]:
    prefixed = _PrefixNames(linker)

    def keys_in(text: str) -> set[str]:
        return set(linker.terms_in(text)) | prefixed.keys_in(normalized(text))

    found: list[NamedWindow] = []
    # Many fragments share a section path: each distinct one is linked once.
    titles: dict[str, frozenset[str]] = {}
    for done, fragment in enumerate(fragments):
        if progress is not None:
            progress(done, len(fragments))
        sha, text = fragment.text_sha256, fragment.text
        shared = frozenset(location.source_relative_path for location in fragment.locations)
        titled: frozenset[str] = frozenset()
        if fragment.heading:
            known_title = titles.get(fragment.heading)
            if known_title is None:
                known_title = titles[fragment.heading] = frozenset(keys_in(fragment.heading))
            titled = known_title
        titled_kinds = {_kind(key) for key in titled}
        for window in split_windows(text):
            part = text[window.start : window.end]
            keys = keys_in(part)
            products = frozenset(key for key in keys if _kind(key) == "herb")
            conditions = frozenset(key for key in keys if _kind(key) == "condition")
            if (products or "herb" in titled_kinds) and (conditions or "condition" in titled_kinds):
                found.append(
                    NamedWindow(
                        sha, window.start, window.end, part, products, conditions, shared, titled
                    )
                )
    if progress is not None:
        progress(len(fragments), len(fragments))
    return found


# The (product, condition) pairs named together in one window or its section path, with the
# documents of each window.
def co_mentions(windows: Iterable[NamedWindow]) -> dict[Pair, frozenset[str]]:
    found: dict[Pair, set[str]] = {}
    for window in windows:
        products = window.products | {key for key in window.titled if _kind(key) == "herb"}
        conditions = window.conditions | {key for key in window.titled if _kind(key) == "condition"}
        for product in products:
            for condition in conditions:
                found.setdefault((product, condition), set()).update(window.documents)
    return {pair: frozenset(documents) for pair, documents in found.items()}


# A link the sources make without naming its documents (a fact carried from an older run) stays
# known whatever is hidden.
_ANY_DOCUMENT = ""


@dataclass(frozen=True)
class Known:
    """The pairs the sources already join, each with the documents that do: `linked` by a fact in
    any relation (an edge, a conflict, a fact without an edge), `mentioned` by an index window,
    `warned` by an unsafe fact or a published prohibition of the rankings or warning of the safety
    lists (what makes a
    precaution known, and a use never proposed; plan 2026-12-15, N10). `forms` holds each
    condition's `form_of` target ("guta cronica" -> "guta")."""

    linked: Mapping[Pair, frozenset[str]]
    mentioned: Mapping[Pair, frozenset[str]]
    warned: Mapping[Pair, frozenset[str]]
    forms: Mapping[str, str] = field(default_factory=dict)

    # The pairs the sources join, linked or mentioned, closed over `form_of`: a product known for a
    # form of a condition ("guta cronica") is known for the condition ("guta") too.
    def pairs(self) -> set[Pair]:
        return closed_over_forms((*self.linked, *self.mentioned), self.forms)

    # The warned pairs closed over `form_of`: a warning about a form of a condition ("guta cronica")
    # holds for the condition ("guta") too.
    def warned_pairs(self) -> set[Pair]:
        return closed_over_forms(self.warned, self.forms)

    # The pairs known without one document, or with some pairs hidden altogether.
    def without(self, document: str | None = None, pairs: frozenset[Pair] = frozenset()) -> Known:
        def keep(found: Mapping[Pair, frozenset[str]]) -> dict[Pair, frozenset[str]]:
            kept: dict[Pair, frozenset[str]] = {}
            for pair, documents in found.items():
                if pair in pairs:
                    continue
                rest = documents - {document} if document is not None else documents
                if rest:
                    kept[pair] = rest
            return kept

        return Known(keep(self.linked), keep(self.mentioned), keep(self.warned), self.forms)


# Each pair with every condition its condition is a form of (`forms`, followed up the chain).
def closed_over_forms(pairs: Iterable[Pair], forms: Mapping[str, str]) -> set[Pair]:
    found: set[Pair] = set()
    for product, condition in pairs:
        seen: set[str] = set()
        current: str | None = condition
        while current is not None and current not in seen:
            seen.add(current)
            found.add((product, current))
            current = forms.get(current)
    return found


# Each condition's `form_of` target, from the graph's edge rows.
def condition_forms(edge_rows: Iterable[Sequence[Any]]) -> dict[str, str]:
    return {
        str(src): str(dst)
        for src, relation, dst, *_ in edge_rows
        if relation == FORM_OF and _kind(str(src)) == _kind(str(dst)) == "condition"
    }


# What the sources join, from every edge of the graph (conflicts included), every fact naming a
# product and a condition (relation, its keys, its documents), the index windows and the pairs
# the published rankings and safety lists warn about (`prohibited`: known for any document, linked and warned).
def known_pairs(
    edge_rows: Iterable[Sequence[Any]],
    fact_rows: Iterable[tuple[str, Sequence[str | None], Sequence[str]]],
    mentioned: Mapping[Pair, frozenset[str]],
    prohibited: Iterable[Pair] = (),
) -> Known:
    linked: dict[Pair, set[str]] = {}
    warned: dict[Pair, set[str]] = {}
    forms: dict[str, str] = {}

    def add(relation: str, pair: Pair | None, documents: Iterable[str]) -> None:
        if pair is None:
            return
        found = set(documents) or {_ANY_DOCUMENT}
        linked.setdefault(pair, set()).update(found)
        if relation in SAFETY_RELATIONS:
            warned.setdefault(pair, set()).update(found)

    for src, relation, dst, documents, *_ in edge_rows:
        if relation == FORM_OF and _kind(str(src)) == _kind(str(dst)) == "condition":
            forms[str(src)] = str(dst)
        add(str(relation), product_condition_pair((src, dst)), documents or ())
    for relation, keys, documents in fact_rows:
        add(relation, product_condition_pair(keys), documents)
    for pair in prohibited:
        add("contraindicated", pair, ())
    return Known(
        {pair: frozenset(found) for pair, found in linked.items()},
        dict(mentioned),
        {pair: frozenset(found) for pair, found in warned.items()},
        forms,
    )


class _Axis:
    def __init__(self) -> None:
        self.keys: list[str] = []
        self.at: dict[str, int] = {}

    def add(self, key: str) -> int:
        index = self.at.get(key)
        if index is None:
            index = self.at[key] = len(self.keys)
            self.keys.append(key)
        return index

    def __len__(self) -> int:
        return len(self.keys)


def _sparse(entries: Mapping[tuple[int, int], float], shape: tuple[int, int]) -> sparse.csr_matrix:
    from scipy import sparse

    if not entries:
        return sparse.csr_matrix(shape, dtype=np.float64)
    keys = list(entries)
    return sparse.csr_matrix(
        (
            np.fromiter(entries.values(), dtype=np.float64, count=len(keys)),
            ([row for row, _ in keys], [column for _, column in keys]),
        ),
        shape=shape,
    )


def _boolean(matrix: sparse.spmatrix) -> sparse.csr_matrix:
    return (matrix > 0).astype(np.float64).tocsr()


@dataclass
class Graph:
    """The usable edges as sparse matrices: products (rows of A) x nodes (B) x conditions (C),
    weights levelled. `matrices` names each edge family (see build_graph). `forms` feeds only the
    KGE: it counts in neither the degrees, the pairs nor the neighbours. The warnings are no part of
    it since N8 (plan 2026-12-15): they are filters only (Known)."""

    edges: tuple[LbdEdge, ...]
    products: _Axis
    conditions: _Axis
    nodes: _Axis
    matrices: dict[str, Any]
    degree: np.ndarray
    # product index -> its analogs (product index, cosine, shared terms), closest first.
    analogs: dict[int, list[tuple[int, float, int]]]
    by_pair: dict[Pair, list[LbdEdge]] = field(default_factory=dict)
    into: dict[str, list[LbdEdge]] = field(default_factory=dict)
    out: dict[str, list[LbdEdge]] = field(default_factory=dict)
    forms: tuple[LbdEdge, ...] = ()


# Which edges each matrix holds, as (source kinds, relations, target kinds, rows, columns): rows
# and columns name the axis ("product", "node", "condition"). The kind of the target node says what it is (D4): `property` also takes a use of a property node
# (body_pattern), and a symptom is never a property.
_FAMILIES: Mapping[str, tuple[frozenset[str], frozenset[str], frozenset[str], str, str]] = {
    "property": (
        frozenset({"herb"}),
        POSITIVE_RELATIONS | {"property"},
        UNLINKED_KINDS,
        "product",
        "node",
    ),
    "contains": (
        frozenset({"herb"}),
        frozenset({"contains"}),
        UNLINKED_KINDS | {"herb"},
        "product",
        "node",
    ),
    "uses": (
        frozenset({"herb"}),
        POSITIVE_RELATIONS,
        (UNLINKED_KINDS - {"property"}) | {"condition"},
        "product",
        "node",
    ),
    "treats": (
        frozenset({"herb"}),
        POSITIVE_RELATIONS,
        frozenset({"condition"}),
        "product",
        "condition",
    ),
    "helps": (
        UNLINKED_KINDS | {"herb"},
        POSITIVE_RELATIONS,
        frozenset({"condition"}),
        "node",
        "condition",
    ),
    "symptom": (
        frozenset({"symptom", "condition"}),
        frozenset({SYMPTOM_OF}),
        frozenset({"condition"}),
        "node",
        "condition",
    ),
    "stimulates": (
        frozenset({"herb"}),
        frozenset({"stimulates"}),
        frozenset({"process"}),
        "product",
        "node",
    ),
    "inhibits": (
        frozenset({"herb"}),
        frozenset({"inhibits"}),
        frozenset({"process"}),
        "product",
        "node",
    ),
    "against": (
        frozenset({"herb"}),
        frozenset({"acts_against"}),
        frozenset({"microbe"}),
        "product",
        "node",
    ),
    "infects": (
        frozenset({"microbe"}),
        frozenset({"causes"}),
        frozenset({"condition"}),
        "node",
        "condition",
    ),
}


def build_graph(edges: Sequence[LbdEdge], forms: Sequence[LbdEdge] = ()) -> Graph:
    products, conditions, nodes = _Axis(), _Axis(), _Axis()
    for edge in edges:
        for key in (edge.src, edge.dst):
            nodes.add(key)
            if _kind(key) == "herb":
                products.add(key)
            elif _kind(key) == "condition":
                conditions.add(key)
    axes = {"product": products, "condition": conditions, "node": nodes}
    entries: dict[str, dict[tuple[int, int], float]] = {name: {} for name in _FAMILIES}
    neighbours: dict[int, set[int]] = {}
    graph = Graph(tuple(edges), products, conditions, nodes, {}, np.zeros(0), {})
    graph.forms = tuple(forms)

    def enter(edge: LbdEdge) -> None:
        for name, (sources, relations, targets, rows, columns) in _FAMILIES.items():
            if (
                edge.relation not in relations
                or _kind(edge.src) not in sources
                or _kind(edge.dst) not in targets
                or (name == "property" and body_pattern(edge.relation, edge.dst) != "P")
            ):
                continue
            cell = (axes[rows].at[edge.src], axes[columns].at[edge.dst])
            entries[name][cell] = max(entries[name].get(cell, 0.0), edge.weight)

    for edge in edges:
        source, target = nodes.at[edge.src], nodes.at[edge.dst]
        neighbours.setdefault(source, set()).add(target)
        neighbours.setdefault(target, set()).add(source)
        graph.by_pair.setdefault((edge.src, edge.dst), []).append(edge)
        graph.out.setdefault(edge.src, []).append(edge)
        graph.into.setdefault(edge.dst, []).append(edge)
        enter(edge)
    for name, (_, _, _, rows, columns) in _FAMILIES.items():
        graph.matrices[name] = _sparse(entries[name], (len(axes[rows]), len(axes[columns])))
    graph.degree = np.array([len(neighbours.get(index, ())) for index in range(len(nodes))])
    graph.analogs = _analogs(graph)
    return graph


# The terms of a product (properties and constituents), weighted, products x nodes.
def _profiles(graph: Graph) -> sparse.csr_matrix:
    matrices = graph.matrices
    return (matrices["property"].maximum(matrices["contains"])).tocsr()


def _normalized_rows(matrix: sparse.spmatrix) -> sparse.csr_matrix:
    from scipy import sparse

    norms = np.sqrt(np.asarray(matrix.multiply(matrix).sum(axis=1)).ravel())
    scale = np.divide(1.0, norms, out=np.zeros_like(norms), where=norms > 0)
    return (sparse.diags(scale) @ matrix).tocsr()


# The analogy's own profiles: without the harmful columns, so two products are never analogs
# because they share one of those properties (plan 2026-12-15, P21).
def _analogy_profiles(graph: Graph) -> sparse.csr_matrix:
    from scipy import sparse

    kept = np.array([0.0 if harmful(key) else 1.0 for key in graph.nodes.keys])
    profiles = (_profiles(graph) @ sparse.diags(kept)).tocsr()
    profiles.eliminate_zeros()
    return profiles


def _analogs(graph: Graph) -> dict[int, list[tuple[int, float, int]]]:
    profiles = _analogy_profiles(graph)
    if profiles.nnz == 0:
        return {}
    similarity = (_normalized_rows(profiles) @ _normalized_rows(profiles).T).toarray()
    present = _boolean(profiles)
    shared = (present @ present.T).toarray()
    np.fill_diagonal(similarity, 0.0)
    found: dict[int, list[tuple[int, float, int]]] = {}
    for row in range(similarity.shape[0]):
        close = np.flatnonzero(
            (similarity[row] >= MIN_ANALOG_COSINE) & (shared[row] >= MIN_ANALOG_SHARED)
        )
        if close.size:
            order = close[np.lexsort((close, -similarity[row, close]))][:ANALOGS]
            found[row] = [
                (int(other), float(similarity[row, other]), int(shared[row, other]))
                for other in order
            ]
    return found


@dataclass
class _Paths:
    """Per (product, condition): the link terms (LTC), the Adamic-Adar sum, the sum of each path's
    minimum weight and the paths whose B also reaches another condition of C's theme."""

    ltc: np.ndarray
    adamic_adar: np.ndarray
    min_weight: np.ndarray
    themed: np.ndarray

    def __add__(self, other: _Paths) -> _Paths:
        return _Paths(
            self.ltc + other.ltc,
            self.adamic_adar + other.adamic_adar,
            self.min_weight + other.min_weight,
            self.themed + other.themed,
        )


@dataclass(frozen=True)
class Themes:
    """The themes over the graph's conditions: membership (conditions x themes), each
    theme's condition indices and each condition's theme (-1 without one)."""

    membership: Any
    members: tuple[np.ndarray, ...]
    of: np.ndarray


def graph_themes(graph: Graph, themes: Mapping[str, str]) -> Themes:
    ids = sorted(set(themes.values()))
    column = {theme: index for index, theme in enumerate(ids)}
    of = np.full(len(graph.conditions), -1, dtype=np.int64)
    entries: dict[tuple[int, int], float] = {}
    for key, index in graph.conditions.at.items():
        theme = themes.get(key)
        if theme is not None:
            of[index] = column[theme]
            entries[(index, column[theme])] = 1.0
    members = tuple(np.flatnonzero(of == theme) for theme in range(len(ids)))
    return Themes(_sparse(entries, (len(graph.conditions), len(ids))), members, of)


# The paths of one (A x B, B x C) part. `own` (B x C) marks the links whose one route to C is the
# single product with B that helps with C: for that product, when it already helps with C (`treats`),
# such a path is its own use counted back, not a term that explains it, so it is left out (plan
# 2026-12-15, P23), as link_paths leaves it out.
def _paths(
    ab: sparse.csr_matrix,
    bc: sparse.csr_matrix,
    inverse_log_degree: np.ndarray,
    themes: Themes,
    own: sparse.csr_matrix | None = None,
    treats: np.ndarray | None = None,
) -> _Paths:
    found = _counted(ab, bc, inverse_log_degree, themes, bc)
    if own is None or treats is None or not own.nnz:
        return found
    alone = _counted(ab, bc.multiply(own).tocsr(), inverse_log_degree, themes, bc)

    def less(whole: np.ndarray, part: np.ndarray) -> np.ndarray:
        return whole - np.where(treats, part, 0.0)

    return _Paths(
        less(found.ltc, alone.ltc),
        less(found.adamic_adar, alone.adamic_adar),
        less(found.min_weight, alone.min_weight),
        less(found.themed, alone.themed),
    )


# The paths through B: their count, Adamic-Adar sum, minimum weights and those whose B is in C's
# theme, B's reach of the theme read from `reach_from` (the whole B x C part).
def _counted(
    ab: sparse.csr_matrix,
    bc: sparse.csr_matrix,
    inverse_log_degree: np.ndarray,
    themes: Themes,
    reach_from: sparse.csr_matrix,
) -> _Paths:
    from scipy import sparse

    first, second = _boolean(ab), _boolean(bc)
    ltc = (first @ second).toarray()
    adamic_adar = (first @ sparse.diags(inverse_log_degree) @ second).toarray()
    # sum over B of min(a, b) = sum over the levels t of (t - previous) * [a >= t][b >= t].
    min_weight = np.zeros_like(ltc)
    previous = 0.0
    for level in np.unique(np.concatenate([ab.data, bc.data])):
        min_weight += (level - previous) * (
            (ab >= level).astype(np.float64) @ (bc >= level).astype(np.float64)
        ).toarray()
        previous = float(level)
    themed = np.zeros_like(ltc)
    if themes.members:
        # B is in C's theme when it reaches C and at least one more of the theme's conditions.
        reach = (_boolean(reach_from) @ themes.membership).toarray()
        columns = first.tocsc()
        for theme, members in enumerate(themes.members):
            inside = np.flatnonzero(reach[:, theme] >= 2)
            if inside.size and members.size:
                themed[:, members] += (columns[:, inside] @ second[inside][:, members]).toarray()
    return _Paths(ltc, adamic_adar, min_weight, themed)


# The link matrices of each pattern: (A x B, B x C, own) parts, B a node. P and K reach C directly
# from B or through the other products with B that help with C (how many, capped like a weight); M
# through the other products with the same effect, or from the microbe that gives C. `own` (B x C, or
# None) marks the links made only by one product with B that helps with C (see _paths).
# The condition's own move of the process, turned back by the product (D8), makes no candidate here:
# measured on run 159, its 20 signed edges reached 421 pairs, 230 of them through a process most
# products act on ("greutate", "apetit", "energie"), which reads as the condition's symptom, not as
# its mechanism. It is a chain of a candidate found by the other patterns (link_paths), where the
# sign replaces the direction `acts_on` never had (A7).
def pattern_parts(graph: Graph) -> dict[str, list[tuple[Any, Any, Any]]]:
    matrices = graph.matrices
    treats = _boolean(matrices["treats"])

    # nodes x conditions: how many products with the term help with the condition.
    def through_products(body: sparse.csr_matrix) -> sparse.csr_matrix:
        counted = (_boolean(body).T @ treats).tocsr()
        counted.data = np.minimum(counted.data, MAX_WEIGHT)
        return counted

    # The links through one product only, with no direct link from B to C (`base`).
    def only_one(counted: sparse.csr_matrix, base: sparse.csr_matrix | None) -> sparse.csr_matrix:
        sole = counted.copy()
        sole.data = (sole.data == 1).astype(np.float64)
        sole.eliminate_zeros()
        if base is not None:
            sole = (sole - sole.multiply(_boolean(base))).tocsr()
            sole.eliminate_zeros()
        return sole

    def through(
        body: sparse.csr_matrix, base: sparse.csr_matrix | None = None
    ) -> tuple[Any, Any, Any]:
        counted = through_products(body)
        return (body, counted if base is None else base.maximum(counted), only_one(counted, base))

    helps = matrices["helps"]
    return {
        "P": [through(matrices["property"], helps)],
        "K": [through(matrices["contains"], helps)],
        "S": [(matrices["uses"], matrices["symptom"], None)],
        "N": [(_analog_matrix(graph), helps, None)],
        "M": [
            through(matrices["stimulates"]),
            through(matrices["inhibits"]),
            through(matrices["against"], matrices["infects"]),
        ],
    }


# Pattern N's first leg: each product to its analogs' nodes, weighted by the cosine in tenths.
def _analog_matrix(graph: Graph) -> sparse.csr_matrix:
    entries: dict[tuple[int, int], float] = {}
    for row, analogs in graph.analogs.items():
        for other, similarity, _ in analogs:
            node = graph.nodes.at[graph.products.keys[other]]
            entries[(row, node)] = round(similarity / ANALOG_STEP) * ANALOG_STEP
    return _sparse(entries, (len(graph.products), len(graph.nodes)))


@dataclass
class Scores:
    """Every scope's measures over the products x conditions matrix, and which pairs are its
    candidates (a path or a rule, and new for the scope's kind)."""

    graph: Graph
    measures: dict[str, dict[str, np.ndarray]]
    candidates: dict[str, np.ndarray]
    known: np.ndarray
    rules: list[Rule]
    # The measure that ranks the scope `all`: the KGE, or "adamic_adar" when the admin started
    # the links with that ranking (the KGE is then not trained).
    ranked_by: str = KGE_MEASURE
    # The rules by conclusion and target, in their order, built at the first lookup (plan
    # 2026-12-15, X3: rules_for no longer walks every rule for every pair).
    _by_target: dict[tuple[str, str], list[Rule]] | None = field(
        default=None, init=False, repr=False
    )

    def rules_to(self, conclusion: str, target: str) -> list[Rule]:
        if self._by_target is None:
            found: dict[tuple[str, str], list[Rule]] = {}
            for rule in self.rules:
                found.setdefault((rule.conclusion, rule.target), []).append(rule)
            self._by_target = found
        return self._by_target.get((conclusion, target), [])


def _pair_matrix(graph: Graph, pairs: Iterable[Pair]) -> np.ndarray:
    found = np.zeros((len(graph.products), len(graph.conditions)), dtype=bool)
    for product, condition in pairs:
        row, column = graph.products.at.get(product), graph.conditions.at.get(condition)
        if row is not None and column is not None:
            found[row, column] = True
    return found


def _profile_cosine(graph: Graph) -> np.ndarray:
    profiles = _profiles(graph)
    matrices = graph.matrices
    # A condition's profile: the terms said to help with it and the terms of its products.
    condition_profiles = matrices["helps"].T + _boolean(matrices["treats"]).T @ profiles
    return (_normalized_rows(profiles) @ _normalized_rows(condition_profiles).T).toarray()


def _dossier_cosine(graph: Graph, vectors: Mapping[str, np.ndarray]) -> np.ndarray:
    def stacked(axis: _Axis) -> np.ndarray | None:
        found = [vectors.get(key) for key in axis.keys]
        size = next((len(vector) for vector in found if vector is not None), 0)
        if not size:
            return None
        rows = np.zeros((len(axis), size), dtype=np.float32)
        for index, vector in enumerate(found):
            if vector is not None:
                norm = float(np.linalg.norm(vector))
                if norm:
                    rows[index] = vector / norm
        return rows

    products, conditions = stacked(graph.products), stacked(graph.conditions)
    if products is None or conditions is None:
        return np.zeros((len(graph.products), len(graph.conditions)))
    return (products @ conditions.T).astype(np.float64)


def _rule_matrices(graph: Graph, rules: Sequence[Rule], conclusion: str) -> tuple[Any, Any]:
    lift = np.zeros((len(graph.products), len(graph.conditions)))
    count = np.zeros_like(lift)
    for rule in rules:
        column = graph.conditions.at.get(rule.target)
        if rule.conclusion != conclusion or column is None:
            continue
        for product in rule.predicted:
            row = graph.products.at.get(product)
            if row is not None:
                lift[row, column] = max(lift[row, column], rule.lift)
                count[row, column] += 1
    return lift, count


def score(
    graph: Graph,
    known: Known,
    themes: Mapping[str, str],
    dossiers: Mapping[str, np.ndarray],
) -> Scores:
    themed = graph_themes(graph, themes)
    inverse_log_degree = 1.0 / np.log(np.maximum(graph.degree, 2))
    treats = _boolean(graph.matrices["treats"]).toarray() > 0
    paths = {
        pattern: _sum_paths(
            [_paths(ab, bc, inverse_log_degree, themed, own, treats) for ab, bc, own in parts],
            graph,
        )
        for pattern, parts in pattern_parts(graph).items()
    }
    paths["all"] = _sum_paths([paths[pattern] for pattern in LINK_PATTERNS], graph)
    # The graph's edges are already without conflict: one source for, none against, no weights.
    rules = mine_rules(
        rule_edges(
            (e.src, e.relation, e.dst, e.documents, e.fact_id, 1, 0, 0.0, 0.0) for e in graph.edges
        )
    )
    helps_lift, helps_count = _rule_matrices(graph, rules, "helps")
    empty = np.zeros_like(helps_lift)
    paths["R"] = _Paths(helps_count, empty, empty, empty)
    profile = _profile_cosine(graph)
    dossier = _dossier_cosine(graph, dossiers)
    in_theme = np.zeros_like(helps_lift, dtype=bool)
    has_theme = themed.of >= 0
    if themed.members:
        reach = (_boolean(graph.matrices["treats"]) @ themed.membership).toarray() > 0
        in_theme[:, has_theme] = reach[:, themed.of[has_theme]]
    known_pairs = _pair_matrix(graph, known.pairs())
    measures: dict[str, dict[str, np.ndarray]] = {}
    candidates: dict[str, np.ndarray] = {}
    for scope, counted in paths.items():
        ltc = counted.ltc
        with np.errstate(divide="ignore", invalid="ignore"):
            amw = np.where(ltc > 0, counted.min_weight / np.where(ltc > 0, ltc, 1), 0.0)
            themed_share = np.where(ltc > 0, counted.themed / np.where(ltc > 0, ltc, 1), 0.0)
        context = np.where(has_theme[None, :], (in_theme + themed_share) / 2, 0.0)
        measures[scope] = {
            "ltc": ltc,
            "amw": amw,
            "adamic_adar": counted.adamic_adar,
            "profile_cosine": profile,
            "dossier_cosine": dossier,
            "context": context,
            "rule_lift": helps_lift,
        }
        candidates[scope] = (ltc > 0) & ~known_pairs
    return Scores(graph, measures, candidates, known_pairs, rules)


def _sum_paths(found: Sequence[_Paths], graph: Graph) -> _Paths:
    total = _Paths(*(np.zeros((len(graph.products), len(graph.conditions))) for _ in range(4)))
    for paths in found:
        total = total + paths
    return total


def scope_measures(scope: str) -> tuple[str, ...]:
    return RULE_MEASURES if scope == "R" else MEASURES


# The measures a pair of the scope shows: the scope's, and the KGE score when the run added it.
def pair_measure_names(scores: Scores, scope: str) -> tuple[str, ...]:
    extra = (KGE_MEASURE,) if KGE_MEASURE in scores.measures[scope] else ()
    return scope_measures(scope) + extra


# The KGE scores (products x conditions, in the graph's order) as the measure `kge` of `all`.
def with_kge(scores: Scores, matrix: np.ndarray) -> Scores:
    expected = (len(scores.graph.products), len(scores.graph.conditions))
    if matrix.shape != expected:
        raise ValueError(f"KGE scores of shape {matrix.shape}, the graph is {expected}")
    # A node without triples scores -inf; the items' attributes are JSON, so it ranks last instead.
    values = matrix.astype(np.float64)
    finite = np.isfinite(values)
    values[~finite] = values[finite].min() - 1.0 if finite.any() else 0.0
    scores.measures["all"][KGE_MEASURE] = values
    return scores


# The measure a run ranks the scope by: RANKING_MEASURES, except `all` with the run's own choice.
def ranked_by(scores: Scores, scope: str) -> str:
    return scores.ranked_by if scope == "all" else RANKING_MEASURES[scope]


# The candidates of a scope as flat indices of the products x conditions matrix, best first: by
# the measure, then the link terms, then Adamic-Adar, then the index (deterministic). The KGE
# ranking is by its score alone, then the index: Adamic-Adar does not even break its ties
# (2026-12-07). A scores without the KGE matrix cannot rank by it (KNOWLEDGE_KGE_SCORES_MISSING).
def ranking(scores: Scores, scope: str, measure: str) -> np.ndarray:
    measures = scores.measures[scope]
    flat = np.flatnonzero(scores.candidates[scope])
    if measure == KGE_MEASURE:
        if KGE_MEASURE not in measures:
            raise RuntimeError("KNOWLEDGE_KGE_SCORES_MISSING: the run did not add the KGE scores")
        return flat[np.lexsort((flat, -measures[KGE_MEASURE].ravel()[flat]))]
    return flat[
        np.lexsort(
            (
                flat,
                -measures["adamic_adar"].ravel()[flat],
                -measures["ltc"].ravel()[flat],
                -measures[measure].ravel()[flat],
            )
        )
    ]


# Each candidate's place in ranking(scores, scope, measure) (1 the best; 0 elsewhere), products x
# conditions.
def places(scores: Scores, scope: str, measure: str) -> np.ndarray:
    shape = scores.candidates[scope].shape
    found = np.zeros(shape[0] * shape[1], dtype=np.int64)
    order = ranking(scores, scope, measure)
    found[order] = np.arange(1, order.size + 1)
    return found.reshape(shape)


@dataclass(frozen=True)
class Candidate:
    scope: str
    rank: int
    product: str
    condition: str
    measures: dict[str, float]
    # The patterns with a path for the pair (for `all`, which of LINK_PATTERNS).
    patterns: tuple[str, ...]


# The scope's first `limit` candidates by its ranking measure; those `skip` names (product,
# condition) are passed over and do not count, so the walk goes on down the ranking.
def candidates(
    scores: Scores,
    scope: str,
    limit: int,
    measure: str | None = None,
    skip: Callable[[str, str], bool] | None = None,
) -> list[Candidate]:
    graph = scores.graph
    order = ranking(scores, scope, measure or ranked_by(scores, scope))
    columns = len(graph.conditions)
    found: list[Candidate] = []
    for rank, flat in enumerate(order if skip is not None else order[:limit], start=1):
        if len(found) >= limit:
            break
        row, column = divmod(int(flat), columns)
        if skip is not None and skip(graph.products.keys[row], graph.conditions.keys[column]):
            continue
        if scope == "all":
            patterns = tuple(
                pattern
                for pattern in LINK_PATTERNS
                if scores.measures[pattern]["ltc"][row, column] > 0
            )
        else:
            patterns = (scope,)
        found.append(
            Candidate(
                scope,
                rank,
                graph.products.keys[row],
                graph.conditions.keys[column],
                {
                    name: round(float(scores.measures[scope][name][row, column]), 4)
                    for name in pair_measure_names(scores, scope)
                },
                patterns,
            )
        )
    return found


@dataclass(frozen=True)
class LinkPath:
    """One A-B-C path of a candidate (closed discovery): the edges from A to B and from B to C,
    or the other products with B (for M, with the same effect on B) that help with C, or the analog
    for pattern N."""

    pattern: str
    term: str
    first: tuple[LbdEdge, ...]
    second: tuple[LbdEdge, ...]
    weight: float
    through: tuple[str, ...] = ()
    similarity: float | None = None


def _positive(edges: Iterable[LbdEdge]) -> tuple[LbdEdge, ...]:
    return tuple(edge for edge in edges if edge.relation in POSITIVE_RELATIONS)


def _symptom(graph: Graph, term: str, condition: str) -> tuple[LbdEdge, ...]:
    return tuple(
        edge for edge in graph.by_pair.get((term, condition), ()) if edge.relation == SYMPTOM_OF
    )


# Whether an edge into B says of its product what `first` says of A: the same property or
# constituent, or the same effect.
def same_body(first: LbdEdge, other: LbdEdge) -> bool:
    if first.relation in EFFECT_RELATIONS:
        return other.relation == first.relation
    pattern = body_pattern(first.relation, first.dst)
    return pattern is not None and body_pattern(other.relation, other.dst) == pattern


# The paths between a product and a condition (of the given patterns), strongest first: the minimum
# of their two legs.
def link_paths(
    graph: Graph,
    product: str,
    condition: str,
    patterns: Iterable[str] = LINK_PATTERNS,
    limit: int = MAX_PATHS,
) -> list[LinkPath]:
    found: list[LinkPath] = []
    # A property both stated and used makes one path.
    bodies: set[tuple[str, str]] = set()
    for edge in graph.out.get(product, ()):
        term = edge.dst
        pattern = body_pattern(edge.relation, term)
        effect = edge.relation in EFFECT_RELATIONS
        if effect:
            pattern = "M"
        body = (edge.relation if effect else pattern or "", term)
        if pattern and body not in bodies:
            second_leg = graph.by_pair.get((term, condition), ())
            # From an effect's end a condition is reached by a microbe's cause of it, or by the
            # condition's own move of the process, the other way than the product's (D8).
            moved = OPPOSITE_MOVES.get(edge.relation, "")
            direct = (
                tuple(e for e in second_leg if e.relation == "causes")
                + tuple(
                    e
                    for e in graph.by_pair.get((condition, term), ())
                    if moved and e.relation == moved
                )
                if effect
                else _positive(second_leg)
            )
            through = tuple(
                sorted(
                    {
                        other.src
                        for other in graph.into.get(term, ())
                        if same_body(edge, other)
                        and other.src != product
                        and _positive(graph.by_pair.get((other.src, condition), ()))
                    }
                )
            )
            if direct or through:
                bodies.add(body)
                second = max([e.weight for e in direct] + [min(len(through), MAX_WEIGHT)])
                found.append(
                    LinkPath(pattern, term, (edge,), direct, min(edge.weight, second), through)
                )
        if edge.relation in POSITIVE_RELATIONS and _kind(term) != "property":
            symptom = _symptom(graph, term, condition)
            if symptom:
                weight = min(edge.weight, max(e.weight for e in symptom))
                found.append(LinkPath("S", term, (edge,), symptom, weight))
    row = graph.products.at.get(product)
    for other, similarity, _ in graph.analogs.get(row, []) if row is not None else []:
        analog = graph.products.keys[other]
        direct = _positive(graph.by_pair.get((analog, condition), ()))
        if direct:
            weight = min(similarity, max(e.weight for e in direct))
            found.append(LinkPath("N", analog, (), direct, weight, similarity=similarity))
    wanted = set(patterns)
    found = [path for path in found if path.pattern in wanted]
    found.sort(key=lambda path: (-path.weight, path.pattern, path.term))
    return found[:limit]


def rules_for(scores: Scores, product: str, condition: str, conclusion: str) -> list[Rule]:
    return [rule for rule in scores.rules_to(conclusion, condition) if product in rule.predicted]


@dataclass(frozen=True)
class Gap:
    """A condition whose main documented terms no product linked to it has (pattern G)."""

    condition: str
    # The main terms not covered, with their weight and how many products elsewhere have them.
    terms: tuple[tuple[str, float, int], ...]
    documented: int
    products: int


# The gaps, most uncovered main terms first, then by their weight.
def gaps(graph: Graph) -> list[Gap]:
    matrices = graph.matrices
    bodies = _boolean(_profiles(graph))
    has_body = np.asarray(bodies.sum(axis=0)).ravel()
    helps = matrices["helps"].tocsc()
    treats = _boolean(matrices["treats"]).tocsc()
    found: list[Gap] = []
    for column, condition in enumerate(graph.conditions.keys):
        start, end = helps.indptr[column], helps.indptr[column + 1]
        documented = [
            (graph.nodes.keys[node], float(weight))
            for node, weight in zip(helps.indices[start:end], helps.data[start:end], strict=True)
            if has_body[node] > 0 and _kind(graph.nodes.keys[node]) in GAP_KINDS
        ]
        if len(documented) < GAP_MIN_TERMS:
            continue
        documented.sort(key=lambda pair: (-pair[1], pair[0]))
        linked = treats.indices[treats.indptr[column] : treats.indptr[column + 1]]
        covered = (
            {graph.nodes.keys[node] for node in bodies[linked].indices} if linked.size else set()
        )
        uncovered = tuple(
            (term, weight, int(has_body[graph.nodes.at[term]]))
            for term, weight in documented[:GAP_TERMS]
            if term not in covered
        )
        if uncovered:
            found.append(Gap(condition, uncovered, len(documented), int(linked.size)))
    found.sort(
        key=lambda gap: (-len(gap.terms), -sum(weight for _, weight, _ in gap.terms), gap.condition)
    )
    return found


def harmonic(size: int) -> float:
    """The expected reciprocal rank of one item in a random ranking of `size` items."""
    if size <= 0:
        return 0.0
    if size < 1000:
        return sum(1.0 / rank for rank in range(1, size + 1)) / size
    return (math.log(size) + 0.5772156649 + 1.0 / (2 * size)) / size
