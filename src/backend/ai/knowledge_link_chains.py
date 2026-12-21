"""The links' chains (plan 2026-12-12): whole paths from a candidate's product to its condition whose
every edge is anchored in its passage, through a link term, another product that has it, a rule of
the themes or a product close in the KGE space, an effect another product shares (pattern M), or only an
organ or a form of the condition's name (SUPPORTING); and whether a candidate is robust.

Pure functions."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.ai import knowledge_kge as kge
from backend.ai import knowledge_lbd as lbd
from backend.ai.knowledge_lbd import Graph, LbdEdge, LinkPath, harmful
from backend.ai.knowledge_link_validation import Leg, robust
from backend.ai.knowledge_relations import POSITIVE_RELATIONS
from backend.ai.knowledge_rules import Rule

# A link term that this many products have (property or constituent) is general: "diuretic",
# "carminativ", "antiinflamatoare". Through another product alone it links unrelated conditions
# (gate of E11c: "papadie -> Nevralgie prin diuretic", "busuioc -> Guta prin carminativ").
GENERAL_PRODUCTS = 30


# What the model is given of a candidate (knowledge_links.MAX_LINKS): the other products shown per term
# and the rules.
THROUGH_SHOWN = 2
RULES_SHOWN = 3


def name_of(key: str) -> str:
    return key.split(":", 1)[-1]


@dataclass(frozen=True)
class Evidence:
    """What the validation adds to the graph: the facts kept although their passages do not name
    both ends (they never carry a path alone) and the general link terms."""

    unanchored: frozenset[int] = frozenset()
    general: frozenset[str] = frozenset()

    def anchored(self, edge: LbdEdge) -> bool:
        return edge.fact_id not in self.unanchored


# The terms that at least GENERAL_PRODUCTS products have as a property or a constituent, the catalog's
# own products included (vitamin C or calcium links as many products as any property), or act on in
# the same way ("digestie", stimulated by most carminatives).
def general_terms(graph: Graph) -> frozenset[str]:
    matrices = graph.matrices
    counts = np.zeros(len(graph.nodes), dtype=np.int64)
    for family in (
        matrices["property"].maximum(matrices["contains"]),
        matrices["stimulates"],
        matrices["inhibits"],
        matrices["against"],
    ):
        counts = np.maximum(counts, np.asarray((family > 0).sum(axis=0)).ravel())
    return frozenset(
        key
        for key, count in zip(graph.nodes.keys, counts, strict=True)
        if count >= GENERAL_PRODUCTS
    )


# The relation of a link that is no edge of the graph: the product's resemblance to another one.
ANALOG = "analog"
# The pattern of the chains that only accompany a mechanism (plan 2026-12-14, A7): through `acts_on`,
# which says no direction, or `form_of`, which no book states. At most this many are shown.
SUPPORTING = "A"
SUPPORTING_SHOWN = 2
# How a condition reaches a process of its own: whichever way it moves it, or none worded.
CONDITION_MOVES = frozenset({"affects", lbd.RAISES, lbd.LOWERS})


@dataclass(frozen=True)
class Link:
    """One link of a chain: an edge of the validated graph with its fact and passage, an analogy
    (patterns N and KGE) or a rule of the themes (`rule_key`), worded in `text`."""

    src: str
    relation: str
    dst: str
    fact_id: int | None = None
    documents: frozenset[str] = frozenset()
    text: str = ""
    passage: str = ""
    heading: str = ""
    rule_key: str = ""
    # `model`: a step from the substances' model composition (plan 2026-12-18, G2), with no fact and no
    # passage; `answers` of its two answers named it (`text` then says so).
    origin: str = lbd.CORPUS
    answers: int = 0

    def edge(self) -> list[Any]:
        return [self.src, self.relation, self.dst, self.fact_id]

    @property
    def from_model(self) -> bool:
        return self.origin == lbd.MODEL


def edge_link(edge: LbdEdge) -> Link:
    if edge.origin == lbd.MODEL:
        return Link(edge.src, edge.relation, edge.dst, None, origin=lbd.MODEL, answers=edge.answers)
    return Link(edge.src, edge.relation, edge.dst, edge.fact_id, edge.documents)


@dataclass(frozen=True)
class Chain:
    """A whole grounded path from the product to the condition, its links in order (plan 2026-12-12,
    C1): the code builds the chains, the model only picks some of them, so a mechanism always joins
    its two ends. `term` is the link term or the analog; `specific` says whether the chain may stand
    alone: one through a general term carried by another product may not."""

    pattern: str
    term: str
    links: tuple[Link, ...]
    specific: bool = True
    # The other product that carries the chain to the condition ("" when the term or a rule does).
    via: str = ""

    @property
    def key(self) -> tuple[str, tuple[tuple[str, str, str], ...]]:
        return self.pattern, tuple((link.src, link.relation, link.dst) for link in self.links)

    def nodes(self) -> set[str]:
        return {key for link in self.links for key in (link.src, link.dst)}

    def row(self) -> dict[str, Any]:
        return {
            "pattern": self.pattern,
            "term": self.term,
            "specific": self.specific,
            "links": [link.edge() for link in self.links],
            # The links from the substances' model, by position; the key is absent without any.
            **(
                {"model_links": [i for i, link in enumerate(self.links) if link.from_model]}
                if self.from_model
                else {}
            ),
        }

    @property
    def from_model(self) -> bool:
        return any(link.from_model for link in self.links)


# A set of chains is a mechanism when one of them may stand alone, or when two go through different
# general terms that the same other product has both (plan 2026-12-12, C3: any two general terms
# were enough before, "antiinflamatoare + carminativ"; scripts.evaluate_lbd --general-terms measures
# the difference). Requiring a specific term instead halved the hypotheses without making them more
# useful (E11c, run 49).
def holds(chains: Iterable[Chain]) -> bool:
    terms_of: dict[str, set[str]] = {}
    for chain in chains:
        if chain.pattern == SUPPORTING:
            continue
        if chain.specific:
            return True
        terms_of.setdefault(chain.via, set()).add(chain.term)
    return any(len(terms) >= 2 for terms in terms_of.values())


# The distinct links of some chains, in their order.
def chain_links(chains: Iterable[Chain]) -> list[Link]:
    return list(dict.fromkeys(link for chain in chains for link in chain.links))


# The names go into the model's message, so into its answers' cache key: "R" keeps the old number of
# the themes on purpose, since renaming it would ask the model again.
def pattern_name(pattern: str) -> str:
    return {
        "P": "property",
        "K": "constituent",
        "S": "symptom (symptomatic only)",
        "N": "analog",
        "M": "same effect on the body, or the move the condition makes turned back",
        SUPPORTING: "context only",
        "KGE": "learned analog (graph embedding)",
        "R": "level-3 rule",
    }.get(pattern, pattern)


# The other products' term and use edges that carry a path of pattern P, K or M to the condition.
def _through_pairs(graph: Graph, path: LinkPath, condition: str) -> list[tuple[LbdEdge, LbdEdge]]:
    pairs: list[tuple[LbdEdge, LbdEdge]] = []
    for other in path.through:
        terms = [
            edge
            for edge in graph.by_pair.get((other, path.term), ())
            if any(lbd.same_body(first, edge) for first in path.first)
        ]
        uses = [
            edge
            for edge in graph.by_pair.get((other, condition), ())
            if edge.relation in POSITIVE_RELATIONS
        ]
        pairs += [(term, use) for term in terms for use in uses]
    return pairs


# The legs of a path for the robustness check (6.5, check 4), on its anchored edges only: the
# product's edge, then the direct edges to the condition or the other products that have the term
# and help with the condition.
def path_legs(
    graph: Graph, path: LinkPath, condition: str, evidence: Evidence = Evidence()
) -> list[Leg]:
    first = [edge for edge in path.first if evidence.anchored(edge)]
    if path.first and not first:
        return []
    legs: list[Leg] = [Leg(tuple((edge.documents,) for edge in first))] if first else []
    alternatives: list[tuple[frozenset[str], ...]] = [
        (edge.documents,) for edge in path.second if evidence.anchored(edge)
    ]
    alternatives += [
        (term.documents, use.documents)
        for term, use in _through_pairs(graph, path, condition)
        if evidence.anchored(term) and evidence.anchored(use)
    ]
    if not alternatives:
        return []
    return [*legs, Leg(tuple(alternatives))]


def _analog_link(product: str, other: str, text: str) -> Link:
    return Link(product, ANALOG, other, text=text)


# Every grounded chain of a path (all its edges anchored): directly from the term to the condition,
# then through each other product that has the term and helps with the condition. A general term carried only by another product makes
# the chain not specific.
def path_chains(
    graph: Graph, path: LinkPath, product: str, condition: str, evidence: Evidence
) -> list[Chain]:
    ends = [edge for edge in path.second if evidence.anchored(edge)]
    if path.pattern == "N":
        text = f"similar property and constituent profile (cosine {path.similarity or 0:.2f})"
        analog = _analog_link(product, path.term, text)
        return [Chain("N", path.term, (analog, edge_link(edge))) for edge in ends]
    starts = [edge_link(edge) for edge in path.first if evidence.anchored(edge)]
    found = [
        Chain(path.pattern, path.term, (start, edge_link(edge)))
        for start in starts
        for edge in ends
    ]
    specific = path.term not in evidence.general
    found += [
        Chain(
            path.pattern,
            path.term,
            (start, edge_link(term), edge_link(use)),
            specific,
            use.src,
        )
        for start in starts
        for term, use in _through_pairs(graph, path, condition)
        if evidence.anchored(term) and evidence.anchored(use)
    ]
    return found


# The chains of the themes' rules that predict the pair: the product's anchored edge to a rule's
# body, then the rule, which stands for the term's relevance whatever the term.
def rule_chains(
    graph: Graph, product: str, applied: Iterable[Rule], evidence: Evidence
) -> list[Chain]:
    return [
        Chain(
            "R",
            rule.body,
            (edge_link(edge), Link(rule.body, rule.conclusion, rule.target, rule_key=rule.key)),
        )
        for rule in applied
        for edge in graph.by_pair.get((product, rule.body), ())
        if edge.relation == rule.body_relation and evidence.anchored(edge)
    ]


# The KGE neighbours as analogs: a product close in the learned space whose use for the condition
# the sources state.
def neighbour_chains(product: str, neighbours: Iterable[kge.Neighbour]) -> list[Chain]:
    found: list[Chain] = []
    for near in neighbours:
        shared = [name_of(term) for term in near.shared if not harmful(term)]
        shares = f"; shares: {', '.join(shared)}" if shared else ""
        text = f"close in the learned embedding of the graph (cosine {near.cosine:.2f}{shares})"
        analog = _analog_link(product, near.product, text)
        found.append(Chain("KGE", near.product, (analog, edge_link(near.edge))))
    return found


def supporting_chains(
    graph: Graph, product: str, condition: str, evidence: Evidence
) -> list[Chain]:
    """The chains that only accompany a mechanism (SUPPORTING): the product acts on an organ or a
    process that the condition affects, or helps with a form of the condition."""
    found: list[Chain] = []
    forms = {edge.src for edge in graph.forms if edge.dst == condition}
    for edge in graph.out.get(product, ()):
        if not evidence.anchored(edge):
            continue
        if edge.relation == "acts_on":
            found += [
                Chain(SUPPORTING, edge.dst, (edge_link(edge), edge_link(end)), False)
                for end in graph.by_pair.get((condition, edge.dst), ())
                if end.relation in CONDITION_MOVES and evidence.anchored(end)
            ]
        elif edge.relation in POSITIVE_RELATIONS and edge.dst in forms:
            form = Link(
                edge.dst, lbd.FORM_OF, condition, text="the name is a form of the condition's"
            )
            found.append(Chain(SUPPORTING, edge.dst, (edge_link(edge), form), False))
    return found[:SUPPORTING_SHOWN]


def candidate_paths(graph: Graph, product: str, condition: str) -> list[LinkPath]:
    found = lbd.link_paths(graph, product, condition, lbd.LINK_PATTERNS, limit=10_000)
    return [path for path in found if not harmful(path.term)]


# Every grounded chain of a pair but the KGE ones, by path (strongest first), then those of its rules.
def grounded_chains(
    graph: Graph,
    product: str,
    condition: str,
    paths: Iterable[LinkPath],
    applied: Iterable[Rule],
    evidence: Evidence,
) -> list[list[Chain]]:
    by_path = [path_chains(graph, path, product, condition, evidence) for path in paths]
    return [found for found in by_path if found] + [rule_chains(graph, product, applied, evidence)]


# The chains a candidate may be given: those that may stand alone first, by path, at most MAX_PATHS
# paths and RULES_SHOWN rules; for each path its first direct chain and one through each of
# THROUGH_SHOWN other products. The products that carry most of the pair's general terms come
# first, since only together do two such chains make a mechanism.
def shown_chains(by_path: Sequence[Sequence[Chain]], by_rules: Sequence[Chain]) -> list[Chain]:
    carried: dict[str, set[str]] = {}
    for found in by_path:
        for chain in found:
            if not chain.specific:
                carried.setdefault(chain.via, set()).add(chain.term)

    def weight(chain: Chain) -> int:
        return 0 if chain.specific else -len(carried[chain.via])

    alone: list[list[Chain]] = []
    joined: list[Chain] = []
    for found in by_path:
        by_via: dict[str, Chain] = {}
        for chain in sorted(found, key=weight):
            by_via.setdefault(chain.via, chain)
        first = [by_via.pop("")] if "" in by_via else []
        shown = [*first, *list(by_via.values())[:THROUGH_SHOWN]]
        specific = [chain for chain in shown if chain.specific]
        if specific:
            alone.append(specific)
        joined += [chain for chain in shown if not chain.specific]
    joined.sort(key=weight)
    return [
        *(chain for found in alone[: lbd.MAX_PATHS] for chain in found),
        *by_rules[:RULES_SHOWN],
        *joined[: lbd.MAX_PATHS],
    ]


# Robust (6.5, check 4) when some anchored path survives leaving out any one book; a rule-only
# candidate is robust when the product's anchored body edge has two books.
def is_robust(
    graph: Graph,
    paths: Sequence[LinkPath],
    condition: str,
    body: Sequence[LbdEdge],
    evidence: Evidence = Evidence(),
) -> bool:
    legs = [path_legs(graph, path, condition, evidence) for path in paths]
    legs = [found for found in legs if found]
    legs += [[Leg(((edge.documents,),))] for edge in body if evidence.anchored(edge)]
    return robust(legs)
