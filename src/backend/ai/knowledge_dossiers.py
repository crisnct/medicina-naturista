"""Level 4 of the multilevel knowledge: the dossiers of conditions, products and free groups of facts.

Pure functions (the prompt file and the texts are the only things read). A dossier has a computed
part, the lists the chat already shows (the conditions search, "La ce e bun X", the safety messages,
the top of a condition), and a summary the level's model writes from the subject's L3 facts and
fragments within a fixed budget (plan section 26). Every sentence of the summary must cite a given
fact or quote a given fragment (the quote is located in the fragment, as at level 3) and may name
only catalog entities its citations name; anything else is dropped. The safety messages come from a
model's own knowledge, so they are attached verbatim, labelled, and never given to the model. The
free dossiers group the facts that name no catalog entity (knowledge_dossier_free); the model titles
each group and writes its short summary.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import EXCESS, LACK
from backend.ai.knowledge_facts import SAFETY_RELATIONS, model_text, strip_diacritics
from backend.ai.knowledge_quotes import locate_quote
from backend.core.language import Language, read_prompt

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_dossiers_system.md"
# Bumped when the meaning of the stored output changes, so the cache and the runs start over. The
# cache keeps the model's raw answer (version 2), checked again at every read, so a better check
# applies without asking the model again.
OUTPUT_VERSION = 4
# The budget of one request to a 32,768-token model: the fragments and the facts it is given, in
# characters. At 2.5 characters per token (Romanian with diacritics, the worst case) the input stays
# under ~22,000 tokens, leaving room for the system prompt and MAX_OUTPUT_TOKENS.
FRAGMENT_CHARS = 36_000
FACT_CHARS = 18_000
# The facts a condition's introduction is written from, shared by its slots: the best supported first.
INTRO_FACT_CHARS = 6_000
# A longer fragment is never given whole: it would take a third of the budget, and its L3 facts
# (extracted from every window of it) stand for it.
MAX_FRAGMENT_CHARS = 12_000
MAX_OUTPUT_TOKENS = 4_096
MAX_SENTENCES = 10
MAX_QUOTE_CHARS = 300
# A free dossier's title, written by the model: at most this long, else the fallback title.
MAX_TITLE_CHARS = 100
# The grouping of the free dossiers (knowledge_dossier_free), fixed by the pilot (plan 26.8): HDBSCAN
# on a PCA of the normalized vectors, the left-out facts attached to the closest centroid at this
# cosine (0.65 since plan L4 F6: of the facts read, those at 0.65-0.70 fit their group about as
# often as those above, those at 0.60-0.65 much less).
# Here, not there, because it decides the run's units and so belongs to the level's hash.
FREE_PCA_DIMENSIONS = 50
FREE_MIN_CLUSTER_SIZE = 5
FREE_MIN_SAMPLES = 3
FREE_ATTACH_COSINE = 0.65
FREE_SEED = 20261130

# The sections the model writes, with what each holds; the guide is part of the model's message (and
# so of the cache key). Every dossier is computed from the data (knowledge_dossier_condition,
# knowledge_dossier_product); the model writes only a condition's introduction, from the facts about
# the condition itself, in up to three slots, and a free dossier's summary.
SECTION_GUIDE: Mapping[str, str] = {
    "definition": "what the condition is, only from the facts listed under it",
    "causes": "what causes the condition, only from the facts listed under it",
    "effects": "what the condition causes (symptoms and complications), only from the facts listed "
    "under it",
    "summary": "what these facts say together: which products or practices they concern, what "
    "they are used for, which properties, which risks",
}
# The slots of a condition's introduction, one "Pe scurt" section of the body (BODY_SECTION).
INTRO_SLOTS = ("definition", "causes", "effects")
CONDITION_SECTIONS = ("intro",)
FREE_SECTIONS = ("summary",)
BODY_SECTION: Mapping[str, str] = dict.fromkeys(INTRO_SLOTS, "intro")
# The sections whose answer also carries the group's "title" (a free dossier has no catalog name).
TITLED_SECTIONS = frozenset({"summary"})
# Sentences per section in the answer's schema, at least and at most (a slot may stay empty).
SECTION_MIN_SENTENCES: Mapping[str, int] = {"summary": 3}
SECTION_MAX_SENTENCES: Mapping[str, int] = dict.fromkeys(INTRO_SLOTS, 3)
# Added to a request whose answer was cut off or kept too few sentences, asked once more.
RETRY_NOTE = (
    "Your previous answer to this request was cut off or too few of its sentences were valid. "
    "Write it again: at most 3 short sentences per section, each with correct citations, and no "
    "mention of facts, sources or fragments in the text."
)
# A sentence that talks about the facts or the sources instead of their content, on the text
# without diacritics, lower case.
_META = re.compile(
    r"\[\s*\d+(?:\s*[,-]\s*\d+)*\s*\]"
    r"|\b(?:fapta|faptul|faptele|faptelor|fapturile|sursa|sursele|fragmentul|fragmentele|facts?|"
    r"sources?|fragments?)\s+(?:nr\.?\s*)?\d"
    r"|\b(?:fapta|fapte|faptele|faptelor|fapturile|fapturilor|the facts|the sources|the fragments)\b"
    r"|\b(?:sursa|sursele|sources?)\s+(?:spun|spune|afirma|mentioneaza|arata|indica|descrie|"
    r"descriu|precizeaza|sustin|sustine|say|says|state|states|mention|mentions)\b"
    r"|^(?:facts?\b|conform (?:surselor|faptelor))"
)
# A lack, an excess or a poisoning worded in a statement, on the text without diacritics, lower case.
_AMOUNT = re.compile(
    LACK + "|" + EXCESS.pattern + r"|\b(?:scaz\w*|scad\w*|sarac\w*|otrav\w*|depas\w*|crescut\w*"
    r"|cantit\w* (?:\w+ )?mar\w*|doz\w* (?:\w+ )?mar\w*|consum\w* (?:\w+ )?mult\w*"
    r"|deficien\w*|low|high|excess\w*|poison\w*)\b"
)
# What the model reads instead of such a fact's subject and object, which alone would say the
# opposite ("causes | vitamin E -> Parkinson" for a lack of vitamin E).
AMOUNT_NOTE = "maybe a lack or an excess: say only what the statement says causes it"
# Two sentences of one answer with the same citations and at least this share of their words in
# common (Jaccard of the first five letters of the words of four letters or more) say the same.
NEAR_DUPLICATE_SHARE = 0.6
_WORD = re.compile(r"[a-z]{4,}")
# Relations of the product's properties and constituents (the B terms of level 6, plan 3.5b).
PROPERTY_RELATIONS = frozenset({"property", "contains"})
POSITIVE_RELATIONS = frozenset({"helps", "treats", "prevents"})
NEGATIVE_RELATIONS = frozenset({"contraindicated", "side_effect", "caution"})


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def system_prompt(language: Language) -> str:
    return read_prompt(PROMPT_PATH, language)


def _sentence_schema() -> dict[str, Any]:
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "text": text,
            "facts": {"type": "array", "items": {"type": "integer"}},
            "quotes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"fragment": {"type": "integer"}, "quote": text},
                    "required": ["fragment", "quote"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["text", "facts", "quotes"],
        "additionalProperties": False,
    }


def _titled(sections: Iterable[str]) -> bool:
    return any(section in TITLED_SECTIONS for section in sections)


def response_schema(sections: Sequence[str]) -> dict[str, Any]:
    sentence = _sentence_schema()
    properties: dict[str, Any] = {"title": {"type": "string"}} if _titled(sections) else {}
    properties.update(
        {
            section: {
                "type": "array",
                "minItems": SECTION_MIN_SENTENCES.get(section, 0),
                "maxItems": SECTION_MAX_SENTENCES.get(section, MAX_SENTENCES),
                "items": sentence,
            }
            for section in sections
        }
    )
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


# Everything that changes what the model is asked or how its answer is read; part of every key.
def prompt_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                OUTPUT_VERSION,
                system_prompt(language),
                _sentence_schema(),
                dict(SECTION_GUIDE),
                dict(SECTION_MIN_SENTENCES),
                dict(SECTION_MAX_SENTENCES),
                RETRY_NOTE,
                AMOUNT_NOTE,
                FRAGMENT_CHARS,
                FACT_CHARS,
                INTRO_FACT_CHARS,
                MAX_FRAGMENT_CHARS,
                MAX_OUTPUT_TOKENS,
                MAX_SENTENCES,
                sorted(TITLED_SECTIONS),
                MAX_TITLE_CHARS,
                FREE_PCA_DIMENSIONS,
                FREE_MIN_CLUSTER_SIZE,
                FREE_MIN_SAMPLES,
                FREE_ATTACH_COSINE,
                FREE_SEED,
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# The Merkle key of one request: the exact message (facts and fragments included), the prompt and
# the model. An unchanged input is answered from the cache.
def request_key(message: str, prompt_sha: str, model: str) -> str:
    return sha256_text(json.dumps([message, prompt_sha, model], ensure_ascii=False))


@dataclass(frozen=True)
class DossierFact:
    """An L3 fact of the published run, as a dossier uses it."""

    item_id: int
    body: str
    relation: str
    subject: str
    object: str
    document_count: int
    weight: float
    conflict: bool
    qualifiers: str
    # The catalog keys the fact names (subject and object), for the closed-world check.
    keys: frozenset[str]
    # Its fragments (text_sha256), to order a condition's fragments by the facts they gave.
    sources: frozenset[str] = frozenset()
    # Its subject and object as linked at level 3 (empty when unlinked), the subject's type and
    # its qualifiers by name (plant_part, preparation_form, dose, duration, population), for the
    # computed dossier of a condition.
    subject_key: str = ""
    object_key: str = ""
    subject_type: str = ""
    values: tuple[tuple[str, str], ...] = ()
    # The claims for and against the fact (a conflict has both).
    support: int = 0
    against: int = 0
    # Level 3 kept it out of the graph because its subject's lack, excess or poisoning causes the
    # object, not the subject (edge_rejected "deficiency_wording").
    amount: bool = False


@dataclass(frozen=True)
class DossierFragment:
    text_sha256: str
    heading: str
    text: str
    document: str
    # Characters of the text the model sees (model_text), measured once per fragment.
    model_chars: int


@dataclass(frozen=True)
class DossierRequest:
    """One request to the model: its sections, the facts and fragments within the budget, and how
    many there were in all."""

    sections: tuple[str, ...]
    facts: tuple[DossierFact, ...]
    fragments: tuple[DossierFragment, ...]
    facts_total: int
    fragments_total: int
    # When the facts are given per section: how many of `facts`, in order, each section has.
    groups: tuple[int, ...] = ()


@dataclass(frozen=True)
class Sentence:
    text: str
    fact_ids: tuple[int, ...]
    # (fragment hash, start, end) in the stored fragment text.
    quotes: tuple[tuple[str, int, int], ...]


@dataclass
class ParsedAnswer:
    sections: dict[str, list[Sentence]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    failed: bool = False
    # The group's title, when asked and valid (empty otherwise: the caller's fallback stands).
    title: str = ""

    def count(self, name: str, value: int = 1) -> None:
        self.counters[name] = self.counters.get(name, 0) + value


def fact_line(number: int, fact: DossierFact) -> str:
    parts = [
        f"[{number}] {fact.relation} | "
        + (AMOUNT_NOTE if fact.amount else f"{fact.subject} -> {fact.object}")
    ]
    # One document is every fact's least; the model would only repeat it.
    if fact.document_count >= 2:
        parts.append(f"{fact.document_count} documents")
    if fact.conflict:
        parts.append("contradicted by other sources")
    if fact.qualifiers:
        parts.append(fact.qualifiers)
    parts.append(fact.body)
    return " | ".join(parts)


def words_amount(text: str) -> bool:
    return _AMOUNT.search(strip_diacritics(text).casefold()) is not None


# Whether the statement itself names the fact's subject (without its last letter, an ending).
def _names_subject(fact: DossierFact) -> bool:
    name = strip_diacritics(fact.subject).casefold().strip()
    short = len(name.rsplit(" ", 1)[-1]) <= 3
    pattern = re.escape(name) + r"\b" if short else re.escape(name[:-1])
    return (
        bool(name)
        and re.search(r"\b" + pattern, strip_diacritics(fact.body).casefold()) is not None
    )


# Whether the model may be given the fact: one about a lack or an excess only when its statement
# says so or names what it blames, else the model would blame the subject level 3 filed it under.
def tellable(fact: DossierFact) -> bool:
    return not fact.amount or words_amount(fact.body) or _names_subject(fact)


# The facts within the budget: safety relations first (the rare cases a summary must not lose),
# then by documents, weight and id, so the choice is stable.
def select_facts(facts: Iterable[DossierFact], budget: int = FACT_CHARS) -> list[DossierFact]:
    ordered = sorted(
        filter(tellable, facts),
        key=lambda fact: (
            fact.relation not in SAFETY_RELATIONS,
            -fact.document_count,
            -fact.weight,
            fact.item_id,
        ),
    )
    chosen: list[DossierFact] = []
    used = 0
    for fact in ordered:
        size = len(fact_line(len(chosen) + 1, fact)) + 1
        if used + size > budget:
            continue
        chosen.append(fact)
        used += size
    return chosen


# The facts within the budget in proportion to their relations: one of each relation first, then
# always the relation furthest below its share (D'Hondt), each relation's best supported first.
def select_proportional(
    facts: Iterable[DossierFact], budget: int = FACT_CHARS
) -> list[DossierFact]:
    groups: dict[str, list[DossierFact]] = {}
    ordered = sorted(
        filter(tellable, facts), key=lambda f: (-f.document_count, -f.weight, f.item_id)
    )
    for fact in ordered:
        groups.setdefault(fact.relation, []).append(fact)
    totals = {relation: len(items) for relation, items in groups.items()}
    taken = dict.fromkeys(groups, 0)
    chosen: list[DossierFact] = []
    used = 0
    while any(groups.values()):
        relation = min(
            (name for name, items in groups.items() if items),
            key=lambda name: (taken[name] > 0, -totals[name] / (taken[name] + 1), name),
        )
        fact = groups[relation].pop(0)
        size = len(fact_line(len(chosen) + 1, fact)) + 1
        if used + size > budget:
            continue
        chosen.append(fact)
        used += size
        taken[relation] += 1
    return chosen


# The fragments within the budget, in the order given (the caller's priority); a fragment over
# MAX_FRAGMENT_CHARS is skipped, a smaller one that still fits is taken after a bigger one that did not.
def select_fragments(
    fragments: Iterable[DossierFragment], budget: int = FRAGMENT_CHARS
) -> list[DossierFragment]:
    chosen: list[DossierFragment] = []
    used = 0
    seen: set[str] = set()
    for fragment in fragments:
        if fragment.text_sha256 in seen:
            continue
        seen.add(fragment.text_sha256)
        size = fragment.model_chars + len(fragment.heading)
        if size > MAX_FRAGMENT_CHARS or used + size > budget:
            continue
        chosen.append(fragment)
        used += size
    return chosen


def build_request(
    sections: Sequence[str],
    facts: Sequence[DossierFact],
    fragments: Sequence[DossierFragment],
    fact_budget: int = FACT_CHARS,
    select: Callable[[Iterable[DossierFact], int], list[DossierFact]] = select_facts,
) -> DossierRequest:
    return DossierRequest(
        tuple(sections),
        tuple(select(facts, fact_budget)),
        tuple(select_fragments(fragments)),
        len(facts),
        len({fragment.text_sha256 for fragment in fragments}),
    )


# One request whose sections have their own facts (a condition's introduction): the sections with
# no fact are left out and the budget is shared, what a small section leaves going to the others.
def build_slot_request(
    slots: Sequence[tuple[str, Sequence[DossierFact]]], fact_budget: int = INTRO_FACT_CHARS
) -> DossierRequest:
    present = [(name, list(facts)) for name, facts in slots if facts]
    chosen: dict[str, list[DossierFact]] = {}
    remaining = fact_budget
    for left, (name, facts) in enumerate(sorted(present, key=lambda slot: len(slot[1]))):
        chosen[name] = select_facts(facts, remaining // (len(present) - left))
        remaining -= sum(
            len(fact_line(number, fact)) + 1 for number, fact in enumerate(chosen[name], start=1)
        )
    kept = [name for name, _facts in present if chosen[name]]
    return DossierRequest(
        tuple(kept),
        tuple(fact for name in kept for fact in chosen[name]),
        (),
        sum(len(facts) for _name, facts in present),
        0,
        tuple(len(chosen[name]) for name in kept),
    )


def user_message(subject: str, subject_kind: str, request: DossierRequest) -> str:
    lines = [
        f"Dossier subject: {subject} ({subject_kind})",
        "",
        "Sections to write:",
        *(f"- {section}: {SECTION_GUIDE[section]}" for section in request.sections),
        "",
        'Facts (cite them by number in "facts"):',
    ]
    numbered = [fact_line(number, fact) for number, fact in enumerate(request.facts, start=1)]
    if request.groups:
        start = 0
        for section, size in zip(request.sections, request.groups, strict=True):
            lines += [f"{section}:", *numbered[start : start + size]]
            start += size
    else:
        lines += numbered
    if not request.facts:
        lines.append("(none)")
    lines += ["", 'Fragments (cite them by number in "quotes", copying their exact words):']
    for number, fragment in enumerate(request.fragments, start=1):
        lines += [
            f"[{number}] Section path: {fragment.heading or '-'}",
            "<<<",
            model_text(fragment.text).text,
            ">>>",
        ]
    if not request.fragments:
        lines.append("(none)")
    return "\n".join(lines)


# The sentences an answer should keep: one per slot of an introduction, else each section's minimum.
def required_sentences(request: DossierRequest) -> int:
    return sum(
        1 if section in INTRO_SLOTS else SECTION_MIN_SENTENCES.get(section, 0)
        for section in request.sections
    )


def kept_sentences(answer: ParsedAnswer) -> int:
    return sum(len(sentences) for sentences in answer.sections.values())


def needs_retry(answer: ParsedAnswer, request: DossierRequest) -> bool:
    return answer.failed or kept_sentences(answer) < required_sentences(request)


# Of the first answer and the retry, the one with more valid sentences (the first on a tie).
def better_answer(first: ParsedAnswer, second: ParsedAnswer) -> ParsedAnswer:
    if first.failed != second.failed:
        return second if first.failed else first
    return second if kept_sentences(second) > kept_sentences(first) else first


def talks_about_sources(text: str) -> bool:
    return _META.search(strip_diacritics(text).casefold()) is not None


def _stems(text: str) -> set[str]:
    return {word[:5] for word in _WORD.findall(strip_diacritics(text).casefold())}


# The same words say the same whatever they cite; with `single` (an introduction) so do two
# sentences on the same one fact.
def near_duplicate(sentence: Sentence, kept: Iterable[Sentence], single: bool = False) -> bool:
    words = _stems(sentence.text)
    for other in kept:
        if words and words == _stems(other.text):
            return True
        if set(other.fact_ids) != set(sentence.fact_ids) or set(other.quotes) != set(
            sentence.quotes
        ):
            continue
        if single and len(sentence.fact_ids) == 1:
            return True
        union = words | _stems(other.text)
        if union and len(words & _stems(other.text)) / len(union) >= NEAR_DUPLICATE_SHARE:
            return True
    return False


# A request worth sending: at least one fact or two fragments (a single fragment is its own dossier).
def worth_asking(request: DossierRequest) -> bool:
    return bool(request.facts) or len(request.fragments) >= 2


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


# A group's title as the model wrote it: one line, without a final period, within MAX_TITLE_CHARS,
# naming no catalog entity that the request's facts and fragments do not name; empty otherwise.
def group_title(
    value: object, allowed: frozenset[str], linker: CatalogLinker, language: Language
) -> str:
    title = _text(value).rstrip(".").strip()
    if not title or len(title) > MAX_TITLE_CHARS or set(linker.terms_in(title)) - allowed:
        return ""
    return strip_diacritics(title) if language == "ro" else title


# The answer to one request, kept sentence by sentence: a sentence needs a valid citation (a given
# fact's number, or a given fragment's number with a quote found in it) and may name only catalog
# entities that the subject, its cited facts or its cited fragments name. With `plain` (level 4) a
# sentence about the facts or sources, or one nearly the same as a kept one, is dropped too.
def parse_answer(
    content: str,
    request: DossierRequest,
    subject_key: str,
    linker: CatalogLinker,
    language: Language,
    plain: bool = False,
) -> ParsedAnswer:
    parsed = ParsedAnswer()
    try:
        data = json.loads(content)
    except ValueError:
        parsed.failed = True
        return parsed
    if not isinstance(data, dict):
        parsed.failed = True
        return parsed
    texts = [model_text(fragment.text) for fragment in request.fragments]
    # What a cited fact names: its keys and the catalog names in its statement.
    fact_keys = [
        fact.keys | frozenset(linker.terms_in(f"{fact.subject}\n{fact.object}\n{fact.body}"))
        for fact in request.facts
    ]
    fragment_keys = [
        frozenset(linker.terms_in(f"{fragment.heading}\n{fragment.text}"))
        for fragment in request.fragments
    ]
    if _titled(request.sections):
        parsed.title = group_title(
            data.get("title"),
            frozenset({subject_key}).union(*fact_keys, *fragment_keys),
            linker,
            language,
        )
        parsed.count("titles_kept" if parsed.title else "titles_rejected")
    seen: set[str] = set()
    accepted: list[Sentence] = []
    for section in request.sections:
        kept: list[Sentence] = []
        items = data.get(section)
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            text = _text(item.get("text"))
            if not text:
                continue
            parsed.count("sentences")
            if plain and talks_about_sources(text):
                parsed.count("sentences_meta")
                continue
            numbers: list[int] = []
            allowed = {subject_key}
            for number in item.get("facts") or []:
                if isinstance(number, int) and 1 <= number <= len(request.facts):
                    if number not in numbers:
                        numbers.append(number)
                        allowed |= fact_keys[number - 1]
            quotes: list[tuple[str, int, int]] = []
            for quote in item.get("quotes") or []:
                if not isinstance(quote, dict):
                    continue
                number, words = quote.get("fragment"), _text(quote.get("quote"))
                if not (isinstance(number, int) and 1 <= number <= len(request.fragments)):
                    continue
                if not words or len(words) > MAX_QUOTE_CHARS:
                    continue
                found = locate_quote(texts[number - 1].text, words)
                if found is None:
                    parsed.count("quotes_not_found")
                    continue
                start, end = texts[number - 1].raw_span(found[0], found[1])
                fragment = request.fragments[number - 1]
                quotes.append((fragment.text_sha256, start, end))
                allowed |= fragment_keys[number - 1]
            if not numbers and not quotes:
                parsed.count("sentences_uncited")
                continue
            if set(linker.terms_in(text)) - allowed:
                parsed.count("sentences_unsupported_name")
                continue
            if language == "ro":
                text = strip_diacritics(text)
            if text.casefold() in seen:
                parsed.count("sentences_duplicate")
                continue
            sentence = Sentence(
                text,
                tuple(request.facts[number - 1].item_id for number in numbers),
                tuple(dict.fromkeys(quotes)),
            )
            # A fact about a lack or an excess must be told as one.
            cited = [request.facts[number - 1] for number in numbers]
            if plain and any(fact.amount and words_amount(fact.body) for fact in cited):
                if not words_amount(text):
                    parsed.count("sentences_amount_lost")
                    continue
            if plain and near_duplicate(sentence, accepted, section in INTRO_SLOTS):
                parsed.count("sentences_near_duplicate")
                continue
            seen.add(text.casefold())
            accepted.append(sentence)
            kept.append(sentence)
            parsed.count("sentences_kept")
        parsed.sections[section] = kept
    return parsed


# Quote positions per fragment, in the format the chat highlights for facts (attributes.quotes).
def quote_spans(answers: Iterable[ParsedAnswer]) -> dict[str, list[list[int]]]:
    spans: dict[str, list[list[int]]] = {}
    for answer in answers:
        for sentences in answer.sections.values():
            for sentence in sentences:
                for sha, start, end in sentence.quotes:
                    if [start, end] not in spans.setdefault(sha, []):
                        spans[sha].append([start, end])
    return {sha: sorted(values) for sha, values in spans.items()}
