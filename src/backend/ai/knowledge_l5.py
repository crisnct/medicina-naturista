"""Level 7 of the multilevel knowledge: free hypotheses, dreamed in a loop
(plan aiPlans/2026-12-08-nivelul-l5-visare-si-tribunal.md, stages F2-F3).

Pure functions (only the prompt files and the texts are read). A seed is a starting point drawn from
the published levels L3-L6; the model dreams freely at a high temperature (knowledge_level_five), a
second call structures the dream into an atomic hypothesis (links tagged `fact N` or `new`), and the
tribunal records its signals: T1 anchors every `fact` link on its cited level-3 fact through the
level-6 deterministic validation (knowledge_l4_validation), T2 notes a level-3 safety edge against
the use, T3 a use a source already states, and the votes T4-T6 (L4 dossier, L5 rule, L6/KGE/LBD).

Validation relaxed (D11, 2026-12-08): generation comes first. Nothing the tribunal finds refuses a
hypothesis; its signals are kept as attributes for the stricter rules the admin will write. Only an
unusable structuring (no statement, no product, another language) and a near duplicate are not
written. The model judge of D10 (two passes, keep / safety_concern / drop) is kept here, unused by
the loop, for those rules.

The written hypotheses form the run's population (stage F3): a new one close to a member merges
into it (`seen` grows), pairs of close Elo are judged in both orders, the `mutate` and `crossover`
seeds come from the best by Elo, a bandit over strategy x temperature learns which seeds give new
hypotheses, and the new ones per hour measure saturation.
"""

from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from backend.ai.knowledge_consolidation import body_pattern
from backend.ai.knowledge_facts import CatalogLinker, strip_diacritics
from backend.ai.knowledge_l4 import Sampling, in_language, sha256_text
from backend.ai.knowledge_l4_validation import (
    Confirmation,
    Names,
    confirmation,
    mentions,
    normalized,
    validation_constants,
)
from backend.ai.knowledge_lbd import LbdEdge
from backend.core.language import Language, read_prompt

PROMPTS = Path(__file__).resolve().parent / "prompts"
DREAM_PROMPT = PROMPTS / "knowledge_l5_dream_system.md"
STRUCTURE_PROMPT = PROMPTS / "knowledge_l5_structure_system.md"
JUDGE_STRICT_PROMPT = PROMPTS / "knowledge_l5_judge_strict_system.md"
JUDGE_SANITY_PROMPT = PROMPTS / "knowledge_l5_judge_sanity_system.md"

# Bumped when the meaning of a stored level-7 item changes, so the cache and the runs start over.
OUTPUT_VERSION = 1
# The kinds the structuring may produce (migration 061). `hypothesis` and `research_gap` existed.
MODEL_KINDS = (
    "hypothesis",
    "combination",
    "transfer",
    "population",
    "safety_concern",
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
    "contraindicated",
    "caution",
    "side_effect",
    "interacts",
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
    "contraindicated": "este contraindicat in",
    "caution": "cere prudenta la",
    "side_effect": "are ca efect advers",
    "interacts": "interactioneaza cu",
}
POSITIVE = frozenset({"helps", "treats", "prevents"})
SAFETY_RELATIONS = frozenset({"contraindicated", "caution", "side_effect"})

# One iteration works on a batch of this many seeds: vllm-qwen35's --max-num-seqs (24, the
# VLLM_PARALLEL of the other levels), so the server is full while the batch dreams.
SEED_BATCH = 24
# The strategies and how many seeds of each a full batch draws (plan 5.1).
STRATEGY_COUNTS = {
    "walk": 2,
    "bridge": 2,
    "transfer": 2,
    "mutate": 2,
    "crossover": 2,
    "invert": 2,
    "gap": 1,
    "combo": 1,
}
FACTS_PER_NODE = 8
# How a dream is sampled (plan 5.2): high temperature with min_p, thinking on (D9).
DREAM_TEMPERATURE = 1.3
DREAM_MIN_P = 0.1
THINKING_TOKENS = 1024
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
    "invert": "Leap: what would contradict this theme or rule, or make it dangerous? Write a risk: "
    "a product that could harm in one of these conditions, or a population for which it should not hold.",
    "gap": "Leap: an open question of the library. What question has nobody asked, and which product "
    "could answer it, through which chain?",
    "combo": "Leap: two products with shared properties or constituents. Would they work together? "
    "For which condition? With what risk?",
}


def dream_prompt(language: Language) -> str:
    return read_prompt(DREAM_PROMPT, language)


def structure_prompt(language: Language) -> str:
    return read_prompt(STRUCTURE_PROMPT, language)


def judge_prompts(language: Language) -> tuple[str, str]:
    return read_prompt(JUDGE_STRICT_PROMPT, language), read_prompt(JUDGE_SANITY_PROMPT, language)


# The level's prompt hash: a change abandons the unpublished runs and starts the cache over.
def prompt_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                OUTPUT_VERSION,
                dream_prompt(language),
                structure_prompt(language),
                tournament_prompt(language),
                list(RELATIONS),
                BANDIT_REWARD,
                sorted(STRATEGY_INSTRUCTION),
                [DREAM_TEMPERATURE, DREAM_MIN_P, THINKING_TOKENS, MAX_STATEMENT],
                [
                    ELO_START,
                    ELO_K,
                    TOP_SHARE,
                    DEDUP_COSINE,
                    DEDUP_SAME_PRODUCTS,
                    list(ARM_TEMPERATURES),
                ],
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


# --- The catalog resolver (plan 5.3): a product/condition name the model wrote, to a catalog key. A
# catalog name is found inside the written name by the first five letters of its words ("sunatoarea"
# is sunatoare); the longest, closest match wins. -----------------------------------------------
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
                        if mentions([tuple(term.split())], text)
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


@dataclass
class SeedInputs:
    """Everything the seed drawing and the tribunal read, as values (no I/O)."""

    edges: tuple[LbdEdge, ...]
    usable: frozenset[int]  # fact ids whose edge or warning passed the level-6 validation
    out_edges: Mapping[str, Sequence[LbdEdge]]
    in_edges: Mapping[str, Sequence[LbdEdge]]
    fact_body: Mapping[int, str]
    dossiers: Mapping[str, str]  # condition key -> level-4 summary text
    themes: Sequence[Theme]
    rules: Sequence[Mapping[str, Any]]
    l3_gaps: Sequence[Mapping[str, Any]]
    l4_items: Sequence[Mapping[str, Any]]  # hypotheses and connections
    l4_gaps: Sequence[Mapping[str, Any]]  # research gaps
    # The level-3 warnings, facts without an edge (plan 2026-12-14, 4.5): read by the tribunal only.
    warnings: tuple[LbdEdge, ...] = ()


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
    helping = [e for k in theme.keys for e in inputs.in_edges.get(k, ()) if e.relation in POSITIVE]
    rng.shuffle(helping)
    return lines + [fact_line(e) for e in helping[:5]]


def draw_seeds(
    inputs: SeedInputs,
    rng: random.Random,
    batch: int = SEED_BATCH,
    counts: Mapping[str, int] | None = None,
) -> list[Seed]:
    """A batch of seeds, drawn across the strategies in `counts` (STRATEGY_COUNTS by default)
    until `batch` is reached; a strategy whose inputs are missing gives fewer seeds."""
    products = [
        k for k, edges in inputs.out_edges.items() if k.startswith("herb:") and len(edges) >= 5
    ]
    terms_of = {
        p: {e.dst for e in inputs.out_edges.get(p, ()) if body_pattern(e.relation, e.dst)}
        for p in products
    }
    themes = [t for t in inputs.themes if t.vector.size]
    helps_rules = [r for r in inputs.rules if r.get("conclusion") == "helps"]
    model_items = [i for i in inputs.l4_items if i["kind"] in ("hypothesis", "connection")]
    hypotheses = [i for i in model_items if i["kind"] == "hypothesis"]
    seeds: list[Seed] = []
    wanted = {strategy: 0 for strategy in STRATEGY_COUNTS}
    wanted.update(counts if counts is not None else STRATEGY_COUNTS)

    def add(strategy: str, blocks: list[Block], keys: Sequence[str | None]) -> None:
        index = sum(1 for s in seeds if s.strategy == strategy) + 1
        seeds.append(
            Seed(
                f"{strategy}-{index}",
                strategy,
                tuple(b for b in blocks if b.lines),
                tuple(sorted({str(key) for key in keys if key})),
            )
        )

    def want(strategy: str) -> bool:
        return (
            len(seeds) < batch
            and sum(1 for s in seeds if s.strategy == strategy) < wanted[strategy]
        )

    guard = 0
    while len(seeds) < batch and guard < batch * 20:
        guard += 1
        if want("walk") and products:
            start = rng.choice(products)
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
                        Block("Drumul in graful L1", tuple(fact_line(e) for e in path)),
                        Block(
                            f"Alte fapte L1 despre {name(start)}",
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
                        Block("Tema L3 (A)", tuple(_theme_lines(inputs, first, rng))),
                        Block("Tema L3 (B)", tuple(_theme_lines(inputs, second, rng))),
                    ],
                    [*first.keys[:5], *second.keys[:5]],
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
                        Block("Regula L3", (str(rule["body"]),)),
                        Block("Produse cu termenul regulii (L1)", tuple(body)),
                        Block(
                            "Tema L3 in care regula nu apare",
                            tuple(_theme_lines(inputs, theme, rng)),
                        ),
                    ],
                    [rule.get("target_key", ""), *theme.keys[:5]],
                )
        if want("mutate") and model_items:
            item = rng.choice(model_items)
            add(
                "mutate",
                _l4_blocks(inputs, item, "Ipoteza L4 de modificat", rng),
                [item.get("a_key"), item.get("c_key")],
            )
        if want("crossover") and len(hypotheses) >= 2:
            first_h, second_h = rng.sample(hypotheses, 2)
            add(
                "crossover",
                [
                    Block("Ipoteza L4 (A)", (str(first_h["body"]),)),
                    Block("Ipoteza L4 (B)", (str(second_h["body"]),)),
                ],
                [
                    first_h.get("a_key"),
                    first_h.get("c_key"),
                    second_h.get("a_key"),
                    second_h.get("c_key"),
                ],
            )
        if want("invert") and (themes or inputs.rules):
            if rng.random() < 0.5 and themes:
                theme = rng.choice(themes)
                add(
                    "invert",
                    [Block("Tema L3", tuple(_theme_lines(inputs, theme, rng)))],
                    theme.keys[:5],
                )
            elif inputs.rules:
                rule = rng.choice(list(inputs.rules))
                body = [fact_line(e) for e in inputs.in_edges.get(rule.get("body_key", ""), ())[:6]]
                add(
                    "invert",
                    [
                        Block("Regula L3", (str(rule["body"]),)),
                        Block("Produse cu termenul regulii", tuple(body)),
                    ],
                    [rule.get("target_key", "")],
                )
        if want("gap") and (inputs.l4_gaps or inputs.l3_gaps):
            if inputs.l4_gaps and rng.random() < 0.5:
                gap = rng.choice(list(inputs.l4_gaps))
                c_key = str(gap.get("c_key") or "")
                add(
                    "gap",
                    [
                        Block("Gol de cercetare L4", (str(gap["body"]),)),
                        Block(
                            f"Fapte L1 despre {name(c_key)}",
                            tuple(_facts_of(inputs, c_key, rng, 6)),
                        ),
                    ],
                    [c_key] if c_key else [],
                )
            elif inputs.l3_gaps:
                gap = rng.choice(list(inputs.l3_gaps))
                add("gap", [Block("Gol L3", (str(gap["body"])[:900],))], [])
        if want("combo") and products:
            first_p = rng.choice(products)
            partners = [
                p for p in products if p != first_p and len(terms_of[p] & terms_of[first_p]) >= 2
            ]
            if partners:
                second_p = rng.choice(partners)
                shared = terms_of[first_p] & terms_of[second_p]
                add(
                    "combo",
                    [
                        Block(
                            "Termeni comuni (L1)",
                            (", ".join(name(t) for t in sorted(shared)[:12]),),
                        ),
                        Block(
                            f"Fapte L1 despre {name(first_p)}",
                            tuple(_facts_of(inputs, first_p, rng, 7)),
                        ),
                        Block(
                            f"Fapte L1 despre {name(second_p)}",
                            tuple(_facts_of(inputs, second_p, rng, 7)),
                        ),
                    ],
                    [first_p, second_p],
                )
    return seeds[:batch]


def _l4_blocks(
    inputs: SeedInputs, item: Mapping[str, Any], label: str, rng: random.Random
) -> list[Block]:
    blocks = [Block(label, (str(item["body"]),))]
    for key in (item.get("a_key"), item.get("c_key")):
        if key:
            blocks.append(
                Block(
                    f"Fapte L1 despre {name(str(key))}", tuple(_facts_of(inputs, str(key), rng, 5))
                )
            )
    c_key = str(item.get("c_key") or "")
    if c_key in inputs.dossiers:
        blocks.append(Block(f"Dosarul L2 al afectiunii {name(c_key)}", (inputs.dossiers[c_key],)))
    return blocks


# --- The dream's numbered facts (plan 5.2-5.3) --------------------------------------------------

FACT_LINE = re.compile(r"^(.+?) \| (\w+) \| (.+?) \| surse: \d+$")


def numbered_facts(seed: Seed, edges_by_line: Mapping[str, Sequence[int]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for block in seed.blocks:
        for line in block.lines:
            if FACT_LINE.match(line) and line not in seen:
                seen.add(line)
                found.append(
                    {
                        "number": len(found) + 1,
                        "line": line,
                        "fact_ids": list(edges_by_line.get(line, ())),
                    }
                )
    return found


def dream_user_message(seed: Seed, facts: Sequence[Mapping[str, Any]]) -> str:
    parts = []
    for block in seed.blocks:
        lines = []
        numbers = {f["line"]: f["number"] for f in facts}
        for line in block.lines:
            lines.append(f"[{numbers[line]}] {line}" if line in numbers else f"- {line}")
        parts.append(f"## {block.title}\n" + "\n".join(lines))
    return f"{STRATEGY_INSTRUCTION[seed.strategy]}\n\nStarting point:\n\n" + "\n\n".join(parts)


def structure_user_message(dream: str, facts: Sequence[Mapping[str, Any]]) -> str:
    listing = "\n".join(f"[{f['number']}] {f['line']}" for f in facts) or "(none)"
    return f"Numbered facts of the starting point:\n{listing}\n\nThe idea:\n\n{dream}"


def dream_sampling(temperature: float = DREAM_TEMPERATURE) -> Sampling:
    return Sampling(temperature=temperature, min_p=DREAM_MIN_P, thinking_tokens=THINKING_TOKENS)


def validation_sampling() -> Sampling:
    # Structuring and judging run at temperature 0, with thinking (D9).
    return Sampling(temperature=0.0, min_p=0.0, thinking_tokens=THINKING_TOKENS)


# --- Structuring (plan 5.3) ---------------------------------------------------------------------


def structure_schema() -> dict[str, Any]:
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
            "population",
            "form",
            "links",
            "questions",
        ],
        "additionalProperties": False,
    }


COMPOUND = re.compile(r"\s(?:si|sau|and|or)\s|/|,")
# The dream's citations of its numbered facts and of its own steps ("[3]", "[2, 5]", "[new]"), which
# the structuring sometimes copies into the statement.
CITATION = re.compile(r"\s*\[(?:\d+(?:\s*,\s*\d+)*|new)\]", re.IGNORECASE)


def uncited(text: str) -> str:
    return re.sub(r"\s{2,}", " ", CITATION.sub("", text)).strip()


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


def parse_structured(
    content: str, facts: Sequence[Mapping[str, Any]], resolver: Resolver, language: Language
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
    products = tuple(resolver.resolve(p, "herb:") for p in parsed.get("products") or [])
    conditions = tuple(resolver.resolve(c, "condition:") for c in parsed.get("conditions") or [])
    new_links = sum(1 for link in links if link.get("source") == "new")
    # Validation relaxed (D11, 2026-12-08): only what makes an item unusable as data is refused (no
    # statement, no product named, another language). The catalog, the number of new links and the
    # model's own `usable` are recorded, not enforced; a long statement is cut, not refused.
    product_names = tuple(plain(str(p), language) for p in parsed.get("products") or [] if p)
    statement = uncited(plain(str(parsed.get("statement") or ""), language))[:MAX_STATEMENT]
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


# --- The tribunal (plan 5.4) --------------------------------------------------------------------


@dataclass
class Anchoring:
    anchored: tuple[bool, ...]
    fact_ids: tuple[int | None, ...]


class Graph:
    """The validated level-3 edges and warnings indexed for the tribunal: by node, and the usable verdict per
    fact id (from knowledge_l4_validation.check_edges)."""

    def __init__(self, inputs: SeedInputs, verdicts: Mapping[int, Any], names: Names) -> None:
        self.inputs = inputs
        self.verdicts = verdicts
        self.names = names
        self.by_node: dict[str, list[LbdEdge]] = defaultdict(list)
        for edge in (*inputs.edges, *inputs.warnings):
            self.by_node[edge.src].append(edge)
            self.by_node[edge.dst].append(edge)
        self.warned = frozenset(
            (edge.src, edge.dst)
            for edge in inputs.warnings
            if edge.relation in SAFETY_RELATIONS and edge.fact_id in inputs.usable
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


def anchor(structured: Structured, graph: Graph, cited: Mapping[int, Sequence[int]]) -> Anchoring:
    """T1 (plan 5.4): a `fact` link is anchored when its cited level-3 fact names its subject and
    object (catalog + synonyms) and the edge is usable and anchored by the level-6 validation. The
    cosine of a searched fact is not used (a fact's vector is its whole source sentence)."""
    anchored: list[bool] = []
    fact_ids: list[int | None] = []
    edge_of = {edge.fact_id: edge for edge in (*graph.inputs.edges, *graph.inputs.warnings)}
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
                ends = {edge.src, edge.dst}
                if (subjects & ends) and (objects & ends) and verdict.usable and verdict.anchored:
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
            edge.dst == c and edge.relation in POSITIVE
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
        edge.dst == c and edge.relation in POSITIVE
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
    return Verdict(state, anchoring, votes, pairs, contradicted, rediscovered, in_l4, kge_top, lbd)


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


# --- The population, the tournament and the evolution (plan 5.5, stage F3) ----------------------

TOURNAMENT_PROMPT = PROMPTS / "knowledge_l5_tournament_system.md"
ELO_START = 1000.0
ELO_K = 32.0
# Pairs the tournament judges per iteration (each in both orders).
TOURNAMENT_PAIRS = 8
# The seeds of `mutate` and `crossover` come from this top share of the population by Elo.
TOP_SHARE = 0.2
# A new hypothesis this close to a member (cosine of their statements) merges into it (plan 5.5:
# the L6 threshold, to recalibrate on F7's long run).
DEDUP_COSINE = 0.92
# Two ideas on the same catalog products are one idea from this cosine (F7 interim, 2026-12-09: on
# run 75 the pairs with the same products between 0.80 and 0.92 were the same idea reworded, e.g.
# caprifoi + leustean for acne three times); ideas on different products never merge (a pair at
# 0.946 swapped magnesium for parsley). DEDUP_COSINE stays for an idea without a linked product.
DEDUP_SAME_PRODUCTS = 0.80
# What the bandit rewards, part of the level's hash so that a change starts it over.
BANDIT_REWARD = "plausible_not_in_l4"
# The working population is capped by Elo (plan 5.5, POPULATION_MAX); a published cap comes in F5.
POPULATION_MAX = 300
# The bandit's arms: the strategies x the dream temperatures that passed F0's 70% (D4, D9).
ARM_TEMPERATURES = (1.0, 1.3)
# Saturation (plan 5.6): new plausible hypotheses per hour over this window, against the first
# hour's rate; the threshold is provisional until F7.
SATURATION_WINDOW_SECONDS = 3 * 3600
SATURATION_SHARE = 0.05
# An epoch (plan 7.2, D3): a level-7 run closes and is published after this long.
EPOCH_HOURS = 4
EPOCH_SECONDS = EPOCH_HOURS * 3600


def tournament_prompt(language: Language) -> str:
    return read_prompt(TOURNAMENT_PROMPT, language)


@dataclass
class Member:
    """One hypothesis of the run's population: what the seeds, the tournament and the dedup read."""

    item_id: int
    kind: str
    statement: str
    products: tuple[str, ...]
    conditions: tuple[str, ...]
    verdict: str
    strategy: str
    vector: np.ndarray
    elo: float = ELO_START
    seen: int = 1


def top_members(members: Sequence[Member], share: float = TOP_SHARE) -> list[Member]:
    """The best `share` of the plausible ideas by Elo (at least one, when any); the others evolve
    only when the run has no plausible one yet."""
    ideas = [m for m in members if m.verdict == "plausible"] or list(members)
    ranked = sorted(ideas, key=lambda m: -m.elo)
    return ranked[: max(1, int(len(ranked) * share))] if ranked else []


def population_seed(
    strategy: str, members: Sequence[Member], inputs: SeedInputs, rng: random.Random
) -> Seed | None:
    """A `mutate` or `crossover` seed from the population's best (plan 5.5); None when the
    population is too small, so the caller falls back to the level-6 items."""
    top = top_members(members)
    if strategy == "mutate" and top:
        member = rng.choice(top)
        blocks = [Block("Ipoteza L5 de modificat", (member.statement,))]
        for key in (*member.products, *member.conditions):
            blocks.append(
                Block(f"Fapte L1 despre {name(key)}", tuple(_facts_of(inputs, key, rng, 5)))
            )
        return Seed(
            "mutate-pop",
            "mutate",
            tuple(b for b in blocks if b.lines),
            tuple(sorted({*member.products, *member.conditions})),
        )
    if strategy == "crossover" and len(top) >= 2:
        first, second = rng.sample(top, 2)
        blocks = [
            Block("Ipoteza L5 (A)", (first.statement,)),
            Block("Ipoteza L5 (B)", (second.statement,)),
        ]
        return Seed(
            "crossover-pop",
            "crossover",
            tuple(blocks),
            tuple(
                sorted({*first.products, *first.conditions, *second.products, *second.conditions})
            ),
        )
    return None


def duplicate_of(
    vector: np.ndarray, members: Sequence[Member], products: Sequence[str] = ()
) -> Member | None:
    if not vector.size:
        return None
    own = frozenset(products)
    best: Member | None = None
    best_value = -1.0
    for member in members:
        if member.vector.size != vector.size:
            continue
        theirs = frozenset(member.products)
        if own and theirs:
            if own != theirs:
                continue
            threshold = DEDUP_SAME_PRODUCTS
        else:
            threshold = DEDUP_COSINE
        value = float(member.vector @ vector)
        if value >= threshold and value > best_value:
            best, best_value = member, value
    return best


@dataclass
class Arm:
    strategy: str
    temperature: float

    @property
    def label(self) -> str:
        return f"{self.strategy}@{self.temperature}"


def arms() -> list[Arm]:
    return [Arm(s, t) for s in STRATEGY_COUNTS for t in ARM_TEMPERATURES]


@dataclass
class Bandit:
    """Thompson sampling over strategy x temperature (the mechanism of L6's bandit, E12b): a seed
    that ends as a new written hypothesis the tribunal labels `plausible` and whose product-condition
    pair is not already a level-6 item is a success, any other a failure (D11: the label steers the
    effort, it refuses nothing; the level-6 condition is the admin's, 2026-12-09). The state lives in
    the run's counters (plan 9.1) and starts the next run."""

    state: dict[str, list[int]]

    @classmethod
    def from_counters(cls, value: object) -> Bandit:
        state: dict[str, list[int]] = {}
        if isinstance(value, dict):
            for label, pair in value.items():
                if (
                    isinstance(pair, list)
                    and len(pair) == 2
                    and all(isinstance(n, int) for n in pair)
                ):
                    state[str(label)] = [max(0, pair[0]), max(0, pair[1])]
        return cls(state)

    def draw(self, candidates: Sequence[Arm], rng: random.Random) -> Arm:
        best, best_value = candidates[0], -1.0
        for arm in candidates:
            successes, failures = self.state.get(arm.label, [0, 0])
            value = rng.betavariate(1 + successes, 1 + failures)
            if value > best_value:
                best, best_value = arm, value
        return best

    def update(self, arm: Arm, success: bool) -> None:
        successes, failures = self.state.setdefault(arm.label, [0, 0])
        self.state[arm.label] = [successes + int(success), failures + int(not success)]


def elo_update(winner_elo: float, loser_elo: float, score: float) -> tuple[float, float]:
    """`score` is the first player's result: 1 win, 0.5 draw, 0 loss."""
    expected = 1.0 / (1.0 + 10 ** ((loser_elo - winner_elo) / 400.0))
    change = ELO_K * (score - expected)
    return winner_elo + change, loser_elo - change


def tournament_pairs(
    members: Sequence[Member], rng: random.Random, limit: int = TOURNAMENT_PAIRS
) -> list[tuple[Member, Member]]:
    """Pairs of close Elo, the same condition preferred (plan 5.5)."""
    pool = sorted(members, key=lambda m: (m.elo, rng.random()))
    used: set[int] = set()
    pairs: list[tuple[Member, Member]] = []
    for index, first in enumerate(pool):
        if first.item_id in used or len(pairs) >= limit:
            continue
        window = [m for m in pool[index + 1 : index + 6] if m.item_id not in used]
        if not window:
            continue
        same = [m for m in window if set(m.conditions) & set(first.conditions)]
        second = (same or window)[0]
        used.update({first.item_id, second.item_id})
        pairs.append((first, second))
    return pairs


def tournament_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "winner": {"type": "string", "enum": ["A", "B", "tie"]},
            "reason": {"type": "string"},
        },
        "required": ["winner", "reason"],
        "additionalProperties": False,
    }


def tournament_message(first: Member, second: Member) -> str:
    return f"Hypothesis A: {first.statement}\n\nHypothesis B: {second.statement}"


def tournament_score(forward: str, backward: str) -> float:
    """The first member's score from the judge asked in both orders (A=first, then A=second); two
    different verdicts are a draw (plan 5.5: a small model favours what it reads first)."""
    if forward == "A" and backward == "B":
        return 1.0
    if forward == "B" and backward == "A":
        return 0.0
    return 0.5


def saturation(new_times: Sequence[float], started: float, now: float) -> dict[str, Any]:
    """New hypotheses per hour over the last window, and against the first hour (plan 5.6)."""
    elapsed = max(1.0, now - started)
    window = min(elapsed, SATURATION_WINDOW_SECONDS)
    recent = sum(1 for t in new_times if t >= now - window)
    rate = round(recent / (window / 3600.0), 2)
    first_hour = sum(1 for t in new_times if t < started + 3600)
    first_rate = float(first_hour) if elapsed >= 3600 else None
    saturated = (
        first_rate is not None
        and elapsed >= 2 * 3600
        and first_rate > 0
        and rate < SATURATION_SHARE * first_rate
    )
    return {
        "new_per_hour": rate,
        "window_hours": round(window / 3600.0, 2),
        "first_hour_rate": first_rate,
        "saturated": saturated,
    }
