"""The published knowledge levels at answer time (plan section 8.1, stage E9).

Three uses, all read-only and all local:

- routing: a message (segment) the condition dictionary does not know is compared with the vectors
  of the published level 4 condition dossiers; the closest one, when close enough, becomes the
  segment's condition (P1/P2), before the condition AI is asked;
- the report's prompt: the text of the dossiers of the report's conditions, which the report model
  reads as a derived synthesis it must not cite (every report model, local or in the cloud);
- the report's warnings: the level 3 facts on which the sources disagree (against_count > 0) about
  the report's conditions and the products it recommends, and the level 6 precautions and safety
  conflicts about a recommended product in one of the report's conditions (plan 6.3, D10, D18),
  added by the application and labelled.

Nothing here is evidence: the report still cites only fragments (level 0). Every failure means
"nothing from the knowledge levels", so a report or a search never fails because of them.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from typing import Any

import numpy as np

from backend.ai.condition_ai import (
    ERROR,
    IDENTIFIED,
    NONE,
    AIConditionResult,
    catalog_condition_names,
)
from backend.ai.conditions import ResolvedQuery, load_dictionary
from backend.ai.embedding_model import cached_query_model, get_profile
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.herb_safety import report_herb_title
from backend.ai.index_state import index_reader
from backend.ai.knowledge_dossier_body import SAFETY_PARTS, render_text
from backend.config import knowledge_languages, settings
from backend.core.contracts import (
    IdentifiedCondition,
    ProfilePayload,
    ReportHerbSafety,
    ReportSafetyKind,
)
from backend.core.language import Language, current_language, language_scope, validate_language
from backend.core.learning import DOSSIERS_LEVEL, FACTS_LEVEL, LINKS_LEVEL
from backend.core.texts import tr

logger = logging.getLogger("naturist.knowledge_report")

# The cosine from which the closest condition dossier names a message's condition. Measured on run
# 33 (2026-12-01): right at 0.544 and above ("nu pot dormi noaptea" -> Insomnie 0.60, "ma ustura
# cand urinez" -> Cistita 0.64, "am nasul infundat si ma doare fruntea" -> Sinuzita 0.544);
# messages without a condition peak at 0.51 ("cum se prepara o tinctura", "buna ziua").
ROUTE_MIN_COSINE = 0.53
# The second closest dossier is routed too when it also reaches ROUTE_MIN_COSINE within this
# margin of the first (plan D14, the user's choice of 2026-12-16). On the 60 labelled messages of
# aiWork/l4-referinta (run 160) the right condition is then among the routed ones in 32 instead of
# 25 ("tusesc de doua saptamani": Tuse convulsiva 0.566, Tuse 0.555), with a second, unrelated
# one in 15; none of the 20 messages without a condition is routed.
ROUTE_BOTH_MARGIN = 0.02
CONDITION_PREFIX = "condition:"
HERB_PREFIX = "herb:"
# The routing backend named in the result and the logs.
ROUTING_BACKEND = "dossiers"

_ACTIVE_RUN_SQL = """
SELECT run_id FROM knowledge_runs WHERE language = %s AND level = %s AND is_active
"""
# Only a run embedded with the index's model has vectors comparable with the message's.
_EMBEDDED_RUN_SQL = _ACTIVE_RUN_SQL + " AND counters->>'embedding_model' = %s"
# The two closest condition dossiers, exactly (a run has ~1,300 of them).
_ROUTE_SQL = """
SELECT subject_key, -(embedding <#> %(vector)s::halfvec) AS cosine
FROM knowledge_items
WHERE run_id = %(run)s AND kind = 'dossier' AND subject_key LIKE 'condition:%%'
  AND embedding IS NOT NULL
ORDER BY embedding <#> %(vector)s::halfvec, item_id
LIMIT 2
"""
_DOSSIERS_SQL = """
SELECT subject_key, body FROM knowledge_items
WHERE run_id = %s AND kind = 'dossier' AND subject_key = ANY(%s)
"""
_CONFLICTS_SQL = """
SELECT subject_key, attributes->>'object_key', body,
       COALESCE((attributes->>'support_count')::int, 0),
       COALESCE((attributes->>'against_count')::int, 0)
FROM knowledge_items
WHERE run_id = %(run)s AND kind = 'fact'
  AND COALESCE((attributes->>'against_count')::int, 0) > 0
  AND (subject_key = ANY(%(keys)s) OR attributes->>'object_key' = ANY(%(keys)s))
ORDER BY item_id
"""
# The level-6 precautions and safety conflicts marked for the report (a rule above the report's
# lift, or a conflict with a use the corpus recommends) about a recommended product in one of the
# report's conditions.
_PRECAUTIONS_SQL = """
SELECT attributes->>'a_key', body FROM knowledge_items
WHERE run_id = %(run)s AND kind IN ('precaution', 'safety_conflict')
  AND COALESCE((attributes->>'report')::boolean, false)
  AND attributes->>'a_key' = ANY(%(products)s) AND attributes->>'c_key' = ANY(%(conditions)s)
ORDER BY item_id
"""


def _active_run(connection: Any, language: str, level: int, model: str | None = None) -> int | None:
    if language not in knowledge_languages(settings):
        return None
    if model is None:
        row = connection.execute(_ACTIVE_RUN_SQL, (language, level)).fetchone()
    else:
        row = connection.execute(_EMBEDDED_RUN_SQL, (language, level, model)).fetchone()
    return int(row[0]) if row else None


def _language(profile: ProfilePayload) -> Language:
    return validate_language(profile.get("language", current_language()))


# The segments of `resolved` without a condition, each compared with the condition dossiers of the
# published level 4 run; a segment whose closest dossier reaches ROUTE_MIN_COSINE gets that
# condition (and the second closest within ROUTE_BOTH_MARGIN), as an answer shaped like the condition AI's ({"index", "name", "terms"}), so search,
# chat and PDF treat it like any identified condition (condition_ai.with_ai_conditions()).
def route_condition_dossiers(resolved: ResolvedQuery) -> AIConditionResult:
    pending = [
        (index, segment.text)
        for index, segment in enumerate(resolved.segments, start=1)
        if not segment.conditions and segment.text.strip()
    ]
    if not pending:
        return AIConditionResult(backend=ROUTING_BACKEND, reason=NONE)
    started = time.perf_counter()
    cosines: list[str] = []
    try:
        answers: list[IdentifiedCondition] = []
        with index_reader() as (connection, metadata):
            run = _active_run(connection, current_language(), DOSSIERS_LEVEL, metadata.model_name)
            if run is None:
                return AIConditionResult(backend=ROUTING_BACKEND, reason=NONE)
            profile = get_profile(metadata.model_name)
            if profile.dimension != metadata.model_dimension:
                raise RuntimeError("index dimension does not match its model")
            model = cached_query_model(metadata.model_name)
            vectors = list(model.query_embed([profile.query_text(text) for _, text in pending]))
            for (index, _text), raw in zip(pending, vectors, strict=True):
                vector = np.asarray(raw, dtype=np.float32)
                vector /= np.linalg.norm(vector)
                rows = connection.execute(_ROUTE_SQL, {"vector": vector, "run": run}).fetchall()
                if not rows:
                    continue
                first = float(rows[0][1])
                cosines.append(f"{first:.3f}")
                if first < ROUTE_MIN_COSINE:
                    continue
                routed = [rows[0][0]]
                if len(rows) > 1 and (
                    float(rows[1][1]) >= ROUTE_MIN_COSINE
                    and first - float(rows[1][1]) < ROUTE_BOTH_MARGIN
                ):
                    routed.append(rows[1][0])
                for key in routed:
                    name = str(key)[len(CONDITION_PREFIX) :]
                    answers.append({"index": index, "name": name, "terms": [name]})
    except Exception as exc:
        logger.warning("condition_routing_failed type=%s", type(exc).__name__)
        return AIConditionResult(backend=ROUTING_BACKEND, reason=ERROR)
    logger.info(
        "condition_routing_completed segments=%s routed=%s best_cosines=%s min_cosine=%s "
        "duration_ms=%s",
        len(pending),
        len(answers),
        ",".join(cosines) or "-",
        ROUTE_MIN_COSINE,
        round((time.perf_counter() - started) * 1000),
    )
    return AIConditionResult(tuple(answers), ROUTING_BACKEND, IDENTIFIED if answers else NONE)


# The text of the published level 4 dossiers of the report's catalog conditions, in the order the
# message names them, a blank line between them, without the fragments' places (the report model
# must not take them for sources). "" when there is none or the knowledge cannot be read.
def load_report_dossiers(profile: ProfilePayload) -> str:
    names = catalog_condition_names(profile)
    if not names:
        return ""
    language = _language(profile)
    try:
        with language_scope(language), index_reader() as (connection, _metadata):
            run = _active_run(connection, language, DOSSIERS_LEVEL)
            if run is None:
                return ""
            keys = [f"{CONDITION_PREFIX}{name}" for name in names]
            bodies = dict(connection.execute(_DOSSIERS_SQL, (run, keys)).fetchall())
            texts = [
                # A run before plan N5 still stores warnings: they are left out of the prompt.
                render_text(str(bodies[key]), language, with_places=False, exclude=SAFETY_PARTS)
                for key in keys
                if key in bodies
            ]
    except Exception as exc:
        logger.warning("report_dossiers_unavailable type=%s", type(exc).__name__)
        return ""
    text = "\n\n".join(texts)
    logger.info(
        "report_dossiers_loaded conditions=%s dossiers=%s chars=%s",
        len(names),
        len(texts),
        len(text),
    )
    return text


# The level 3 facts the sources disagree on (against_count > 0) about the report's catalog
# conditions or a catalog product its recommendations name (`labels`, see safety_labels()), as
# warning entries: one per product (titled like its safety messages, so both merge) or condition,
# each fact under its subject when that is one of them, else under its object. They come from the
# published level 3 run; none when it cannot be read. The level-6 precautions of a recommended
# product in one of the report's conditions follow its conflicts, from the published level 6.
def load_report_conflicts(
    labels: Sequence[str], profile: ProfilePayload
) -> tuple[ReportHerbSafety, ...]:
    names = catalog_condition_names(profile)
    if not labels and not names:
        return ()
    language = _language(profile)
    try:
        with language_scope(language), index_reader() as (connection, _metadata):
            run = _active_run(connection, language, FACTS_LEVEL)
            if run is None:
                return ()
            catalog = catalog_snapshot(connection).catalog
            herbs = {
                herb.id: herb for label in dict.fromkeys(labels) for herb in catalog.mentions(label)
            }
            display = {
                condition.name: condition.display_name for condition in load_dictionary().conditions
            }
            titles = {f"{CONDITION_PREFIX}{name}": display.get(name, name) for name in names} | {
                f"{HERB_PREFIX}{herb.ro}": report_herb_title(herb) for herb in herbs.values()
            }
            rows = connection.execute(_CONFLICTS_SQL, {"run": run, "keys": list(titles)}).fetchall()
            deduced = _active_run(connection, language, LINKS_LEVEL)
            products = [key for key in titles if key.startswith(HERB_PREFIX)]
            precautions = (
                connection.execute(
                    _PRECAUTIONS_SQL,
                    {
                        "run": deduced,
                        "products": products,
                        "conditions": [key for key in titles if key.startswith(CONDITION_PREFIX)],
                    },
                ).fetchall()
                if deduced is not None and products
                else []
            )
    except Exception as exc:
        logger.warning("report_conflicts_unavailable type=%s", type(exc).__name__)
        return ()
    # A statement level 3 filed under several relations is several facts: it shows once, with the
    # counts of the fact that has the most claims.
    grouped: dict[str, dict[str, tuple[str, int, int]]] = {}
    for subject_key, object_key, body, support, against in rows:
        key = subject_key if subject_key in titles else object_key
        if key not in titles:
            continue
        statement = str(body).strip().rstrip(".")
        folded = " ".join(statement.casefold().split())
        kept = grouped.setdefault(key, {}).get(folded)
        if kept is None or support + against > kept[1] + kept[2]:
            grouped[key][folded] = (statement, int(support), int(against))
    deduced_by: dict[str, list[str]] = {}
    for product, body in precautions:
        if str(body) not in deduced_by.setdefault(str(product), []):
            deduced_by[str(product)].append(str(body))
    logger.info(
        "report_conflicts_loaded subjects=%s with_conflicts=%s conflicts=%s precautions=%s",
        len(titles),
        len(grouped),
        sum(len(facts) for facts in grouped.values()),
        sum(len(bodies) for bodies in deduced_by.values()),
    )
    entries: dict[str, list[tuple[ReportSafetyKind, str]]] = {}
    for key, facts in grouped.items():
        entries.setdefault(key, []).extend(
            (
                "conflict",
                tr(
                    "conversation.knowledge_dossier_conflict",
                    text=statement,
                    support=support,
                    against=against,
                ),
            )
            for statement, support, against in facts.values()
        )
    for key, bodies in deduced_by.items():
        entries.setdefault(key, []).extend(("precaution", body) for body in bodies)
    return tuple(
        ReportHerbSafety(titles[key], tuple(messages))
        for key, messages in entries.items()
        if key in titles
    )


# The report's warnings added by the application: every title once, its safety messages first,
# then its conflicts.
def merge_report_safety(
    first: Sequence[ReportHerbSafety], second: Sequence[ReportHerbSafety]
) -> tuple[ReportHerbSafety, ...]:
    merged: dict[str, list[Any]] = {}
    for entry in (*first, *second):
        merged.setdefault(entry.title, []).extend(entry.messages)
    return tuple(ReportHerbSafety(title, tuple(messages)) for title, messages in merged.items())
