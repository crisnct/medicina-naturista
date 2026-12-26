"""Read-only views of the published multilevel knowledge for the chat (plan section 9b).

Only active runs (the levels built from the corpus) and the current index are read, inside one
index reader transaction.
A page names the version its message was built from; once another run or index generation is
published the version no longer matches and the page answers KNOWLEDGE_STALE, so the user asks
again. Nothing here calls a model or searches: a level is listed, filtered and paged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NotRequired, TypedDict

from psycopg import Connection
from psycopg_pool import PoolTimeout

from backend.ai.conditions import Condition, find_conditions
from backend.ai.herb_association_rules import NameMatcher
from backend.ai.herb_evidence import highlights
from backend.ai.herb_index_catalog import normalize_herb_name
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.herb_substance_view import dossier_composition
from backend.ai.herbs import Herb
from backend.ai.hypothesis_studies import checked_item, read_studies
from backend.ai.index_state import IndexUnavailable, index_reader
from backend.ai.knowledge_consolidation import claim_spans
from backend.ai.knowledge_dossier_body import (
    SAFETY_PARTS,
    Section,
    VisibleSources,
    cited_facts,
    render_text,
)
from backend.ai.knowledge_dossier_warnings import dossier_warnings
from backend.ai.knowledge_text import strip_diacritics
from backend.config import knowledge_languages, settings
from backend.core.contracts import (
    HerbHighlight,
    HypothesisStudies,
    KnowledgeDossierType,
    KnowledgeDossierTypeCount,
    KnowledgeKind,
    KnowledgeKindCount,
    KnowledgeOverview,
    KnowledgeRelevance,
    KnowledgeSubject,
)
from backend.core.errors import ApplicationError
from backend.core.language import Language, current_language
from backend.core.learning import (
    INDEX_LEVEL,
    LINKS_LEVEL,
    LOOP_LEVEL,
    POSITIVE_LEVEL,
    SAFETY_LEVEL,
    Level,
    level_number,
    stored_level,
)
from backend.core.operation_context import checkpoint
from backend.core.source_scope import restricted, visible_sql
from backend.core.texts import tr

PAGE_SIZE = 20
# A filter over a whole level scans it; bound the worst case instead of holding a pool connection.
STATEMENT_TIMEOUT = "15s"
# Romanian letters with diacritics and their plain forms, for matching text typed without them
# against fragments written with them (both cedilla and comma forms occur in the corpus).
_RO_LETTERS = ("ăâîșşțţ", "aaiisstt")


class KnowledgeItem(TypedDict):
    itemId: int
    kind: KnowledgeKind
    body: str
    subjectKey: str | None
    subject: str
    relation: str
    object: str
    subjectType: str
    plantPart: str
    preparationForm: str
    dose: str
    duration: str
    population: str
    relevance: KnowledgeRelevance
    sourceCount: int
    ancestorCount: int
    origin: str
    verificationStatus: str | None
    conflict: bool
    # A pair of the links on top of KGE: "both" when also on top of Adamic-Adar, "kge_only"
    # otherwise (knowledge_links.convergence); None for the other items and the runs before the
    # mark.
    methods: str | None
    # A hypothesis or connection of the links: how many of the model's answers asked support its
    # mechanism
    # (plan 2026-12-12, D1: every one is shown, labelled); None for the other items.
    agreement: ModelAgreement | None
    # An item of the links with a step of the substances' model composition (plan 2026-12-18, G2):
    # the chat
    # shows a fixed label, since no source states that step.
    modelComposition: bool
    # The dreams' free hypotheses (plan 2026-12-08, 10): never backed directly by a source; the
    # tribunal's label, the Elo, how often the loop reached it and the dream it started from.
    freeHypothesis: FreeHypothesis | None
    # A hypothesis of the links or of the dreams: the scientific studies that support it, as the
    # study cache holds them now (hypothesis_studies); None for the other items and when the read
    # failed.
    studies: HypothesisStudies | None


class ModelAgreement(TypedDict):
    agreeing: int
    samples: int


class SafetyFlag(TypedDict):
    product: str
    text: str


class FreeHypothesis(TypedDict):
    tribunal: str
    elo: float | None
    seen: int | None
    strategy: str
    dream: str
    # The safety lists' warnings of its products about its condition or population (plan 2026-12-12,
    # H3).
    safetyFlags: list[SafetyFlag]


class KnowledgeFragment(TypedDict):
    chunkId: int | None
    textSha256: str
    document: str
    lineStart: int
    lineEnd: int
    heading: str
    # None when the fragment is no longer in the index (its document was changed or deleted).
    text: str | None
    headingHighlights: list[HerbHighlight]
    textHighlights: list[HerbHighlight]
    # The heading and text are an excerpt (core/excerpts.py), not the whole fragment.
    excerpt: NotRequired[bool]


class KnowledgeItemsPage(TypedDict):
    level: Level
    version: str
    total: int
    nextOffset: int | None
    items: NotRequired[list[KnowledgeItem]]
    fragments: NotRequired[list[KnowledgeFragment]]


class KnowledgeSourcesPage(TypedDict):
    itemId: int
    total: int
    nextOffset: int | None
    fragments: list[KnowledgeFragment]


class KnowledgeLevelCount(TypedDict):
    level: Level
    # The number the level is shown with.
    number: int
    count: int


class KnowledgeAncestorsPage(TypedDict):
    itemId: int
    level: Level | None
    levels: list[KnowledgeLevelCount]
    total: int
    nextOffset: int | None
    items: list[KnowledgeItem]


def stale() -> ApplicationError:
    return ApplicationError("KNOWLEDGE_STALE", tr("errors.knowledge_stale"), 409)


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# The plain lowercase form both sides of a text filter are compared in.
def _plain(value: str) -> str:
    return strip_diacritics(" ".join(value.split())).casefold()


def _herb_name(herb: Herb, language: Language) -> str:
    return herb.ro if language == "ro" else herb.en or herb.latin or herb.ro


# A condition named alone wins, then a product named alone; anything else (several entities, none)
# filters by text, so the request is never refused and the header says which filter applies.
def _subject(
    connection: Connection, text: str, language: Language
) -> tuple[KnowledgeSubject | None, str | None]:
    conditions = find_conditions(text)
    if len(conditions) == 1:
        condition = conditions[0]
        return {
            "key": f"condition:{condition.name}",
            "name": condition.display_name,
            "type": "condition",
        }, None
    herbs = catalog_snapshot(connection).catalog.mentions(text) if not conditions else []
    # A canonical name wins over another product's regional alias ("musetel"), as in the facts'
    # linking.
    canonical = [
        herb for herb in herbs if normalize_herb_name(herb.ro) == normalize_herb_name(text)
    ]
    if len(canonical) == 1:
        herbs = canonical
    if len(herbs) == 1:
        return {
            "key": f"herb:{herbs[0].ro}",
            "name": _herb_name(herbs[0], language),
            "type": "herb",
        }, None
    return None, " ".join(text.split())


def _begin(connection: Connection) -> None:
    connection.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")


# The published run of a level; none in a language the knowledge is not built in (English unless
# KNOWLEDGE_ENGLISH_ENABLED), even if one was published while it was.
def _active_run(connection: Connection, language: str, level: Level) -> tuple[Any, ...] | None:
    if language not in knowledge_languages(settings):
        return None
    return connection.execute(
        """
        SELECT run_id, model, published_utc FROM knowledge_runs
        WHERE language = %s AND level = %s AND is_active
        """,
        (language, level),
    ).fetchone()


# The visibility rule of the levels built from the corpus outside the full source scope (decision
# D9), for the items under the alias `item`: an item is shown when one of its sources is visible;
# one without direct sources, when an item it comes from has one; one with neither, never. Nothing
# is added in the full scope. Measured on the published runs: 0.7 s for all the facts, so it stays a query filter.
def _visible_item_sql(item: str = "i") -> str:
    if not restricted():
        return ""
    source = visible_sql("vs.source_relative_path")
    return (
        f" AND (EXISTS (SELECT 1 FROM knowledge_item_sources vs "
        f"WHERE vs.item_id={item}.item_id AND {source}) "
        f"OR ({item}.source_count=0 AND EXISTS (SELECT 1 FROM knowledge_item_ancestors va "
        f"JOIN knowledge_item_sources vs ON vs.item_id=va.ancestor_item_id "
        f"WHERE va.item_id={item}.item_id AND {source})))"
    )


def knowledge_overview(level: Level, subject_text: str | None) -> KnowledgeOverview:
    language = current_language()
    try:
        with index_reader() as (connection, metadata):
            _begin(connection)
            subject, query = (
                _subject(connection, subject_text, language) if subject_text else (None, None)
            )
            if level == INDEX_LEVEL:
                row = connection.execute(
                    "SELECT count(*) FROM chunks WHERE language = %s"
                    f" AND {visible_sql('source_relative_path')}",
                    (language,),
                ).fetchone()
                assert row is not None
                return {
                    "status": "ready",
                    "level": level,
                    "number": level_number(level),
                    "version": metadata.index_generation,
                    "itemsCount": int(row[0]),
                    "publishedUtc": None,
                    "model": metadata.model_name,
                    "kinds": [],
                    "dossierTypes": [],
                    "subject": subject,
                    "query": query,
                }
            # The rankings and the safety lists keep their data in the herb tables:
            # there is nothing to page through, only the control row of the learning window.
            if level in (POSITIVE_LEVEL, SAFETY_LEVEL):
                return {"status": "not_listed", "level": level}
            if language not in knowledge_languages(settings):
                return {"status": "language_disabled", "level": level}
            run = _active_run(connection, language, level)
            if run is None:
                return {"status": "not_built", "level": level}
            kinds: list[KnowledgeKindCount] = [
                {"kind": kind, "count": int(count)}
                for kind, count in connection.execute(
                    f"""
                    SELECT i.kind, count(*) FROM knowledge_items i
                    WHERE i.run_id = %s{_visible_item_sql()}
                    GROUP BY i.kind ORDER BY count(*) DESC, i.kind
                    """,
                    (run[0],),
                ).fetchall()
            ]
            # The dreams' questions are a type of the filter but not part of their count of items.
            counted = sum(
                entry["count"]
                for entry in kinds
                if not (level == LOOP_LEVEL and entry["kind"] == "question")
            )
            dossier_types: list[KnowledgeDossierTypeCount] = [
                {"type": dossier_type, "count": int(count)}
                for dossier_type, count in connection.execute(
                    f"""
                    SELECT i.attributes->>'subject_type', count(*) FROM knowledge_items i
                    WHERE i.run_id = %s AND i.kind = 'dossier'
                      AND i.attributes->>'subject_type' IN ('condition', 'herb', 'free')
                      {_visible_item_sql()}
                    GROUP BY 1
                    ORDER BY array_position(
                        ARRAY['condition', 'herb', 'free'], i.attributes->>'subject_type'
                    )
                    """,
                    (run[0],),
                ).fetchall()
            ]
            return {
                "status": "ready",
                "level": level,
                "number": level_number(level),
                "version": str(run[0]),
                "itemsCount": counted,
                "publishedUtc": run[2].isoformat() if run[2] else None,
                "model": str(run[1]),
                "kinds": kinds,
                "dossierTypes": dossier_types,
                "subject": subject,
                "query": query,
            }
    except PoolTimeout:
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None


# `visible`: see render_text(); None in the full source scope. `warnings` are the sections the
# chat attaches to a dossier (knowledge_dossier_warnings).
def _item(
    row: tuple[Any, ...],
    visible: VisibleSources | None = None,
    warnings: Sequence[Section] = (),
) -> KnowledgeItem:
    (
        item_id,
        kind,
        body,
        subject_key,
        attributes,
        source_count,
        ancestor_count,
        origin,
        verification,
    ) = row

    def field(name: str) -> str:
        value = attributes.get(name)
        return "" if value is None else str(value)

    return {
        "itemId": int(item_id),
        "kind": kind,
        # A dossier's or a theme's body is JSON (knowledge_dossier_body); the chat shows its text,
        # with the current warnings in place of those a run before plan N5 stored.
        "body": render_text(body, visible=visible, exclude=SAFETY_PARTS, extra=warnings)
        if kind in ("dossier", "theme")
        else body,
        "subjectKey": subject_key,
        "subject": field("subject"),
        "relation": field("relation"),
        "object": field("object"),
        "subjectType": field("subject_type"),
        "plantPart": field("plant_part"),
        "preparationForm": field("preparation_form"),
        "dose": field("dose"),
        "duration": field("duration"),
        "population": field("population"),
        "relevance": "low" if attributes.get("relevance") == "low" else "normal",
        "sourceCount": int(source_count),
        "ancestorCount": int(ancestor_count),
        "origin": origin,
        "verificationStatus": verification,
        "conflict": kind == "safety_conflict" or bool(attributes.get("conflict")),
        "methods": methods(attributes),
        "agreement": model_agreement(attributes),
        "modelComposition": model_composition(attributes),
        "freeHypothesis": free_hypothesis(attributes),
        "studies": None,
    }


# Called after the connection the items were read on is given back: the studies are read on others.
def _attach_studies(
    items: list[KnowledgeItem], hypotheses: Mapping[int, Mapping[str, Any]]
) -> None:
    if not hypotheses:
        return
    studies = read_studies(settings, hypotheses, current_language())
    for item in items:
        item["studies"] = studies.get(item["itemId"])


def model_composition(attributes: Mapping[str, Any]) -> bool:
    validation = attributes.get("validation")
    labels = validation.get("labels") if isinstance(validation, dict) else None
    return isinstance(labels, list) and "model_composition" in labels


def free_hypothesis(attributes: Mapping[str, Any]) -> FreeHypothesis | None:
    tribunal = attributes.get("tribunal")
    if not isinstance(tribunal, str):
        return None
    elo, seen = attributes.get("elo"), attributes.get("seen")
    return {
        "tribunal": tribunal,
        "elo": float(elo) if isinstance(elo, (int, float)) else None,
        "seen": int(seen) if isinstance(seen, int) else None,
        "strategy": str(attributes.get("strategy") or ""),
        "dream": str(attributes.get("dream") or ""),
        "safetyFlags": [
            {
                "product": str(flag.get("product") or "").partition(":")[2]
                or str(flag.get("product") or ""),
                "text": str(flag.get("text") or ""),
            }
            for flag in (attributes.get("safety_flag") or [])
            if isinstance(flag, dict) and flag.get("text")
        ],
    }


def methods(attributes: Mapping[str, Any]) -> str | None:
    found = attributes.get("convergence")
    learned = attributes.get("kge")
    if not isinstance(found, list) or "kge" not in found:
        return None
    if not isinstance(learned, dict) or "adamic_adar_rank" not in learned:
        return None
    return "both" if "adamic_adar" in found else "kge_only"


# None for an item without the model's answers, or with one chain, whose answers agree by
# construction (plan 2026-12-15, X2); the order still reads its share.
def model_agreement(attributes: Mapping[str, Any]) -> ModelAgreement | None:
    found = attributes.get("agreement")
    if not isinstance(found, dict) or found.get("single_chain"):
        return None
    agreeing, samples = found.get("agreeing"), found.get("samples")
    if not isinstance(agreeing, int) or not isinstance(samples, int):
        return None
    return {"agreeing": agreeing, "samples": samples}


# The links' hypotheses and connections by what the data says of them (plan 2026-12-12, C6): robust
# without any one book, a chain that may stand alone, the share of the model's answers that agree (2
# of 2 stands above 3 of 4: the first two answers settle a pair only when they agree), the methods
# that found the pair. The items the code words have none of these and come last. The model's
# plausibility never ordered anything (AUC 0.44 and 0.64) and is no longer asked (2026-12-16).
_LINKS_ORDER = (
    "ORDER BY (i.attributes->'validation'->>'robust')::boolean DESC NULLS LAST, "
    "(i.attributes->'validation'->>'specific')::boolean DESC NULLS LAST, "
    "(i.attributes->'agreement'->>'agreeing')::float8 "
    "/ NULLIF((i.attributes->'agreement'->>'samples')::int, 0) DESC NULLS LAST, "
    "jsonb_array_length(i.attributes->'convergence') DESC NULLS LAST, i.item_id "
)
# The dreams: their questions support the search signal H and are not listed; their hypotheses come
# by their evidence first and their Elo last (plan 2026-12-15, D1: the ones a source quote supports
# come before the rest), those the structuring itself found unusable last and, before them, those
# with a warning of the safety lists about their condition or population (plan 2026-12-12, C6 and
# H3: lowered, never removed). An item written before the check has no `support_share` and ranks by
# Elo among the unquoted ones.
_ELO_ORDER = (
    "ORDER BY COALESCE((i.attributes->>'usable')::boolean, true) DESC, "
    "COALESCE(jsonb_array_length(CASE WHEN jsonb_typeof(i.attributes->'safety_flag') = 'array' "
    "THEN i.attributes->'safety_flag' END), 0) > 0, "
    "COALESCE((i.attributes->>'support_share')::float8, 0) > 0 DESC, "
    "COALESCE((i.attributes->>'support_share')::float8, 0) DESC, "
    "(i.attributes->>'elo')::float8 DESC NULLS LAST, i.item_id "
)


# Outside the full source scope the sources and ancestors are counted as they are then listed.
def _item_columns() -> str:
    sources, ancestors = "i.source_count", "i.ancestor_count"
    if restricted():
        sources = (
            "(SELECT count(*) FROM knowledge_item_sources cs WHERE cs.item_id=i.item_id "
            f"AND {visible_sql('cs.source_relative_path')})"
        )
        ancestors = (
            "(SELECT count(*) FROM knowledge_item_ancestors ca "
            "JOIN knowledge_items ci ON ci.item_id=ca.ancestor_item_id "
            f"WHERE ca.item_id=i.item_id{_visible_item_sql('ci')})"
        )
    return (
        f"i.item_id, i.kind, i.body, i.subject_key, i.attributes, {sources}, {ancestors}, "
        "i.origin, i.verification_status"
    )


# The rows as items; a dossier's text is limited to its visible fragments and facts, and gets
# attached what it does not store: a product's composition (the substances, a model's knowledge)
# and its warnings. The attributes of the hypotheses among them go into `hypotheses`, for
# _attach_studies.
def _items(
    connection: Connection,
    rows: list[tuple[Any, ...]],
    hypotheses: dict[int, Mapping[str, Any]],
) -> list[KnowledgeItem]:
    hypotheses.update(
        {int(row[0]): row[4] for row in rows if checked_item(str(row[1]), row[4] or {})}
    )
    warnings = {
        row[0]: [
            *dossier_composition(connection, row[4] or {}),
            *dossier_warnings(connection, str(row[3] or ""), row[4] or {}),
        ]
        for row in rows
        if row[1] == "dossier"
    }
    if not restricted():
        return [_item(row, None, warnings.get(row[0], ())) for row in rows]
    fragments: dict[int, set[str]] = {}
    facts: set[int] = set()
    bodies = {row[0]: row[2] for row in rows if row[1] in ("dossier", "theme")}
    if bodies:
        for item_id, sha in connection.execute(
            "SELECT s.item_id, s.text_sha256 FROM knowledge_item_sources s "
            f"WHERE s.item_id = ANY(%s) AND {visible_sql('s.source_relative_path')}",
            (list(bodies),),
        ).fetchall():
            fragments.setdefault(item_id, set()).add(sha)
        cited = set().union(*(cited_facts(body) for body in bodies.values()))
        facts = {
            item_id
            for (item_id,) in connection.execute(
                "SELECT i.item_id FROM knowledge_items i "
                f"WHERE i.item_id = ANY(%s){_visible_item_sql()}",
                (sorted(cited),),
            ).fetchall()
        }
    return [
        _item(row, VisibleSources(fragments.get(row[0], set()), facts), warnings.get(row[0], ()))
        for row in rows
    ]


# Every filter is optional; a NULL parameter disables it. Questions and other items without a
# relevance count as normal. Built once from constants: no value enters the statement text. An
# item of the themes is about the dossiers it lists (attributes.keys: a theme's members, the
# products and conditions a pattern or gap counts).
# With the condition or product dossiers chosen, the text filter reads only the dossier's title
# ("Dosarul afectiunii Abces anorectal"), not its whole body, which names many other subjects; the
# title is read only from a JSON body (CASE keeps the cast off any other body).
_ITEMS_FILTER = """
FROM knowledge_items i
WHERE i.run_id = %(run_id)s
  AND NOT (%(hide_questions)s AND i.kind = 'question')
  AND (%(kind)s::text IS NULL OR i.kind = %(kind)s)
  AND (%(subject)s::text IS NULL OR i.subject_key = %(subject)s
       OR i.attributes->>'object_key' = %(subject)s
       OR COALESCE(i.attributes->'keys', '[]'::jsonb) ? %(subject)s)
  AND (%(relevance)s::text IS NULL
       OR COALESCE(i.attributes->>'relevance', 'normal') = %(relevance)s)
  AND (%(dossier)s::text IS NULL
       OR (i.kind = 'dossier' AND i.attributes->>'subject_type' = %(dossier)s))
  AND (%(query)s::text IS NULL
       OR (CASE WHEN %(dossier)s::text IN ('condition', 'herb')
           THEN translate(lower(CASE WHEN left(i.body, 1) = '{' THEN i.body::jsonb->>'title' END),
                          %(from)s, %(to)s) LIKE %(query)s
           ELSE translate(lower(i.body), %(from)s, %(to)s) LIKE %(query)s
                OR translate(lower(i.attributes->>'subject'), %(from)s, %(to)s) LIKE %(query)s
                OR translate(lower(i.attributes->>'object'), %(from)s, %(to)s) LIKE %(query)s
           END))
"""


def _items_page(
    connection: Connection,
    level: Level,
    version: str,
    offset: int,
    kind: KnowledgeKind | None,
    subject_key: str | None,
    query: str | None,
    relevance: KnowledgeRelevance | None,
    dossier_type: KnowledgeDossierType | None,
    hypotheses: dict[int, Mapping[str, Any]],
) -> KnowledgeItemsPage:
    language = current_language()
    run = _active_run(connection, language, level)
    if run is None or str(run[0]) != version:
        raise stale()
    params = {
        "run_id": run[0],
        "kind": kind,
        "subject": subject_key,
        "relevance": relevance,
        "dossier": dossier_type,
        "query": _like(_plain(query)) if query else None,
        "from": _RO_LETTERS[0],
        "to": _RO_LETTERS[1],
        "limit": PAGE_SIZE,
        "offset": offset,
        # The dreams' questions (one to a few per hypothesis, over a thousand) are listed only when
        # the type filter asks for them; they would bury the hypotheses.
        "hide_questions": level == LOOP_LEVEL and kind != "question",
    }
    items_filter = _ITEMS_FILTER + _visible_item_sql() + " "
    row = connection.execute("SELECT count(*) " + items_filter, params).fetchone()
    assert row is not None
    total = int(row[0])
    rows = connection.execute(
        "SELECT "
        + _item_columns()
        + items_filter
        # The levels without an order of their own list their items as they were written.
        + {LINKS_LEVEL: _LINKS_ORDER, LOOP_LEVEL: _ELO_ORDER}.get(level, "ORDER BY i.item_id ")
        + "LIMIT %(limit)s OFFSET %(offset)s",
        params,
    ).fetchall()
    items = _items(connection, rows, hypotheses)
    return {
        "level": level,
        "version": version,
        "total": total,
        "nextOffset": offset + len(items) if items and offset + len(items) < total else None,
        "items": items,
    }


# A catalog name as a whole-word regular expression over the plain text of a fragment.
def _word_pattern(name: str) -> str:
    words = [re.sub(r"([^0-9a-z])", r"\\\1", word) for word in _plain(name).split()]
    return r"\m" + r"\s+".join(words) + r"\M"


def _herb(connection: Connection, name: str) -> Herb | None:
    return next(
        (herb for herb in catalog_snapshot(connection).catalog.herbs if herb.ro == name), None
    )


def _condition(name: str) -> Condition | None:
    return next((found for found in find_conditions(name) if found.name == name), None)


# The subject's names marked in a fragment, as in the product evidence panel.
def _subject_matchers(
    connection: Connection, subject_key: str | None
) -> tuple[NameMatcher, NameMatcher]:
    empty = NameMatcher(())
    if not subject_key:
        return empty, empty
    kind, _, name = subject_key.partition(":")
    if kind == "herb" and (herb := _herb(connection, name)) is not None:
        names = tuple((normalize_herb_name(term), (herb.id,)) for term in herb.names)
        return NameMatcher(tuple((term, ids) for term, ids in names if term)), empty
    if kind == "condition" and (condition := _condition(name)) is not None:
        terms = {normalize_herb_name(term) for term in condition.terms}
        return empty, NameMatcher(tuple((term, (1,)) for term in sorted(terms) if term))
    return empty, empty


_FRAGMENTS_FILTER = """
FROM chunks c
WHERE c.language = %(language)s
  AND (%(condition)s::text IS NULL OR %(condition)s = ANY(c.primary_medical_conditions)
       OR %(condition)s = ANY(c.secondary_medical_conditions))
  AND (%(names)s::text[] IS NULL OR translate(lower(c.text), %(from)s, %(to)s) ~ ANY(%(names)s))
  AND (%(query)s::text IS NULL OR translate(lower(c.text), %(from)s, %(to)s) LIKE %(query)s
       OR translate(lower(c.heading), %(from)s, %(to)s) LIKE %(query)s)
"""


def _fragments_page(
    connection: Connection,
    generation: str,
    version: str,
    offset: int,
    subject_key: str | None,
    query: str | None,
) -> KnowledgeItemsPage:
    if generation != version:
        raise stale()
    kind, _, name = (subject_key or "").partition(":")
    herb = _herb(connection, name) if kind == "herb" else None
    params = {
        "language": current_language(),
        "condition": name if kind == "condition" else None,
        "names": sorted({_word_pattern(term) for term in herb.names}) if herb else None,
        "query": _like(_plain(query)) if query else None,
        "from": _RO_LETTERS[0],
        "to": _RO_LETTERS[1],
        "limit": PAGE_SIZE,
        "offset": offset,
    }
    if kind == "herb" and herb is None:
        params["names"] = []
    fragments_filter = _FRAGMENTS_FILTER + f"  AND {visible_sql('c.source_relative_path')}\n"
    row = connection.execute("SELECT count(*) " + fragments_filter, params).fetchone()
    assert row is not None
    total = int(row[0])
    rows = connection.execute(
        "SELECT c.chunk_id, c.text_sha256, c.source_relative_path, c.line_start, c.line_end, "
        "c.heading, c.text "
        + fragments_filter
        + "ORDER BY c.source_relative_path, c.line_start, c.chunk_id "
        "LIMIT %(limit)s OFFSET %(offset)s",
        params,
    ).fetchall()
    herb_matcher, condition_matcher = _subject_matchers(connection, subject_key)
    fragments: list[KnowledgeFragment] = []
    for chunk_id, sha, document, line_start, line_end, heading, text in rows:
        checkpoint()
        fragments.append(
            {
                "chunkId": chunk_id,
                "textSha256": sha,
                "document": document,
                "lineStart": line_start,
                "lineEnd": line_end,
                "heading": heading,
                "text": text,
                "headingHighlights": highlights(heading, herb_matcher, condition_matcher),
                "textHighlights": highlights(text, herb_matcher, condition_matcher),
            }
        )
    return {
        "level": INDEX_LEVEL,
        "version": version,
        "total": total,
        "nextOffset": offset + len(rows) if rows and offset + len(rows) < total else None,
        "fragments": fragments,
    }


def knowledge_page(
    level: Level,
    version: str,
    *,
    offset: int = 0,
    kind: KnowledgeKind | None = None,
    subject_key: str | None = None,
    query: str | None = None,
    relevance: KnowledgeRelevance | None = None,
    dossier_type: KnowledgeDossierType | None = None,
) -> KnowledgeItemsPage:
    hypotheses: dict[int, Mapping[str, Any]] = {}
    try:
        with index_reader() as (connection, metadata):
            _begin(connection)
            if level == INDEX_LEVEL:
                return _fragments_page(
                    connection, metadata.index_generation, version, offset, subject_key, query
                )
            page = _items_page(
                connection,
                level,
                version,
                offset,
                kind,
                subject_key,
                query,
                relevance,
                dossier_type,
                hypotheses,
            )
    except PoolTimeout:
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None
    _attach_studies(page["items"], hypotheses)
    return page


# The item, when its run is still published in the current language: (level, kind, attributes). An
# item the request may not see answers like one that does not exist.
def _published_item(connection: Connection, item_id: int) -> tuple[Level, str, dict[str, Any]]:
    if current_language() not in knowledge_languages(settings):
        raise stale()
    row = connection.execute(
        f"""
        SELECT r.level, i.kind, i.attributes FROM knowledge_items i
        JOIN knowledge_runs r USING (run_id)
        WHERE i.item_id = %s AND r.is_active AND r.language = %s{_visible_item_sql()}
        """,
        (item_id, current_language()),
    ).fetchone()
    if row is None:
        raise stale()
    return stored_level(row[0]), str(row[1]), dict(row[2])


# The quotes to mark in a source fragment: the passages the item cites that stand in it (`linked`,
# from knowledge_item_evidence: a claim's or a question's sentences, a fact's union of its claims'
# passages); for an item stored before migration 052, a claim's or question's own spans or quote, a
# fact's, a dossier's or a theme's quotes by fragment hash (attributes.quotes).
def _quote_spans(
    kind: str,
    attributes: dict[str, Any],
    text_sha256: str,
    text: str,
    linked: dict[str, list[list[int]]] | None = None,
) -> list[HerbHighlight]:
    if linked:
        spans = linked.get(text_sha256) or []
    elif kind in ("claim", "question"):
        spans = [list(span) for span in claim_spans(attributes)]
    elif kind in ("fact", "dossier", "theme") and isinstance(attributes.get("quotes"), dict):
        spans = attributes["quotes"].get(text_sha256) or []
    else:
        return []
    marks: list[HerbHighlight] = []
    for span in spans:
        if not (isinstance(span, list) and len(span) == 2):
            continue
        start, end = span
        if isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text):
            marks.append({"start": start, "end": end, "kind": "quote"})
    return sorted(marks, key=lambda mark: mark["start"])


def knowledge_sources(item_id: int, *, offset: int = 0) -> KnowledgeSourcesPage:
    try:
        with index_reader() as (connection, _):
            _begin(connection)
            _, kind, attributes = _published_item(connection, item_id)
            linked: dict[str, list[list[int]]] = {}
            for sha, start, end in connection.execute(
                """
                SELECT e.text_sha256, e.span_start, e.span_end
                FROM knowledge_item_evidence l JOIN knowledge_evidence e USING (evidence_id)
                WHERE l.item_id = %s ORDER BY l.position
                """,
                (item_id,),
            ).fetchall():
                linked.setdefault(str(sha), []).append([int(start), int(end)])
            visible = visible_sql("source_relative_path")
            row = connection.execute(
                f"SELECT count(*) FROM knowledge_item_sources WHERE item_id = %s AND {visible}",
                (item_id,),
            ).fetchone()
            assert row is not None
            total = int(row[0])
            sources = connection.execute(
                f"""
                SELECT language, text_sha256, source_relative_path, line_start, line_end
                FROM knowledge_item_sources WHERE item_id = %s AND {visible}
                ORDER BY source_relative_path, line_start, text_sha256
                LIMIT %s OFFSET %s
                """,
                (item_id, PAGE_SIZE, offset),
            ).fetchall()
            # The fragments of the page in today's index, by content hash; the occurrence at the
            # stored place first, since the same text may stand in several documents.
            current: dict[str, list[tuple[Any, ...]]] = {}
            if sources:
                for chunk in connection.execute(
                    f"""
                    SELECT text_sha256, chunk_id, source_relative_path, line_start, line_end,
                           heading, text
                    FROM chunks WHERE language = %s AND text_sha256 = ANY(%s) AND {visible}
                    ORDER BY chunk_id
                    """,
                    (sources[0][0], sorted({source[1] for source in sources})),
                ).fetchall():
                    current.setdefault(chunk[0], []).append(chunk)
            fragments: list[KnowledgeFragment] = []
            for _language, sha, document, line_start, line_end in sources:
                checkpoint()
                chunks = sorted(
                    current.get(sha, []),
                    key=lambda chunk: (chunk[2] != document, abs(chunk[3] - line_start)),
                )
                chunk = chunks[0] if chunks else None
                text = None if chunk is None else str(chunk[6])
                fragments.append(
                    {
                        "chunkId": None if chunk is None else int(chunk[1]),
                        "textSha256": sha,
                        "document": document if chunk is None else str(chunk[2]),
                        "lineStart": line_start if chunk is None else int(chunk[3]),
                        "lineEnd": line_end if chunk is None else int(chunk[4]),
                        "heading": "" if chunk is None else str(chunk[5]),
                        "text": text,
                        "headingHighlights": [],
                        "textHighlights": []
                        if text is None
                        else _quote_spans(kind, attributes, sha, text, linked),
                    }
                )
            return {
                "itemId": item_id,
                "total": total,
                "nextOffset": offset + len(sources)
                if sources and offset + len(sources) < total
                else None,
                "fragments": fragments,
            }
    except PoolTimeout:
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None


def knowledge_ancestors(
    item_id: int, *, level: Level | None = None, offset: int = 0
) -> KnowledgeAncestorsPage:
    hypotheses: dict[int, Mapping[str, Any]] = {}
    try:
        with index_reader() as (connection, _):
            _begin(connection)
            item_level, _, _ = _published_item(connection, item_id)
            levels: list[KnowledgeLevelCount] = [
                {"level": found, "number": level_number(found), "count": int(count)}
                for stored, count in connection.execute(
                    f"""
                    SELECT a.ancestor_level, count(*) FROM knowledge_item_ancestors a
                    JOIN knowledge_items i ON i.item_id = a.ancestor_item_id
                    WHERE a.item_id = %s{_visible_item_sql()}
                    GROUP BY a.ancestor_level
                    """,
                    (item_id,),
                ).fetchall()
                for found in (stored_level(stored),)
            ]
            # The closest level first, by LEVEL_ORDER: the level just below opens first (a dossier
            # shows its facts).
            levels.sort(key=lambda entry: entry["number"], reverse=True)
            if level is None:
                place = level_number(item_level)
                below = [entry["level"] for entry in levels if entry["number"] < place]
                level = below[0] if below else None
            total = next((entry["count"] for entry in levels if entry["level"] == level), 0)
            rows = (
                connection.execute(
                    "SELECT "
                    + _item_columns()
                    + f"""
                    FROM knowledge_item_ancestors a
                    JOIN knowledge_items i ON i.item_id = a.ancestor_item_id
                    WHERE a.item_id = %s AND a.ancestor_level = %s{_visible_item_sql()}
                    ORDER BY i.item_id LIMIT %s OFFSET %s
                    """,
                    (item_id, level, PAGE_SIZE, offset),
                ).fetchall()
                if level is not None
                else []
            )
            items = _items(connection, rows, hypotheses)
            page: KnowledgeAncestorsPage = {
                "itemId": item_id,
                "level": level,
                "levels": levels,
                "total": total,
                "nextOffset": offset + len(items)
                if items and offset + len(items) < total
                else None,
                "items": items,
            }
    except PoolTimeout:
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None
    _attach_studies(page["items"], hypotheses)
    return page
