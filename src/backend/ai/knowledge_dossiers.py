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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.ai.knowledge_facts import (
    SAFETY_RELATIONS,
    CatalogLinker,
    locate_quote,
    model_text,
    strip_diacritics,
)
from backend.core.language import Language, read_prompt

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_dossiers_system.md"
# Bumped when the meaning of the stored output changes, so the cache and the runs start over. The
# cache keeps the model's raw answer (version 2), checked again at every read, so a better check
# applies without asking the model again.
OUTPUT_VERSION = 3
# The budget of one request to a 32,768-token model: the fragments and the facts it is given, in
# characters. At 2.5 characters per token (Romanian with diacritics, the worst case) the input stays
# under ~22,000 tokens, leaving room for the system prompt and MAX_OUTPUT_TOKENS.
FRAGMENT_CHARS = 36_000
FACT_CHARS = 18_000
# The facts a condition's three-sentence introduction is written from: the best supported first.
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
# cosine. Here, not there, because it decides the run's units and so belongs to the level's hash.
FREE_PCA_DIMENSIONS = 50
FREE_MIN_CLUSTER_SIZE = 5
FREE_MIN_SAMPLES = 3
FREE_ATTACH_COSINE = 0.60
FREE_SEED = 20261130

# The section the model writes, with what it holds; the guide is part of the model's message (and
# so of the cache key). Every dossier is computed from the data (knowledge_dossier_condition,
# knowledge_dossier_product); the model writes only a condition's introduction, from the facts about
# the condition itself.
SECTION_GUIDE: Mapping[str, str] = {
    "intro": "at least three sentences introducing the condition: what it is, its causes, its "
    "symptoms, its course",
    "summary": "at least three sentences on what these facts say together: which products, "
    "medicines or practices they concern, which risks, for whom",
}
CONDITION_SECTIONS = ("intro",)
FREE_SECTIONS = ("summary",)
# The sections whose answer also carries the group's "title" (a free dossier has no catalog name).
TITLED_SECTIONS = frozenset({"summary"})
# Sentences per section in the answer's schema, at least and at most.
SECTION_MIN_SENTENCES: Mapping[str, int] = {"intro": 3, "summary": 3}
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
                "maxItems": MAX_SENTENCES,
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
        f"[{number}] {fact.relation} | {fact.subject} -> {fact.object}",
        f"{fact.document_count} documents",
    ]
    if fact.conflict:
        parts.append("contradicted by other sources")
    if fact.qualifiers:
        parts.append(fact.qualifiers)
    parts.append(fact.body)
    return " | ".join(parts)


# The facts within the budget: safety relations first (the rare cases a summary must not lose),
# then by documents, weight and id, so the choice is stable.
def select_facts(facts: Iterable[DossierFact], budget: int = FACT_CHARS) -> list[DossierFact]:
    ordered = sorted(
        facts,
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
) -> DossierRequest:
    return DossierRequest(
        tuple(sections),
        tuple(select_facts(facts, fact_budget)),
        tuple(select_fragments(fragments)),
        len(facts),
        len({fragment.text_sha256 for fragment in fragments}),
    )


def user_message(subject: str, subject_kind: str, request: DossierRequest) -> str:
    lines = [
        f"Dossier subject: {subject} ({subject_kind})",
        "",
        "Sections to write:",
        *(f"- {section}: {SECTION_GUIDE[section]}" for section in request.sections),
        "",
        'Facts (cite them by number in "facts"):',
        *(fact_line(number, fact) for number, fact in enumerate(request.facts, start=1)),
    ]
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


# A request worth sending: at least one fact or two fragments (a single fragment is its own dossier).
def worth_asking(request: DossierRequest) -> bool:
    return bool(request.facts) or len(request.fragments) >= 2


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


# A group's title as the model wrote it: one line, without a final period, within MAX_TITLE_CHARS,
# naming no catalog entity that the request's facts and fragments do not name; empty otherwise.
def _title(
    value: object, allowed: frozenset[str], linker: CatalogLinker, language: Language
) -> str:
    title = _text(value).rstrip(".").strip()
    if not title or len(title) > MAX_TITLE_CHARS or set(linker.terms_in(title)) - allowed:
        return ""
    return strip_diacritics(title) if language == "ro" else title


# The answer to one request, kept sentence by sentence: a sentence needs a valid citation (a given
# fact's number, or a given fragment's number with a quote found in it) and may name only catalog
# entities that the subject, its cited facts or its cited fragments name.
def parse_answer(
    content: str,
    request: DossierRequest,
    subject_key: str,
    linker: CatalogLinker,
    language: Language,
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
        parsed.title = _title(
            data.get("title"),
            frozenset({subject_key}).union(*fact_keys, *fragment_keys),
            linker,
            language,
        )
        parsed.count("titles_kept" if parsed.title else "titles_rejected")
    seen: set[str] = set()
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
            seen.add(text.casefold())
            kept.append(
                Sentence(
                    text,
                    tuple(request.facts[number - 1].item_id for number in numbers),
                    tuple(dict.fromkeys(quotes)),
                )
            )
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
