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
and level 5 mines no `unsafe` rules (all ten judged were false).
"""

from __future__ import annotations

import json
import random
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import zip_longest
from pathlib import Path
from typing import Any

from backend.ai import knowledge_kge as kge
from backend.ai import knowledge_lbd as lbd
from backend.ai import knowledge_rules as rules
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import is_unlinked
from backend.ai.knowledge_l4_chains import (
    ANALOG,
    GENERAL_PRODUCTS,
    RULES_SHOWN,
    SUPPORTING,
    SUPPORTING_SHOWN,
    THROUGH_SHOWN,
    Chain,
    Evidence,
    Link,
    candidate_paths,
    chain_links,
    edge_link,
    grounded_chains,
    holds,
    is_robust,
    name_of,
    neighbour_chains,
    pattern_name,
    shown_chains,
    supporting_chains,
)
from backend.ai.knowledge_l4_research import Found
from backend.ai.knowledge_l4_validation import (
    Confirmation,
    ConfirmationText,
    Names,
    Passage,
    confirmation,
    mentions,
    normalized,
    validation_constants,
)
from backend.ai.knowledge_lbd import Graph, LbdEdge, LinkPath, NamedWindow, Pair, Scores
from backend.ai.knowledge_relations import POSITIVE_RELATIONS
from backend.ai.knowledge_rules import Rule
from backend.ai.knowledge_text import sha256_text, strip_diacritics
from backend.ai.knowledge_theme_patterns import rule_text
from backend.core.language import Language, read_prompt

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_system.md"
VERIFY_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_verify_system.md"
# One system prompt, the strategies in it: the automatic rewriting of a separate strategy section
# (plan 6.4, D17) was removed on 2026-12-13 (its gain threshold was below the noise of its 30 + 30
# pairs; plan 2026-12-12, D4), and the section joined the prompt unchanged (plan 2026-12-15, C6).
# Bumped when the meaning of the stored output changes, so the cache and the runs start over.
# 4: chains may hold a step of level 8's model composition (plan 2026-12-18).
OUTPUT_VERSION = 4
# How a model step reads in the candidate's inputs (plan 2026-12-18, G2): the composition is the
# model's own knowledge of the product, never a source, and the statement must say so.
MODEL_STEP_TEXT = "named by a language model, no source states it"
MODEL_STEP_NOTE = (
    "Steps marked 'model composition' come from a language model's own knowledge of the "
    "product, not from a source: word them as the model's composition, unverified, never as "
    "what the sources say."
)
# The kinds the model writes (the connections are worded by the code since X1).
MODEL_KINDS = ("hypothesis", "connection")
# What one run explores anew (untried candidates; plan 6.1: new explorations at every run), and how
# many hypotheses the level keeps (MODEL_ITEMS_MAX less the new ones): the carried ones go in by
# their status, the decided ones first, then in the chat's order, and those past the cap leave
# (knowledge_level_four_carry.carry; plan 2026-12-15, C6). The connections have no
# limit (decided 2026-12-07): a run explores every untried one (None), and the published ones that
# still derive are all carried. The budget was 40 + 10 of 150 kept until 2026-12-16, when 50 new
# hypotheses stood against 3,754 connections (plan 2026-12-15, D7: the user chose 400 new).
NEW_HYPOTHESES = 320
NEW_RULE_HYPOTHESES = 80
# The scopes a run chooses its new hypotheses from: `all` (by the KGE), then the rules' own.
CHOSEN_SCOPES = ("all", "R")
NEW_CONNECTIONS: int | None = None
MODEL_ITEMS_MAX = 1_000
# The best candidates by the ranking measure whose robustness is computed (the robust go first):
# enough for the hypotheses of a run once the caps per product and per condition pass some over.
POOL = 2_000
# The research gaps the code words at every run, at most.
GAPS = 15
# The hub products (many terms) lead every ranking, and the best documented conditions gather the
# hypotheses (Guta had 15 of 146): at most this many new hypotheses per product and per condition.
MAX_PER_PRODUCT = 3
MAX_PER_CONDITION = 3
# Self-consistency (plan 6.3): independent samples per candidate, with thinking; the first
# FIRST_SAMPLES are enough when they are all valid and agree (`settled`). The temperature is the
# lowest one tried, which gave the most valid answers (plan 2026-12-12, C8), min_p keeping the text
# coherent.
SAMPLES = 4
FIRST_SAMPLES = 2
# A candidate with one chain: every valid answer picks it, so its answers agree by construction (plan
# 2026-12-15, X2). One answer first, the second only when the first is invalid, then the rest.
SINGLE_CHAIN_FIRST = 1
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


def system_prompt(language: Language) -> str:
    return read_prompt(PROMPT_PATH, language)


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
        },
        # No plausibility since 2026-12-16: it ordered nothing and did not tell true pairs from
        # others (AUC 0.44 and 0.64; plan 2026-12-15, C6).
        "required": ["chains", "statement", "falsifier"],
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
    return _method_sha256(language, kge.method_sha256())


# The key of the hidden-sources evaluation (LbdInputs.key) is the same hash without the KGE method:
# the evaluation scores the path patterns and never trains the KGE, so a new KGE_VERSION must not
# make a run score every hidden book again. The KGE figures kept in it (`kge_shared`) are dropped
# on reuse when the method changed (knowledge_level_four).
def evaluation_sha256(language: Language) -> str:
    return _method_sha256(language, None)


def _method_sha256(language: Language, kge_method: str | None) -> str:
    return sha256_text(
        json.dumps(
            [
                generation_sha256(language),
                validation_constants(),
                # Only the measures a run chooses by; the patterns' own serve the evaluation (C6).
                {scope: lbd.RANKING_MEASURES[scope] for scope in CHOSEN_SCOPES},
                kge_method,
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
                sorted(lbd.HARMFUL_TERMS),
                GAPS,
                EXCESS_WORDS.pattern,
                MAY_CAUSE_WORDS.pattern,
                ADVICE_WORDS.pattern,
                SAMPLES,
                FIRST_SAMPLES,
                SINGLE_CHAIN_FIRST,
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


class Counting:
    """What one preparation step has checked, for the popup. A part whose size is known before it
    runs is reserved (reserve), and its loop then states its real size (expect with the same
    part), which corrects the total; a loop without a reservation adds its size when it starts,
    and gives back what it did not reach."""

    def __init__(self, report: Callable[[int, int], None]) -> None:
        self.done = 0
        self.total = 0
        self._report = report
        self._reserved: dict[str, int] = {}

    def reserve(self, part: str, size: int) -> None:
        self._reserved[part] = self._reserved.get(part, 0) + size
        self.total += size
        self._report(self.done, self.total)

    def expect(self, size: int, part: str | None = None) -> None:
        planned = self._reserved.pop(part, 0) if part is not None else 0
        self.total += size - planned
        self._report(self.done, self.total)

    # A part reserved that did not run gives its reservation back.
    def close(self, part: str) -> None:
        if part in self._reserved:
            self.expect(0, part)

    # The progress(done, total) of a loop that reports its own: its first call states the part's
    # size, then every item done is counted.
    def progress(self, part: str) -> Callable[[int, int], None]:
        seen = {"started": 0, "done": 0}

        def report(done: int, total: int) -> None:
            if not seen["started"]:
                seen["started"] = 1
                self.expect(total, part)
            if done > seen["done"]:
                self.done += done - seen["done"]
                seen["done"] = done
                self._report(self.done, self.total)

        return report

    def tick(self) -> None:
        self.done += 1
        self._report(self.done, self.total)


def plain(text: str, language: Language) -> str:
    return strip_diacritics(text) if language == "ro" else text


# --- The inputs of one candidate ------------------------------------------------------------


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
    # A new hypothesis's passages of level 0 naming two ends of its chains (knowledge_l4_research).
    research: tuple[Found, ...] = ()

    @property
    def unit(self) -> str:
        return unit_key(self.kind, self.product, self.condition)

    @property
    def links(self) -> list[Link]:
        return list(dict.fromkeys([*self.direct, *chain_links(self.chains)]))

    # The fragments its research passages come from: they become sources of its item.
    @property
    def research_fragments(self) -> list[str]:
        return list(dict.fromkeys(item.fragment for item in self.research))

    @property
    def fact_ids(self) -> list[int]:
        return list(dict.fromkeys(link.fact_id for link in self.links if link.fact_id is not None))


@dataclass(frozen=True)
class Chosen:
    """A pair the model will write about, with what found it: its paths on the validated graph,
    the level-5 rules that predict it, the product's body edges of those rules and the chains it
    may be given (shown_chains)."""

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

    # The edges the sources state: a model edge (level 8) has no fact to keep as a parent.
    def edges(self) -> list[LbdEdge]:
        found = [*self.direct, *self.body]
        for path in self.paths:
            found += [*path.first, *path.second]
        return [edge for edge in found if edge.origin == lbd.CORPUS]

    # Whether a step of the pair's chains is the model's composition (plan 2026-12-18, G2).
    def from_model(self) -> bool:
        return any(chain.from_model for chain in self.chains)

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
        if not lbd.harmful(rule.body)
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
    chains = shown_chains(by_path, by_rules)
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
    count: Counting | None = None,
) -> list[Chosen]:
    """The scope's best candidates by its ranking measure, the robust ones first (6.5, check 4: a
    single-source one never reaches the top), without the excluded units (tried, carried or over
    the cap): the ranking is walked until POOL candidates not excluded are gathered. At most
    MAX_PER_PRODUCT per product and MAX_PER_CONDITION per condition, those `taken` (carried, or
    chosen by an earlier scope of the run) included. `count` holds the part f"choose-{scope}"
    (at most POOL candidates) reserved."""
    if limit <= 0:
        if count is not None:
            count.close(f"choose-{scope}")
        return []
    skipped = set(exclude)
    pool: list[Chosen] = []
    walked = lbd.candidates(
        scores,
        scope,
        POOL,
        skip=lambda product, condition: unit_key(kind, product, condition) in skipped,
    )
    if count is not None:
        count.expect(len(walked), f"choose-{scope}")
    for candidate in walked:
        found = chosen_pair(scores, kind, candidate.product, candidate.condition, scope, evidence)
        if found is not None:
            pool.append(found)
        if count is not None:
            count.tick()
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


def weak_ranked(scores: Scores, evidence: Evidence = Evidence()) -> list[Pair]:
    """The pairs weak_pairs walks, best first by the ranking of `all`: the uses only one book
    states, with at least two link terms. Known before the walk, which skips the excluded ones."""
    graph = scores.graph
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
    measure = lbd.ranked_by(scores, "all")
    if measure not in measures:
        raise RuntimeError("KNOWLEDGE_KGE_SCORES_MISSING: the run did not add the KGE scores")
    ranked: list[tuple[float, Pair]] = []
    for (product, condition), found in documents.items():
        row, column = graph.products.at[product], graph.conditions.at[condition]
        if len(found) == 1 and measures["ltc"][row, column] >= 2:
            ranked.append((float(measures[measure][row, column]), (product, condition)))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [pair for _, pair in ranked]


def weak_pairs(
    scores: Scores,
    exclude: Iterable[str],
    limit: int | None,
    evidence: Evidence = Evidence(),
    count: Counting | None = None,
    ranked: Sequence[Pair] | None = None,
) -> list[Chosen]:
    """Closed discovery (6.2): the uses only one book states, explained by at least two other link
    terms: the connections. Without a limit per product the order is round-robin: the best pair
    (by the ranking of `all`, the KGE score) of every product first, then the second best of each,
    and so on, so a hub product does not take all of them; `limit` None explores every pair
    left. `ranked` is weak_ranked's list when the caller has it; `count` holds the part
    "connections" (its size) reserved."""
    if limit is not None and limit <= 0:
        if count is not None:
            count.close("connections")
        return []
    if ranked is None:
        ranked = weak_ranked(scores, evidence)
    skipped = set(exclude)
    by_product: dict[str, list[Pair]] = {}
    for found_pair in ranked:
        by_product.setdefault(found_pair[0], []).append(found_pair)
    rounds = zip_longest(*by_product.values())
    chosen: list[Chosen] = []
    if count is not None:
        count.expect(len(ranked), "connections")
    walked = 0
    for product, condition in (
        found_pair for group in rounds for found_pair in group if found_pair
    ):
        walked += 1
        if count is not None:
            count.tick()
        if unit_key("connection", product, condition) in skipped:
            continue
        pair = chosen_pair(scores, "connection", product, condition, "all", evidence)
        if pair is not None and pair.paths:
            chosen.append(pair)
        if limit is not None and len(chosen) >= limit:
            break
    # The pairs a limit left unwalked leave the total.
    if count is not None:
        count.expect(walked - len(ranked))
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
        if link.from_model:
            return replace(link, text=MODEL_STEP_TEXT)
        if link.fact_id is None:
            return link
        passage, heading = _first_passage(passages, link.fact_id)
        text = bodies.get(link.fact_id, "")
        return replace(link, text=text, passage=passage, heading=heading)

    chains = tuple(
        replace(chain, links=tuple(worded(link) for link in chain.links))
        for chain in candidate_chains(chosen, explained.neighbours if explained is not None else ())
    )
    direct = tuple(worded(edge_link(edge)) for edge in chosen.direct[:DIRECT_SHOWN])
    labels = (
        (display_key(chosen.product, linker, language), chosen.product),
        (display_key(chosen.condition, linker, language), chosen.condition),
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
    if link.from_model:
        return (
            f"{name_of(link.src)} --{link.relation}--> {name_of(link.dst)} | "
            f"model composition: {link.text}"
        )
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
            f"Chain {number} ({pattern_name(chain.pattern)}: {name_of(chain.term)}{through}{alone}):"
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
    if any(chain.from_model for chain in candidate.chains):
        lines += ["", MODEL_STEP_NOTE]
    if candidate.direct:
        lines += ["", "The direct link one source makes (what to explain, never the explanation):"]
        lines += [f"  - {_link_line(link)}" for link in candidate.direct]
    if candidate.research:
        lines += [
            "",
            "Passages of the library naming two ends of a chain (found by a search, context for "
            "the mechanism, never a source linking A to C):",
        ]
        lines += [
            f'  - {name_of(item.first)} and {name_of(item.second)}: "{item.text}"'
            + (f" | section: {item.heading}" if item.heading else "")
            for item in candidate.research
        ]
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
    return Sample(
        plain(statement, language),
        tuple(numbers),
        plain(falsifier, language),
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


# How many answers a candidate with `chains` chains is asked at each step, until they settle it.
def sample_steps(chains: int) -> tuple[int, ...]:
    if chains == 1:
        return (SINGLE_CHAIN_FIRST, FIRST_SAMPLES, SAMPLES)
    return (FIRST_SAMPLES, SAMPLES)


# The first samples settle a candidate when all of them are valid and agree; otherwise the rest are
# asked (plan 2026-12-12, P1). With one chain any valid answer settles it (X2).
def settled(samples: Sequence[Sample], chains: int = 0) -> bool:
    if chains == 1:
        return any(sample.valid for sample in samples)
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
            "labels": [
                *([] if candidate.robust else ["single_source"]),
                *(["model_composition"] if any(chain.from_model for chain in chains) else []),
            ],
        },
        **mechanism_attributes(chains),
        "falsifier": chosen.falsifier,
        # One chain: the answers agree by construction, so the chat shows no agreement (X2).
        "agreement": {
            **agreed.attributes(),
            **({"single_chain": True} if len(candidate.chains) == 1 else {}),
        },
        "convergence": convergence(candidate),
        "cove": dict(verification),
        "theme": candidate.theme,
        **({"kge": dict(candidate.kge)} if candidate.kge is not None else {}),
        **(
            {"research": [item.attributes() for item in candidate.research]}
            if candidate.research
            else {}
        ),
    }


# The chains of a published item on the new graph (plan 2026-12-12, C4), with the checks a new
# sample passes: every saved chain must still be one of the pair's grounded chains (each edge
# anchored, the analogy and the rule still found) and the statement must pass on them. None when the
# item is not kept; an item without saved chains (the runs before them) is not.
# The patterns of the chains a carried item may lose on the new graph: the context chains and the
# KGE neighbours.
OPTIONAL_PATTERNS = frozenset({SUPPORTING, "KGE"})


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
    # The nodes of the optional chains no longer found: the statement may still name them.
    gone: set[str] = set()
    for row in saved:
        pattern = str(row["pattern"])
        links = tuple((str(src), str(relation), str(dst)) for src, relation, dst, _ in row["links"])
        chain = current.get((pattern, links))
        if chain is None:
            # A context chain or a KGE neighbour (which a new training moves) is optional (plan
            # 2026-12-15, P26): the item falls only for a missing chain its statement stands on.
            if pattern in OPTIONAL_PATTERNS:
                gone |= {key for link in links for key in (link[0], link[2])}
                continue
            return None
        found.append(chain)
    failure = statement_failure(
        statement, chosen.product, chosen.condition, found, linker, names, language
    )
    if failure == "outside_chains" and gone:
        named = set(linker.terms_in(statement)) - _named_by(found, linker)
        if not named - gone - {chosen.product, chosen.condition}:
            failure = ""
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


# --- Shared with the items the code words (knowledge_l4_derived) ----------------------------


def display_key(key: str, linker: CatalogLinker, language: Language) -> str:
    return (
        linker.display_name(key, language)
        if key.split(":", 1)[0] in ("herb", "condition")
        else name_of(key)
    )


# A warning about too much of the product ("consumul excesiv ... poate provoca diaree") is no
# conflict with its use for the condition it causes in excess.
EXCESS_WORDS = re.compile(
    r"\b(?:excesiv\w*|in exces|exces de|excesul|doze mari|doza mare|supradoz\w*|cantitati mari"
    r"|excessive\w*|overdose|high doses?|large amounts?)\b"
)


# A sentence that only says the product may bring the condition on ("poate provoca alergii") is a
# side effect, no conflict with its use for the condition (plan 2026-12-12, O), unless it also
# advises against the product or speaks of its use with a medicine ("poate cauza hipoglicemie
# impreuna cu medicamente pentru diabet").
MAY_CAUSE_WORDS = re.compile(
    r"\b(?:(?:poate|pot|poti) (?:sa )?(?:provoca|provoace|cauza|cauzeze|declansa|produce|produca"
    r"|duce la|induce|determina|genera|da|aparea|apara)|provocand|cauzand"
    r"|(?:may|might|can|could) (?:cause|trigger|produce|lead to|induce|provoke))\b"
)


ADVICE_WORDS = re.compile(
    r"\b(?:contraindicat\w*|nu se (?:recomanda|administreaza|foloseste|utilizeaza|consuma|ia|asociaza)"
    r"|nu (?:este|e|sunt) (?:recomandat\w*|indicat\w*)|nu trebuie|evit\w*|interzis\w*|in caz de"
    r"|prudent\w*|precauti\w*|persoanele cu|pacientii cu|agrav\w*|inraut\w*|medicament\w*"
    r"|contraindicated|not recommended|avoid\w*|must not|should not|caution\w*|in case of"
    r"|people with|patients with|worsen\w*|aggravat\w*|medications?|medicines?|drugs?)\b"
)


# --- The verification loop against level 0 (check 6) -----------------------------------------


# The windows of level 0 that name each wanted pair.
def pair_windows(
    windows: Sequence[NamedWindow],
    wanted: Iterable[Pair],
    progress: Callable[[int, int], None] | None = None,
) -> dict[Pair, list[NamedWindow]]:
    conditions_of: dict[str, set[str]] = {}
    for product, condition in wanted:
        conditions_of.setdefault(product, set()).add(condition)
    found: dict[Pair, list[NamedWindow]] = {}
    for done, window in enumerate(windows, start=1):
        if progress is not None:
            progress(done, len(windows))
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


def pair_confirmations(
    kept: Mapping[Pair, Sequence[NamedWindow]],
    names: Names,
    progress: Callable[[int, int], None] | None = None,
) -> dict[Pair, list[Confirmation]]:
    """confirmations() of every pair, the same lists in the same order: each window is read once
    (ConfirmationText) for all the conditions of the pairs that keep it, then let go, instead of
    once per pair. `progress` gets the windows read and their number."""
    asked: dict[tuple[str, int, int], tuple[NamedWindow, set[str]]] = {}
    for (_, condition), windows in kept.items():
        for window in windows:
            key = (window.fragment, window.start, window.end)
            asked.setdefault(key, (window, set()))[1].add(condition)
    verdicts: dict[tuple[tuple[str, int, int], str], str] = {}
    for done, (key, (window, conditions)) in enumerate(asked.items()):
        if progress is not None:
            progress(done, len(asked))
        text = ConfirmationText(window.text)
        for condition in conditions:
            verdicts[(key, condition)] = text.confirmed(names.of(condition))
    if progress is not None:
        progress(len(asked), len(asked))
    found: dict[Pair, list[Confirmation]] = {}
    for pair, windows in kept.items():
        found[pair] = []
        for window in windows:
            verdict = verdicts[((window.fragment, window.start, window.end), pair[1])]
            if verdict != "silent":
                found[pair].append(Confirmation(verdict, window.fragment, window.start, window.end))
    return found


# --- The review sample ------------------------------------------------------------------------


def sample_of(items: Sequence[Any], size: int, seed: int) -> list[Any]:
    chosen = list(items)
    random.Random(seed).shuffle(chosen)
    return chosen[:size]
