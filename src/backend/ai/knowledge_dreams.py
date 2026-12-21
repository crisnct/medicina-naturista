"""The dreams level of the multilevel knowledge: free hypotheses, dreamed in a loop
(plan aiPlans/2026-12-08-nivelul-l5-visare-si-tribunal.md, stages F2-F3).

Pure functions (only the prompt files and the texts are read). A seed is a starting point drawn from
the published facts, dossiers, themes and links; the model dreams freely at a high temperature
(knowledge_dreams_build), a second call structures the dream into an atomic hypothesis (links tagged
`fact N` or `new`), and the tribunal records its signals: T1 anchors every `fact` link on its cited
fact through the links' deterministic validation (knowledge_link_validation), T2 notes a safety edge
of the facts against the use, T3 a use a source already states, and the votes T4-T6 (dossier, rule,
links/KGE/LBD).

Validation relaxed (D11, 2026-12-08): generation comes first. Nothing the tribunal finds refuses a
hypothesis; its signals are kept as attributes for the stricter rules the admin will write. Only an
unusable structuring (no statement, no product, another language) and a near duplicate are not
written. The model judge of D10 (two passes, keep / safety_concern / drop) is kept here, unused by
the loop, for those rules.

The written hypotheses form the run's archive and its working population (stage F3, plan
2026-12-12): a new one close to any hypothesis since the last reset merges into it (`seen` grows),
every new one plays PLACEMENT_MATCHES matches (judged in both orders) before it can be cut from the
working population or be a parent, the `mutate` and `crossover` seeds come from the placed best by
Elo, a bandit over strategy x temperature learns which seeds give new hypotheses, and the new ones
per hour measure saturation. The structuring names catalog entries from a closed list (C4), and
the tribunal also labels known uses put side by side (`juxtaposed`) and the safety lists' warnings
about the hypothesis' condition or population (`safety_flag`, C3).
"""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import body_pattern
from backend.ai.knowledge_lbd import LbdEdge
from backend.ai.knowledge_link_validation import (
    Passage,
    mentions,
    normalized,
    validation_constants,
)
from backend.ai.knowledge_links import Sampling, in_language
from backend.ai.knowledge_quotes import locate_quote
from backend.ai.knowledge_relations import POSITIVE_RELATIONS
from backend.ai.knowledge_text import sha256_text, strip_diacritics
from backend.core.language import Language, read_prompt

PROMPTS = Path(__file__).resolve().parent / "prompts"
DREAM_PROMPT = PROMPTS / "knowledge_dreams_dream_system.md"
STRUCTURE_PROMPT = PROMPTS / "knowledge_dreams_structure_system.md"
EVIDENCE_PROMPT = PROMPTS / "knowledge_dreams_evidence_system.md"

# Bumped when the meaning of a stored dream changes, so the cache and the runs start over.
# 2: placement matches, the catalog names chosen from a closed list, `juxtaposed` and
# `safety_flag` (plan 2026-12-12).
# 3: the items of the links it reads may stand on a step of the substances' model composition
# (plan 2026-12-18).
OUTPUT_VERSION = 3
# The kinds the structuring may produce (migration 061). `hypothesis` and `research_gap` existed.
# `safety_concern` is no longer asked for (plan 2026-12-15, N9: the levels built from the corpus
# look for what helps);
# items of that kind written before stay readable.
MODEL_KINDS = (
    "hypothesis",
    "combination",
    "transfer",
    "population",
    "research_gap",
)
RELATIONS = (
    "helps",
    "treats",
    "prevents",
    "property",
    "contains",
    "stimulates",
    "inhibits",
    "acts_on",
    "acts_against",
    "symptom_of",
    "affects",
    "causes",
)
RELATION_RO = {
    "helps": "ajuta la",
    "treats": "trateaza",
    "prevents": "previne",
    "property": "are proprietatea",
    "contains": "contine",
    "stimulates": "stimuleaza",
    "inhibits": "inhiba",
    "acts_on": "actioneaza asupra",
    "acts_against": "actioneaza impotriva",
    "symptom_of": "este simptom al",
    "affects": "afecteaza",
    "causes": "provoaca",
}

# One iteration works on a batch of this many seeds: vllm-qwen35's --max-num-seqs (24, the
# VLLM_PARALLEL of the other levels), so the server is full while the batch dreams.
SEED_BATCH = 24
# The strategies a seed is drawn with (plan 5.1); the bandit picks one per seed.
STRATEGIES = ("walk", "bridge", "bridge_term", "transfer", "mutate", "crossover", "gap", "combo")
# A seed whose random draw gives nothing (a walk without a path, a bridge to itself) is drawn
# again, at most this many times.
SEED_ATTEMPTS = 20
FACTS_PER_NODE = 8
# D2 (plan 2026-12-15): under a numbered fact the dream also reads the sentence of the book the
# fact was read from (the triple says less than the sentence), cut to this many characters.
FACT_SENTENCE_CHARS = 240
# The shared term of a `bridge_term` seed is named by at most this many facts: a rare term, so
# nobody has yet read its two books together (the Swanson leap).
BRIDGE_TERM_FACTS = 6
# How a dream is sampled (plan 5.2): high temperature with min_p, thinking on (D9).
DREAM_TEMPERATURE = 1.3
DREAM_MIN_P = 0.1
# The dream, the structuring and the evidence check think with 1024 tokens. 256 was measured for
# the structuring and rejected (plan 2026-12-12, P3, sample run 152: the catalog keys changed in
# 35 of 72 structurings).
THINKING_TOKENS = 1024
# The tournament's judge thinks with 256: against 1024 the match result changed in 89 of 188
# matches, but 1024 against itself on the same pairs changed it as often (control of 2026-12-17,
# 11 of 23), so the gap was noise, and 256 judges in about a third of the time.
JUDGE_THINKING_TOKENS = 256
DREAM_TOKENS = 700
STRUCTURE_TOKENS = 1400
JUDGE_TOKENS = 400
# The longest statement kept (a longer one is cut; plan 5.3 asked for at most 500 characters).
MAX_STATEMENT = 500

STRATEGY_INSTRUCTION = {
    "walk": "Leap: the starting point is a random walk in the facts graph. What could this chain "
    "mean for a condition that none of these facts names?",
    "bridge": "Leap: two distant themes of conditions. What could link them: a product, a mechanism, "
    "a shared cause that would help with a condition of each theme?",
    "transfer": "Leap: a rule that holds for some conditions, and a theme where it does not appear. "
    "Could the rule also hold for a condition of that theme? Through which product?",
    "mutate": "Leap: change exactly one element of the hypothesis: another product, another "
    "population, another form or another preparation, and say why the new version could hold.",
    "crossover": "Leap: combine the two hypotheses into one new hypothesis (two products together, "
    "or one product's mechanism for the other's condition).",
    "bridge_term": "Leap: two books that do not cite each other, each with a fact about the same "
    "rare term. Read both source sentences: what does the term mean taken together, and which "
    "product could then help with which condition?",
    "gap": "Leap: an open question of the library. What question has nobody asked, and which product "
    "could answer it, through which chain?",
    "combo": "Leap: two products with shared properties or constituents. Would they work together? "
    "For which condition?",
}


# The population's settings that are part of the level's hash (knowledge_dream_population, plan
# 5.5, stage F3).
TOURNAMENT_PROMPT = PROMPTS / "knowledge_dreams_tournament_system.md"
ELO_START = 1000.0
ELO_K = 32.0
# The seeds of `mutate` and `crossover` come from this top share of the population by Elo.
TOP_SHARE = 0.2
# A new hypothesis this close to a member (cosine of their statements) merges into it (plan 5.5:
# the links' threshold, to recalibrate on F7's long run).
DEDUP_COSINE = 0.92
# Two ideas on the same catalog products are one idea from this cosine (F7 interim, 2026-12-09: on
# run 75 the pairs with the same products between 0.80 and 0.92 were the same idea reworded, e.g.
# caprifoi + leustean for acne three times); ideas on different products never merge (a pair at
# 0.946 swapped magnesium for parsley). DEDUP_COSINE stays for an idea without a linked product.
DEDUP_SAME_PRODUCTS = 0.80
# What the bandit rewards, part of the level's hash so that a change starts it over: since plan
# 2026-12-12 (C5) the pair must also be new to the hypotheses gathered since the last reset. The
# value keeps the old number of the links ("l4") on purpose: renaming it would change the hash and
# outdate the published dreams.
BANDIT_REWARD = "plausible_not_in_l4_new_pair"
# The matches a new hypothesis plays before it can leave the working population or be a parent
# (H1): before them its Elo says nothing.
PLACEMENT_MATCHES = 3
# The seeds one member may give as a parent (C1: run 77 mutated ulei de in + calumba 35 times).
PARENT_MAX_CHILDREN = 8
# Every strategy gets at least this share of an epoch's seeds, whatever the bandit thinks (C5).
EXPLORATION_FLOOR = 0.05
# What the bandit keeps of its counts at each new epoch (plan 2026-12-15, P34): its reward thins
# out as the archive fills, so older epochs weigh less. Outside the level's hash: a change only
# reweighs the counts, it does not start the bandit over.
BANDIT_DECAY = 0.5
# The bandit's arms: the strategies x the dream temperatures that passed F0's 70% (D4, D9).
ARM_TEMPERATURES = (1.0, 1.3)


# The populations a warning of the safety lists and a hypothesis are compared on (C3), each by the
# stems of its
# words in a normalized text (Romanian; the English stems for an English knowledge).
POPULATION_STEMS: dict[str, tuple[str, ...]] = {
    "pregnancy": ("sarcin", "gravid", "insarcinat", "pregnan"),
    "breastfeeding": ("alapt", "lactati", "breastfeed", "nursing"),
    "children": (
        "copil",
        "copii",
        "sugari",
        "nou nascut",
        "nounascut",
        "bebelus",
        "pediatr",
        "children",
        "infant",
    ),
    "elderly": ("varstnic", "batran", "elderly"),
}


def dream_prompt(language: Language) -> str:
    return read_prompt(DREAM_PROMPT, language)


def structure_prompt(language: Language) -> str:
    return read_prompt(STRUCTURE_PROMPT, language)


def tournament_prompt(language: Language) -> str:
    return read_prompt(TOURNAMENT_PROMPT, language)


def evidence_prompt(language: Language) -> str:
    return read_prompt(EVIDENCE_PROMPT, language)


# The level's prompt hash: a change abandons the unpublished runs and starts the bandit over. It
# holds every text and setting the model sees (plan 2026-12-15, P30): the strategies' instructions,
# the token limits, the structuring's schema and kinds, the population's size.
def prompt_sha256(language: Language) -> str:
    # knowledge_dream_population imports this module.
    from backend.ai.knowledge_dream_population import POPULATION_MAX

    return sha256_text(
        json.dumps(
            [
                OUTPUT_VERSION,
                dream_prompt(language),
                structure_prompt(language),
                tournament_prompt(language),
                evidence_prompt(language),
                list(RELATIONS),
                BANDIT_REWARD,
                sorted(STRATEGY_INSTRUCTION.items()),
                list(MODEL_KINDS),
                structure_schema(),
                [
                    DREAM_TEMPERATURE,
                    DREAM_MIN_P,
                    THINKING_TOKENS,
                    JUDGE_THINKING_TOKENS,
                    DREAM_TOKENS,
                    STRUCTURE_TOKENS,
                    JUDGE_TOKENS,
                    EVIDENCE_TOKENS,
                    MAX_STATEMENT,
                    EVIDENCE_WINDOWS,
                    EVIDENCE_WINDOW_CHARS,
                    MAX_QUOTE,
                    FACT_SENTENCE_CHARS,
                    BRIDGE_TERM_FACTS,
                ],
                [POPULATION_MAX],
                [
                    ELO_START,
                    ELO_K,
                    TOP_SHARE,
                    DEDUP_COSINE,
                    DEDUP_SAME_PRODUCTS,
                    list(ARM_TEMPERATURES),
                    PLACEMENT_MATCHES,
                    PARENT_MAX_CHILDREN,
                    EXPLORATION_FLOOR,
                    SHORT_FORM_LETTERS,
                ],
                {group: list(stems) for group, stems in POPULATION_STEMS.items()},
                validation_constants(),
            ],
            ensure_ascii=False,
            default=str,
        )
    )


def plain(text: str, language: Language) -> str:
    return strip_diacritics(text) if language == "ro" else text


def name(key: str) -> str:
    return key.split(":", 1)[1] if ":" in key else key


# A one-word catalog name matches a written word only as that word with a Romanian ending of at most
# this many letters ("sunatoarea" is sunatoare); by its first five letters alone, "irita" took
# "iritabilitatea gastrica" and "cauzalgie" took "cauzata de stres" (plan 2026-12-12, C4).
SHORT_FORM_LETTERS = 4


def _one_word_matches(term: str, token: str) -> bool:
    return token.startswith(term) and len(token) - len(term) <= SHORT_FORM_LETTERS


# --- The catalog resolver (plan 5.3): a product/condition name the model wrote, to a catalog key,
# kept as the fallback of the closed list the structuring chooses from (C4). A catalog name of
# several words is found inside the written name by the first five letters of its words; a one-word
# name only as a whole word (_one_word_matches), and not when the written name goes on with another
# species of the same genus ("polygonum cuspidatum" is not troscot's "polygonum aviculare"). The
# longest, closest match wins. -------------------------------------------------------------------
class Resolver:
    def __init__(self, linker: CatalogLinker, graph_keys: Sequence[str]) -> None:
        self._names: dict[str, list[str]] = defaultdict(list)
        for term, key in linker.terms.items():
            self._names[key].append(term)
        for key in graph_keys:
            if key.startswith(("herb:", "condition:")) and key not in self._names:
                self._names[key].append(normalized(name(key)))
        self._by_prefix: dict[str, set[str]] = defaultdict(set)
        for key, terms in self._names.items():
            for term in terms:
                for word in term.split():
                    if len(word) >= 3:
                        self._by_prefix[word[:5]].add(key)
        self._terms = dict(linker.terms)

    def resolve(self, free: str, kind: str) -> str | None:
        text = normalized(free)
        exact = self._terms.get(text)
        if exact and exact.startswith(kind):
            return exact
        best: tuple[int, int] | None = None
        winners: list[str] = []
        for word in text.split():
            if len(word) < 3:
                continue
            for key in self._by_prefix.get(word[:5], set()):
                if not key.startswith(kind):
                    continue
                scored = max(
                    (
                        (len(common_prefix(term, text)), len(term))
                        for term in self._names[key]
                        if self._names_in(key, term, text)
                    ),
                    default=None,
                )
                if scored is None:
                    continue
                if best is None or scored > best:
                    best, winners = scored, [key]
                elif scored == best and key not in winners:
                    winners.append(key)
        return winners[0] if len(winners) == 1 else None

    def _names_in(self, key: str, term: str, text: str) -> bool:
        words = term.split()
        if len(words) > 1:
            return bool(mentions([tuple(words)], text))
        tokens = text.split()
        for index, token in enumerate(tokens):
            if not _one_word_matches(term, token):
                continue
            following = tokens[index + 1] if index + 1 < len(tokens) else None
            other_species = following is not None and any(
                len(longer) > 1 and longer[0] == term and not following.startswith(longer[1][:5])
                for longer in (name.split() for name in self._names[key])
            )
            if not other_species:
                return True
        return False


def common_prefix(first: str, second: str) -> str:
    length = 0
    for a, b in zip(first, second, strict=False):
        if a != b:
            break
        length += 1
    return first[:length]


# --- Seeds (plan 5.1) ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Block:
    title: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Seed:
    seed_id: str
    strategy: str
    blocks: tuple[Block, ...]
    keys: tuple[str, ...]
    # The population members a `mutate` or `crossover` seed was drawn from, by their stable keys
    # (input hashes): an item id changes at every epoch's carry (plan 2026-12-15, P34).
    parents: tuple[str, ...] = ()


@dataclass
class SeedInputs:
    """Everything the seed drawing and the tribunal read, as values (no I/O)."""

    edges: tuple[LbdEdge, ...]
    usable: frozenset[int]  # fact ids whose edge or warning passed the links' validation
    out_edges: Mapping[str, Sequence[LbdEdge]]
    in_edges: Mapping[str, Sequence[LbdEdge]]
    dossiers: Mapping[str, str]  # condition key -> the dossier's summary text
    themes: Sequence[Theme]
    rules: Sequence[Mapping[str, Any]]
    theme_gaps: Sequence[Mapping[str, Any]]
    link_items: Sequence[Mapping[str, Any]]  # hypotheses and connections
    link_gaps: Sequence[Mapping[str, Any]]  # research gaps
    # The warnings of the facts, facts without an edge (plan 2026-12-14, 4.5): read by the tribunal only.
    warnings: tuple[LbdEdge, ...] = ()
    # What draw_seed derives from the inputs, computed once (plan 2026-12-12, P4: it was redone
    # for every slot of every batch).
    _derived: dict[str, Any] = field(default_factory=dict, init=False, repr=False)

    def derived(self) -> dict[str, Any]:
        if not self._derived:
            products = [
                k
                for k, edges in self.out_edges.items()
                if k.startswith("herb:") and len(edges) >= 5
            ]
            terms_of = {
                p: frozenset(
                    e.dst for e in self.out_edges.get(p, ()) if body_pattern(e.relation, e.dst)
                )
                for p in products
            }
            model_items = [i for i in self.link_items if i["kind"] in ("hypothesis", "connection")]
            # D2: the rare terms two books share, each with the pairs of facts to put side by side.
            bridges: list[tuple[str, list[tuple[LbdEdge, LbdEdge]]]] = []
            for key, incident in self.in_edges.items():
                if key.startswith("condition:") or not 2 <= len(incident) <= BRIDGE_TERM_FACTS:
                    continue
                pairs = _bridge_pairs(incident)
                if pairs:
                    bridges.append((key, pairs))
            self._derived.update(
                bridges=bridges,
                products=products,
                terms_of=terms_of,
                partners={
                    p: [q for q in products if q != p and len(terms_of[q] & terms_of[p]) >= 2]
                    for p in products
                },
                themes=[t for t in self.themes if t.vector.size],
                helps_rules=[r for r in self.rules if r.get("conclusion") == "helps"],
                model_items=model_items,
                hypotheses=[i for i in model_items if i["kind"] == "hypothesis"],
            )
        return self._derived


# The pairs of facts a shared term is a bridge between (D2): two facts of different products whose
# documents do not overlap, so the term was read in two books that do not cite each other.
def _bridge_pairs(edges: Sequence[LbdEdge]) -> list[tuple[LbdEdge, LbdEdge]]:
    return [
        (first, second)
        for index, first in enumerate(edges)
        for second in edges[index + 1 :]
        if first.src != second.src and first.documents and not first.documents & second.documents
    ]


@dataclass(frozen=True)
class Theme:
    item_id: int
    title: str
    keys: tuple[str, ...]
    keywords: tuple[str, ...]
    vector: np.ndarray


def fact_line(edge: LbdEdge) -> str:
    return f"{name(edge.src)} | {edge.relation} | {name(edge.dst)} | surse: {len(edge.documents)}"


def _facts_of(
    inputs: SeedInputs, key: str, rng: random.Random, limit: int = FACTS_PER_NODE
) -> list[str]:
    found = sorted(
        [*inputs.out_edges.get(key, ()), *inputs.in_edges.get(key, ())],
        key=lambda e: -len(e.documents),
    )
    head = found[: limit // 2]
    tail = found[limit // 2 :]
    rng.shuffle(tail)
    return [fact_line(e) for e in head + tail[: limit - len(head)]]


def _theme_lines(inputs: SeedInputs, theme: Theme, rng: random.Random) -> list[str]:
    members = [name(k) for k in theme.keys[:14]]
    lines = [
        f"tema: {theme.title}",
        "cuvinte cheie: " + ", ".join(theme.keywords[:10]),
        "afectiuni: " + ", ".join(members),
    ]
    helping = [
        e
        for k in theme.keys
        for e in inputs.in_edges.get(k, ())
        if e.relation in POSITIVE_RELATIONS
    ]
    rng.shuffle(helping)
    return lines + [fact_line(e) for e in helping[:5]]


def draw_seed(
    inputs: SeedInputs,
    rng: random.Random,
    strategy: str,
    archive: Mapping[str, int] | None = None,
) -> Seed | None:
    """One seed of `strategy`, or None when its inputs are missing or SEED_ATTEMPTS draws gave
    nothing. `archive` counts the hypotheses of each product since the last reset: a walk or a
    combination starts
    from a product with weight 1 / (1 + its count) (plan 2026-12-15, D4: drawn uniformly, the
    same products came back while others never started one)."""
    derived = inputs.derived()

    def pick(options: Sequence[str]) -> str:
        if not archive:
            return rng.choice(options)
        weights = [1.0 / (1 + archive.get(option, 0)) for option in options]
        return rng.choices(options, weights=weights)[0]

    products: list[str] = derived["products"]
    terms_of: dict[str, frozenset[str]] = derived["terms_of"]
    partners_of: dict[str, list[str]] = derived["partners"]
    themes: list[Theme] = derived["themes"]
    helps_rules: list[Mapping[str, Any]] = derived["helps_rules"]
    bridges: list[tuple[str, list[tuple[LbdEdge, LbdEdge]]]] = derived["bridges"]
    model_items: list[Mapping[str, Any]] = derived["model_items"]
    hypotheses: list[Mapping[str, Any]] = derived["hypotheses"]
    seeds: list[Seed] = []

    def add(kind: str, blocks: list[Block], keys: Sequence[str | None]) -> None:
        seeds.append(
            Seed(
                f"{kind}-1",
                kind,
                tuple(b for b in blocks if b.lines),
                tuple(sorted({str(key) for key in keys if key})),
            )
        )

    def want(kind: str) -> bool:
        return kind == strategy and not seeds

    attempts = 0
    while not seeds and attempts < SEED_ATTEMPTS:
        attempts += 1
        if want("walk") and products:
            start = pick(products)
            node, path, seen = start, [], {start}
            for _ in range(rng.randint(2, 4)):
                options = [
                    e
                    for e in (*inputs.out_edges.get(node, ()), *inputs.in_edges.get(node, ()))
                    if not e.src.startswith("condition:")
                    and not e.dst.startswith("condition:")
                    and (e.dst if e.src == node else e.src) not in seen
                ]
                if not options:
                    break
                edge = rng.choice(options)
                path.append(edge)
                node = edge.dst if edge.src == node else edge.src
                seen.add(node)
            if len(path) >= 2:
                add(
                    "walk",
                    [
                        Block("Drumul in graful faptelor", tuple(fact_line(e) for e in path)),
                        Block(
                            f"Alte fapte despre {name(start)}",
                            tuple(_facts_of(inputs, start, rng, 6)),
                        ),
                    ],
                    list(seen),
                )
        if want("bridge") and len(themes) >= 2:
            first = rng.choice(themes)
            far = sorted(themes, key=lambda t: float(first.vector @ t.vector))
            second = rng.choice(far[: max(1, len(far) // 4)])
            if second is not first:
                add(
                    "bridge",
                    [
                        Block("Tema (A)", tuple(_theme_lines(inputs, first, rng))),
                        Block("Tema (B)", tuple(_theme_lines(inputs, second, rng))),
                    ],
                    [*first.keys[:5], *second.keys[:5]],
                )
        if want("bridge_term") and bridges:
            shared, pairs = rng.choice(bridges)
            first_e, second_e = rng.choice(pairs)
            add(
                "bridge_term",
                [
                    Block("Termenul rar comun", (name(shared),)),
                    Block(f"Faptul unei carti despre {name(first_e.src)}", (fact_line(first_e),)),
                    Block(
                        f"Faptul altei carti despre {name(second_e.src)}", (fact_line(second_e),)
                    ),
                    *key_blocks(inputs, [first_e.src, second_e.src], rng, 4),
                ],
                [shared, first_e.src, second_e.src],
            )
        if want("transfer") and helps_rules and themes:
            rule = rng.choice(helps_rules)
            foreign = [t for t in themes if rule.get("target_key") not in t.keys]
            if foreign:
                theme = rng.choice(foreign)
                body = [fact_line(e) for e in inputs.in_edges.get(rule.get("body_key", ""), ())[:6]]
                add(
                    "transfer",
                    [
                        Block("Regula", (str(rule["body"]),)),
                        Block("Produse cu termenul regulii", tuple(body)),
                        Block(
                            "Tema in care regula nu apare",
                            tuple(_theme_lines(inputs, theme, rng)),
                        ),
                    ],
                    [rule.get("target_key", ""), *theme.keys[:5]],
                )
        if want("mutate") and model_items:
            item = rng.choice(model_items)
            add(
                "mutate",
                _link_blocks(inputs, item, "Ipoteza de modificat", rng),
                [item.get("a_key"), item.get("c_key")],
            )
        if want("crossover") and len(hypotheses) >= 2:
            first_h, second_h = rng.sample(hypotheses, 2)
            # The parents' facts, numbered like mutate's (plan 2026-12-12, C5): with two bare
            # statements crossover gave nothing anchored (0 successes of 13 draws in run 77).
            add(
                "crossover",
                [
                    Block("Ipoteza (A)", (str(first_h["body"]),)),
                    Block("Ipoteza (B)", (str(second_h["body"]),)),
                    *key_blocks(
                        inputs,
                        [
                            first_h.get("a_key"),
                            first_h.get("c_key"),
                            second_h.get("a_key"),
                            second_h.get("c_key"),
                        ],
                        rng,
                        3,
                    ),
                ],
                [
                    first_h.get("a_key"),
                    first_h.get("c_key"),
                    second_h.get("a_key"),
                    second_h.get("c_key"),
                ],
            )
        if want("gap") and (inputs.link_gaps or inputs.theme_gaps):
            if inputs.link_gaps and rng.random() < 0.5:
                gap = rng.choice(list(inputs.link_gaps))
                c_key = str(gap.get("c_key") or "")
                add(
                    "gap",
                    [
                        Block("Gol de cercetare", (str(gap["body"]),)),
                        Block(
                            f"Fapte despre {name(c_key)}",
                            tuple(_facts_of(inputs, c_key, rng, 6)),
                        ),
                    ],
                    [c_key] if c_key else [],
                )
            elif inputs.theme_gaps:
                gap = rng.choice(list(inputs.theme_gaps))
                add("gap", [Block("Gol al temelor", (str(gap["body"])[:900],))], [])
        if want("combo") and products:
            first_p = pick(products)
            partners = partners_of[first_p]
            if partners:
                second_p = pick(partners)
                shared = terms_of[first_p] & terms_of[second_p]
                add(
                    "combo",
                    [
                        Block(
                            "Termeni comuni",
                            (", ".join(name(t) for t in sorted(shared)[:12]),),
                        ),
                        Block(
                            f"Fapte despre {name(first_p)}",
                            tuple(_facts_of(inputs, first_p, rng, 7)),
                        ),
                        Block(
                            f"Fapte despre {name(second_p)}",
                            tuple(_facts_of(inputs, second_p, rng, 7)),
                        ),
                    ],
                    [first_p, second_p],
                )
    return seeds[0] if seeds else None


# The facts of each distinct key, a block per key.
def key_blocks(
    inputs: SeedInputs, keys: Sequence[str | None], rng: random.Random, limit: int
) -> list[Block]:
    blocks: list[Block] = []
    for key in dict.fromkeys(str(k) for k in keys if k):
        blocks.append(Block(f"Fapte despre {name(key)}", tuple(_facts_of(inputs, key, rng, limit))))
    return blocks


def _link_blocks(
    inputs: SeedInputs, item: Mapping[str, Any], label: str, rng: random.Random
) -> list[Block]:
    blocks = [Block(label, (str(item["body"]),))]
    for key in (item.get("a_key"), item.get("c_key")):
        if key:
            blocks.append(
                Block(f"Fapte despre {name(str(key))}", tuple(_facts_of(inputs, str(key), rng, 5)))
            )
    c_key = str(item.get("c_key") or "")
    if c_key in inputs.dossiers:
        blocks.append(Block(f"Dosarul afectiunii {name(c_key)}", (inputs.dossiers[c_key],)))
    return blocks


# --- The dream's numbered facts (plan 5.2-5.3) --------------------------------------------------

FACT_LINE = re.compile(r"^(.+?) \| (\w+) \| (.+?) \| surse: \d+$")


# D2: the sentence each fact was read from, located in its fragment by the links' validation
# (knowledge_link_validation.in_sentence, as the facts' citation is widened to whole sentences),
# cut to FACT_SENTENCE_CHARS. The first passage of the fact: the facts cite them in their own order.
def fact_sentences(passages: Mapping[int, Sequence[Passage]]) -> dict[int, str]:
    found: dict[int, str] = {}
    for fact_id, cited in passages.items():
        text = next((" ".join(p.text.split()) for p in cited if p.text.strip()), "")
        if text:
            found[int(fact_id)] = cut_statement(text, FACT_SENTENCE_CHARS)
    return found


def numbered_facts(
    seed: Seed,
    edges_by_line: Mapping[str, Sequence[int]],
    sentences: Mapping[int, str] | None = None,
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for block in seed.blocks:
        for line in block.lines:
            if FACT_LINE.match(line) and line not in seen:
                seen.add(line)
                fact_ids = list(edges_by_line.get(line, ()))
                said = [(sentences or {}).get(fact_id, "") for fact_id in fact_ids]
                found.append(
                    {
                        "number": len(found) + 1,
                        "line": line,
                        "fact_ids": fact_ids,
                        "passage": next((text for text in said if text), ""),
                    }
                )
    return found


def dream_user_message(seed: Seed, facts: Sequence[Mapping[str, Any]]) -> str:
    parts = []
    numbered = {f["line"]: f for f in facts}
    for block in seed.blocks:
        lines = []
        for line in block.lines:
            fact = numbered.get(line)
            if fact is None:
                lines.append(f"- {line}")
                continue
            lines.append(f"[{fact['number']}] {line}")
            # D2: what the book itself says, under the triple.
            if fact.get("passage"):
                lines.append(f'    sursa: "{fact["passage"]}"')
        parts.append(f"## {block.title}\n" + "\n".join(lines))
    return f"{STRATEGY_INSTRUCTION[seed.strategy]}\n\nStarting point:\n\n" + "\n\n".join(parts)


@dataclass(frozen=True)
class Choices:
    """The catalog products and conditions the structuring may name (plan 2026-12-12, C4): those the
    linker finds in the dream and the seed's keys, each by its name as the model reads it."""

    products: Mapping[str, str]  # shown name -> key
    conditions: Mapping[str, str]


def catalog_choices(dream: str, seed: Seed, linker: CatalogLinker, language: Language) -> Choices:
    keys = [*linker.terms_in(dream), *seed.keys]
    found: dict[str, dict[str, str]] = {"herb:": {}, "condition:": {}}
    for key in dict.fromkeys(keys):
        for kind, names in found.items():
            if key.startswith(kind):
                names.setdefault(plain(name(key), language), key)
    return Choices(found["herb:"], found["condition:"])


def structure_user_message(
    dream: str, facts: Sequence[Mapping[str, Any]], choices: Choices | None = None
) -> str:
    listing = "\n".join(f"[{f['number']}] {f['line']}" for f in facts) or "(none)"
    lists = ""
    if choices is not None:
        lists = (
            "\n\nCatalog products: "
            + (", ".join(choices.products) or "(none)")
            + "\nCatalog conditions: "
            + (", ".join(choices.conditions) or "(none)")
        )
    return f"Numbered facts of the starting point:\n{listing}{lists}\n\nThe idea:\n\n{dream}"


def dream_sampling(temperature: float = DREAM_TEMPERATURE) -> Sampling:
    return Sampling(temperature=temperature, min_p=DREAM_MIN_P, thinking_tokens=THINKING_TOKENS)


def validation_sampling(thinking_tokens: int = THINKING_TOKENS) -> Sampling:
    # Structuring, judging and the evidence check run at temperature 0, with thinking (D9).
    return Sampling(temperature=0.0, min_p=0.0, thinking_tokens=thinking_tokens)


# --- Taking a hypothesis back to the sources (plan 2026-12-15, D1) ------------------------------


@dataclass(frozen=True)
class Window:
    """A piece of an index fragment shown to the check, and where it sits in that fragment."""

    fragment: str
    start: int
    end: int
    text: str


# The passages one check shows the model, and the longest piece of each: eight windows of 1,200
# characters sit next to the statement and the links well inside STRUCTURE_TOKENS' context.
EVIDENCE_WINDOWS = 8
EVIDENCE_WINDOW_CHARS = 1200
EVIDENCE_TOKENS = 900
# The longest quote kept (the prompt asks for the shortest run of words that settles the link).
MAX_QUOTE = 300


def _link_line(link: Mapping[str, Any]) -> str:
    relation = RELATION_RO.get(str(link.get("relation")), str(link.get("relation")))
    return f"{link.get('subject')} | {relation} | {link.get('object')}"


# The links the hypothesis added itself: only these are checked (a `fact` link is already the
# library's, anchored by T1).
def new_links(structured: Structured) -> list[dict[str, Any]]:
    return [link for link in structured.links if link.get("source") != "fact"]


def evidence_user_message(
    statement: str, links: Sequence[Mapping[str, Any]], windows: Sequence[str]
) -> str:
    numbered = "\n\n".join(
        f"[{number}] {text.strip()[:EVIDENCE_WINDOW_CHARS]}"
        for number, text in enumerate(windows, 1)
    )
    listed = "\n".join(f"{number}. {_link_line(link)}" for number, link in enumerate(links, 1))
    return (
        f"Ipoteza: {statement}\n\n"
        f"Legaturile de verificat, in ordine:\n{listed}\n\n"
        f"Pasaje din documentele bibliotecii:\n\n{numbered}"
    )


def evidence_schema(count: int) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "links": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "verdict": {
                            "type": "string",
                            "enum": ["supports", "contradicts", "silent"],
                        },
                        "passage": {"type": "integer"},
                        "quote": {"type": "string"},
                    },
                    "required": ["verdict", "passage", "quote"],
                    "additionalProperties": False,
                },
                "minItems": count,
                "maxItems": count,
            }
        },
        "required": ["links"],
        "additionalProperties": False,
    }


# The model's answer read against the passages it was shown: a verdict counts only with a quote the
# code finds in the passage it names (knowledge_quotes, as the links locate their own quotes), so a
# quote the model composed itself labels nothing. One entry per checked link, in its order.
def parse_evidence(
    content: str, links: Sequence[Mapping[str, Any]], windows: Sequence[Window]
) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(content)
    except ValueError:
        return []
    answers = parsed.get("links") if isinstance(parsed, dict) else None
    if not isinstance(answers, list) or len(answers) != len(links):
        return []
    found: list[dict[str, Any]] = []
    for link, answer in zip(links, answers, strict=True):
        verdict = str((answer or {}).get("verdict") or "silent")
        number = int((answer or {}).get("passage") or 0)
        quote = str((answer or {}).get("quote") or "").strip()[:MAX_QUOTE]
        entry: dict[str, Any] = {"link": _link_line(link), "verdict": "silent"}
        if verdict in ("supports", "contradicts") and 1 <= number <= len(windows) and quote:
            window = windows[number - 1]
            placed = locate_quote(window.text, quote)
            if placed is not None:
                start, end, how = placed
                entry = {
                    "link": _link_line(link),
                    "verdict": verdict,
                    "quote": window.text[start:end],
                    "match": how,
                    "fragment": window.fragment,
                    "start": window.start + start,
                    "end": window.start + end,
                }
        found.append(entry)
    return found


# What the check says about the whole hypothesis, as attributes (D11: labels, never filters).
# `bridge` is the discovery the level looks for: every settled link is supported and at least one
# is silent, so the idea's own leap stands on documented ground.
def evidence_summary(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    verdicts = [str(entry.get("verdict")) for entry in entries]
    supports = verdicts.count("supports")
    contradicts = verdicts.count("contradicts")
    return {
        "evidence": list(entries),
        "support_share": round(supports / len(verdicts), 3) if verdicts else 0.0,
        "corpus_contradicted": contradicts > 0,
        "bridge": bool(supports and not contradicts and verdicts.count("silent")),
    }


# --- Structuring (plan 5.3) ---------------------------------------------------------------------


def _choice_list(names: Sequence[str]) -> dict[str, Any]:
    # An empty enum is not a valid schema: with nothing to choose the list stays empty.
    if not names:
        return {"type": "array", "items": {"type": "string"}, "maxItems": 0}
    return {
        "type": "array",
        "items": {"type": "string", "enum": list(names)},
        "maxItems": 2,
    }


def structure_schema(choices: Choices | None = None) -> dict[str, Any]:
    link = {
        "type": "object",
        "properties": {
            "subject": {"type": "string"},
            "relation": {"type": "string", "enum": list(RELATIONS)},
            "object": {"type": "string"},
            "source": {"type": "string", "enum": ["fact", "new"]},
            "fact": {"type": "integer"},
        },
        "required": ["subject", "relation", "object", "source", "fact"],
        "additionalProperties": False,
    }
    chosen = choices or Choices({}, {})
    return {
        "type": "object",
        "properties": {
            "usable": {"type": "boolean"},
            "kind": {"type": "string", "enum": list(MODEL_KINDS)},
            "statement": {"type": "string"},
            "products": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 2,
            },
            "conditions": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
            "catalog_products": _choice_list(list(chosen.products)),
            "catalog_conditions": _choice_list(list(chosen.conditions)),
            "population": {"type": "string"},
            "form": {"type": "string"},
            "links": {"type": "array", "items": link, "minItems": 2, "maxItems": 6},
            "questions": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 3,
                "maxItems": 5,
            },
        },
        "required": [
            "usable",
            "kind",
            "statement",
            "products",
            "conditions",
            "catalog_products",
            "catalog_conditions",
            "population",
            "form",
            "links",
            "questions",
        ],
        "additionalProperties": False,
    }


# The dream's citations of its numbered facts and of its own steps ("[3]", "[2, 5]", "[new]"), which
# the structuring sometimes copies into the statement.
CITATION = re.compile(r"\s*\[(?:\d+(?:\s*,\s*\d+)*|new)\]", re.IGNORECASE)


def uncited(text: str) -> str:
    return re.sub(r"\s{2,}", " ", CITATION.sub("", text)).strip()


SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


# A statement over `limit` characters ends at its last whole sentence within the limit, else at its
# last whole word (plan 2026-12-12, C6: 101 statements of run 77 were cut mid-sentence).
def cut_statement(text: str, limit: int = MAX_STATEMENT) -> str:
    if len(text) <= limit:
        return text
    head = text[:limit]
    ends = list(SENTENCE_END.finditer(head))
    if ends and ends[-1].end() >= limit // 3:
        return head[: ends[-1].end()].strip()
    space = head.rfind(" ")
    return (head[:space] if space > 0 else head).rstrip(" ,;:")


@dataclass
class Structured:
    kind: str
    statement: str
    product_keys: tuple[str | None, ...]
    condition_keys: tuple[str | None, ...]
    product_names: tuple[str, ...]
    condition_names: tuple[str, ...]
    usable: bool
    population: str
    form: str
    links: tuple[dict[str, Any], ...]
    questions: tuple[str, ...]
    new_links: int
    failures: tuple[str, ...]

    @property
    def structurable(self) -> bool:
        return not self.failures


# The catalog keys of one kind: those the structuring chose from its closed list (C4), else the
# resolver's reading of the names it wrote (the fallback of plan 5.3).
def _keys(
    chosen: object, names: Mapping[str, str], written: Sequence[str], resolve: Any
) -> tuple[str | None, ...]:
    picked = [
        names[str(item)] for item in (chosen if isinstance(chosen, list) else []) if item in names
    ]
    if picked:
        return tuple(dict.fromkeys(picked))[:2]
    return tuple(resolve(str(free)) for free in written)


def parse_structured(
    content: str,
    facts: Sequence[Mapping[str, Any]],
    resolver: Resolver,
    language: Language,
    choices: Choices | None = None,
) -> Structured | None:
    try:
        parsed = json.loads(content)
    except ValueError:
        return None
    links = list(parsed.get("links") or [])
    fact_count = len(facts)
    for link in links:
        if link.get("source") == "fact" and not 1 <= int(link.get("fact", 0)) <= fact_count:
            link["source"], link["fact"] = "new", 0
    chosen = choices or Choices({}, {})
    products = _keys(
        parsed.get("catalog_products"),
        chosen.products,
        parsed.get("products") or [],
        lambda free: resolver.resolve(free, "herb:"),
    )
    conditions = _keys(
        parsed.get("catalog_conditions"),
        chosen.conditions,
        parsed.get("conditions") or [],
        lambda free: resolver.resolve(free, "condition:"),
    )
    new_links = sum(1 for link in links if link.get("source") == "new")
    # Validation relaxed (D11, 2026-12-08): only what makes an item unusable as data is refused (no
    # statement, no product named, another language). The catalog, the number of new links and the
    # model's own `usable` are recorded, not enforced; a long statement is cut, not refused.
    product_names = tuple(plain(str(p), language) for p in parsed.get("products") or [] if p)
    statement = cut_statement(uncited(plain(str(parsed.get("statement") or ""), language)))
    failures: list[str] = []
    if not statement:
        failures.append("no_statement")
    if not product_names:
        failures.append("no_product")
    if statement and not in_language(statement, language):
        failures.append("language")
    return Structured(
        kind=str(parsed.get("kind") or "hypothesis"),
        statement=statement,
        product_keys=products,
        condition_keys=conditions,
        product_names=product_names,
        condition_names=tuple(plain(str(c), language) for c in parsed.get("conditions") or [] if c),
        usable=bool(parsed.get("usable")),
        population=plain(str(parsed.get("population") or ""), language),
        form=plain(str(parsed.get("form") or ""), language),
        links=tuple(_plain_link(link, language) for link in links),
        questions=tuple(uncited(plain(str(q), language)) for q in parsed.get("questions") or []),
        new_links=new_links,
        failures=tuple(failures),
    )


def _plain_link(link: Mapping[str, Any], language: Language) -> dict[str, Any]:
    return {
        "subject": plain(str(link.get("subject") or ""), language),
        "relation": str(link.get("relation") or ""),
        "object": plain(str(link.get("object") or ""), language),
        "source": str(link.get("source") or "new"),
        "fact": int(link.get("fact", 0)),
    }
