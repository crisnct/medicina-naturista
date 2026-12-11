"""Level 6 of the multilevel knowledge: hypotheses, connections, precautions and research gaps
(plan 6.1-6.5, stage E11c).

Pure functions (the prompt files and the texts are the only things read). The candidates come from
the literature-based discovery (knowledge_lbd) run on the graph of the edges the deterministic
validation kept (knowledge_l4_validation), ranked by the learned link prediction (KGE,
knowledge_kge; Adamic-Adar until 2026-12-07), the robust ones first. A
candidate needs a path whose edge to the condition is anchored in its passage, and a path through
a general link term (one GENERAL_PRODUCTS products share) counts only when the sources link the term
to the condition directly or a second term joins it. The model writes only the hypotheses and the
connections, several samples per candidate at a high temperature (self-consistency), from the
candidate's numbered links (the level-3 facts with their passages, and its closest products in
the KGE space that the sources say help with the condition), the level-4 dossiers of its
product and condition and the level-5 theme of the condition. A sample is kept only when it is in
the run's language, its mechanism chains the given links from the product to the condition by the
same rules and it names only the catalog entities its inputs name; a second request at temperature
0 asks which parts of the statement the inputs state (Chain-of-Verification), a signal only. The
precautions, the safety conflicts and the research gaps are worded by the code from the W paths, the
products' existing warnings and the gaps; the model writes no precaution (its own were model
knowledge, gate of E11c) and the level-5 `unsafe` rules give none (all ten judged were false).
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path
from typing import Any

from backend.ai import knowledge_kge as kge
from backend.ai import knowledge_lbd as lbd
from backend.ai import knowledge_rules as rules
from backend.ai.knowledge_consolidation import (
    POSITIVE_RELATIONS,
    body_pattern,
    is_unlinked,
)
from backend.ai.knowledge_facts import CatalogLinker, split_windows, strip_diacritics
from backend.ai.knowledge_l4_validation import (
    Confirmation,
    Leg,
    Names,
    Passage,
    confirmation,
    mentions,
    normalized,
    robust,
    validation_constants,
)
from backend.ai.knowledge_lbd import Graph, LbdEdge, LinkPath, Pair, Scores
from backend.ai.knowledge_rules import Rule
from backend.ai.knowledge_theme_patterns import rule_text
from backend.core.language import Language, read_prompt
from backend.core.texts import tr

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_system.md"
VERIFY_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_verify_system.md"
# The system prompt has two sections (plan 6.4): the immutable one (closed world, answer fields,
# language rules) with the marker where the strategy section goes, and the strategy section, which
# the automatic tuning may rewrite (knowledge_l4_tuning). The immutable section's hash is fixed
# here: an edit to the file must change it on purpose, and no variant can touch it.
STRATEGY_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_strategy.md"
STRATEGY_MARKER = "{strategy}"
IMMUTABLE_SHA256: Mapping[Language, str] = {
    "ro": "d6436a33f16b28d95a9f23284610223a016cd483b910aee0af2fdb1042d4385a",
    "en": "41d53385f39d8a5b9bfacf9f42a8a9000886cd92e988045a86e0fd98590efca9",
}
# Bumped when the meaning of the stored output changes, so the cache and the runs start over.
OUTPUT_VERSION = 2
# The kinds the model writes, and those the code words from the data.
MODEL_KINDS = ("hypothesis", "connection")
SAFETY_KINDS = ("precaution", "safety_conflict")
# What one run explores anew (untried candidates; plan 6.1: new explorations at every run), and how
# many hypotheses the level keeps: the oldest without evidence leave first. The connections have no
# limit (decided 2026-12-07): a run explores every untried one (None), and the published ones that
# still derive are all carried.
NEW_HYPOTHESES = 40
NEW_RULE_HYPOTHESES = 10
NEW_CONNECTIONS: int | None = None
MODEL_ITEMS_MAX = 150
# The best candidates by the ranking measure whose robustness is computed (the robust go first).
POOL = 400
# The items the code words at every run, at most.
PATH_PRECAUTIONS = 15
WARNING_CONFLICTS = 15
GAPS = 15
# The hub products (many terms) lead every ranking: at most this many new hypotheses per product.
MAX_PER_PRODUCT = 3
# A link term that this many products have (property or constituent) is general: "diuretic",
# "carminativ", "antiinflamatoare". Through another product alone it links unrelated conditions
# (gate of E11c: "papadie -> Nevralgie prin diuretic", "busuioc -> Guta prin carminativ").
GENERAL_PRODUCTS = 30
# Self-consistency (plan 6.3): independent samples per candidate, with thinking, at the highest
# temperature at which the answers stayed valid JSON in the pilot, min_p keeping the text coherent.
SAMPLES = 4
TEMPERATURE = 1.0
MIN_P = 0.1
THINKING_TOKENS = 1_024
MAX_OUTPUT_TOKENS = 1_536
VERIFY_MAX_OUTPUT_TOKENS = 1_024
# Two samples agree when the link terms of their mechanisms overlap this much (Jaccard).
AGREEMENT_JACCARD = 0.5
# What the model is given of a candidate.
MAX_LINKS = 24
THROUGH_SHOWN = 2
DOSSIER_CHARS = 600
PASSAGE_CHARS = 400
MAX_STATEMENT_CHARS = 500
# A new model item this close to an earlier one of the run (cosine) is a duplicate (plan 6.1).
DEDUP_COSINE = 0.95
# The parts of a statement Chain-of-Verification asks about (plan 6.1, point 3).
VERIFY_PARTS = ("mechanism", "dose", "effect", "population")
_FROM_PRODUCT = frozenset({"first", "analog"})
_TO_CONDITION = frozenset({"second", "through_use", "rule"})
# The words that tell a statement's language (a statement in the other one is rejected).
_FUNCTION_WORDS: Mapping[str, frozenset[str]] = {
    "ro": frozenset(
        "si de la cu prin care ar putea poate deoarece datorita iar este sunt pe ca sau din".split()
    ),
    "en": frozenset("the and of to with through which could can because is are by or from".split()),
}


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def default_strategy() -> str:
    return STRATEGY_PATH.read_text(encoding="utf-8").strip()


# The immutable section with the strategy marker still in it; refused when it is not the one whose
# hash the code fixes.
def immutable_prompt(language: Language) -> str:
    text = read_prompt(PROMPT_PATH, language)
    if STRATEGY_MARKER not in text or sha256_text(text) != IMMUTABLE_SHA256[language]:
        raise RuntimeError("KNOWLEDGE_L4_PROMPT_IMMUTABLE_CHANGED: the immutable section differs")
    return text


# The system prompt with the given strategy section (the default one when None).
def system_prompt(language: Language, strategy: str | None = None) -> str:
    return immutable_prompt(language).replace(STRATEGY_MARKER, strategy or default_strategy())


def verify_prompt(language: Language) -> str:
    return read_prompt(VERIFY_PROMPT_PATH, language)


def answer_schema() -> dict[str, Any]:
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "statement": text,
            "mechanism": {"type": "array", "items": {"type": "integer"}, "minItems": 1},
            "falsifier": text,
            "plausibility": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        },
        "required": ["statement", "mechanism", "falsifier", "plausibility"],
        "additionalProperties": False,
    }


def verify_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "checks": {
                "type": "array",
                "minItems": len(VERIFY_PARTS),
                "maxItems": len(VERIFY_PARTS),
                "items": {
                    "type": "object",
                    "properties": {
                        "part": {"type": "string", "enum": list(VERIFY_PARTS)},
                        "claimed": {"type": "boolean"},
                        "stated_in_inputs": {"type": "boolean"},
                        "links": {"type": "array", "items": {"type": "integer"}},
                    },
                    "required": ["part", "claimed", "stated_in_inputs", "links"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["checks"],
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class Sampling:
    """How a request is sampled: temperature, min_p and the thinking budget (0: thinking off)."""

    temperature: float = 0.0
    min_p: float = 0.0
    thinking_tokens: int = 0


GENERATION = Sampling(TEMPERATURE, MIN_P, THINKING_TOKENS)
VERIFICATION = Sampling()


# What changes how the model is asked and how its answers are read: the key of its answers in the
# cache, so a change to the budgets or the ranking never asks again for an unchanged message.
def generation_sha256(language: Language, strategy: str | None = None) -> str:
    return sha256_text(
        json.dumps(
            [
                OUTPUT_VERSION,
                system_prompt(language, strategy),
                verify_prompt(language),
                answer_schema(),
                verify_schema(),
                [GENERATION.temperature, GENERATION.min_p, GENERATION.thinking_tokens],
                MAX_OUTPUT_TOKENS,
                VERIFY_MAX_OUTPUT_TOKENS,
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# Everything that changes the run's items: the run's prompt hash (plan 6.5: the validation's phrases
# and thresholds belong to it), so a change makes the published level 6 outdated.
def prompt_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                generation_sha256(language),
                validation_constants(),
                dict(lbd.RANKING_MEASURES),
                kge.method_sha256(),
                sorted(lbd.EMPTY_LINK_TERMS),
                lbd.WEIGHT_STEP,
                lbd.MAX_WEIGHT,
                lbd.MIN_ANALOG_COSINE,
                lbd.MIN_ANALOG_SHARED,
                lbd.ANALOGS,
                lbd.GAP_MIN_TERMS,
                lbd.GAP_TERMS,
                lbd.MAX_PATHS,
                rules.RULES_VERSION,
                rules.MIN_PRODUCTS,
                rules.MIN_DOCUMENTS,
                rules.MIN_LIFT,
                NEW_HYPOTHESES,
                NEW_RULE_HYPOTHESES,
                NEW_CONNECTIONS,
                MODEL_ITEMS_MAX,
                POOL,
                MAX_PER_PRODUCT,
                GENERAL_PRODUCTS,
                PATH_PRECAUTIONS,
                WARNING_CONFLICTS,
                GAPS,
                _EXCESS_WORDS.pattern,
                SAMPLES,
                AGREEMENT_JACCARD,
                MAX_LINKS,
                THROUGH_SHOWN,
                DOSSIER_CHARS,
                PASSAGE_CHARS,
                {language: sorted(words) for language, words in _FUNCTION_WORDS.items()},
                DEDUP_COSINE,
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# The Merkle key of one request: the exact message, the sample's number, the generation hash and
# the model (a sample at temperature 1 is cached like any answer, so a resumed run reuses it).
def request_key(message: str, sample: int, generation_sha: str, model: str) -> str:
    return sha256_text(json.dumps([message, sample, generation_sha, model], ensure_ascii=False))


def unit_key(kind: str, product: str, condition: str) -> str:
    return f"{kind}|{product}|{condition}"


def plain(text: str, language: Language) -> str:
    return strip_diacritics(text) if language == "ro" else text


def name_of(key: str) -> str:
    return key.split(":", 1)[-1]


# --- The inputs of one candidate ------------------------------------------------------------


@dataclass(frozen=True)
class Evidence:
    """What the validation adds to the graph: the facts kept although their passages do not name
    both ends (they never carry a path alone) and the general link terms."""

    unanchored: frozenset[int] = frozenset()
    general: frozenset[str] = frozenset()

    def anchored(self, edge: LbdEdge) -> bool:
        return edge.fact_id not in self.unanchored


# The terms that at least GENERAL_PRODUCTS products have as a property or a constituent.
def general_terms(graph: Graph) -> frozenset[str]:
    held = (graph.matrices["property"].maximum(graph.matrices["contains"]) > 0).sum(axis=0)
    counts = [int(value) for value in held.A1] if hasattr(held, "A1") else list(held)
    return frozenset(
        key
        for key, count in zip(graph.nodes.keys, counts, strict=True)
        if count >= GENERAL_PRODUCTS and is_unlinked(key)
    )


@dataclass(frozen=True)
class Link:
    """One numbered line the model may cite: an edge of the validated graph with its fact and
    passage, an analogy (pattern N) or a level-5 rule. `role` says which end of the path it holds:
    first (from the product), second (to the condition), through_term and through_use (another
    product with the term that helps with the condition), analog, rule."""

    number: int
    role: str
    pattern: str
    src: str
    relation: str
    dst: str
    fact_id: int | None = None
    documents: frozenset[str] = frozenset()
    text: str = ""
    passage: str = ""
    heading: str = ""
    rule_key: str = ""
    # The fact's passages name both ends (always, on the strict relations).
    anchored: bool = True

    def edge(self) -> list[Any]:
        return [self.src, self.relation, self.dst, self.fact_id]


@dataclass(frozen=True)
class CandidateInput:
    """A candidate the model writes: its pair, how it was found and everything it is given."""

    kind: str
    product: str
    condition: str
    scopes: tuple[str, ...]
    measures: dict[str, float]
    links: tuple[Link, ...]
    robust: bool
    undecided: int
    theme: str = ""
    theme_id: int | None = None
    dossiers: tuple[tuple[str, str], ...] = ()
    dossier_ids: tuple[int, ...] = ()
    rule_ids: tuple[int, ...] = ()
    # The general link terms among the links.
    general: frozenset[str] = frozenset()
    # The pair's KGE score, its place in the KGE ranking and its neighbours (knowledge_kge).
    kge: Mapping[str, Any] | None = None

    @property
    def unit(self) -> str:
        return unit_key(self.kind, self.product, self.condition)

    @property
    def fact_ids(self) -> list[int]:
        return list(dict.fromkeys(link.fact_id for link in self.links if link.fact_id is not None))

    def allowed_keys(self) -> frozenset[str]:
        keys = {self.product, self.condition}
        for link in self.links:
            keys |= {link.src, link.dst}
        return frozenset(keys)


def _pattern_name(pattern: str) -> str:
    return {
        "P": "property",
        "K": "constituent",
        "S": "symptom (symptomatic only)",
        "N": "analog",
        "KGE": "learned analog (graph embedding)",
        "R": "level-3 rule",
    }.get(pattern, pattern)


# The other products' term and use edges that carry a path of pattern P or K to the condition.
def _through_pairs(graph: Graph, path: LinkPath, condition: str) -> list[tuple[LbdEdge, LbdEdge]]:
    pairs: list[tuple[LbdEdge, LbdEdge]] = []
    for other in path.through:
        terms = [
            edge
            for edge in graph.by_pair.get((other, path.term), ())
            if body_pattern(edge.relation, edge.dst)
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


# A path is grounded when its product's edge and one of its edges to the condition are anchored.
def grounded(graph: Graph, path: LinkPath, condition: str, evidence: Evidence) -> bool:
    return bool(path_legs(graph, path, condition, evidence))


# A path through a general term of pattern P or K is relevant only when the sources link the term
# to the condition directly (its `second` edges); any other path is. Requiring a specific term
# instead halved the hypotheses without making them more useful (E11c, run 49).
def relevant(path: LinkPath, evidence: Evidence) -> bool:
    return path.pattern not in ("P", "K") or path.term not in evidence.general or bool(path.second)


# A pair qualifies through a grounded path that is relevant, two grounded paths through distinct
# terms, or an anchored body edge of a level-5 rule (the rule stands for the term's relevance).
def qualifies(
    graph: Graph,
    paths: Sequence[LinkPath],
    condition: str,
    body: Sequence[LbdEdge],
    evidence: Evidence,
) -> bool:
    kept = [path for path in paths if grounded(graph, path, condition, evidence)]
    return (
        any(relevant(path, evidence) for path in kept)
        or len({path.term for path in kept}) >= 2
        or any(evidence.anchored(edge) for edge in body)
    )


def candidate_paths(graph: Graph, product: str, condition: str) -> list[LinkPath]:
    return lbd.link_paths(graph, product, condition, ("P", "K", "S", "N"), limit=10_000)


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


def _first_passage(passages: Mapping[int, Sequence[Passage]], fact_id: int) -> tuple[str, str]:
    found = passages.get(fact_id) or ()
    if not found:
        return "", ""
    return found[0].text[:PASSAGE_CHARS], found[0].heading


@dataclass
class _Numbering:
    passages: Mapping[int, Sequence[Passage]]
    bodies: Mapping[int, str]
    evidence: Evidence = field(default_factory=Evidence)
    links: list[Link] = field(default_factory=list)
    seen: dict[tuple[Any, ...], int] = field(default_factory=dict)

    def edge(self, edge: LbdEdge, role: str, pattern: str) -> None:
        key = (edge.fact_id, role)
        if key in self.seen or len(self.links) >= MAX_LINKS:
            return
        passage, heading = _first_passage(self.passages, edge.fact_id)
        self.seen[key] = len(self.links) + 1
        self.links.append(
            Link(
                len(self.links) + 1,
                role,
                pattern,
                edge.src,
                edge.relation,
                edge.dst,
                edge.fact_id,
                edge.documents,
                self.bodies.get(edge.fact_id, ""),
                passage,
                heading,
                anchored=self.evidence.anchored(edge),
            )
        )

    def other(
        self,
        role: str,
        pattern: str,
        src: str,
        relation: str,
        dst: str,
        text: str,
        rule_key: str = "",
    ) -> None:
        key = (src, relation, dst, role)
        if key in self.seen or len(self.links) >= MAX_LINKS:
            return
        self.seen[key] = len(self.links) + 1
        self.links.append(
            Link(
                len(self.links) + 1, role, pattern, src, relation, dst, text=text, rule_key=rule_key
            )
        )


# The numbered links of a candidate: a connection's direct edges first (context, never its
# mechanism), then the strongest paths, each with its product's edge, its edges to the condition
# and a few of the other products that carry it; the analogs; the rules and their body edges.
def candidate_links(
    graph: Graph,
    product: str,
    condition: str,
    paths: Sequence[LinkPath],
    candidate_rules: Sequence[Rule],
    body_edges: Sequence[LbdEdge],
    direct_edges: Sequence[LbdEdge],
    passages: Mapping[int, Sequence[Passage]],
    bodies: Mapping[int, str],
    language: Language,
    evidence: Evidence = Evidence(),
    neighbours: Sequence[kge.Neighbour] = (),
) -> tuple[Link, ...]:
    numbering = _Numbering(passages, bodies, evidence)
    for edge in direct_edges[:2]:
        numbering.edge(edge, "direct", "")
    for path in paths[: lbd.MAX_PATHS]:
        if path.pattern == "N":
            numbering.other(
                "analog",
                "N",
                product,
                "analog",
                path.term,
                f"similar property and constituent profile (cosine {path.similarity:.2f})",
            )
        for edge in path.first:
            numbering.edge(edge, "first", path.pattern)
        for edge in path.second[:2]:
            numbering.edge(edge, "second", path.pattern)
        for other in path.through[:THROUGH_SHOWN]:
            for edge in graph.by_pair.get((other, path.term), ())[:1]:
                numbering.edge(edge, "through_term", path.pattern)
            uses = [
                edge
                for edge in graph.by_pair.get((other, condition), ())
                if edge.relation in POSITIVE_RELATIONS
            ]
            for edge in uses[:1]:
                numbering.edge(edge, "through_use", path.pattern)
    # The KGE neighbours, as analogs (pattern N): a product close in the learned space whose use for
    # the condition the sources state.
    for neighbour in neighbours:
        shares = f"; shares: {', '.join(name_of(term) for term in neighbour.shared)}"
        numbering.other(
            "analog",
            "KGE",
            product,
            "analog",
            neighbour.product,
            "close in the learned embedding of the graph "
            f"(cosine {neighbour.cosine:.2f}{shares if neighbour.shared else ''})",
        )
        numbering.edge(neighbour.edge, "second", "KGE")
    for edge in body_edges:
        numbering.edge(edge, "first", "R")
    for rule in candidate_rules[:3]:
        numbering.other(
            "rule",
            "R",
            rule.body,
            rule.conclusion,
            rule.target,
            rule_text(rule, language),
            rule.key,
        )
    return tuple(numbering.links)


@dataclass(frozen=True)
class Chosen:
    """A pair the model will write about, with what found it: its paths on the validated graph,
    the level-5 rules that predict it and the product's body edges of those rules."""

    kind: str
    product: str
    condition: str
    measures: dict[str, float]
    paths: tuple[LinkPath, ...]
    rules: tuple[Rule, ...]
    body: tuple[LbdEdge, ...]
    direct: tuple[LbdEdge, ...]
    robust: bool
    scopes: tuple[str, ...]

    @property
    def unit(self) -> str:
        return unit_key(self.kind, self.product, self.condition)

    def edges(self) -> list[LbdEdge]:
        found = [*self.direct, *self.body]
        for path in self.paths:
            found += [*path.first, *path.second]
        return found


def _pair_measures(scores: Scores, scope: str, row: int, column: int) -> dict[str, float]:
    return {
        name: round(float(scores.measures[scope][name][row, column]), 4)
        for name in lbd.pair_measure_names(scores, scope)
    }


def chosen_pair(
    scores: Scores,
    kind: str,
    product: str,
    condition: str,
    scope: str = "all",
    evidence: Evidence = Evidence(),
) -> Chosen | None:
    """A pair with its paths, rules and robustness on the validated graph; None when nothing
    derives it any more or it does not qualify (no grounded and relevant path, see qualifies)."""
    graph = scores.graph
    row, column = graph.products.at.get(product), graph.conditions.at.get(condition)
    if row is None or column is None:
        return None
    paths = tuple(candidate_paths(graph, product, condition))
    applied = tuple(lbd.rules_for(scores, product, condition, "helps"))
    body = tuple(
        dict.fromkeys(
            edge
            for rule in applied
            for edge in graph.by_pair.get((product, rule.body), ())
            if edge.relation == rule.body_relation
        )
    )
    if not qualifies(graph, paths, condition, body, evidence):
        return None
    direct = tuple(
        edge
        for edge in graph.by_pair.get((product, condition), ())
        if edge.relation in POSITIVE_RELATIONS
    )
    scopes = tuple(
        pattern
        for pattern in ("P", "K", "S", "N")
        if scores.measures[pattern]["ltc"][row, column] > 0
    ) + (("R",) if applied else ())
    return Chosen(
        kind,
        product,
        condition,
        _pair_measures(scores, scope, row, column),
        paths,
        applied,
        body,
        direct,
        is_robust(graph, paths, condition, body, evidence),
        scopes,
    )


def choose(
    scores: Scores,
    scope: str,
    kind: str,
    exclude: Iterable[str],
    limit: int,
    evidence: Evidence = Evidence(),
) -> list[Chosen]:
    """The scope's best candidates by its ranking measure, the robust ones first (6.5, check 4: a
    single-source one never reaches the top), without the excluded units (tried or carried)."""
    if limit <= 0:
        return []
    skipped = set(exclude)
    pool: list[Chosen] = []
    for candidate in lbd.candidates(scores, scope, POOL):
        if unit_key(kind, candidate.product, candidate.condition) in skipped:
            continue
        found = chosen_pair(scores, kind, candidate.product, candidate.condition, scope, evidence)
        if found is not None:
            pool.append(found)
    pool.sort(key=lambda found: not found.robust)
    chosen: list[Chosen] = []
    per_product: dict[str, int] = {}
    for found in pool:
        if per_product.get(found.product, 0) < MAX_PER_PRODUCT:
            chosen.append(found)
            per_product[found.product] = per_product.get(found.product, 0) + 1
        if len(chosen) >= limit:
            break
    return chosen


def weak_pairs(
    scores: Scores, exclude: Iterable[str], limit: int | None, evidence: Evidence = Evidence()
) -> list[Chosen]:
    """Closed discovery (6.2): the uses only one book states, explained by at least two other link
    terms: the connections. Without a limit per product the order is round-robin: the best pair
    (by the ranking of `all`, the KGE score) of every product first, then the second best of each,
    and so on, so a hub product does not take all of them; `limit` None explores every pair
    left."""
    if limit is not None and limit <= 0:
        return []
    graph = scores.graph
    skipped = set(exclude)
    documents: dict[Pair, set[str]] = {}
    for edge in graph.edges:
        if (
            edge.relation in POSITIVE_RELATIONS
            and edge.src.startswith("herb:")
            and edge.dst.startswith("condition:")
            and evidence.anchored(edge)
        ):
            documents.setdefault((edge.src, edge.dst), set()).update(edge.documents)
    measures = scores.measures["all"]
    measure = lbd.RANKING_MEASURES["all"]
    if measure not in measures:
        raise RuntimeError("KNOWLEDGE_KGE_SCORES_MISSING: the run did not add the KGE scores")
    ranked: list[tuple[float, Pair]] = []
    for (product, condition), found in documents.items():
        row, column = graph.products.at[product], graph.conditions.at[condition]
        if len(found) == 1 and measures["ltc"][row, column] >= 2:
            ranked.append((float(measures[measure][row, column]), (product, condition)))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    by_product: dict[str, list[Pair]] = {}
    for _, found_pair in ranked:
        by_product.setdefault(found_pair[0], []).append(found_pair)
    rounds = zip_longest(*by_product.values())
    chosen: list[Chosen] = []
    for product, condition in (
        found_pair for group in rounds for found_pair in group if found_pair
    ):
        if unit_key("connection", product, condition) in skipped:
            continue
        pair = chosen_pair(scores, "connection", product, condition, "all", evidence)
        if pair is not None and pair.paths:
            chosen.append(pair)
        if limit is not None and len(chosen) >= limit:
            break
    chosen.sort(key=lambda found: not found.robust)
    return chosen


@dataclass(frozen=True)
class KgeExplanation:
    """A pair's place in the KGE ranking of `all` (0: not a candidate there), its score, its
    neighbours (knowledge_kge.neighbours) and its place in the Adamic-Adar ranking of `all`, which
    only marks the pairs both methods put on top (convergence)."""

    score: float
    rank: int
    neighbours: tuple[kge.Neighbour, ...]
    adamic_adar_rank: int = 0

    def attributes(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 4),
            "rank": self.rank,
            "neighbours": kge.neighbour_attributes(self.neighbours),
            "adamic_adar_rank": self.adamic_adar_rank,
        }


def candidate_input(
    chosen: Chosen,
    graph: Graph,
    passages: Mapping[int, Sequence[Passage]],
    bodies: Mapping[int, str],
    undecided: frozenset[int],
    theme: tuple[int, str] | None,
    dossiers: Mapping[str, tuple[int, str]],
    rule_ids: Mapping[str, int],
    linker: CatalogLinker,
    language: Language,
    evidence: Evidence = Evidence(),
    explained: KgeExplanation | None = None,
) -> CandidateInput:
    links = candidate_links(
        graph,
        chosen.product,
        chosen.condition,
        chosen.paths,
        chosen.rules,
        chosen.body,
        chosen.direct,
        passages,
        bodies,
        language,
        evidence,
        explained.neighbours if explained is not None else (),
    )
    labels = (
        (_display(chosen.product, linker, language), chosen.product),
        (_display(chosen.condition, linker, language), chosen.condition),
    )
    return CandidateInput(
        chosen.kind,
        chosen.product,
        chosen.condition,
        chosen.scopes,
        chosen.measures,
        links,
        chosen.robust,
        sum(1 for link in links if link.fact_id in undecided),
        theme[1] if theme else "",
        theme[0] if theme else None,
        tuple((label, dossiers[key][1]) for label, key in labels if key in dossiers),
        tuple(dossiers[key][0] for _, key in labels if key in dossiers),
        tuple(rule_ids[rule.key] for rule in chosen.rules if rule.key in rule_ids),
        frozenset(key for link in links for key in (link.src, link.dst) if key in evidence.general),
        explained.attributes() if explained is not None else None,
    )


def _link_line(link: Link) -> str:
    if link.role == "analog":
        return f"[{link.number}] analog product: {name_of(link.dst)} — {link.text}"
    if link.role == "rule":
        return f"[{link.number}] level-3 rule: {link.text}"
    documents = f"{len(link.documents)} documents" if link.documents else ""
    parts = [
        f"[{link.number}] {name_of(link.src)} --{link.relation}--> {name_of(link.dst)}",
        documents,
        f"fact: {link.text}" if link.text else "",
        f'passage: "{link.passage}"' if link.passage else "",
        f"section: {link.heading}" if link.heading else "",
        "" if link.anchored else "its passage does not name both ends",
    ]
    return " | ".join(part for part in parts if part)


def user_message(candidate: CandidateInput, hint: str = "") -> str:
    mode = (
        "open discovery: no source links the product to the condition; propose how it could help"
        if candidate.kind == "hypothesis"
        else "closed discovery: one source links them; explain through the other links why the "
        "product could help with the condition"
    )
    lines = [
        f"Product (A): {name_of(candidate.product)}",
        f"Condition (C): {name_of(candidate.condition)}",
        f"Task: {mode}.",
        "Patterns: "
        + ", ".join(
            _pattern_name(scope) for scope in candidate.scopes if scope in ("P", "K", "S", "N", "R")
        ),
    ]
    if candidate.theme:
        lines.append(f"Theme of the condition (level 3): {candidate.theme}")
    if hint:
        lines.append(f"Preferred strategy: {hint}")
    lines += ["", 'Links (cite them by number in "mechanism"):']
    lines += [_link_line(link) for link in candidate.links]
    for label, text in candidate.dossiers:
        lines += ["", f"Dossier of {label} (a synthesis of the library, not a source):", text]
    return "\n".join(lines)


# --- Reading the answers ---------------------------------------------------------------------


@dataclass
class Sample:
    """One answer, checked: kept or the reason it was not."""

    statement: str = ""
    mechanism: tuple[int, ...] = ()
    falsifier: str = ""
    plausibility: int = 0
    failure: str = ""
    terms: frozenset[str] = frozenset()

    @property
    def valid(self) -> bool:
        return not self.failure


# Link numbers ("[10]", "[13]-[15]") and a trailing "Mechanism: ..." copied into a text.
_CITATIONS = re.compile(r"\s*\[\d+\](?:\s*[-,\u2013]\s*\[\d+\])*")
_TRAILING_MECHANISM = re.compile(r"\s*\b(?:mechanism|mecanism)\s*:.*$", re.IGNORECASE)


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = _TRAILING_MECHANISM.sub("", _CITATIONS.sub("", value))
    return " ".join(text.split())


def _numbers(value: object, size: int) -> list[int]:
    found: list[int] = []
    for number in value if isinstance(value, list) else []:
        if isinstance(number, int) and 1 <= number <= size and number not in found:
            found.append(number)
    return found


# A text names only catalog entities its inputs name.
def _closed(text: str, allowed: frozenset[str], linker: CatalogLinker) -> bool:
    return not set(linker.terms_in(text)) - allowed


# A statement is in the run's language when the other language's function words do not outnumber
# its own ("Isop could help with Acnee because ..." in a Romanian run).
def in_language(text: str, language: Language) -> bool:
    words = normalized(text).split()
    other = "en" if language == "ro" else "ro"
    own = sum(1 for word in words if word in _FUNCTION_WORDS[language])
    return own >= sum(1 for word in words if word in _FUNCTION_WORDS[other])


# The link terms a mechanism goes through: what the product has (or its analog), what reaches the
# condition, what the other products share with it, a rule's body.
def mechanism_terms(candidate: CandidateInput, numbers: Sequence[int]) -> set[str]:
    links = {link.number: link for link in candidate.links}
    found: set[str] = set()
    for number in numbers:
        link = links[number]
        if link.role in ("first", "through_term", "analog"):
            found.add(link.dst)
        elif link.role in ("second", "rule"):
            found.add(link.src)
    return found - {candidate.product, candidate.condition, ""}


# The checks of `qualifies` on a mechanism: it reaches the condition through an anchored edge (or a
# rule), and a general term counts only with a direct link of it to the condition or a second term.
def mechanism_holds(candidate: CandidateInput, numbers: Sequence[int]) -> bool:
    links = [link for link in candidate.links if link.number in numbers]
    if not any(
        link.role == "rule" or (link.role in ("second", "through_use") and link.anchored)
        for link in links
    ):
        return False
    terms = mechanism_terms(candidate, numbers)
    direct = {link.src for link in links if link.role == "second"}
    return (
        any(term not in candidate.general for term in terms)
        or bool(terms & direct)
        or len(terms) >= 2
    )


def parse_sample(
    content: str,
    candidate: CandidateInput,
    linker: CatalogLinker,
    names: Names,
    language: Language,
    truncated: bool = False,
) -> Sample:
    """The deterministic checks of 6.1 and 6.2 on one answer: valid JSON; a statement naming the
    product and the condition and no catalog entity outside the inputs; a mechanism of given links
    from the product to the condition (the symbolic derivation: the links are the validated
    graph's edges of the declared patterns) that holds (mechanism_holds); the run's language."""
    if truncated:
        return Sample(failure="truncated")
    try:
        data = json.loads(content)
    except ValueError:
        return Sample(failure="invalid_json")
    if not isinstance(data, dict):
        return Sample(failure="invalid_json")
    statement = _text(data.get("statement"))
    if not statement or len(statement) > MAX_STATEMENT_CHARS:
        return Sample(failure="statement")
    if not in_language(statement, language):
        return Sample(failure="language")
    allowed = candidate.allowed_keys()
    text = normalized(statement)
    if not mentions(names.of(candidate.product), text) or not mentions(
        names.of(candidate.condition), text
    ):
        return Sample(failure="ends_not_named")
    if not _closed(statement, allowed, linker):
        return Sample(failure="outside_inputs")
    links = {link.number: link for link in candidate.links}
    mechanism = _numbers(data.get("mechanism"), len(candidate.links))
    roles = {links[number].role for number in mechanism}
    if not roles & _FROM_PRODUCT or not roles & _TO_CONDITION:
        return Sample(failure="mechanism")
    if not mechanism_holds(candidate, mechanism):
        return Sample(failure="mechanism_weak")
    falsifier = _text(data.get("falsifier"))
    if falsifier and not _closed(falsifier, allowed, linker):
        falsifier = ""
    plausibility = data.get("plausibility")
    terms = frozenset(
        key
        for number in mechanism
        for key in (links[number].src, links[number].dst)
        if key and key not in (candidate.product, candidate.condition)
    )
    return Sample(
        plain(statement, language),
        tuple(mechanism),
        plain(falsifier, language),
        plausibility if isinstance(plausibility, int) else 0,
        "",
        terms,
    )


def _jaccard(first: frozenset[str], second: frozenset[str]) -> float:
    union = first | second
    return len(first & second) / len(union) if union else 1.0


@dataclass(frozen=True)
class Agreement:
    """Self-consistency (6.3): the representative sample and how many valid samples share its
    mechanism's link terms."""

    chosen: Sample | None
    agreeing: int
    valid: int
    samples: int

    def attributes(self) -> dict[str, int]:
        return {"agreeing": self.agreeing, "valid": self.valid, "samples": self.samples}


def agreement(samples: Sequence[Sample]) -> Agreement:
    valid = [sample for sample in samples if sample.valid]
    if not valid:
        return Agreement(None, 0, 0, len(samples))
    scored = [
        (
            sum(1 for other in valid if _jaccard(sample.terms, other.terms) >= AGREEMENT_JACCARD),
            sample.plausibility,
            -index,
            sample,
        )
        for index, sample in enumerate(valid)
    ]
    agreeing, _, _, chosen = max(scored, key=lambda item: item[:3])
    return Agreement(chosen, agreeing, len(valid), len(samples))


def verify_message(candidate: CandidateInput, sample: Sample) -> str:
    cited = {number for number in sample.mechanism}
    lines = [
        f"Statement: {sample.statement}",
        "",
        "Inputs (the only allowed knowledge):",
        *(_link_line(link) for link in candidate.links if link.number in cited),
    ]
    return "\n".join(lines)


# The Chain-of-Verification answer as a signal (never decisive): the parts the statement claims and
# those of them the inputs do not state.
def parse_verification(content: str, truncated: bool = False) -> dict[str, Any]:
    if truncated:
        return {"failed": True}
    try:
        data = json.loads(content)
    except ValueError:
        return {"failed": True}
    checks = data.get("checks") if isinstance(data, dict) else None
    if not isinstance(checks, list):
        return {"failed": True}
    claimed: list[str] = []
    unsupported: list[str] = []
    for check in checks:
        if not isinstance(check, dict) or check.get("part") not in VERIFY_PARTS:
            continue
        if check.get("claimed") is True:
            claimed.append(str(check["part"]))
            if check.get("stated_in_inputs") is not True:
                unsupported.append(str(check["part"]))
    return {"claimed": sorted(set(claimed)), "unsupported": sorted(set(unsupported))}


# --- The items --------------------------------------------------------------------------------


def lbd_attributes(candidate: CandidateInput, mode: str) -> dict[str, Any]:
    terms: dict[str, dict[str, Any]] = {}
    for link in candidate.links:
        if link.role in ("rule", "analog"):
            term = link.dst if link.role == "analog" else link.src
        else:
            term = link.dst if link.role in ("first", "through_term") else link.src
        if term in (candidate.product, candidate.condition):
            continue
        entry = terms.setdefault(term, {"term": term, "pattern": link.pattern, "edges": []})
        if link.fact_id is not None:
            entry["edges"].append(link.edge())
    return {
        "mode": mode,
        "patterns": [scope for scope in candidate.scopes if scope in ("P", "K", "S", "N")],
        "a_key": candidate.product,
        "c_key": candidate.condition,
        "terms": list(terms.values()),
        "scores": candidate.measures,
        "novel": candidate.kind == "hypothesis",
    }


def model_item_attributes(
    candidate: CandidateInput,
    chosen: Sample,
    agreed: Agreement,
    verification: Mapping[str, Any],
) -> dict[str, Any]:
    links = {link.number: link for link in candidate.links}
    return {
        "unit": candidate.unit,
        "a_key": candidate.product,
        "c_key": candidate.condition,
        "keys": [candidate.product, candidate.condition],
        "lbd": lbd_attributes(candidate, "open" if candidate.kind == "hypothesis" else "closed"),
        "validation": {
            "robust": candidate.robust,
            "direction_undecided": candidate.undecided,
            "unanchored_links": sum(1 for link in candidate.links if not link.anchored),
            "labels": [] if candidate.robust else ["single_source"],
        },
        "mechanism": [links[number].edge() for number in chosen.mechanism],
        "falsifier": chosen.falsifier,
        "plausibility": chosen.plausibility,
        "agreement": agreed.attributes(),
        "convergence": convergence(candidate),
        "cove": dict(verification),
        "theme": candidate.theme,
        **({"kge": dict(candidate.kge)} if candidate.kge is not None else {}),
    }


# What found the pair (6.3, point 6): its LBD patterns and rules, "kge" when it is in the top
# kge.CONVERGENCE_TOP of the KGE ranking and "adamic_adar" when in the top ADAMIC_ADAR_TOP of
# Adamic-Adar. On the hidden test sets, of the KGE top 200 those also in the AA top 1,000 were a
# hidden pair 6.7x more often than the rest (1.50% against 0.22%; the most significant thresholds
# were 800-1,000, aiWork/e15-kge/aa_threshold.py, 2026-12-08), so the chat marks them
# (knowledge_view.methods); a label only, never a filter.
ADAMIC_ADAR_TOP = 1000


def convergence(candidate: CandidateInput) -> list[str]:
    found = list(candidate.scopes)
    for name, key, top in (
        ("kge", "rank", kge.CONVERGENCE_TOP),
        ("adamic_adar", "adamic_adar_rank", ADAMIC_ADAR_TOP),
    ):
        rank = int(candidate.kge.get(key, 0)) if candidate.kge is not None else 0
        if 0 < rank <= top:
            found.append(name)
    return found


def item_input_sha(candidate: CandidateInput, message: str, generation_sha: str) -> str:
    return sha256_text(json.dumps([candidate.unit, message, generation_sha], ensure_ascii=False))


# --- Precautions, safety conflicts and gaps, worded by the code -------------------------------


@dataclass(frozen=True)
class Derived:
    """An item the code words: its kind, text, attributes and parents (level-3 facts, level-5
    rules), and its origin."""

    kind: str
    product: str | None
    condition: str
    body: str
    attributes: dict[str, Any]
    facts: tuple[int, ...]
    rule_ids: tuple[int, ...] = ()
    origin: str = "corpus"

    @property
    def unit(self) -> str:
        return unit_key(self.kind, self.product or "", self.condition)


def _t(language: Language, key: str, **params: Any) -> str:
    return plain(tr(f"conversation.{key}", **params), language)


# A precaution's text, or a safety conflict's when the corpus recommends the product for the
# condition: the same reason after either opening.
def _caution_text(
    language: Language, conflict: bool, product: str, condition: str, reason: str
) -> str:
    key = "knowledge_l4_conflict" if conflict else "knowledge_l4_precaution"
    return _t(language, key, product=product, condition=condition, reason=reason)


def _display(key: str, linker: CatalogLinker, language: Language) -> str:
    return (
        linker.display_name(key, language)
        if key.split(":", 1)[0] in ("herb", "condition")
        else name_of(key)
    )


def _recommended(graph: Graph, product: str, condition: str) -> bool:
    return any(
        edge.relation in POSITIVE_RELATIONS for edge in graph.by_pair.get((product, condition), ())
    )


def path_precautions(
    scores: Scores,
    linker: CatalogLinker,
    language: Language,
    limit: int = PATH_PRECAUTIONS,
    evidence: Evidence = Evidence(),
) -> list[Derived]:
    """Pattern W on the validated graph (an `interacts` edge worded as a risk, or a warning about a
    term the condition causes, both anchored by the strict relations; a use of the term for the
    condition only when anchored): a precaution, or a safety conflict when the corpus recommends
    the product for the condition."""
    graph = scores.graph
    found: list[Derived] = []
    for candidate in lbd.candidates(scores, "W", POOL):
        paths = [
            path
            for path in lbd.link_paths(graph, candidate.product, candidate.condition, ("W",))
            if any(evidence.anchored(edge) for edge in path.second)
        ]
        if not paths:
            continue
        path = paths[0]
        first = path.first[0]
        product = _display(candidate.product, linker, language)
        condition = _display(candidate.condition, linker, language)
        term = _display(path.term, linker, language)
        key = (
            "knowledge_l4_reason_risk"
            if first.relation == "interacts"
            else "knowledge_l4_reason_warning"
        )
        reason = _t(language, key, product=product, condition=condition, term=term)
        conflict = _recommended(graph, candidate.product, candidate.condition)
        text = _caution_text(language, conflict, product, condition, reason)
        edges = [*path.first, *[edge for edge in path.second if evidence.anchored(edge)][:2]]
        found.append(
            Derived(
                "safety_conflict" if conflict else "precaution",
                candidate.product,
                candidate.condition,
                text,
                {
                    "source": "path",
                    "term": path.term,
                    "edges": [[e.src, e.relation, e.dst, e.fact_id] for e in edges],
                    "report": conflict,
                },
                tuple(dict.fromkeys(edge.fact_id for edge in edges)),
            )
        )
        if len(found) >= limit:
            break
    return found


# A warning about too much of the product ("consumul excesiv ... poate provoca diaree") is no
# conflict with its use for the condition it causes in excess.
_EXCESS_WORDS = re.compile(
    r"\b(?:excesiv\w*|in exces|exces de|excesul|doze mari|doza mare|supradoz\w*|cantitati mari"
    r"|excessive\w*|overdose|high doses?|large amounts?)\b"
)


def warning_conflicts(
    graph: Graph,
    warnings: Mapping[str, Sequence[tuple[str, str, str]]],
    linker: CatalogLinker,
    language: Language,
    limit: int = WARNING_CONFLICTS,
    evidence: Evidence = Evidence(),
) -> list[Derived]:
    """A use the corpus recommends (an anchored edge) against an existing contraindication or
    warning of the product that names the condition by one of its catalog names ("obstructie
    bronsica" is no "Bronsita"), unless it only warns about too much of the product (plan 6.1,
    origin `warning`): the warning is quoted verbatim and labelled by where it comes from, the
    model's knowledge or a documentary source (`warnings` are (kind, text, origin))."""
    found: list[Derived] = []
    for (product, condition), edges in sorted(graph.by_pair.items()):
        if not (product.startswith("herb:") and condition.startswith("condition:")):
            continue
        uses = [
            edge
            for edge in edges
            if edge.relation in POSITIVE_RELATIONS and evidence.anchored(edge)
        ]
        if not uses:
            continue
        against = [
            (kind, text, origin)
            for kind, text, origin in warnings.get(product, ())
            if kind in ("contraindication", "warning")
            and condition in linker.terms_in(text)
            and not _EXCESS_WORDS.search(normalized(text))
        ]
        if not against:
            continue
        _kind, warning, warning_origin = against[0]
        found.append(
            Derived(
                "safety_conflict",
                product,
                condition,
                _t(
                    language,
                    "knowledge_l4_warning_conflict_source"
                    if warning_origin == "source"
                    else "knowledge_l4_warning_conflict",
                    product=_display(product, linker, language),
                    condition=_display(condition, linker, language),
                    warning=warning,
                ),
                {
                    "source": "warning",
                    "warnings": [
                        {"kind": kind, "text": text, "origin": origin}
                        for kind, text, origin in against
                    ],
                    "edges": [[e.src, e.relation, e.dst, e.fact_id] for e in uses],
                    "report": True,
                },
                tuple(dict.fromkeys(edge.fact_id for edge in uses)),
                origin="warning",
            )
        )
    found.sort(
        key=lambda item: (
            -sum(len(e.documents) for e in graph.by_pair[(item.product or "", item.condition)]),
            item.unit,
        )
    )
    return found[:limit]


def gap_items(
    graph: Graph, linker: CatalogLinker, language: Language, limit: int = GAPS
) -> list[Derived]:
    """Pattern G: a condition whose main documented terms no product linked to it has."""
    found: list[Derived] = []
    for gap in lbd.gaps(graph)[:limit]:
        edges = [
            edge
            for term, _, _ in gap.terms
            for edge in graph.by_pair.get((term, gap.condition), ())
            if edge.relation in POSITIVE_RELATIONS
        ]
        found.append(
            Derived(
                "research_gap",
                None,
                gap.condition,
                _t(
                    language,
                    "knowledge_l4_gap",
                    condition=_display(gap.condition, linker, language),
                    terms=", ".join(f"„{name_of(term)}”" for term, _, _ in gap.terms),
                    products=gap.products,
                ),
                {
                    "terms": [term for term, _, _ in gap.terms],
                    "documented": gap.documented,
                    "products": gap.products,
                    "edges": [[e.src, e.relation, e.dst, e.fact_id] for e in edges],
                },
                tuple(dict.fromkeys(edge.fact_id for edge in edges)),
            )
        )
    return found


def derived_attributes(item: Derived) -> dict[str, Any]:
    keys = [key for key in (item.product, item.condition) if key]
    return {
        "unit": item.unit,
        "a_key": item.product,
        "c_key": item.condition,
        "keys": keys,
        **item.attributes,
    }


def derived_input_sha(item: Derived) -> str:
    return sha256_text(
        json.dumps([OUTPUT_VERSION, item.unit, item.body, sorted(item.facts)], ensure_ascii=False)
    )


# --- The verification loop against level 0 (check 6) -----------------------------------------


# The windows of level 0 (those of level 3) that name a wanted pair: (fragment, start, end, text).
def pair_windows(
    fragments: Iterable[tuple[str, str]],
    keys_in: Any,
    wanted: set[Pair],
) -> dict[Pair, list[tuple[str, int, int, str]]]:
    found: dict[Pair, list[tuple[str, int, int, str]]] = {}
    if not wanted:
        return found
    for sha, text in fragments:
        for window in split_windows(text):
            part = text[window.start : window.end]
            keys = set(keys_in(part))
            for pair in wanted:
                if pair[0] in keys and pair[1] in keys:
                    found.setdefault(pair, []).append((sha, window.start, window.end, part))
    return found


def confirmations(
    windows: Sequence[tuple[str, int, int, str]], condition: str, names: Names
) -> list[Confirmation]:
    found = []
    for sha, start, end, text in windows:
        verdict = confirmation(text, names.of(condition))
        if verdict != "silent":
            found.append(Confirmation(verdict, sha, start, end))
    return found


# --- The review sample ------------------------------------------------------------------------


def sample_of(items: Sequence[Any], size: int, seed: int) -> list[Any]:
    chosen = list(items)
    random.Random(seed).shuffle(chosen)
    return chosen[:size]
