"""Level 6 of the multilevel knowledge: hypotheses, connections, precautions and research gaps
(plan 6.1-6.5, stage E11c).

Pure functions (the prompt files and the texts are the only things read). The candidates come from
the literature-based discovery (knowledge_lbd) run on the graph of the edges the deterministic
validation kept (knowledge_l4_validation), ranked by the learned link prediction (KGE,
knowledge_kge; Adamic-Adar until 2026-12-07), the robust ones first. The code builds the candidate's
chains (plan 2026-12-12): whole paths from the product to the condition whose every edge is anchored
in its passage, through a link term, another product that has it, a level-5 rule or a product close
in the KGE space, or an effect on a process or a microbe that another product shares (pattern M).
What only acts on an organ, or is a form of the condition's name, gives a chain that accompanies the
others and never makes a mechanism (SUPPORTING). A chain through a general term (one GENERAL_PRODUCTS products share) that only
another product carries to the condition counts only together with a chain that goes through a second
term and the same other product. The
model writes only the hypotheses and the connections, two to four samples per candidate
(self-consistency), from the numbered chains (the level-3 facts with their passages), the level-4
dossiers of the product and the condition and the level-5 theme of the condition: it picks chains and
words them. A sample is kept only when it is in the run's language, its chains make a mechanism and
it names no catalog entity besides theirs; every pair with a valid sample is published, labelled with
how many samples agree (D1). For the hypotheses a second request at temperature 0 asks which parts of
the statement the inputs state (Chain-of-Verification), a signal only. A published item is kept by
the next run only while its chains pass the same checks on the new graph. The precautions, the safety
conflicts and the research gaps are worded by the code from the interactions, the products' existing
warnings and the gaps; the model writes no precaution (its own were model knowledge, gate of E11c)
and the level-5 `unsafe` rules give none (all ten judged were false).
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import zip_longest
from pathlib import Path
from typing import Any

import numpy as np

from backend.ai import knowledge_kge as kge
from backend.ai import knowledge_lbd as lbd
from backend.ai import knowledge_rules as rules
from backend.ai.knowledge_consolidation import (
    POSITIVE_RELATIONS,
    is_unlinked,
)
from backend.ai.knowledge_facts import CatalogLinker, strip_diacritics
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
from backend.ai.knowledge_lbd import Graph, LbdEdge, LinkPath, NamedWindow, Pair, Scores
from backend.ai.knowledge_rules import Rule
from backend.ai.knowledge_theme_patterns import rule_text
from backend.core.language import Language, read_prompt
from backend.core.texts import tr

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_system.md"
VERIFY_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_verify_system.md"
# The system prompt has two sections: the immutable one (closed world, answer fields, language
# rules) with the marker where the strategy section goes, and the strategy section. The immutable
# section's hash is fixed here: an edit to the file must change it on purpose. The automatic
# rewriting of the strategy (plan 6.4, D17) was removed on 2026-12-13: its gain threshold was below
# the noise of its 30 + 30 pairs (plan 2026-12-12, D4).
STRATEGY_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_strategy.md"
STRATEGY_MARKER = "{strategy}"
IMMUTABLE_SHA256: Mapping[Language, str] = {
    "ro": "203877805c1b6ed04d96c033326c443f7d3fdfd1438c16613a2ba96b088ae93a",
    "en": "92f744afe8c22e16843525c413781409503e1b97c86e3d5ac06dc6b57fda73fe",
}
# Bumped when the meaning of the stored output changes, so the cache and the runs start over.
OUTPUT_VERSION = 3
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
# The hub products (many terms) lead every ranking, and the best documented conditions gather the
# hypotheses (Guta had 15 of 146): at most this many new hypotheses per product and per condition.
MAX_PER_PRODUCT = 3
MAX_PER_CONDITION = 3
# A link term that this many products have (property or constituent) is general: "diuretic",
# "carminativ", "antiinflamatoare". Through another product alone it links unrelated conditions
# (gate of E11c: "papadie -> Nevralgie prin diuretic", "busuioc -> Guta prin carminativ").
GENERAL_PRODUCTS = 30
# The properties that harm: never the link term of a chain, of a rule or of an analogy's wording.
# Shared with a product that helps, they read as a reason to use a dangerous plant ("Cucuta ar
# putea ajuta la Amigdalita deoarece plantele toxice ...", run 148; the user's decision of
# 2026-12-14). Level 3 no longer makes these, nor `citotoxic`, `narcotic` and `emetic`, property
# edges (plan 2026-12-15, N2); the list still guards a level 3 published before that.
HARMFUL_TERMS = frozenset(
    f"property:{name}"
    for name in (
        "abortiv",
        "alergeni",
        "cancerigen",
        "deprimant cardiaca",
        "genotoxica",
        "hepatotoxica",
        "iritant",
        "otravitoare",
        "toxic",
    )
)
# Self-consistency (plan 6.3): independent samples per candidate, with thinking; the first
# FIRST_SAMPLES are enough when they are all valid and agree (`settled`). The temperature is the
# lowest one tried, which gave the most valid answers (plan 2026-12-12, C8), min_p keeping the text
# coherent.
SAMPLES = 4
FIRST_SAMPLES = 2
TEMPERATURE = 0.8
MIN_P = 0.1
# 512 gave the valid answers, the agreement and the errors of 1,024 for 43% fewer tokens; without
# thinking the rates held, but 12 statements of 40 read false or outside their chains, against 5
# (plan 2026-12-12, F5).
THINKING_TOKENS = 512
MAX_OUTPUT_TOKENS = 1_536
VERIFY_MAX_OUTPUT_TOKENS = 1_024
# Two samples agree when the link terms of their mechanisms overlap this much (Jaccard).
AGREEMENT_JACCARD = 0.5
# What the model is given of a candidate: the distinct links of its chains, the other products
# shown per term, the rules and a connection's own edges.
MAX_LINKS = 24
THROUGH_SHOWN = 2
RULES_SHOWN = 3
DIRECT_SHOWN = 2
# The chains one statement may stand on: it is one or two sentences.
MAX_CHAINS_PICKED = 3
DOSSIER_CHARS = 600
PASSAGE_CHARS = 400
MAX_STATEMENT_CHARS = 500
# A new model item this close to an earlier one of the run (cosine) is a duplicate (plan 6.1).
DEDUP_COSINE = 0.95
# Chain-of-Verification: the kinds it is asked for (it flagged 6% of the items, a request for each;
# plan 2026-12-12, D5) and the parts of a statement it asks about (plan 6.1, point 3).
VERIFIED_KINDS = ("hypothesis",)
VERIFY_PARTS = ("mechanism", "dose", "effect", "population")
# The words that tell a statement's language (a statement in the other one is rejected).
_FUNCTION_WORDS: Mapping[str, frozenset[str]] = {
    "ro": frozenset(
        "si de la cu prin care ar putea poate deoarece datorita iar este sunt pe ca sau din".split()
    ),
    "en": frozenset("the and of to with through which could can because is are by or from".split()),
}


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# The immutable section with the strategy marker still in it; refused when it is not the one whose
# hash the code fixes.
def immutable_prompt(language: Language) -> str:
    text = read_prompt(PROMPT_PATH, language)
    if STRATEGY_MARKER not in text or sha256_text(text) != IMMUTABLE_SHA256[language]:
        raise RuntimeError("KNOWLEDGE_L4_PROMPT_IMMUTABLE_CHANGED: the immutable section differs")
    return text


def system_prompt(language: Language) -> str:
    strategy = STRATEGY_PATH.read_text(encoding="utf-8").strip()
    return immutable_prompt(language).replace(STRATEGY_MARKER, strategy)


def verify_prompt(language: Language) -> str:
    return read_prompt(VERIFY_PROMPT_PATH, language)


# The answer to a candidate with this many chains: the picked ones first, so the statement is
# written after them.
def answer_schema(chains: int) -> dict[str, Any]:
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "chains": {
                "type": "array",
                "items": {"type": "integer", "enum": list(range(1, chains + 1))},
                "minItems": 1,
                "maxItems": min(chains, MAX_CHAINS_PICKED),
            },
            "statement": text,
            "falsifier": text,
            "plausibility": {"type": "integer", "enum": [1, 2, 3, 4, 5]},
        },
        "required": ["chains", "statement", "falsifier", "plausibility"],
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
def generation_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                OUTPUT_VERSION,
                system_prompt(language),
                verify_prompt(language),
                # The number of chains is in the message.
                answer_schema(MAX_CHAINS_PICKED),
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
                sorted(lbd.GAP_KINDS),
                lbd.MAX_PATHS,
                sorted(lbd.EFFECT_RELATIONS),
                SUPPORTING_SHOWN,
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
                MAX_PER_CONDITION,
                GENERAL_PRODUCTS,
                sorted(HARMFUL_TERMS),
                PATH_PRECAUTIONS,
                WARNING_CONFLICTS,
                GAPS,
                _EXCESS_WORDS.pattern,
                _MAY_CAUSE_WORDS.pattern,
                _ADVICE_WORDS.pattern,
                SAMPLES,
                FIRST_SAMPLES,
                VERIFIED_KINDS,
                AGREEMENT_JACCARD,
                MAX_LINKS,
                THROUGH_SHOWN,
                RULES_SHOWN,
                DIRECT_SHOWN,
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
# the model (a warm sample is cached like any answer, so a resumed run reuses it).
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


@dataclass(frozen=True)
class Link:
    """One link of a chain: an edge of the validated graph with its fact and passage, an analogy
    (patterns N and KGE) or a level-5 rule (`rule_key`), worded in `text`."""

    src: str
    relation: str
    dst: str
    fact_id: int | None = None
    documents: frozenset[str] = frozenset()
    text: str = ""
    passage: str = ""
    heading: str = ""
    rule_key: str = ""

    def edge(self) -> list[Any]:
        return [self.src, self.relation, self.dst, self.fact_id]


def _edge_link(edge: LbdEdge) -> Link:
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
        }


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


@dataclass(frozen=True)
class CandidateInput:
    """A candidate the model writes: its pair, how it was found and everything it is given. The
    chains are numbered from 1 in their order; `direct` holds a connection's own edges, context that
    is never its mechanism."""

    kind: str
    product: str
    condition: str
    scopes: tuple[str, ...]
    measures: dict[str, float]
    chains: tuple[Chain, ...]
    direct: tuple[Link, ...]
    robust: bool
    undecided: int
    theme: str = ""
    theme_id: int | None = None
    dossiers: tuple[tuple[str, str], ...] = ()
    dossier_ids: tuple[int, ...] = ()
    rule_ids: tuple[int, ...] = ()
    # The pair's KGE score, its place in the KGE ranking and its neighbours (knowledge_kge).
    kge: Mapping[str, Any] | None = None

    @property
    def unit(self) -> str:
        return unit_key(self.kind, self.product, self.condition)

    @property
    def links(self) -> list[Link]:
        return list(dict.fromkeys([*self.direct, *chain_links(self.chains)]))

    @property
    def fact_ids(self) -> list[int]:
        return list(dict.fromkeys(link.fact_id for link in self.links if link.fact_id is not None))


# The distinct links of some chains, in their order.
def chain_links(chains: Iterable[Chain]) -> list[Link]:
    return list(dict.fromkeys(link for chain in chains for link in chain.links))


def _pattern_name(pattern: str) -> str:
    return {
        "P": "property",
        "K": "constituent",
        "S": "symptom (symptomatic only)",
        "N": "analog",
        "M": "same effect on the body",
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
        return [Chain("N", path.term, (analog, _edge_link(edge))) for edge in ends]
    starts = [_edge_link(edge) for edge in path.first if evidence.anchored(edge)]
    found = [
        Chain(path.pattern, path.term, (start, _edge_link(edge)))
        for start in starts
        for edge in ends
    ]
    specific = path.term not in evidence.general
    found += [
        Chain(
            path.pattern,
            path.term,
            (start, _edge_link(term), _edge_link(use)),
            specific,
            use.src,
        )
        for start in starts
        for term, use in _through_pairs(graph, path, condition)
        if evidence.anchored(term) and evidence.anchored(use)
    ]
    return found


# The chains of the level-5 rules that predict the pair: the product's anchored edge to a rule's
# body, then the rule, which stands for the term's relevance whatever the term.
def rule_chains(
    graph: Graph, product: str, applied: Iterable[Rule], evidence: Evidence
) -> list[Chain]:
    return [
        Chain(
            "R",
            rule.body,
            (_edge_link(edge), Link(rule.body, rule.conclusion, rule.target, rule_key=rule.key)),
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
        shared = [name_of(term) for term in near.shared if term not in HARMFUL_TERMS]
        shares = f"; shares: {', '.join(shared)}" if shared else ""
        text = f"close in the learned embedding of the graph (cosine {near.cosine:.2f}{shares})"
        analog = _analog_link(product, near.product, text)
        found.append(Chain("KGE", near.product, (analog, _edge_link(near.edge))))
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
                Chain(SUPPORTING, edge.dst, (_edge_link(edge), _edge_link(end)), False)
                for end in graph.by_pair.get((condition, edge.dst), ())
                if end.relation == "affects" and evidence.anchored(end)
            ]
        elif edge.relation in POSITIVE_RELATIONS and edge.dst in forms:
            form = Link(
                edge.dst, lbd.FORM_OF, condition, text="the name is a form of the condition's"
            )
            found.append(Chain(SUPPORTING, edge.dst, (_edge_link(edge), form), False))
    return found[:SUPPORTING_SHOWN]


def candidate_paths(graph: Graph, product: str, condition: str) -> list[LinkPath]:
    found = lbd.link_paths(graph, product, condition, lbd.LINK_PATTERNS, limit=10_000)
    return [path for path in found if path.term not in HARMFUL_TERMS]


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
def _shown(by_path: Sequence[Sequence[Chain]], by_rules: Sequence[Chain]) -> list[Chain]:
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


@dataclass(frozen=True)
class Chosen:
    """A pair the model will write about, with what found it: its paths on the validated graph,
    the level-5 rules that predict it, the product's body edges of those rules and the chains it
    may be given (_shown)."""

    kind: str
    product: str
    condition: str
    measures: dict[str, float]
    paths: tuple[LinkPath, ...]
    rules: tuple[Rule, ...]
    body: tuple[LbdEdge, ...]
    direct: tuple[LbdEdge, ...]
    chains: tuple[Chain, ...]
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

    # The facts whose texts its candidate may show.
    def shown_facts(self) -> set[int]:
        return {edge.fact_id for edge in self.direct} | {
            link.fact_id for link in chain_links(self.chains) if link.fact_id is not None
        }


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
    """A pair with its paths, rules, chains and robustness on the validated graph; None when nothing
    derives it any more or its chains make no mechanism (holds)."""
    graph = scores.graph
    row, column = graph.products.at.get(product), graph.conditions.at.get(condition)
    if row is None or column is None:
        return None
    paths = tuple(candidate_paths(graph, product, condition))
    applied = tuple(
        rule
        for rule in lbd.rules_for(scores, product, condition, "helps")
        if rule.body not in HARMFUL_TERMS
    )
    body = tuple(
        dict.fromkeys(
            edge
            for rule in applied
            for edge in graph.by_pair.get((product, rule.body), ())
            if edge.relation == rule.body_relation
        )
    )
    *by_path, by_rules = grounded_chains(graph, product, condition, paths, applied, evidence)
    chains = _shown(by_path, by_rules)
    if not holds(chains):
        return None
    chains += supporting_chains(graph, product, condition, evidence)
    direct = tuple(
        edge
        for edge in graph.by_pair.get((product, condition), ())
        if edge.relation in POSITIVE_RELATIONS
    )
    scopes = tuple(
        pattern for pattern in lbd.LINK_PATTERNS if scores.measures[pattern]["ltc"][row, column] > 0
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
        tuple(chains),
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
    taken: Iterable[Chosen] = (),
) -> list[Chosen]:
    """The scope's best candidates by its ranking measure, the robust ones first (6.5, check 4: a
    single-source one never reaches the top), without the excluded units (tried or carried); at most
    MAX_PER_PRODUCT per product and MAX_PER_CONDITION per condition, those `taken` by an earlier
    scope of the run included."""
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
    earlier = list(taken)
    per_product = Counter(found.product for found in earlier)
    per_condition = Counter(found.condition for found in earlier)
    for found in pool:
        if (
            per_product[found.product] < MAX_PER_PRODUCT
            and per_condition[found.condition] < MAX_PER_CONDITION
        ):
            chosen.append(found)
            per_product[found.product] += 1
            per_condition[found.condition] += 1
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


def _first_passage(passages: Mapping[int, Sequence[Passage]], fact_id: int) -> tuple[str, str]:
    found = passages.get(fact_id) or ()
    if not found:
        return "", ""
    return found[0].text[:PASSAGE_CHARS], found[0].heading


# The chains a candidate is given, numbered in this order: those that may stand alone first (the
# paths by strength, the rules, the KGE neighbours the analogs do not already name), then those
# through a general term; whole chains, as long as their distinct links fit in MAX_LINKS.
def candidate_chains(chosen: Chosen, neighbours: Sequence[kge.Neighbour] = ()) -> list[Chain]:
    analogs = {chain.term for chain in chosen.chains if chain.pattern == "N"}
    near = [
        chain for chain in neighbour_chains(chosen.product, neighbours) if chain.term not in analogs
    ]
    alone = [chain for chain in chosen.chains if chain.specific]
    ordered = [*alone, *near, *(chain for chain in chosen.chains if not chain.specific)]
    kept: list[Chain] = []
    links: set[Link] = set()
    for chain in ordered:
        if len(links | set(chain.links)) <= MAX_LINKS:
            kept.append(chain)
            links |= set(chain.links)
    return kept


def candidate_input(
    chosen: Chosen,
    passages: Mapping[int, Sequence[Passage]],
    bodies: Mapping[int, str],
    undecided: frozenset[int],
    theme: tuple[int, str] | None,
    dossiers: Mapping[str, tuple[int, str]],
    rule_ids: Mapping[str, int],
    linker: CatalogLinker,
    language: Language,
    explained: KgeExplanation | None = None,
) -> CandidateInput:
    rule_texts = {rule.key: rule_text(rule, language) for rule in chosen.rules}

    def worded(link: Link) -> Link:
        if link.rule_key:
            return replace(link, text=rule_texts[link.rule_key])
        if link.fact_id is None:
            return link
        passage, heading = _first_passage(passages, link.fact_id)
        text = bodies.get(link.fact_id, "")
        return replace(link, text=text, passage=passage, heading=heading)

    chains = tuple(
        replace(chain, links=tuple(worded(link) for link in chain.links))
        for chain in candidate_chains(chosen, explained.neighbours if explained is not None else ())
    )
    direct = tuple(worded(_edge_link(edge)) for edge in chosen.direct[:DIRECT_SHOWN])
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
        chains,
        direct,
        chosen.robust,
        sum(1 for link in chain_links(chains) if link.fact_id in undecided),
        theme[1] if theme else "",
        theme[0] if theme else None,
        tuple((label, dossiers[key][1]) for label, key in labels if key in dossiers),
        tuple(dossiers[key][0] for _, key in labels if key in dossiers),
        tuple(rule_ids[rule.key] for rule in chosen.rules if rule.key in rule_ids),
        explained.attributes() if explained is not None else None,
    )


def _link_line(link: Link) -> str:
    if link.relation == ANALOG:
        return f"analog product: {name_of(link.dst)} — {link.text}"
    if link.rule_key:
        return f"level-3 rule: {link.text}"
    parts = [
        f"{name_of(link.src)} --{link.relation}--> {name_of(link.dst)}",
        f"{len(link.documents)} documents" if link.documents else "",
        f"fact: {link.text}" if link.text else "",
        f'passage: "{link.passage}"' if link.passage else "",
        f"section: {link.heading}" if link.heading else "",
    ]
    return " | ".join(part for part in parts if part)


# The numbered chains, each with its links in order below; a link an earlier chain already gave is
# named again without its fact and passage.
def _chain_lines(chains: Sequence[Chain]) -> list[str]:
    lines: list[str] = []
    given: set[Link] = set()
    for number, chain in enumerate(chains, start=1):
        through = f", through {name_of(chain.via)}" if chain.via else ""
        alone = (
            ""
            if chain.specific
            else "; only context, never enough"
            if chain.pattern == SUPPORTING
            else "; common term, not enough alone"
        )
        lines.append(
            f"Chain {number} ({_pattern_name(chain.pattern)}: {name_of(chain.term)}{through}{alone}):"
        )
        for link in chain.links:
            if link in given and link.fact_id is not None:
                text = f"{name_of(link.src)} --{link.relation}--> {name_of(link.dst)} (given above)"
            else:
                text = _link_line(link)
            lines.append(f"  - {text}")
            given.add(link)
    return lines


def user_message(candidate: CandidateInput) -> str:
    mode = (
        "open discovery: no source links the product to the condition; propose how it could help"
        if candidate.kind == "hypothesis"
        else "closed discovery: one source links them; explain through the chains why the product "
        "could help with the condition"
    )
    lines = [
        f"Product (A): {name_of(candidate.product)}",
        f"Condition (C): {name_of(candidate.condition)}",
        f"Task: {mode}.",
    ]
    if candidate.theme:
        lines.append(f"Theme of the condition (level 3): {candidate.theme}")
    lines += ["", 'Chains from A to C (pick them by number in "chains"):']
    lines += _chain_lines(candidate.chains)
    if candidate.direct:
        lines += ["", "The direct link one source makes (what to explain, never the explanation):"]
        lines += [f"  - {_link_line(link)}" for link in candidate.direct]
    for label, text in candidate.dossiers:
        lines += ["", f"Dossier of {label} (a synthesis of the library, not a source):", text]
    return "\n".join(lines)


# --- Reading the answers ---------------------------------------------------------------------


@dataclass
class Sample:
    """One answer, checked: kept or the reason it was not. `chains` are the numbers it picked,
    `terms` their link terms."""

    statement: str = ""
    chains: tuple[int, ...] = ()
    falsifier: str = ""
    plausibility: int = 0
    failure: str = ""
    terms: frozenset[str] = frozenset()
    # The words of the statement that the corpus never uses ("constiutente", "tratatoare").
    unknown: int = 0

    @property
    def valid(self) -> bool:
        return not self.failure


# Chain or link numbers ("[10]", "[13]-[15]", "(Chain 2)") and a trailing "Mechanism: ..." copied
# into a text.
_CITATIONS = re.compile(
    r"\s*\[\d+\](?:\s*[-,–]\s*\[\d+\])*"
    r"|\s*\((?:chains?|lant(?:ul|uri|urile)?)\s+\d+(?:\s*(?:,|and|si|-)\s*\d+)*\)",
    re.IGNORECASE,
)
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


# The catalog entities some chains name: their nodes, and the ones an unlinked node's own name
# contains ("suc de lamaie").
def _named_by(chains: Iterable[Chain], linker: CatalogLinker) -> set[str]:
    nodes = {key for chain in chains for key in chain.nodes()}
    return nodes | {
        key for node in nodes if is_unlinked(node) for key in linker.terms_in(name_of(node))
    }


# A statement is in the run's language when the other language's function words do not outnumber
# its own ("Isop could help with Acnee because ..." in a Romanian run).
def in_language(text: str, language: Language) -> bool:
    words = normalized(text).split()
    other = "en" if language == "ro" else "ro"
    own = sum(1 for word in words if word in _FUNCTION_WORDS[language])
    return own >= sum(1 for word in words if word in _FUNCTION_WORDS[other])


_WORDS = re.compile(r"[a-z]{4,}")


# The words of a text, from four letters on, as the corpus and the statements are compared.
def words_of(text: str) -> set[str]:
    return set(_WORDS.findall(strip_diacritics(text).lower()))


# The checks of one statement against the chains it stands on, a new answer's or a published item's
# (6.1, 6.2; plan 2026-12-12, C1 and C4): its length and language, both ends named, the chains a
# mechanism, and no catalog entity besides those of its chains. "" when it passes.
def statement_failure(
    statement: str,
    product: str,
    condition: str,
    chains: Sequence[Chain],
    linker: CatalogLinker,
    names: Names,
    language: Language,
) -> str:
    if not statement or len(statement) > MAX_STATEMENT_CHARS:
        return "statement"
    if not in_language(statement, language):
        return "language"
    text = normalized(statement)
    if not mentions(names.of(product), text) or not mentions(names.of(condition), text):
        return "ends_not_named"
    if not chains:
        return "chains"
    if not holds(chains):
        return "chains_weak"
    if set(linker.terms_in(statement)) - _named_by(chains, linker) - {product, condition}:
        return "outside_chains"
    return ""


def parse_sample(
    content: str,
    candidate: CandidateInput,
    linker: CatalogLinker,
    names: Names,
    language: Language,
    vocabulary: frozenset[str],
    truncated: bool = False,
) -> Sample:
    """The deterministic checks on one answer: valid JSON, then those of its statement against the
    chains it picked (statement_failure). `vocabulary` holds the corpus' words."""
    if truncated:
        return Sample(failure="truncated")
    try:
        data = json.loads(content)
    except ValueError:
        return Sample(failure="invalid_json")
    if not isinstance(data, dict):
        return Sample(failure="invalid_json")
    statement = _text(data.get("statement"))
    numbers = _numbers(data.get("chains"), len(candidate.chains))
    picked = [candidate.chains[number - 1] for number in numbers]
    failure = statement_failure(
        statement, candidate.product, candidate.condition, picked, linker, names, language
    )
    if failure:
        return Sample(failure=failure)
    falsifier = _text(data.get("falsifier"))
    allowed = _named_by(candidate.chains, linker) | {candidate.product, candidate.condition}
    if falsifier and set(linker.terms_in(falsifier)) - allowed:
        falsifier = ""
    plausibility = data.get("plausibility")
    return Sample(
        plain(statement, language),
        tuple(numbers),
        plain(falsifier, language),
        plausibility if isinstance(plausibility, int) else 0,
        "",
        frozenset(chain.term for chain in picked),
        len(words_of(statement) - vocabulary),
    )


def _jaccard(first: frozenset[str], second: frozenset[str]) -> float:
    union = first | second
    return len(first & second) / len(union) if union else 1.0


@dataclass(frozen=True)
class Agreement:
    """Self-consistency (6.3): the representative sample (the one most others agree with, then the
    one with the fewest words the corpus never uses) and how many valid samples share its
    mechanism's link terms, of those asked."""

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
            -sample.unknown,
            -index,
            sample,
        )
        for index, sample in enumerate(valid)
    ]
    agreeing, _, _, chosen = max(scored, key=lambda item: item[:3])
    return Agreement(chosen, agreeing, len(valid), len(samples))


# The first samples settle a candidate when all of them are valid and agree; otherwise the rest are
# asked (plan 2026-12-12, P1).
def settled(samples: Sequence[Sample]) -> bool:
    return bool(samples) and agreement(samples).agreeing == len(samples)


def picked_chains(candidate: CandidateInput, sample: Sample) -> list[Chain]:
    return [candidate.chains[number - 1] for number in sample.chains]


def verify_message(candidate: CandidateInput, sample: Sample) -> str:
    links = chain_links(picked_chains(candidate, sample))
    lines = [
        f"Statement: {sample.statement}",
        "",
        "Inputs (the only allowed knowledge):",
        *(f"[{number}] {_link_line(link)}" for number, link in enumerate(links, start=1)),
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
    for chain in candidate.chains:
        entry = terms.setdefault(
            chain.term, {"term": chain.term, "pattern": chain.pattern, "edges": []}
        )
        for link in chain.links:
            if link.fact_id is not None and link.edge() not in entry["edges"]:
                entry["edges"].append(link.edge())
    return {
        "mode": mode,
        "patterns": [scope for scope in candidate.scopes if scope in lbd.LINK_PATTERNS],
        "a_key": candidate.product,
        "c_key": candidate.condition,
        "terms": list(terms.values()),
        "scores": candidate.measures,
        "novel": candidate.kind == "hypothesis",
    }


# What an item keeps of its mechanism: the chains it stands on, so a later run checks them again
# (rechecked), and their links as one list.
def mechanism_attributes(chains: Sequence[Chain]) -> dict[str, Any]:
    return {
        "chains": [chain.row() for chain in chains],
        "mechanism": [link.edge() for link in chain_links(chains)],
    }


def model_item_attributes(
    candidate: CandidateInput,
    chosen: Sample,
    agreed: Agreement,
    verification: Mapping[str, Any],
) -> dict[str, Any]:
    chains = picked_chains(candidate, chosen)
    return {
        "unit": candidate.unit,
        "a_key": candidate.product,
        "c_key": candidate.condition,
        "keys": [candidate.product, candidate.condition],
        "lbd": lbd_attributes(candidate, "open" if candidate.kind == "hypothesis" else "closed"),
        "validation": {
            "robust": candidate.robust,
            "specific": any(chain.specific for chain in chains),
            "direction_undecided": candidate.undecided,
            "labels": [] if candidate.robust else ["single_source"],
        },
        **mechanism_attributes(chains),
        "falsifier": chosen.falsifier,
        "plausibility": chosen.plausibility,
        "agreement": agreed.attributes(),
        "convergence": convergence(candidate),
        "cove": dict(verification),
        "theme": candidate.theme,
        **({"kge": dict(candidate.kge)} if candidate.kge is not None else {}),
    }


# The chains of a published item on the new graph (plan 2026-12-12, C4), with the checks a new
# sample passes: every saved chain must still be one of the pair's grounded chains (each edge
# anchored, the analogy and the rule still found) and the statement must pass on them. None when the
# item is not kept; an item without saved chains (the runs before them) is not.
def rechecked(
    statement: str,
    saved: object,
    chosen: Chosen,
    graph: Graph,
    neighbours: Sequence[kge.Neighbour],
    evidence: Evidence,
    linker: CatalogLinker,
    names: Names,
    language: Language,
) -> list[Chain] | None:
    if not isinstance(saved, list) or not saved:
        return None
    current = {
        chain.key: chain
        for chain in [
            *(
                chain
                for found in grounded_chains(
                    graph,
                    chosen.product,
                    chosen.condition,
                    chosen.paths,
                    chosen.rules,
                    evidence,
                )
                for chain in found
            ),
            *neighbour_chains(chosen.product, neighbours),
            *supporting_chains(graph, chosen.product, chosen.condition, evidence),
        ]
    }
    found: list[Chain] = []
    for row in saved:
        links = tuple((str(src), str(relation), str(dst)) for src, relation, dst, _ in row["links"])
        chain = current.get((str(row["pattern"]), links))
        if chain is None:
            return None
        found.append(chain)
    failure = statement_failure(
        statement, chosen.product, chosen.condition, found, linker, names, language
    )
    return None if failure else found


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
    """The interactions of pattern W on the validated graph (an `interacts` edge worded as a risk and
    anchored by the strict relations, with a term that an anchored edge says helps with the
    condition): a precaution, or a safety conflict when the corpus recommends the product for the
    condition. The warnings about a term the condition causes give none: they read as false ("cere
    prudenta in operatii, iar operatii apare la Boala celiaca"; plan 2026-12-12, D3)."""
    graph = scores.graph
    found: list[Derived] = []
    for candidate in lbd.candidates(scores, "W", int(scores.candidates["W"].sum())):
        paths = [
            path
            for path in lbd.link_paths(graph, candidate.product, candidate.condition, ("W",))
            if path.first[0].relation == "interacts"
            and any(evidence.anchored(edge) for edge in path.second)
        ]
        if not paths:
            continue
        path = paths[0]
        product = _display(candidate.product, linker, language)
        condition = _display(candidate.condition, linker, language)
        term = _display(path.term, linker, language)
        reason = _t(
            language, "knowledge_l4_reason_risk", product=product, condition=condition, term=term
        )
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
# A sentence that only says the product may bring the condition on ("poate provoca alergii") is a
# side effect, no conflict with its use for the condition (plan 2026-12-12, O), unless it also
# advises against the product or speaks of its use with a medicine ("poate cauza hipoglicemie
# impreuna cu medicamente pentru diabet").
_MAY_CAUSE_WORDS = re.compile(
    r"\b(?:(?:poate|pot|poti) (?:sa )?(?:provoca|provoace|cauza|cauzeze|declansa|produce|produca"
    r"|duce la|induce|determina|genera|da|aparea|apara)|provocand|cauzand"
    r"|(?:may|might|can|could) (?:cause|trigger|produce|lead to|induce|provoke))\b"
)
_ADVICE_WORDS = re.compile(
    r"\b(?:contraindicat\w*|nu se (?:recomanda|administreaza|foloseste|utilizeaza|consuma|ia|asociaza)"
    r"|nu (?:este|e|sunt) (?:recomandat\w*|indicat\w*)|nu trebuie|evit\w*|interzis\w*|in caz de"
    r"|prudent\w*|precauti\w*|persoanele cu|pacientii cu|agrav\w*|inraut\w*|medicament\w*"
    r"|contraindicated|not recommended|avoid\w*|must not|should not|caution\w*|in case of"
    r"|people with|patients with|worsen\w*|aggravat\w*|medications?|medicines?|drugs?)\b"
)
_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+")


# Whether a warning speaks against using the product for the condition: it names the condition, not
# only for too much of the product, in a sentence that does more than list it among the effects.
def _against(text: str, condition: str, linker: CatalogLinker) -> bool:
    if _EXCESS_WORDS.search(normalized(text)):
        return False
    naming = [part for part in _SENTENCES.split(text) if condition in linker.terms_in(part)]
    return any(
        not _MAY_CAUSE_WORDS.search(sentence) or _ADVICE_WORDS.search(sentence)
        for sentence in map(normalized, naming)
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
    bronsica" is no "Bronsita"), unless it only warns about too much of the product or only says
    that it may cause the condition (_against; plan 6.1, origin `warning`): the warning is quoted verbatim and labelled by where it comes from, the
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
            if kind in ("contraindication", "warning") and _against(text, condition, linker)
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


# The windows of level 0 that name each wanted pair.
def pair_windows(
    windows: Iterable[NamedWindow], wanted: Iterable[Pair]
) -> dict[Pair, list[NamedWindow]]:
    conditions_of: dict[str, set[str]] = {}
    for product, condition in wanted:
        conditions_of.setdefault(product, set()).add(condition)
    found: dict[Pair, list[NamedWindow]] = {}
    for window in windows:
        for product in window.products & conditions_of.keys():
            for condition in window.conditions & conditions_of[product]:
                found.setdefault((product, condition), []).append(window)
    return found


def confirmations(
    windows: Sequence[NamedWindow], condition: str, names: Names
) -> list[Confirmation]:
    found = []
    for window in windows:
        verdict = confirmation(window.text, names.of(condition))
        if verdict != "silent":
            found.append(Confirmation(verdict, window.fragment, window.start, window.end))
    return found


# --- The review sample ------------------------------------------------------------------------


def sample_of(items: Sequence[Any], size: int, seed: int) -> list[Any]:
    chosen = list(items)
    random.Random(seed).shuffle(chosen)
    return chosen[:size]
