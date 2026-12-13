"""The computed dossier of a condition (level 4, plan section 26): every section from the data.

Pure functions, no model and no database; the result is the sections of the dossier's JSON body. The inputs are what the database already holds about the
condition: its L3 facts (with their subject, object, type and qualifiers), the chat's top of
products for it, the sentence of each recommendation the positive ranking found, and the
prohibitions found in the sources. Every product of the top is listed, with its L3 facts or, when it
has none, the recommending sentences of its fragments; nothing is cut to a budget.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache

from backend.ai.knowledge_dossier_body import (
    Location,
    Node,
    Section,
    conflict_node,
    fragment_paths,
    from_fact,
    node_text,
    section,
    sentence_node,
    text_node,
    unique_nodes,
)
from backend.ai.knowledge_dossiers import NEGATIVE_RELATIONS, POSITIVE_RELATIONS, DossierFact
from backend.ai.knowledge_facts import strip_diacritics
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
# How to prepare or dose something for the condition: a remedy, never a trait of the condition.
USAGE_RELATIONS = frozenset({"preparation", "dose"})
# The relations a fact "condition -> remedy" (extracted the other way round at level 3) can have.
INVERTED_REMEDY_RELATIONS = frozenset({"helps", "treats"})
# "About the condition" groups: a fact "condition -> something" by its relation (what the
# condition causes, its properties, its duration, its course and treatment), a fact "something ->
# condition" with `causes` (a cause), anything else that is not a remedy or a warning.
ABOUT_GROUPS = ("property", "cause", "effect", "duration", "course", "other")
_INVERTED_GROUP = {
    "causes": "effect",
    "deficiency_causes": "effect",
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
class Prohibition:
    name: str
    fragments: int
    recommended: bool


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
    avoid: list[DossierFact] = field(default_factory=list)
    conflicts: list[DossierFact] = field(default_factory=list)


# Every fact of the condition in one place: a remedy (a catalog product or another remedy), a
# warning, or something about the condition. The direction is the level-3 subject and object, never
# the item's subject key (which falls back to the object when the subject is unlinked).
def _sort(key: str, name: str, facts: Iterable[DossierFact]) -> _Sorted:
    result = _Sorted()
    for fact in facts:
        if fact.conflict:
            result.conflicts.append(fact)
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
            elif fact.relation in NEGATIVE_RELATIONS:
                result.avoid.append(fact)
            else:
                cause = fact.relation in ("causes", "deficiency_causes")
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
            elif fact.relation in NEGATIVE_RELATIONS:
                result.avoid.append(fact)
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
    prohibitions: Sequence[Prohibition],
    herb_names: Mapping[str, str],
    locations: Mapping[str, Sequence[Location]] | None = None,
) -> ConditionDossier:
    """`locations` holds every place of each fragment (by hash) in the index: each fact cites its
    fragments as path:first-last line."""
    sorted_facts = _sort(key, name, facts)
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
    if top:
        nodes = []
        for position, herb in enumerate(top, start=1):
            title = herb.name + (
                f" ({herb.latin})" if herb.latin and herb.latin != herb.name else ""
            )
            herb_facts = herbs.pop(herb.key, [])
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
                    ).split(". ", 1)[-1],
                    children,
                    position=position,
                    herb=herb.key.split(":", 1)[-1],
                    title_fragments=herb.title_fragments,
                    text_fragments=herb.text_fragments,
                    conditions=herb.conditions,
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
        ranked = sorted(herbs.items(), key=lambda pair: (-len(pair[1]), pair[0]))
        sections.append(
            section(
                tr("conversation.knowledge_dossier_remedies_facts", count=len(ranked)),
                [
                    text_node(
                        herb_names.get(herb_key, herb_key.split(":", 1)[1]),
                        listed(herb_facts),
                        herb=herb_key.split(":", 1)[-1],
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

    avoid = [
        text_node(
            tr("conversation.knowledge_dossier_prohibited", name=item.name, count=item.fragments)
            + (
                tr("conversation.knowledge_dossier_prohibited_recommended")
                if item.recommended
                else ""
            ),
            prohibited=item.name,
            fragments=item.fragments,
            recommended=item.recommended,
        )
        for item in prohibitions
    ] + listed(sorted_facts.avoid)
    sections.append(
        section(
            tr("conversation.knowledge_dossier_avoid"),
            avoid or [text_node(tr("conversation.knowledge_dossier_avoid_none"))],
            part="avoid",
        )
    )

    used.update(dict.fromkeys(fact.item_id for fact in sorted_facts.conflicts))
    disagreements = unique_nodes(
        [conflict_node(fact) for fact in sorted_facts.conflicts]
        + [
            text_node(
                tr("conversation.knowledge_dossier_recommended_and_prohibited", name=item.name)
            )
            for item in prohibitions
            if item.recommended
        ]
    )
    if disagreements:
        sections.append(
            section(
                tr("conversation.knowledge_dossier_disagreements"),
                disagreements,
                part="disagreements",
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
