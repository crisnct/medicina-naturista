"""The dossiers level of the multilevel knowledge: the dossiers of conditions, products and free
groups of facts.

Pure functions (the prompt file and the texts are the only things read). A dossier has a computed
part, the lists the chat already shows (the conditions search, "La ce e bun X", the top of a
condition), and a summary the level's model writes from the subject's facts within a fixed budget
(plan section 26). Every sentence of the summary must cite a given fact and may name only catalog
entities its cited facts name; anything else is dropped. A dossier holds no warning (plans N5, N6):
the chat attaches them when it is read, and no model is given one. The free dossiers group the facts that name no catalog entity (knowledge_dossier_free); the model titles
each group and writes its short summary.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_text import sha256_text, strip_diacritics
from backend.core.language import Language, read_prompt

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_dossiers_system.md"
# Bumped when the meaning of the stored output changes, so the cache and the runs start over. The
# cache keeps the model's raw answer (version 2), checked again at every read: a better check makes
# the run outdated (prompt_sha256) without asking the model again (asking_sha256, plan C2).
OUTPUT_VERSION = 5
# The budget of one request: the facts it is given, in characters (C7: the model is given facts
# only, never fragments).
FACT_CHARS = 18_000
# The facts a condition's introduction is written from, shared by its slots: the best supported first.
INTRO_FACT_CHARS = 6_000
MAX_OUTPUT_TOKENS = 4_096
MAX_SENTENCES = 10
# A free dossier's title, written by the model: at most this long, else the fallback title.
MAX_TITLE_CHARS = 100
# The grouping of the free dossiers (knowledge_dossier_free), fixed by the pilot (plan 26.8): HDBSCAN
# on a PCA of the normalized vectors, the left-out facts attached to the closest centroid at this
# cosine (0.65 since the dossiers' plan, F6: of the facts read, those at 0.65-0.70 fit their group about as
# often as those above, those at 0.60-0.65 much less).
# Here, not there, because it decides the run's units and so belongs to the level's hash.
FREE_PCA_DIMENSIONS = 50
FREE_MIN_CLUSTER_SIZE = 5
FREE_MIN_SAMPLES = 3
FREE_ATTACH_COSINE = 0.65
FREE_SEED = 20261130
# The facts left out of every group still make a dossier of their own unlinked product (plan D14,
# the user's thresholds of 2026-12-16): at least this many facts from this many documents.
RESIDUAL_MIN_FACTS = 5
RESIDUAL_MIN_DOCUMENTS = 2
# What a condition's dossier shows beyond the top (plan D13, the user's thresholds of 2026-12-16,
# knowledge_dossier_condition): a product many books link to the condition but ranked low ("many
# books, low rank"), one only a single book links to it, and the properties and constituents its
# recommended products share far more than the catalog does (a hypergeometric test).
MANY_BOOKS = 3
LOW_RANK = 10
MECHANISM_P = 0.01
MECHANISM_MIN_PRODUCTS = 3
MECHANISMS_SHOWN = 5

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
    "they are used for, which properties",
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
# Two sentences of one answer with the same citations and at least this share of their words in
# common (Jaccard of the first five letters of the words of four letters or more) say the same.
NEAR_DUPLICATE_SHARE = 0.6
_WORD = re.compile(r"[a-z]{4,}")
# A dossier's sentence must take at least this share of its words (as near_duplicate, without
# _FILLER) from the facts it cites, their qualifiers included (plan D14). Measured on run 160: of
# 9,454 sentences 16 fall below, about half of them false ("these facts are in 2 documents", a
# sentence in English); the rest of the false ones say only what is missing (_ABSENT).
MIN_COVERAGE = 0.2
_FILLER = frozenset(
    word[:5]
    for word in (
        "acest acesta aceasta aceea aceia aceste acestea astfel care este sunt poate pentru despre "
        "dintr printr dupa intre fiind precum folosit utilizat mentionat continut inclus asociat "
        "fapte surse putea avea fost foarte multe mult unor unei unui catre doua trei"
    ).split()
)
# A sentence that says only what the facts do not give (on the text without diacritics, lower
# case): run 160 kept "Nu sunt specificate doze...", "X nu contine parti sau forme".
_ABSENT = re.compile(
    r"\bnu (?:sunt|este|se|au fost) (?:specificat|mentionat|indicat|precizat|mentioneaza|"
    r"precizeaza|indica|specifica)\w*"
    r"|\bnu (?:contine|are|au) (?:parti|forme|doze|informatii)\b"
    r"|\blipsit\w* de (?:parti|forme|doze|informatii)\b"
    r"|\bnu exista informatii\b"
    r"|\b(?:not|never) (?:specified|mentioned|given|stated)\b|\bno information\b"
)


def system_prompt(language: Language) -> str:
    return read_prompt(PROMPT_PATH, language)


def _sentence_schema() -> dict[str, Any]:
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "text": text,
            "facts": {"type": "array", "items": {"type": "integer"}},
        },
        "required": ["text", "facts"],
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


# What the model is given besides each request's message (which is part of the request's key): the
# cache's partition (plan C2), so a change to the checks, the grouping or the computed sections
# never asks the model again for an unchanged request.
def asking_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                OUTPUT_VERSION,
                system_prompt(language),
                _sentence_schema(),
                dict(SECTION_MIN_SENTENCES),
                dict(SECTION_MAX_SENTENCES),
                MAX_SENTENCES,
                sorted(TITLED_SECTIONS),
                MAX_OUTPUT_TOKENS,
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# Everything that changes the run's dossiers: what the model is asked, how its answers are checked,
# how the facts are chosen and grouped and what the computed sections show. The run's prompt hash,
# so a change makes the published dossiers outdated.
def prompt_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                asking_sha256(language),
                dict(SECTION_GUIDE),
                RETRY_NOTE,
                FACT_CHARS,
                INTRO_FACT_CHARS,
                MAX_TITLE_CHARS,
                NEAR_DUPLICATE_SHARE,
                MIN_COVERAGE,
                sorted(_FILLER),
                _META.pattern,
                _ABSENT.pattern,
                FREE_PCA_DIMENSIONS,
                FREE_MIN_CLUSTER_SIZE,
                FREE_MIN_SAMPLES,
                FREE_ATTACH_COSINE,
                FREE_SEED,
                RESIDUAL_MIN_FACTS,
                RESIDUAL_MIN_DOCUMENTS,
                MANY_BOOKS,
                LOW_RANK,
                MECHANISM_P,
                MECHANISM_MIN_PRODUCTS,
                MECHANISMS_SHOWN,
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


@dataclass(frozen=True)
class DossierFact:
    """A fact of the published run, as a dossier uses it."""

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
    # Its subject and object as the facts linked them (empty when unlinked), the subject's type and
    # its qualifiers by name (plant_part, preparation_form, dose, duration, population), for the
    # computed dossier of a condition.
    subject_key: str = ""
    object_key: str = ""
    subject_type: str = ""
    values: tuple[tuple[str, str], ...] = ()
    # The claims for and against the fact (a conflict has both).
    support: int = 0
    against: int = 0


@dataclass(frozen=True)
class DossierFragment:
    text_sha256: str
    heading: str
    text: str
    document: str


@dataclass(frozen=True)
class DossierRequest:
    """One request to the model: its sections, the facts within the budget, and how many there
    were in all."""

    sections: tuple[str, ...]
    facts: tuple[DossierFact, ...]
    facts_total: int
    # When the facts are given per section: how many of `facts`, in order, each section has.
    groups: tuple[int, ...] = ()


@dataclass(frozen=True)
class Sentence:
    text: str
    fact_ids: tuple[int, ...]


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
    parts = [f"[{number}] {fact.relation} | {fact.subject} -> {fact.object}"]
    # One document is every fact's least; the model would only repeat it.
    if fact.document_count >= 2:
        parts.append(f"{fact.document_count} documents")
    if fact.conflict:
        parts.append("contradicted by other sources")
    if fact.qualifiers:
        parts.append(fact.qualifiers)
    parts.append(fact.body)
    return " | ".join(parts)


# The facts within the budget, by documents, weight and id, so the choice is stable.
def select_facts(facts: Iterable[DossierFact], budget: int = FACT_CHARS) -> list[DossierFact]:
    ordered = sorted(
        facts,
        key=lambda fact: (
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
    ordered = sorted(facts, key=lambda f: (-f.document_count, -f.weight, f.item_id))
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


def build_request(
    sections: Sequence[str],
    facts: Sequence[DossierFact],
    fact_budget: int = FACT_CHARS,
    select: Callable[[Iterable[DossierFact], int], list[DossierFact]] = select_facts,
) -> DossierRequest:
    return DossierRequest(
        tuple(sections),
        tuple(select(facts, fact_budget)),
        len(facts),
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
        sum(len(facts) for _name, facts in present),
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


# The share of a sentence's words its cited facts hold (their statement, ends and qualifiers);
# 1.0 for a sentence of filler words only.
def coverage(text: str, facts: Iterable[DossierFact]) -> float:
    own = _stems(text) - _FILLER
    if not own:
        return 1.0
    held = set().union(
        *(
            _stems(" ".join([fact.subject, fact.object, fact.body, *(v for _k, v in fact.values)]))
            for fact in facts
        )
    )
    return len(own & held) / len(own)


def says_absence(text: str) -> bool:
    return _ABSENT.search(strip_diacritics(text).casefold()) is not None


# The same words say the same whatever they cite; with `single` (an introduction) so do two
# sentences on the same one fact.
def near_duplicate(sentence: Sentence, kept: Iterable[Sentence], single: bool = False) -> bool:
    words = _stems(sentence.text)
    for other in kept:
        if words and words == _stems(other.text):
            return True
        if set(other.fact_ids) != set(sentence.fact_ids):
            continue
        if single and len(sentence.fact_ids) == 1:
            return True
        union = words | _stems(other.text)
        if union and len(words & _stems(other.text)) / len(union) >= NEAR_DUPLICATE_SHARE:
            return True
    return False


# A request worth sending: at least one fact.
def worth_asking(request: DossierRequest) -> bool:
    return bool(request.facts)


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


# A group's title as the model wrote it: one line, without a final period, within MAX_TITLE_CHARS,
# naming no catalog entity that the request's facts do not name; empty otherwise.
def group_title(
    value: object, allowed: frozenset[str], linker: CatalogLinker, language: Language
) -> str:
    title = _text(value).rstrip(".").strip()
    if not title or len(title) > MAX_TITLE_CHARS or set(linker.terms_in(title)) - allowed:
        return ""
    return strip_diacritics(title) if language == "ro" else title


# The answer to one request, kept sentence by sentence: a sentence needs a valid citation (a given
# fact's number) and may name only catalog entities that the subject or its cited facts name. With `plain` (the dossiers) a
# sentence about the facts or sources, one saying only what is missing, one its cited facts cover
# below MIN_COVERAGE, or one nearly the same as a kept one, is dropped too.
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
    # What a cited fact names: its keys and the catalog names in its statement.
    fact_keys = [
        fact.keys | frozenset(linker.terms_in(f"{fact.subject}\n{fact.object}\n{fact.body}"))
        for fact in request.facts
    ]
    if _titled(request.sections):
        parsed.title = group_title(
            data.get("title"),
            frozenset({subject_key}).union(*fact_keys),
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
            if plain and says_absence(text):
                parsed.count("sentences_absent")
                continue
            numbers: list[int] = []
            allowed = {subject_key}
            for number in item.get("facts") or []:
                if isinstance(number, int) and 1 <= number <= len(request.facts):
                    if number not in numbers:
                        numbers.append(number)
                        allowed |= fact_keys[number - 1]
            if not numbers:
                parsed.count("sentences_uncited")
                continue
            if set(linker.terms_in(text)) - allowed:
                parsed.count("sentences_unsupported_name")
                continue
            if plain and (
                coverage(text, (request.facts[number - 1] for number in numbers)) < MIN_COVERAGE
            ):
                parsed.count("sentences_uncovered")
                continue
            if language == "ro":
                text = strip_diacritics(text)
            if text.casefold() in seen:
                parsed.count("sentences_duplicate")
                continue
            sentence = Sentence(
                text,
                tuple(request.facts[number - 1].item_id for number in numbers),
            )
            if plain and near_duplicate(sentence, accepted, section in INTRO_SLOTS):
                parsed.count("sentences_near_duplicate")
                continue
            seen.add(text.casefold())
            accepted.append(sentence)
            kept.append(sentence)
            parsed.count("sentences_kept")
        parsed.sections[section] = kept
    return parsed
