"""The computed dossier of a product (level 4, plan section 26): every section from the data.

Pure functions, no model and no database; the result is the sections of the dossier's JSON body. The inputs are what the database already holds about the
product: its L3 facts, the conditions of the chat's answer to "La ce e bun X" with the sentence of
each recommendation the positive ranking found, the prohibitions found in the sources, its
properties and its safety messages (from a model's own knowledge, attached verbatim and labelled).
Every condition is listed, with the product's L3 facts for it or, when there are none, the
recommending sentences; nothing is cut to a budget.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from backend.ai.knowledge_dossier_body import (
    Location,
    Node,
    Section,
    disagreements_section,
    fragment_paths,
    from_fact,
    section,
    sentence_node,
    text_node,
    unique_nodes,
)
from backend.ai.knowledge_dossier_condition import Recommendation
from backend.ai.knowledge_dossiers import DossierFact
from backend.ai.knowledge_relations import (
    BODY_RELATIONS,
    POSITIVE_RELATIONS,
    SAFETY_RELATIONS,
    USAGE_RELATIONS,
)
from backend.core.texts import tr


@dataclass(frozen=True)
class ProductProhibition:
    condition: str
    recommended: bool


@dataclass(frozen=True)
class ProductDossier:
    # The computed sections of the dossier's JSON body (knowledge_dossier_body).
    sections: tuple[Section, ...]
    # The facts the dossier lists (its ancestors), the fragments it quotes directly and the quoted
    # spans per fragment (marked in "View sources").
    fact_ids: tuple[int, ...]
    fragments: tuple[str, ...]
    quotes: Mapping[str, list[list[int]]] = field(default_factory=dict)


# The other side of a fact of the product: its object when the product is the subject, else its
# subject (level 3 sometimes extracts "condition helps product").
def _other(fact: DossierFact, key: str) -> tuple[str, str]:
    if fact.subject_key == key:
        return fact.object_key, fact.object
    return fact.subject_key, fact.subject


def product_dossier(
    key: str,
    facts: Sequence[DossierFact],
    conditions: Sequence[tuple[str, str]],
    recommendations: Sequence[Recommendation],
    prohibitions: Sequence[ProductProhibition],
    properties: Sequence[str],
    safety_messages: Sequence[Section],
    mentions: Sequence[Recommendation] = (),
    locations: Mapping[str, Sequence[Location]] | None = None,
) -> ProductDossier:
    """`conditions` are the conditions of "La ce e bun X" as (key, display name);
    `recommendations` the recommending sentences keyed by condition key; `safety_messages` the
    sections of the product's safety messages (the model's knowledge and a documentary source's,
    verbatim, one section each); `mentions` the sentences
    of the fragments that name a product the library says nothing else about; `locations` every
    place of each fragment (by hash) in the index, cited by each fact as path:first-last line."""
    sections: list[Section] = []
    used: dict[int, None] = {}
    quotes: dict[str, list[list[int]]] = defaultdict(list)
    fragments: dict[str, None] = {}
    places = locations or {}

    def listed(items: Iterable[DossierFact]) -> list[Node]:
        items = list(items)
        used.update(dict.fromkeys(fact.item_id for fact in items))
        return unique_nodes(from_fact(fact, fragment_paths(fact.sources, places)) for fact in items)

    def quoted(items: Iterable[Recommendation]) -> list[Node]:
        items = list(items)
        for item in items:
            fragments[item.text_sha256] = None
            if [item.start, item.end] not in quotes[item.text_sha256]:
                quotes[item.text_sha256].append([item.start, item.end])
        return unique_nodes(
            sentence_node(item.text, item.text_sha256, item.start, item.end) for item in items
        )

    uses: dict[str, list[DossierFact]] = defaultdict(list)
    usage: dict[tuple[str, str], list[DossierFact]] = defaultdict(list)
    safety: list[DossierFact] = []
    body: list[DossierFact] = []
    # Every other fact of the product (a cause, a use or dose of which it is the object): listed
    # under "Other", so no fact of the product is lost from the dossier and its ancestors.
    other: list[DossierFact] = []
    conflicts: list[DossierFact] = []
    for fact in facts:
        if fact.conflict:
            conflicts.append(fact)
        other_key, other_name = _other(fact, key)
        if fact.relation in POSITIVE_RELATIONS:
            uses[other_key or f"name:{other_name}"].append(fact)
        elif fact.relation in USAGE_RELATIONS and fact.subject_key == key:
            values = dict(fact.values)
            usage[(values.get("plant_part", ""), values.get("preparation_form", ""))].append(fact)
        elif fact.relation in SAFETY_RELATIONS:
            safety.append(fact)
        elif fact.relation in BODY_RELATIONS:
            body.append(fact)
        else:
            other.append(fact)

    by_condition: dict[str, list[Recommendation]] = defaultdict(list)
    for recommendation in recommendations:
        by_condition[recommendation.key].append(recommendation)
    if conditions:
        ordered = sorted(
            conditions,
            key=lambda pair: (
                -sum(not item.extra for item in by_condition.get(pair[0], [])),
                pair[1],
            ),
        )
        nodes = []
        for condition_key, name in ordered:
            condition_facts = uses.pop(condition_key, [])
            nodes.append(
                text_node(
                    name,
                    listed(condition_facts)
                    if condition_facts
                    else quoted(by_condition.get(condition_key, [])),
                    condition=condition_key.split(":", 1)[-1],
                )
            )
        sections.append(
            section(
                tr("conversation.knowledge_dossier_product_uses", count=len(ordered)),
                nodes,
                part="uses",
            )
        )
    if uses:
        ranked = sorted(uses.items(), key=lambda pair: (-len(pair[1]), pair[0]))
        sections.append(
            section(
                tr("conversation.knowledge_dossier_product_other_uses", count=len(ranked)),
                [
                    text_node(_other(items[0], key)[1] or group.split(":", 1)[1], listed(items))
                    for group, items in ranked
                ],
                part="other_uses",
            )
        )

    if usage:
        nodes = []
        for (part, form), items in sorted(usage.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            labels = [
                f"{tr('conversation.knowledge_dossier_qualifier_part')}: {part}" if part else "",
                f"{tr('conversation.knowledge_dossier_qualifier_form')}: {form}" if form else "",
            ]
            header = " · ".join(label for label in labels if label)
            nodes.append(
                text_node(
                    header or tr("conversation.knowledge_dossier_product_unspecified"),
                    listed(items),
                    plant_part=part,
                    preparation_form=form,
                )
            )
        sections.append(
            section(tr("conversation.knowledge_dossier_product_usage"), nodes, part="usage")
        )

    if properties:
        sections.append({"part": "properties", "terms": list(properties)})
    if body:
        sections.append(
            section(
                tr("conversation.knowledge_dossier_free_properties"),
                listed(body),
                part="property_facts",
            )
        )

    corpus = [
        text_node(
            tr("conversation.knowledge_dossier_product_prohibited", name=item.condition)
            + (
                tr("conversation.knowledge_dossier_prohibited_recommended")
                if item.recommended
                else ""
            ),
            prohibited=item.condition,
            recommended=item.recommended,
        )
        for item in prohibitions
    ] + listed(safety)
    sections.append(
        section(
            tr("conversation.knowledge_dossier_product_safety"),
            corpus or [text_node(tr("conversation.knowledge_dossier_avoid_none"))],
            part="safety",
        )
    )
    sections.extend(safety_messages)
    if other:
        sections.append(
            section(tr("conversation.knowledge_dossier_about_other"), listed(other), part="other")
        )

    used.update(dict.fromkeys(fact.item_id for fact in conflicts))
    disagreements = disagreements_section(
        conflicts, [item.condition for item in prohibitions if item.recommended]
    )
    if disagreements:
        sections.append(disagreements)

    if mentions:
        sections.append(
            section(
                tr("conversation.knowledge_dossier_product_mentions"),
                quoted(mentions),
                part="mentions",
            )
        )

    return ProductDossier(
        tuple(sections),
        tuple(used),
        tuple(fragments),
        {sha: sorted(spans) for sha, spans in quotes.items()},
    )
