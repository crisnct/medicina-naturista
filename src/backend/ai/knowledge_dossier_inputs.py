"""Inputs of the level 4 dossiers (plan section 26), read once per build in one index snapshot.

Nothing here is new retrieval. A condition's dossier is computed from the data
(knowledge_dossier_condition): its L3 facts, the chat's top of products for it with the sentence of
each recommendation the positive ranking found, the prohibitions found in the sources, and the
counts of the chat's "Căutare afecțiuni" (ai/search.py rank() with the conditions signal alone);
the model writes only its short introduction. A product's lists and fragments are those of the
chat's answer to "La ce e bun X" (herb_conditions_for, the evidence of its recommendations and
prohibitions) and its safety messages those the chat shows. Every catalog product gets a dossier,
and every condition with a fragment or a fact. The facts that name no catalog entity are grouped by
their embeddings into free dossiers (knowledge_dossier_free), listed from the data and titled and
summarized by the model.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields
from typing import Any

import numpy as np

from backend.ai.conditions import QuerySegment, ResolvedQuery, load_dictionary
from backend.ai.herb_caution_repository import active_caution_run
from backend.ai.herb_conditions import herb_conditions_for
from backend.ai.herb_evidence import evidence_chunk_ids
from backend.ai.herb_index_catalog import normalize_herb_name
from backend.ai.herb_product_safety_repository import active_product_safety_run
from backend.ai.herb_ranking import condition_top_rows
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.herb_run_cache import active_run
from backend.ai.herb_safety import product_safety_messages
from backend.ai.herbs import Herb
from backend.ai.index_state import IndexUnavailable, index_reader
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import is_unlinked
from backend.ai.knowledge_dossier_body import Section, section, text_node
from backend.ai.knowledge_dossier_condition import (
    SENTENCE_CHARS,
    Prohibition,
    Recommendation,
    TopHerb,
    condition_dossier,
    is_title,
    sentence_span,
)
from backend.ai.knowledge_dossier_free import (
    UnlinkedSubject,
    fallback_title,
    free_dossier,
    group_facts,
    group_unit,
    is_free,
    unlinked_subjects,
)
from backend.ai.knowledge_dossier_product import ProductProhibition, product_dossier
from backend.ai.knowledge_dossiers import (
    CONDITION_SECTIONS,
    FREE_SECTIONS,
    INTRO_FACT_CHARS,
    DossierFact,
    DossierFragment,
    DossierRequest,
    build_request,
    build_slot_request,
    select_proportional,
    worth_asking,
)
from backend.ai.knowledge_facts import model_text
from backend.ai.knowledge_relations import BODY_RELATIONS
from backend.ai.knowledge_repository import Fragment
from backend.ai.knowledge_text import strip_diacritics
from backend.ai.search import SearchSignals, rank
from backend.config import Settings
from backend.core.contracts import HerbCautionStatus
from backend.core.language import Language
from backend.core.texts import tr

# "Căutare afecțiuni": only the conditions signal of the search. Built from the signals' fields, so
# a signal added later (or on by default, like the level-7 questions) stays off here.
CONDITIONS_ONLY = SearchSignals(
    **{signal.name: signal.name == "conditions" for signal in fields(SearchSignals)}
)
# Every product of a condition's top (the chat asks for at most 10,000).
TOP_ALL = 10_000
_QUALIFIERS = (
    ("plant_part", "parts"),
    ("preparation_form", "forms"),
    ("dose", "dose"),
    ("duration", "duration"),
    ("population", "population"),
)
_SAFETY_PREFIX = {
    "warning": "report.herb_safety_warning_prefix",
    "contraindication": "report.herb_safety_contraindication_prefix",
    "interaction": "report.herb_safety_interaction_prefix",
}
# A product's safety messages by origin: (origin, the section's part, the note under its title).
_SAFETY_SECTIONS = (
    ("model", "safety_messages", "interface.herb_warnings_ai_note"),
    ("source", "safety_source_messages", "interface.herb_warnings_source_note"),
)


@dataclass(frozen=True)
class Subject:
    # The run's unit: condition:<name>, herb:<id> (several products share a Romanian name) or
    # free:<hash of the group's facts>.
    unit: str
    kind: str
    # The knowledge items' subject key: condition:<name> or herb:<Romanian name>, as at level 3; a
    # free dossier's unit.
    key: str
    title: str
    herb_id: int | None = None


@dataclass(frozen=True)
class DossierPlan:
    subject: Subject
    sections: tuple[str, ...]
    requests: tuple[DossierRequest, ...]
    # The computed sections of the dossier's JSON body (knowledge_dossier_body).
    computed: tuple[Section, ...]
    # Every fact and fragment the dossier is built from (given to the model or listed), for its
    # ancestors and sources.
    fact_ids: tuple[int, ...]
    fragments: tuple[str, ...]
    facts_total: int
    fragments_total: int
    attributes: dict[str, Any] = field(default_factory=dict)
    # The quoted spans per fragment of a computed dossier (marked in "View sources") and its last
    # line; None gives the product's line of what the model was given.
    quotes: dict[str, list[list[int]]] = field(default_factory=dict)
    footer: str | None = None
    # A condition's display name and synonyms, for its vector.
    names: tuple[str, ...] = ()


# Told while the plans are read, so the popup shows the preparation moving: the step
# ("conditions", "products") and how many of its subjects are done, of how many.
PlanProgress = Callable[[str, int, int], None]


def _no_progress(step: str, done: int, total: int) -> None:
    pass


@dataclass(frozen=True)
class PlanSources:
    """The published generations the dossiers were read from; a change in any makes them old."""

    positive_run: str | None
    caution_run: str | None
    safety_run: str | None
    # The safety generation's status as active_product_safety_run() gave it, read once.
    safety_status: HerbCautionStatus = "not_ready"


@dataclass
class _Facts:
    by_subject: dict[str, list[DossierFact]] = field(default_factory=lambda: defaultdict(list))
    by_object: dict[str, list[DossierFact]] = field(default_factory=lambda: defaultdict(list))


# A qualifier's values (level 3 joins those of merged claims by "; "), each once, compared without
# case and diacritics.
def _once(value: str) -> str:
    kept: dict[str, str] = {}
    for part in value.split(";"):
        part = part.strip()
        if part:
            kept.setdefault(strip_diacritics(part).casefold(), part)
    return "; ".join(kept.values())


def dossier_fact(
    item_id: int, body: str, attributes: Mapping[str, Any], sources: Iterable[str]
) -> DossierFact:
    values = tuple(
        (name, _once(str(attributes[name]))) for name, _label in _QUALIFIERS if attributes.get(name)
    )
    labels = dict(_QUALIFIERS)
    keys = {
        str(attributes[name])
        for name in ("subject_key", "object_key", "src_key", "dst_key")
        if attributes.get(name)
    }
    return DossierFact(
        item_id,
        body,
        str(attributes.get("relation") or ""),
        str(attributes.get("subject") or ""),
        str(attributes.get("object") or ""),
        int(attributes.get("document_count") or 0),
        float(attributes.get("weight") or 0.0),
        bool(attributes.get("conflict")),
        "; ".join(f"{labels[name]}: {value}" for name, value in values if value),
        frozenset(keys),
        frozenset(sources),
        str(attributes.get("subject_key") or ""),
        str(attributes.get("object_key") or ""),
        str(attributes.get("subject_type") or ""),
        values,
        int(attributes.get("support_count") or 0),
        int(attributes.get("against_count") or 0),
        attributes.get("edge_rejected") == "deficiency_wording",
    )


def _index_facts(rows: Iterable[tuple[int, str, str | None, dict[str, Any], list[str]]]) -> _Facts:
    facts = _Facts()
    for item_id, body, subject_key, attributes, sources in rows:
        fact = dossier_fact(item_id, body, attributes, sources)
        subject = subject_key or attributes.get("subject_key")
        if subject:
            facts.by_subject[str(subject)].append(fact)
        target = attributes.get("object_key")
        if target and target != subject:
            facts.by_object[str(target)].append(fact)
    return facts


def _unique(facts: Iterable[DossierFact]) -> list[DossierFact]:
    return list({fact.item_id: fact for fact in facts}.values())


# A product's properties and constituents: the canonical B terms of its `property` and `contains`
# facts (unlinked nodes, synonyms merged at level 3), most documents first. A phrase, a dose or a
# catalog entity is no term, so it stays out.
def _terms(facts: Iterable[DossierFact]) -> list[str]:
    counts: dict[str, int] = {}
    for fact in facts:
        if fact.relation not in BODY_RELATIONS:
            continue
        for key in fact.keys:
            if is_unlinked(key):
                name = key.split(":", 1)[1]
                counts[name] = counts.get(name, 0) + fact.document_count
    return [name for name, _ in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))]


def _plan(
    subject: Subject,
    sections: Sequence[str],
    requests: Sequence[DossierRequest],
    computed: Sequence[Section],
    facts: Sequence[DossierFact],
    fragments_total: int,
    attributes: dict[str, Any],
    listed_facts: Iterable[int] = (),
    listed_fragments: Iterable[str] = (),
    quotes: dict[str, list[list[int]]] | None = None,
    footer: str | None = None,
    names: Sequence[str] = (),
) -> DossierPlan:
    asked = [request for request in requests if worth_asking(request)]
    fact_ids = dict.fromkeys(fact.item_id for request in asked for fact in request.facts)
    fact_ids.update(dict.fromkeys(listed_facts))
    fragment_shas = dict.fromkeys(
        fragment.text_sha256 for request in asked for fragment in request.fragments
    )
    fragment_shas.update(dict.fromkeys(listed_fragments))
    return DossierPlan(
        subject,
        tuple(sections),
        tuple(asked),
        tuple(computed),
        tuple(fact_ids),
        tuple(fragment_shas),
        len(facts),
        fragments_total,
        attributes,
        quotes or {},
        footer,
        tuple(names),
    )


# The products of the chat's top for the condition with their keys (herb:<Romanian name>): the top
# shows the display name, matched back to the catalog by its normalized name and Latin name.
def _top(
    connection: Any,
    positive_run: str,
    condition_id: int,
    herbs: Sequence[Herb],
    settings: Settings,
) -> list[TopHerb]:
    try:
        rows = condition_top_rows(
            connection,
            positive_run,
            TOP_ALL,
            None,
            condition_id,
            settings.herb_condition_top_formula,
        )
    except IndexUnavailable:
        return []
    by_name: dict[tuple[str, str], str] = {}
    for herb in herbs:
        by_name.setdefault((normalize_herb_name(herb.ro), herb.latin or ""), f"herb:{herb.ro}")
        by_name.setdefault((normalize_herb_name(herb.ro), ""), f"herb:{herb.ro}")
    top = []
    for row in rows:
        name, latin = str(row["ro"]), str(row.get("latin") or "")
        key = by_name.get((normalize_herb_name(name), latin)) or by_name.get(
            (normalize_herb_name(name), ""), f"herb:{name}"
        )
        top.append(
            TopHerb(
                key,
                name,
                latin,
                int(row.get("title_fragments") or 0),
                int(row.get("text_fragments") or 0),
                int(row["ranking"]),
            )
        )
    return top


# The positive recommendations the positive ranking kept (the evidence the chat's "View source
# excerpts" shows) for one condition (the products recommended for it) or one product (the
# conditions it is recommended for), each as the sentence of its fragment: around the product's
# mention in a condition's dossier, around the closest mention of the condition (its name or a
# synonym) in a product's dossier, where one fragment often names many conditions.
def _recommendations(
    connection: Any,
    positive_run: str,
    chunk_shas: Mapping[int, str],
    fragments: Mapping[str, DossierFragment],
    *,
    condition_id: int | None = None,
    herb_id: int | None = None,
    keys: Mapping[int, str],
    condition_terms: Mapping[int, Sequence[str]] | None = None,
) -> list[Recommendation]:
    column, value = (
        ("medical_condition_id", condition_id) if herb_id is None else ("herb_id", herb_id)
    )
    rows = connection.execute(
        _RECOMMENDATIONS_SQL.replace("{column}", column), (positive_run, value)
    ).fetchall()
    found = []
    for found_herb, found_condition, chunk_id, start, end in rows:
        sha = chunk_shas.get(int(chunk_id))
        fragment = fragments.get(sha) if sha else None
        other = found_herb if herb_id is None else found_condition
        if fragment is None or other not in keys:
            continue
        start, end = int(start), int(end)
        terms = condition_terms.get(found_condition, ()) if condition_terms is not None else ()
        for index, (left, right) in enumerate(quote_passages(fragment.text, start, end, terms)):
            text = " ".join(fragment.text[left:right].split())
            if text:
                found.append(
                    Recommendation(
                        keys[other], fragment.text_sha256, left, right, text, extra=index > 0
                    )
                )
    return found


# The passages a recommendation quotes: the sentence around the product's mention [start, end).
# When it does not name the condition (`terms`), the one passage from it to the sentence of the
# condition's closest mention when that fits in SENTENCE_CHARS, else both sentences, the product's
# first; without a mention of the condition, the product's sentence alone.
def quote_passages(text: str, start: int, end: int, terms: Sequence[str]) -> list[tuple[int, int]]:
    product = sentence_span(text, start, end)
    if not terms or names_any(text[product[0] : product[1]], terms):
        return [product]
    mention = closest_mention(text, terms, start, end)
    if mention == (start, end):
        return [product]
    condition = sentence_span(text, *mention)
    left, right = min(product[0], condition[0]), max(product[1], condition[1])
    if right - left <= SENTENCE_CHARS:
        return [(left, right)]
    return [product, condition]


_RECOMMENDATIONS_SQL = """
SELECT e.herb_id, e.medical_condition_id, e.chunk_id,
       e.unit_start + e.mention_start, e.unit_start + e.mention_end
FROM herb_positive_evidence e
JOIN herb_positive_pairs p USING (run_id, herb_id, medical_condition_id)
WHERE e.run_id = %s AND e.{column} = %s AND e.label = 'positive' AND p.state = 'positive'
ORDER BY e.herb_id, e.medical_condition_id, e.chunk_id, e.mention_start
"""


# Without diacritics and case; the spacing stays as written.
def _unaccented(text: str) -> str:
    return strip_diacritics(text).casefold()


def names_any(text: str, terms: Sequence[str]) -> bool:
    folded = _unaccented(text)
    return any(
        re.search(r"\b" + re.escape(_unaccented(term).strip()), folded)
        for term in terms
        if len(term.strip()) >= 3
    )


# The mention of one of `terms` (a condition's name and synonyms) in `text` closest to [start,
# end), compared without case and diacritics (Romanian letters keep the text's length when
# stripped), outside the title lines (a section title says nothing about the product); the given
# span when the text names none of them there.
def closest_mention(text: str, terms: Sequence[str], start: int, end: int) -> tuple[int, int]:
    folded = strip_diacritics(text).casefold()
    if len(folded) != len(text):
        return start, end
    best: tuple[int, int] | None = None
    for term in terms:
        needle = strip_diacritics(term).casefold().strip()
        if len(needle) < 3:
            continue
        for match in re.finditer(r"\b" + re.escape(needle), folded):
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_end = text.find("\n", match.end())
            if is_title(text[line_start : line_end if line_end >= 0 else len(text)]):
                continue
            if best is None or abs(match.start() - start) < abs(best[0] - start):
                best = (match.start(), match.end())
    return best or (start, end)


def _prohibitions(
    connection: Any, caution_run: str | None, condition_id: int, herb_names: Mapping[int, str]
) -> list[Prohibition]:
    if caution_run is None:
        return []
    rows = connection.execute(
        """
        SELECT herb_id, prohibition_count, has_recommendation FROM herb_caution_pairs
        WHERE run_id = %s AND medical_condition_id = %s AND prohibition_count > 0
        ORDER BY prohibition_count DESC, herb_id
        """,
        (caution_run, condition_id),
    ).fetchall()
    return [
        Prohibition(herb_names[herb_id], int(count), bool(recommended))
        for herb_id, count, recommended in rows
        if herb_id in herb_names
    ]


def _condition_plans(
    connection: Any,
    language: Language,
    facts: _Facts,
    fragments: Mapping[str, DossierFragment],
    sources: PlanSources,
    chunk_shas: Mapping[int, str],
    settings: Settings,
    locations: Mapping[str, Sequence[tuple[str, int, int]]],
    progress: PlanProgress = _no_progress,
) -> list[DossierPlan]:
    in_chunks = {
        str(name)
        for (name,) in connection.execute(
            """
            SELECT DISTINCT unnest(primary_medical_conditions || secondary_medical_conditions)
            FROM chunks WHERE language = %s
            """,
            (language,),
        ).fetchall()
    }
    ids = {
        str(name): int(identifier)
        for identifier, name in connection.execute(
            "SELECT id, name FROM medical_conditions"
        ).fetchall()
    }
    with_facts = {
        key.split(":", 1)[1]
        for key in (*facts.by_subject, *facts.by_object)
        if key.startswith("condition:")
    }
    herbs = catalog_snapshot(connection).catalog.herbs
    herb_keys = {herb.id: f"herb:{herb.ro}" for herb in herbs}
    herb_names = {herb.id: herb.ro for herb in herbs}
    key_names = {f"herb:{herb.ro}": herb.ro for herb in herbs}
    plans = []
    conditions = [
        condition
        for condition in load_dictionary().conditions
        if condition.name in in_chunks or condition.name in with_facts
    ]
    for done, condition in enumerate(conditions):
        progress("conditions", done, len(conditions))
        key = f"condition:{condition.name}"
        resolved = ResolvedQuery((QuerySegment(condition.name, (condition,), "", True),))
        found = (
            rank(condition.name, signals=CONDITIONS_ONLY, resolved=resolved, language=language)
            if condition.name in in_chunks
            else []
        )
        subject_facts = _unique([*facts.by_subject.get(key, []), *facts.by_object.get(key, [])])
        condition_id = ids.get(condition.name)
        top: list[TopHerb] = []
        recommendations: list[Recommendation] = []
        if sources.positive_run is not None and condition_id is not None:
            top = _top(connection, sources.positive_run, condition_id, herbs, settings)
            recommendations = _recommendations(
                connection,
                sources.positive_run,
                chunk_shas,
                fragments,
                condition_id=condition_id,
                keys=herb_keys,
            )
        prohibitions = (
            _prohibitions(connection, sources.caution_run, condition_id, herb_names)
            if condition_id is not None
            else []
        )
        shas = {str(row["text_sha256"]) for row in found}
        title_shas = {str(row["text_sha256"]) for row in found if row["condition_in_title"]}
        documents = {str(row["source_relative_path"]) for row in found}
        # A product's quotes that name the condition come first.
        recommendations.sort(key=lambda item: not names_any(item.text, condition.terms))
        dossier = condition_dossier(
            key,
            condition.name,
            subject_facts,
            top,
            recommendations,
            prohibitions,
            key_names,
            locations,
        )
        footer = tr(
            "conversation.knowledge_dossier_condition_counts",
            fragments=len(shas),
            documents=len(documents),
            title=len(title_shas),
            facts=len(subject_facts),
        )
        intro = build_slot_request(dossier.intro_facts)
        plans.append(
            _plan(
                Subject(key, "condition", key, condition.display_name),
                CONDITION_SECTIONS,
                [intro],
                dossier.sections,
                subject_facts,
                len(shas),
                {
                    "title_fragments": len(title_shas),
                    "text_fragments": len(shas - title_shas),
                    "top_herbs": len(top),
                    "recommendations": len(recommendations),
                    "prohibitions": len(prohibitions),
                },
                dossier.fact_ids,
                dossier.fragments,
                dict(dossier.quotes),
                footer,
                (condition.display_name, *condition.terms),
            )
        )
    return plans


# The sentences of the index that name each product key, for the products the library says nothing
# else about (no recommendation, no fact): the same name matching as level 3, the sentence around
# the first place the name is written.
def mentions(
    keys: set[str], fragments: Iterable[DossierFragment], linker: CatalogLinker
) -> dict[str, list[Recommendation]]:
    found: dict[str, list[Recommendation]] = defaultdict(list)
    if not keys:
        return found
    for fragment in fragments:
        for key, term in linker.terms_in(f"{fragment.heading}\n{fragment.text}").items():
            if key not in keys:
                continue
            span = closest_mention(fragment.text, (term, key.split(":", 1)[1]), 0, 0)
            if span == (0, 0):
                continue
            left, right = sentence_span(fragment.text, *span)
            text = " ".join(fragment.text[left:right].split())
            if text:
                found[key].append(Recommendation(key, fragment.text_sha256, left, right, text))
    return found


def _herb_plans(
    connection: Any,
    language: Language,
    facts: _Facts,
    fragments: Mapping[str, DossierFragment],
    linker: CatalogLinker,
    sources: PlanSources,
    chunk_shas: Mapping[int, str],
    settings: Settings,
    locations: Mapping[str, Sequence[tuple[str, int, int]]],
    progress: PlanProgress = _no_progress,
) -> list[DossierPlan]:
    herbs = catalog_snapshot(connection).catalog.herbs
    safety = (
        product_safety_messages(connection, sources.safety_run, [herb.id for herb in herbs])
        if sources.safety_run is not None
        else {}
    )
    names = Counter(herb.ro for herb in herbs)
    conditions_by_id = {condition.name: condition for condition in load_dictionary().conditions}
    condition_rows = connection.execute("SELECT id, name FROM medical_conditions").fetchall()
    condition_keys = {int(identifier): f"condition:{name}" for identifier, name in condition_rows}
    condition_terms = {
        int(identifier): conditions_by_id[name].terms if name in conditions_by_id else (name,)
        for identifier, name in condition_rows
    }
    lookups = {}
    recommended: dict[int, list[Recommendation]] = {}
    caution_shas: dict[int, list[str]] = {}
    for done, herb in enumerate(herbs):
        progress("products", done, len(herbs))
        lookups[herb.id] = herb_conditions_for(
            connection, herb, settings, (sources.safety_run, sources.safety_status)
        )
        recommended[herb.id] = (
            _recommendations(
                connection,
                sources.positive_run,
                chunk_shas,
                fragments,
                herb_id=herb.id,
                keys=condition_keys,
                condition_terms=condition_terms,
            )
            if sources.positive_run is not None
            else []
        )
        caution = (
            evidence_chunk_ids(
                connection, sources.caution_run, herb.id, evidence_kind="contraindication"
            )
            if sources.caution_run is not None
            else []
        )
        caution_shas[herb.id] = [chunk_shas[chunk] for chunk in caution if chunk in chunk_shas]
    silent = {
        f"herb:{herb.ro}"
        for herb in herbs
        if not recommended[herb.id]
        and not caution_shas[herb.id]
        and not facts.by_subject.get(f"herb:{herb.ro}")
        and not facts.by_object.get(f"herb:{herb.ro}")
    }
    progress("products", len(herbs), len(herbs))
    mentioned = mentions(silent, fragments.values(), linker)
    plans = []
    for herb in herbs:
        key = f"herb:{herb.ro}"
        lookup = lookups[herb.id]
        name = str(lookup.get("herbName") or herb.ro)
        title = f"{name} ({herb.latin})" if herb.latin and herb.latin not in name else name
        own = _unique([*facts.by_subject.get(key, []), *facts.by_object.get(key, [])])
        conditions = [
            (f"condition:{item['name']}", str(item["name"]))
            for item in lookup.get("conditions") or []
        ]
        prohibitions = [
            ProductProhibition(str(item["name"]), bool(item.get("hasRecommendation")))
            for item in lookup.get("contraindications") or []
        ]
        messages = safety.get(herb.id, [])
        # The safety messages come from a model's own knowledge or from a documentary source, each
        # kind in its own labelled section; never given to a model.
        safety_sections = [
            section(
                tr("interface.herb_warnings_title"),
                [
                    text_node(f"{tr(_SAFETY_PREFIX[kind])}: {problem}", message=kind)
                    for kind, problem, message_origin in messages
                    if message_origin == origin
                ],
                part=part,
                origin=origin,
                note=tr(note),
            )
            for origin, part, note in _SAFETY_SECTIONS
            if any(message_origin == origin for _kind, _problem, message_origin in messages)
        ]
        dossier = product_dossier(
            key,
            own,
            conditions,
            recommended[herb.id],
            prohibitions,
            _terms(own),
            safety_sections,
            mentioned.get(key, []) if key in silent else [],
            locations,
        )
        computed = list(dossier.sections)
        if own and names[herb.ro] > 1:
            computed.append(
                {"text": tr("conversation.knowledge_dossier_shared_name", name=herb.ro)}
            )
        if not own and not conditions and not prohibitions and not mentioned.get(key):
            computed.insert(0, {"text": tr("conversation.knowledge_dossier_nothing")})
        recommendation_shas = {item.text_sha256 for item in recommended[herb.id]}
        all_shas = {*recommendation_shas, *caution_shas[herb.id], *dossier.fragments}
        all_shas |= {sha for fact in own for sha in fact.sources}
        footer = tr(
            "conversation.knowledge_dossier_product_counts",
            positive=len(recommendation_shas),
            caution=len(set(caution_shas[herb.id])),
            facts=len(own),
        )
        plans.append(
            _plan(
                Subject(f"herb:{herb.id}", "herb", key, title, herb.id),
                (),
                [],
                computed,
                own,
                len(all_shas),
                {
                    "herb_id": herb.id,
                    "latin": herb.latin,
                    "conditions": len(conditions),
                    "prohibitions": len(prohibitions),
                    "safety_messages": len(messages),
                },
                dossier.fact_ids,
                [*dossier.fragments, *caution_shas[herb.id]],
                dict(dossier.quotes),
                footer,
            )
        )
    return plans


FactRow = tuple[int, str, str | None, dict[str, Any], list[str]]


# The facts of the free dossiers (plan 26.8): no catalog condition or product as subject or object,
# nor as the item's subject key; by item id, so the grouping sees them in a stable order.
def free_facts(fact_rows: Iterable[FactRow]) -> list[DossierFact]:
    facts = []
    for item_id, body, subject_key, attributes, sources in fact_rows:
        fact = dossier_fact(item_id, body, attributes, sources)
        if is_free(fact) and not (subject_key or "").startswith(("condition:", "herb:")):
            facts.append(fact)
    return sorted(facts, key=lambda fact: fact.item_id)


@dataclass(frozen=True)
class FreeGrouping:
    plans: list[DossierPlan]
    # How the facts were grouped, for the run's counters (plan 26.8): free facts, facts without an
    # embedding, grouped by HDBSCAN, attached afterwards, left as level-3 facts only.
    counters: dict[str, int]
    # The product names no catalog entry links, most facts first (plan L4 C7).
    unlinked: list[UnlinkedSubject]


# The groups of the free facts by their embeddings, as item ids, with their counters; JSON, so it
# is kept in knowledge_cache.
def group_free(facts: Sequence[DossierFact], vectors: Mapping[int, np.ndarray]) -> dict[str, Any]:
    embedded = [fact for fact in facts if fact.item_id in vectors]
    grouping = group_facts(
        np.stack([vectors[fact.item_id] for fact in embedded])
        if embedded
        else np.zeros((0, 0), dtype=np.float32)
    )
    return {
        "groups": [[embedded[index].item_id for index in group] for group in grouping.groups],
        "counters": {
            "free_without_embedding": len(facts) - len(embedded),
            "free_clustered": grouping.clustered,
            "free_attached": grouping.attached,
            "free_unassigned": grouping.unassigned,
        },
    }


# One free dossier per group: its facts listed from the data, and one request for its title and
# summary from its facts in proportion to their relations (the budget of a condition's
# introduction).
def free_plans(
    facts: Sequence[DossierFact],
    grouping: Mapping[str, Any],
    fragments: Iterable[Fragment],
) -> FreeGrouping:
    by_id = {fact.item_id: fact for fact in facts}
    documents = {
        fragment.text_sha256: fragment.locations[0].source_relative_path for fragment in fragments
    }
    plans = []
    for ids in grouping["groups"]:
        members = [by_id[item_id] for item_id in ids]
        unit = group_unit(members)
        dossier = free_dossier(members)
        shas = {sha for fact in members for sha in fact.sources}
        footer = tr(
            "conversation.knowledge_dossier_free_counts",
            facts=len(members),
            documents=len({documents[sha] for sha in shas if sha in documents}),
            fragments=len(shas),
        )
        request = build_request(FREE_SECTIONS, members, [], INTRO_FACT_CHARS, select_proportional)
        plans.append(
            _plan(
                Subject(unit, "free", unit, fallback_title(members)),
                FREE_SECTIONS,
                [request],
                dossier.sections,
                members,
                len(shas),
                {"relations": dict(Counter(fact.relation for fact in members))},
                dossier.fact_ids,
                footer=footer,
            )
        )
    return FreeGrouping(
        plans,
        {"free_facts": len(facts), **grouping["counters"]},
        unlinked_subjects(facts, documents),
    )


def dossier_fragments(fragments: Iterable[Fragment]) -> dict[str, DossierFragment]:
    return {
        fragment.text_sha256: DossierFragment(
            fragment.text_sha256,
            fragment.heading,
            fragment.text,
            fragment.locations[0].source_relative_path,
            len(model_text(fragment.text).text),
        )
        for fragment in fragments
    }


# Every dossier plan of the language, conditions first, read in one index snapshot (rank() and the
# product lookups share the reader's connection and transaction).
def dossier_plans(
    fact_rows: Iterable[FactRow],
    fragments: Iterable[Fragment],
    linker: CatalogLinker,
    language: Language,
    settings: Settings,
    progress: PlanProgress = _no_progress,
) -> tuple[list[DossierPlan], PlanSources]:
    facts = _index_facts(fact_rows)
    fragments = tuple(fragments)
    by_sha = dossier_fragments(fragments)
    # Every place of each fragment, for the documents and fragments a product's dossier cites.
    locations = {
        fragment.text_sha256: [
            (place.source_relative_path, place.line_start, place.line_end)
            for place in fragment.locations
        ]
        for fragment in fragments
    }
    with index_reader() as (connection, _):
        positive_run = active_run(connection, settings)
        caution_run, _status = active_caution_run(connection, positive_run)
        safety_run, safety_status = active_product_safety_run(connection, settings)
        sources = PlanSources(positive_run, caution_run, safety_run, safety_status)
        chunk_shas = {
            int(chunk_id): str(sha)
            for chunk_id, sha in connection.execute(
                "SELECT chunk_id, text_sha256 FROM chunks WHERE language = %s", (language,)
            ).fetchall()
        }
        plans = _condition_plans(
            connection, language, facts, by_sha, sources, chunk_shas, settings, locations, progress
        )
        plans += _herb_plans(
            connection,
            language,
            facts,
            by_sha,
            linker,
            sources,
            chunk_shas,
            settings,
            locations,
            progress,
        )
    return plans, sources
