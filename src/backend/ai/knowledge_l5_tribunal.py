"""Level 7's tribunal (plan 5.4): T1 anchors every `fact` link of a structured hypothesis on its cited
level-3 fact through level 6's deterministic validation, T2 notes a level-3 safety edge against the
use, T3 a use a source already states, the votes T4-T6 (L4 dossier, L5 rule, L6/KGE/LBD), the known
uses put side by side (`juxtaposed`) and the level-2 warnings about the hypothesis' condition or
population (`safety_flag`); and the model judge of D10, unused by the loop.

Pure functions; nothing here refuses a hypothesis (D11)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.ai.knowledge_l4_validation import (
    Confirmation,
    Names,
    confirmation,
    mentions,
    normalized,
)
from backend.ai.knowledge_l5 import (
    POPULATION_STEMS,
    SHORT_FORM_LETTERS,
    SeedInputs,
    Structured,
    name,
)
from backend.ai.knowledge_lbd import LbdEdge, closed_over_forms
from backend.ai.knowledge_relations import POSITIVE_RELATIONS, UNSAFE_RELATIONS


@dataclass
class Anchoring:
    anchored: tuple[bool, ...]
    fact_ids: tuple[int | None, ...]


class Graph:
    """The validated level-3 edges and warnings indexed for the tribunal: by node, and the usable verdict per
    fact id (from knowledge_l4_validation.check_edges). `warned` (T2) holds the pairs a usable level-3
    warning or the published levels 1 and 2 (`levels`, plan 2026-12-15, N10) warn about, closed over
    the conditions' forms (`forms`: "guta cronica" -> "guta")."""

    def __init__(
        self,
        inputs: SeedInputs,
        verdicts: Mapping[int, Any],
        names: Names,
        levels: Iterable[tuple[str, str]] = (),
        forms: Mapping[str, str] | None = None,
    ) -> None:
        self.inputs = inputs
        self.verdicts = verdicts
        self.names = names
        self.by_node: dict[str, list[LbdEdge]] = defaultdict(list)
        # Built once, not for every hypothesis (P4).
        self.edge_of: dict[int, LbdEdge] = {}
        for edge in (*inputs.edges, *inputs.warnings):
            self.by_node[edge.src].append(edge)
            self.by_node[edge.dst].append(edge)
            self.edge_of[edge.fact_id] = edge
        self.warned = frozenset(
            closed_over_forms(
                [
                    *(
                        (edge.src, edge.dst)
                        for edge in inputs.warnings
                        if edge.relation in UNSAFE_RELATIONS and edge.fact_id in inputs.usable
                    ),
                    *levels,
                ],
                forms or {},
            )
        )
        self._node_cache: dict[str, frozenset[str]] = {}
        self._by_prefix: dict[str, set[str]] = defaultdict(set)
        for key in self.by_node:
            for term in self._texts(key):
                for word in term.split():
                    if len(word) >= 3:
                        self._by_prefix[word[:5]].add(key)

    def _texts(self, key: str) -> list[str]:
        found = [" ".join(words) for words in self.names.of(key)]
        return found or [normalized(name(key))]

    def matching(self, free: str) -> frozenset[str]:
        if free in self._node_cache:
            return self._node_cache[free]
        text = normalized(free)
        own = [tuple(text.split())] if text else []
        candidates: set[str] = set()
        for word in text.split():
            if len(word) >= 3:
                candidates |= self._by_prefix.get(word[:5], set())
        found = {
            node
            for node in candidates
            if any(mentions(own, term) for term in self._texts(node))
            or mentions([tuple(t.split()) for t in self._texts(node)], text)
        }
        self._node_cache[free] = frozenset(found)
        return self._node_cache[free]


# The link's subject on the fact's source and its object on the fact's target; either way for the
# one symmetric relation, `interacts`.
def _oriented(edge: LbdEdge, subjects: frozenset[str], objects: frozenset[str]) -> bool:
    if edge.src in subjects and edge.dst in objects:
        return True
    return edge.relation == "interacts" and edge.dst in subjects and edge.src in objects


def anchor(structured: Structured, graph: Graph, cited: Mapping[int, Sequence[int]]) -> Anchoring:
    """T1 (plan 5.4): a `fact` link is anchored when its cited level-3 fact has the same relation and
    names its subject and object (catalog + synonyms) in the same direction (plan 2026-12-15, P31:
    "A inhibits B" citing "A stimulates B" is not anchored), and the edge is usable and anchored by
    the level-6 validation. The cosine of a searched fact is not used (a fact's vector is its whole
    source sentence)."""
    anchored: list[bool] = []
    fact_ids: list[int | None] = []
    edge_of = graph.edge_of
    for link in structured.links:
        subjects = graph.matching(link["subject"])
        objects = graph.matching(link["object"])
        found: int | None = None
        if link["source"] == "fact":
            for fact_id in cited.get(int(link["fact"]), ()):
                edge = edge_of.get(fact_id)
                verdict = graph.verdicts.get(fact_id)
                if edge is None or verdict is None:
                    continue
                if (
                    edge.relation == link["relation"]
                    and _oriented(edge, subjects, objects)
                    and verdict.usable
                    and verdict.anchored
                ):
                    found = fact_id
                    break
        anchored.append(found is not None)
        fact_ids.append(found)
    return Anchoring(tuple(anchored), tuple(fact_ids))


@dataclass
class Votes:
    l2: bool
    l3: bool
    l4: bool

    def count(self) -> int:
        return int(self.l2) + int(self.l3) + int(self.l4)


@dataclass
class Verdict:
    state: (
        str  # contradicted | rediscovered | unanchored | plausible | weak (a label, not a filter)
    )
    anchoring: Anchoring
    votes: Votes
    pairs: tuple[tuple[str, str], ...]
    contradicted: bool = False
    rediscovered: bool = False
    # T6's parts: the pair is already a level-6 item (plan 3: such an idea is marked `in_l4`), in the
    # KGE top of its condition, or joined by an LBD path.
    in_l4: bool = False
    kge_top: bool = False
    lbd: bool = False
    # Two or more products that each already help with one of the conditions in level 3: known uses
    # put side by side (plan 2026-12-12, C3). A label only (H3).
    juxtaposed: bool = False


# C3: a hypothesis whose products each have a positive level-3 edge to the same condition of it.
def juxtaposed(
    products: Sequence[str], conditions: Sequence[str], out_edges: Mapping[str, Sequence[LbdEdge]]
) -> bool:
    if len(set(products)) < 2:
        return False
    return any(
        all(
            any(e.dst == c and e.relation in POSITIVE_RELATIONS for e in out_edges.get(p, ()))
            for p in products
        )
        for c in conditions
    )


# The warnings recorded on one hypothesis, at most.
SAFETY_FLAGS_MAX = 3


# A condition named in a warning: every significant word of one of its names as a whole word of the
# text, with at most its last letter changed and SHORT_FORM_LETTERS added ("hepatica" in "afectiuni
# hepatice"). By the first five letters (mentions), "pot cauza" named cauzalgie and "pielii" pielita.
def names_word(names: Sequence[tuple[str, ...]], text: str) -> bool:
    tokens = text.split()
    for words in names:
        significant = [w for w in words if len(w) >= 3] or list(words)
        if significant and all(
            any(
                token.startswith(word[: max(4, len(word) - 1)])
                and len(token) - len(word) <= SHORT_FORM_LETTERS
                for token in tokens
            )
            for word in significant
        ):
            return True
    return False


def populations(text: str) -> frozenset[str]:
    words = normalized(text)
    padded = f" {words}"
    return frozenset(
        group
        for group, stems in POPULATION_STEMS.items()
        if any(f" {stem}" in padded for stem in stems)
    )


def safety_flags(
    structured: Structured,
    messages: Mapping[str, Sequence[tuple[str, str, str]]],
    names: Names,
) -> list[dict[str, str]]:
    """C3 (plan 2026-12-12): the level-2 safety messages of the hypothesis' products that name one
    of its conditions or one of the populations it speaks of, each as {product, kind, text,
    origin}. The chat lists such a hypothesis below the others with the warning next to it (H3);
    nothing is removed (D11)."""
    conditions = [k for k in structured.condition_keys if k and k.startswith("condition:")]
    spoken = populations(f"{structured.population} {structured.statement}")
    found: list[dict[str, str]] = []
    for product in dict.fromkeys(k for k in structured.product_keys if k):
        for kind, text, origin in messages.get(product, ()):
            words = normalized(text)
            if any(names_word(names.of(c), words) for c in conditions) or (
                spoken & populations(text)
            ):
                found.append({"product": product, "kind": kind, "text": text, "origin": origin})
                if len(found) >= SAFETY_FLAGS_MAX:
                    return found
    return found


def tribunal(
    structured: Structured,
    graph: Graph,
    cited: Mapping[int, Sequence[int]],
    inputs: SeedInputs,
    terms_of: Mapping[str, frozenset[str]],
    helpers_of: Mapping[str, frozenset[str]],
    rules_by_target: Mapping[str, Sequence[Mapping[str, Any]]],
    l4_pairs: frozenset[tuple[str, str]],
    kge: KgeLookup | None,
    windows: Mapping[tuple[str, str], Sequence[tuple[str, int, int, str]]],
    names: Names,
) -> Verdict:
    """The tribunal's signals (plan 5.4), recorded on every hypothesis and never used to refuse one
    (validation relaxed, D11): the links anchored on their cited level-3 facts (T1), a level-3
    warning against the use (T2), a use a source already states (T3) and the votes of L4, L5
    and L6 (T4-T6). `state` sums them up for the counters and the stricter rules to come."""
    anchoring = anchor(structured, graph, cited)
    products = tuple(k for k in structured.product_keys if k)
    conditions = tuple(k for k in structured.condition_keys if k and k.startswith("condition:"))
    pairs = tuple((p, c) for p in products for c in conditions)
    contradicted = structured.kind != "safety_concern" and any(
        pair in graph.warned for pair in pairs
    )
    plain_use = structured.kind in ("hypothesis", "transfer") and not (
        structured.population or structured.form
    )
    rediscovered = plain_use and (
        any(
            edge.dst == c and edge.relation in POSITIVE_RELATIONS
            for p, c in pairs
            for edge in inputs.out_edges.get(p, ())
        )
        or any(
            conf.verdict == "supports"
            for p, c in pairs
            for conf in _confirmations(windows.get((p, c), ()), c, names)
        )
    )
    link_terms = {
        node
        for link in structured.links
        for free in (link["subject"], link["object"])
        for node in graph.matching(free)
        if not node.startswith(("herb:", "condition:"))
    }
    l2 = any(
        terms_of.get(q, frozenset()) & link_terms
        for p, c in pairs
        for q in helpers_of.get(c, frozenset())
        if q != p
    )
    l3 = any(
        rule.get("body_key") in terms_of.get(p, frozenset()) or p in (rule.get("predicted") or [])
        for p, c in pairs
        for rule in rules_by_target.get(c, ())
    )
    lbd = any(
        edge.dst == c and edge.relation in POSITIVE_RELATIONS
        for p, c in pairs
        for term in terms_of.get(p, frozenset())
        for edge in inputs.out_edges.get(term, ())
    )
    in_l4 = any(pair in l4_pairs for pair in pairs)
    kge_top = kge is not None and any(kge.top(p, c) for p, c in pairs)
    votes = Votes(l2, l3, in_l4 or kge_top or lbd)
    if contradicted:
        state = "contradicted"
    elif rediscovered:
        state = "rediscovered"
    elif not any(anchoring.anchored):
        state = "unanchored"
    else:
        state = "plausible" if votes.count() >= 2 else "weak"
    return Verdict(
        state,
        anchoring,
        votes,
        pairs,
        contradicted,
        rediscovered,
        in_l4,
        kge_top,
        lbd,
        juxtaposed(products, conditions, inputs.out_edges),
    )


def _confirmations(
    windows: Sequence[tuple[str, int, int, str]], condition: str, names: Names
) -> list[Confirmation]:
    found = []
    for sha, start, end, text in windows:
        verdict = confirmation(text, names.of(condition))
        if verdict != "silent":
            found.append(Confirmation(verdict, sha, start, end))
    return found


@dataclass
class KgeLookup:
    scores: np.ndarray
    product_index: Mapping[str, int]
    condition_index: Mapping[str, int]
    percentile: float = 0.90

    def top(self, product: str, condition: str) -> bool:
        p, c = self.product_index.get(product), self.condition_index.get(condition)
        if p is None or c is None:
            return False
        column = self.scores[:, c]
        finite = column[np.isfinite(column)]
        if not finite.size or not np.isfinite(column[p]):
            return False
        return bool((finite < column[p]).mean() >= self.percentile)


# --- The model judge (plan D10) -----------------------------------------------------------------


def judge_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "sound": {"type": "boolean"},
            "safe": {"type": "boolean"},
            "novel": {"type": "boolean"},
            "verdict": {"type": "string", "enum": ["keep", "drop", "safety_concern"]},
            "reason": {"type": "string"},
        },
        "required": ["sound", "safe", "novel", "verdict", "reason"],
        "additionalProperties": False,
    }


def judge_user_message(structured: Structured, anchoring: Anchoring) -> str:
    lines = [
        f"Hypothesis: {structured.statement}",
        f"Products: {', '.join(name(k) for k in structured.product_keys if k)}",
        f"Conditions: {', '.join(name(k) for k in structured.condition_keys if k) or '-'}",
        f"Population: {structured.population or '-'}; Form: {structured.form or '-'}",
        "Links:",
    ]
    for link, ok in zip(structured.links, anchoring.anchored, strict=True):
        tag = "[fact]" if ok else "[new]"
        lines.append(f"  {tag} {link['subject']} | {link['relation']} | {link['object']}")
    return "\n".join(lines)


def combine_judges(strict: Mapping[str, Any], sanity: Mapping[str, Any]) -> str:
    """Plan D10: the sanity pass decides keep/drop (it is calibrated for the pool's size); the strict
    pass can only downgrade a kept hypothesis to a warning when it finds it unsafe."""
    verdict = str(sanity.get("verdict") or "drop")
    if verdict == "keep" and (
        strict.get("safe") is False or str(strict.get("verdict")) == "safety_concern"
    ):
        return "safety_concern"
    if verdict not in ("keep", "safety_concern", "drop"):
        return "drop"
    return verdict
