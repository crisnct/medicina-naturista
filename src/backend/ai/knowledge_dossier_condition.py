"""The computed dossier of a condition (level 4, plan section 26): every section from the data.

Pure functions, no model and no database; the result is the sections of the dossier's JSON body. The inputs are what the database already holds about the
condition: its L3 facts (with their subject, object, type and qualifiers), the chat's top of
products for it and the sentence of each recommendation the positive ranking found. Every product of
the top is listed, with its L3 facts or, when it has none, the recommending sentences of its
fragments; nothing is cut to a budget. No warning is stored (plan N5): the safety facts are left
out, and the chat attaches the products prohibited in the sources when the dossier is read
(knowledge_dossier_warnings).
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache

from backend.ai.knowledge_dossier_body import (
    Location,
    Node,
    Section,
    fragment_paths,
    from_fact,
    node_text,
    section,
    sentence_node,
    text_node,
    unique_nodes,
)
from backend.ai.knowledge_dossiers import DossierFact
from backend.ai.knowledge_relations import POSITIVE_RELATIONS, SAFETY_RELATIONS, USAGE_RELATIONS
from backend.ai.knowledge_text import strip_diacritics
from backend.core.texts import tr

# What a remedy can be among the L3 subject types: every product, food and practice, never a
# symptom, a condition or `other`.
REMEDY_TYPES = frozenset(
    {
        "herb",
        "supplement",
        "fruit",
        "veggie",
        "cereal",
        "oil",
        "essential_oil",
        "aminoacid",
        "vitamin",
        "mineral",
        "medicine",
        "practice",
    }
)
# The relations a fact "condition -> remedy" (extracted the other way round at level 3) can have.
INVERTED_REMEDY_RELATIONS = frozenset({"helps", "treats"})
# "About the condition" groups: a fact "condition -> something" by its relation (what the
# condition causes, its properties, its duration, its course and treatment), a fact "something ->
# condition" with `causes` (a cause), anything else that is not a remedy or a warning.
ABOUT_GROUPS = ("property", "cause", "effect", "duration", "course", "other")
_INVERTED_GROUP = {
    "causes": "effect",
    "property": "property",
    "dose": "duration",
    "prevents": "course",
}
# A recommending sentence ends at . ! ? ; followed by space, at a blank line, before a line that
# starts a list item, a heading or a table row, and after a heading, title or table row; a single
# line break inside a paragraph (a wrapped or OCR line) does not end it. At most SENTENCE_CHARS
# around the mention when the text has no break (OCR tables, long paragraphs), cut between words.
_PUNCTUATION_END = re.compile(r"(?<=[.!?;])\s+")
_LINE_START = re.compile(r"[ \t]*(?:[-*+\u2022\u25cf\u25aa]\s|\d{1,3}[.)]\s|#|\|)")
_BOLD_LINE = re.compile(r"(?:\*\*|__)(?:(?!\*\*|__).)+(?:\*\*|__)[\s:.]*$")
SENTENCE_CHARS = 400
# What a condition's dossier shows beyond the top (plan D13, the user's thresholds of 2026-12-16):
# a product many books link to the condition but ranked low ("many books, low rank"), one only a
# single book links to it, and the properties and constituents its recommended products share
# far more than the catalog does (a hypergeometric test).
MANY_BOOKS = 3
LOW_RANK = 10
MECHANISM_P = 0.01
MECHANISM_MIN_PRODUCTS = 3
MECHANISMS_SHOWN = 5


@dataclass(frozen=True)
class TopHerb:
    """One product of the chat's top for the condition, with the top's own numbers."""

    key: str
    name: str
    latin: str
    title_fragments: int
    text_fragments: int
    conditions: int


@dataclass(frozen=True)
class Recommendation:
    """The sentence of a fragment in which the positive ranking found the product recommended for
    the condition: the fragment and the sentence's place in its stored text."""

    # What the sentence recommends: a product (in a condition's dossier) or a condition (in a
    # product's dossier), as a knowledge key.
    key: str
    text_sha256: str
    start: int
    end: int
    text: str
    # The second passage of one recommendation (the condition's, after the product's), which does
    # not count as another recommendation.
    extra: bool = False


@dataclass(frozen=True)
class ProductTerms:
    """The properties and constituents of every catalog product (by key) that has any, and how
    many of these products have each term: the catalog the recommended products are tested
    against."""

    terms: Mapping[str, frozenset[str]]
    catalog: Mapping[str, int]

    @classmethod
    def build(cls, terms: Mapping[str, Iterable[str]]) -> ProductTerms:
        kept = {key: frozenset(items) for key, items in terms.items() if items}
        return cls(kept, Counter(term for items in kept.values() for term in items))


@dataclass(frozen=True)
class Mechanism:
    name: str
    shared: int
    recommended: int
    catalog_shared: int
    catalog: int
    p_value: float


def _log_comb(total: int, chosen: int) -> float:
    return math.lgamma(total + 1) - math.lgamma(chosen + 1) - math.lgamma(total - chosen + 1)


# P(X >= shared) for X hypergeometric: `recommended` products drawn from `catalog`, of which
# `catalog_shared` have the term.
def _over_represented(shared: int, recommended: int, catalog_shared: int, catalog: int) -> float:
    whole = _log_comb(catalog, recommended)
    return min(
        1.0,
        sum(
            math.exp(
                _log_comb(catalog_shared, count)
                + _log_comb(catalog - catalog_shared, recommended - count)
                - whole
            )
            for count in range(shared, min(catalog_shared, recommended) + 1)
            if recommended - count <= catalog - catalog_shared
        ),
    )


# The terms the recommended products share far more than the catalog: in at least
# MECHANISM_MIN_PRODUCTS of them and below MECHANISM_P, the most significant first.
def mechanisms(recommended: Iterable[str], products: ProductTerms) -> list[Mechanism]:
    members = [key for key in dict.fromkeys(recommended) if key in products.terms]
    counts = Counter(term for key in members for term in products.terms[key])
    catalog = len(products.terms)
    found = []
    for term, shared in counts.items():
        if shared < MECHANISM_MIN_PRODUCTS:
            continue
        catalog_shared = products.catalog[term]
        p_value = _over_represented(shared, len(members), catalog_shared, catalog)
        if p_value < MECHANISM_P:
            found.append(Mechanism(term, shared, len(members), catalog_shared, catalog, p_value))
    found.sort(key=lambda item: (item.p_value, -item.shared, item.name))
    return found[:MECHANISMS_SHOWN]


# How many books (distinct documents) the fragments name.
def _books(shas: Iterable[str], locations: Mapping[str, Sequence[Location]]) -> int:
    return len({path for sha in shas for path, _start, _end in locations.get(sha, ())})


# A product's mark by its books: a single one, or many while it ranks low or not at all.
def _books_note(books: int, low_rank: bool) -> str:
    if books == 1:
        return tr("conversation.knowledge_dossier_single_book")
    if books >= MANY_BOOKS and low_rank:
        return tr("conversation.knowledge_dossier_many_books_low_rank", count=books, rank=LOW_RANK)
    return ""


@dataclass(frozen=True)
class ConditionDossier:
    # The computed sections of the dossier's JSON body (knowledge_dossier_body).
    sections: tuple[Section, ...]
    # The facts the dossier lists (its ancestors), the fragments it quotes directly and the quoted
    # spans per fragment (marked in "View sources").
    fact_ids: tuple[int, ...]
    fragments: tuple[str, ...]
    quotes: Mapping[str, list[list[int]]] = field(default_factory=dict)
    # The facts about the condition itself per slot of the model's short introduction
    # (knowledge_dossiers.INTRO_SLOTS): what it is, what causes it, what it causes.
    intro_facts: tuple[tuple[str, tuple[DossierFact, ...]], ...] = ()


# A line that only names what follows: a heading, all bold, all capitals, or ending in "\\".
def is_title(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if stripped.startswith("#") or stripped.endswith("\\") or _BOLD_LINE.fullmatch(stripped):
        return True
    letters = [char for char in stripped if char.isalpha()]
    return len(letters) >= 3 and all(char.isupper() for char in letters)


# The breaks between sentences as (end of one, start of the next), in order.
@lru_cache(maxsize=4_096)
def _breaks(text: str) -> tuple[tuple[int, int], ...]:
    found = {(match.start(), match.end()) for match in _PUNCTUATION_END.finditer(text)}
    lines = text.split("\n")
    offset = 0
    for index, line in enumerate(lines[:-1]):
        offset += len(line)
        following = lines[index + 1]
        if (
            not line.strip()
            or not following.strip()
            or _LINE_START.match(following)
            or is_title(line)
            or line.lstrip().startswith("|")
        ):
            found.add((offset, offset + 1))
        offset += 1
    return tuple(sorted(found))


# The sentence around a mention [start, end) of `text`, without the breaks around it.
def _sentence(text: str, start: int, end: int) -> tuple[int, int]:
    breaks = _breaks(text)
    left = max((after for _before, after in breaks if after <= start), default=0)
    right = min((before for before, _after in breaks if before >= end), default=len(text))
    while left < start and text[left].isspace():
        left += 1
    while right > end and text[right - 1].isspace():
        right -= 1
    return left, right


# The sentence around a mention [start, end) of `text`: from the previous sentence end to the next,
# within SENTENCE_CHARS around the mention, cut between words. A sentence that is only a title says
# nothing by itself, so it takes the sentence after it too.
def sentence_span(text: str, start: int, end: int) -> tuple[int, int]:
    left, right = _sentence(text, start, end)
    if "\n" not in text[left:right] and is_title(text[left:right]):
        following = right
        while following < len(text) and text[following].isspace():
            following += 1
        if following < len(text):
            right = _sentence(text, following, following + 1)[1]
    low, high = start - SENTENCE_CHARS // 2, end + SENTENCE_CHARS // 2
    if left < low:
        cut = low
        while cut < start and not text[cut - 1].isspace():
            cut += 1
        left = cut
    if right > high:
        cut = high
        while cut > end and not text[cut].isspace():
            cut -= 1
        while cut > end and text[cut - 1].isspace():
            cut -= 1
        right = cut
    return left, right


# A fact "condition -> X" written as a description of the condition ("sinuzita este ...",
# "sinuzitele sunt ..."), which level 3 sometimes filed under `helps`: not a remedy.
def describes(body: str, condition: str) -> bool:
    words = strip_diacritics(body).casefold().split()
    stem = strip_diacritics(condition).casefold()[:6]
    return len(words) > 1 and words[0].startswith(stem) and words[1] in ("este", "sunt", "e")


@dataclass
class _Sorted:
    about: dict[str, list[DossierFact]] = field(default_factory=lambda: defaultdict(list))
    herbs: dict[str, list[DossierFact]] = field(default_factory=lambda: defaultdict(list))
    remedies: dict[str, list[DossierFact]] = field(default_factory=lambda: defaultdict(list))


# Every fact of the condition in one place: a remedy (a catalog product or another remedy) or
# something about the condition; a warning is left out. The direction is the level-3 subject and object, never
# the item's subject key (which falls back to the object when the subject is unlinked).
def _sort(key: str, name: str, facts: Iterable[DossierFact]) -> _Sorted:
    result = _Sorted()
    for fact in facts:
        if fact.relation in SAFETY_RELATIONS:
            continue
        towards = fact.object_key == key and fact.subject_key != key
        from_condition = fact.subject_key == key and fact.object_key != key
        if towards:
            if fact.relation in USAGE_RELATIONS and fact.subject_key.startswith("herb:"):
                result.herbs[fact.subject_key].append(fact)
            elif fact.relation in USAGE_RELATIONS:
                remedy = "" if fact.subject_key.startswith("condition:") else fact.subject
                result.remedies[remedy].append(fact)
            elif fact.relation in POSITIVE_RELATIONS and fact.subject_key.startswith("herb:"):
                result.herbs[fact.subject_key].append(fact)
            elif fact.relation in POSITIVE_RELATIONS and fact.subject_type in REMEDY_TYPES:
                remedy = "" if fact.subject_key.startswith("condition:") else fact.subject
                result.remedies[remedy].append(fact)
            else:
                cause = fact.relation == "causes"
                result.about["cause" if cause else "other"].append(fact)
        elif from_condition:
            if fact.relation in INVERTED_REMEDY_RELATIONS and fact.object_key.startswith("herb:"):
                result.herbs[fact.object_key].append(fact)
            elif (
                fact.relation in INVERTED_REMEDY_RELATIONS
                and not fact.object_key.startswith("condition:")
                and not describes(fact.body, name)
            ):
                result.remedies[fact.object].append(fact)
            elif fact.relation == "preparation":
                result.remedies[""].append(fact)
            else:
                result.about[_INVERTED_GROUP.get(fact.relation, "property")].append(fact)
        # Both ends are the condition: how to treat it, without a remedy's name.
        elif fact.relation in USAGE_RELATIONS:
            result.remedies[""].append(fact)
        else:
            result.about["other"].append(fact)
    return result


def condition_dossier(
    key: str,
    name: str,
    facts: Sequence[DossierFact],
    top: Sequence[TopHerb],
    recommendations: Sequence[Recommendation],
    herb_names: Mapping[str, str],
    locations: Mapping[str, Sequence[Location]] | None = None,
    products: ProductTerms | None = None,
) -> ConditionDossier:
    """`locations` holds every place of each fragment (by hash) in the index: each fact cites its
    fragments as path:first-last line, and a product counts its books by them. `products` are
    the catalog's properties and constituents, for those its recommended products share."""
    sorted_facts = _sort(key, name, facts)
    places = locations or {}
    sections: list[Section] = []
    used: dict[int, None] = {}
    quotes: dict[str, list[list[int]]] = defaultdict(list)

    def listed(items: Iterable[DossierFact]) -> list[Node]:
        items = list(items)
        used.update(dict.fromkeys(fact.item_id for fact in items))
        return unique_nodes(
            from_fact(fact, fragment_paths(fact.sources, locations or {})) for fact in items
        )

    # A statement level 3 filed under two relations shows once, in the first group.
    shown: set[str] = set()

    def listed_once(items: Iterable[DossierFact]) -> list[Node]:
        kept = []
        for node in listed(items):
            folded = " ".join(node_text(node).casefold().split())
            if folded not in shown:
                shown.add(folded)
                kept.append(node)
        return kept

    about = [group for group in ABOUT_GROUPS if sorted_facts.about.get(group)]
    if about:
        sections.append(
            section(
                tr("conversation.knowledge_dossier_about"),
                [
                    text_node(
                        tr(f"conversation.knowledge_dossier_about_{group}"),
                        listed_once(sorted_facts.about[group]),
                        group=group,
                    )
                    for group in about
                ],
                part="about",
            )
        )

    by_herb: dict[str, list[Recommendation]] = defaultdict(list)
    for recommendation in recommendations:
        by_herb[recommendation.key].append(recommendation)
    herbs = dict(sorted_facts.herbs)
    recommended = [herb.key for herb in top] + list(herbs)
    if top:
        nodes = []
        for position, herb in enumerate(top, start=1):
            title = herb.name + (
                f" ({herb.latin})" if herb.latin and herb.latin != herb.name else ""
            )
            herb_facts = herbs.pop(herb.key, [])
            books = _books(
                [sha for fact in herb_facts for sha in fact.sources]
                + [item.text_sha256 for item in by_herb.get(herb.key, [])],
                places,
            )
            if herb_facts:
                children = listed(herb_facts)
            else:
                children = unique_nodes(
                    sentence_node(item.text, item.text_sha256, item.start, item.end)
                    for item in by_herb.get(herb.key, [])
                )
                for item in by_herb.get(herb.key, []):
                    if [item.start, item.end] not in quotes[item.text_sha256]:
                        quotes[item.text_sha256].append([item.start, item.end])
            nodes.append(
                text_node(
                    tr(
                        "conversation.knowledge_dossier_remedy_top",
                        position=position,
                        name=title,
                        title=herb.title_fragments,
                        text=herb.text_fragments,
                        conditions=herb.conditions,
                    ).split(". ", 1)[-1]
                    + _books_note(books, position > LOW_RANK),
                    children,
                    position=position,
                    herb=herb.key.split(":", 1)[-1],
                    title_fragments=herb.title_fragments,
                    text_fragments=herb.text_fragments,
                    conditions=herb.conditions,
                    books=books,
                )
            )
        sections.append(
            section(
                tr("conversation.knowledge_dossier_remedies_top", count=len(top)),
                nodes,
                part="remedies_top",
            )
        )
    if herbs:
        # The products outside the top, the most books first (plan D13).
        books_of = {
            herb_key: _books((sha for fact in herb_facts for sha in fact.sources), places)
            for herb_key, herb_facts in herbs.items()
        }
        ranked = sorted(
            herbs.items(), key=lambda pair: (-books_of[pair[0]], -len(pair[1]), pair[0])
        )
        sections.append(
            section(
                tr("conversation.knowledge_dossier_remedies_facts", count=len(ranked)),
                [
                    text_node(
                        herb_names.get(herb_key, herb_key.split(":", 1)[1])
                        + _books_note(books_of[herb_key], True),
                        listed(herb_facts),
                        herb=herb_key.split(":", 1)[-1],
                        books=books_of[herb_key],
                    )
                    for herb_key, herb_facts in ranked
                ],
                part="remedies_facts",
            )
        )

    if sorted_facts.remedies:
        named = sorted(
            ((remedy, items) for remedy, items in sorted_facts.remedies.items() if remedy),
            key=lambda pair: (-len(pair[1]), pair[0]),
        )
        unnamed = sorted_facts.remedies.get("", [])
        sections.append(
            section(
                tr(
                    "conversation.knowledge_dossier_remedies_other",
                    count=len(named) + len(unnamed),
                ),
                [text_node(remedy, listed(items)) for remedy, items in named] + listed(unnamed),
                part="remedies_other",
            )
        )

    shared = mechanisms(recommended, products) if products is not None else []
    if shared:
        sections.append(
            section(
                tr("conversation.knowledge_dossier_mechanisms", count=len(shared)),
                [
                    text_node(
                        tr(
                            "conversation.knowledge_dossier_mechanism",
                            name=item.name,
                            shared=item.shared,
                            recommended=item.recommended,
                            catalog_shared=item.catalog_shared,
                            catalog=item.catalog,
                        ),
                        term=item.name,
                        p_value=round(item.p_value, 6),
                    )
                    for item in shared
                ],
                part="mechanisms",
            )
        )

    # The introduction is written from what the condition is, what causes it and what it causes;
    # its course, duration and prevention stay listed only.
    by_group = sorted_facts.about
    intro_facts = (
        ("definition", tuple(f for f in by_group.get("property", []) if f.relation == "property")),
        ("causes", tuple(by_group.get("cause", []))),
        ("effects", tuple(by_group.get("effect", []))),
    )
    return ConditionDossier(
        tuple(sections),
        tuple(used),
        tuple(quotes),
        {sha: sorted(spans) for sha, spans in quotes.items()},
        intro_facts,
    )
