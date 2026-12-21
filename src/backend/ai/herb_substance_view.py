"""What the chat shows of the published substances run (plan 2026-12-15): the top of the products
by their content of substances with one activity, and the composition section of a product's
dossier.

All of it is a model's knowledge and is labelled so where it is shown; none of it is evidence. The
top is the administrator's (the caller decides); the dossier's section is everyone's, with the
activity labels only in the full source scope (decisions D6, D9).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, cast

import psycopg
from psycopg import Connection
from psycopg_pool import PoolTimeout

from backend.ai import db
from backend.ai.conditions import _normalize
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.herb_substance_repository import (
    ActivityRow,
    SubstanceSummary,
    active_run,
    activity_counts,
    activity_rows,
    composition,
    content_rows,
    products_of_substances,
    read_synonyms,
    run_figures,
    source_products,
    substance_names,
    substance_products,
    substance_summaries,
)
from backend.ai.herb_substances import activity_score, central_amount
from backend.ai.index_state import IndexUnavailable
from backend.ai.knowledge_dossier_body import Section, section, text_node
from backend.ai.substance_activity_grades import Grades, read_grades
from backend.core.contracts import (
    ActiveSubstanceCount,
    SubstanceTopProduct,
    SubstanceTopSubstance,
)
from backend.core.errors import ApplicationError
from backend.core.herb_categories import HERB_CATEGORIES, HerbCategory, TopProperty
from backend.core.language import current_language
from backend.core.operation_context import remaining_timeout
from backend.core.source_scope import restricted
from backend.core.texts import tr

# The plant parts the level's prompt names, and the text of each; another part is shown as given.
PART_LABELS: Mapping[str, str] = {
    "leaf": "conversation.substance_part_leaf",
    "leaves": "conversation.substance_part_leaf",
    "root": "conversation.substance_part_root",
    "flower": "conversation.substance_part_flower",
    "flowers": "conversation.substance_part_flower",
    "seed": "conversation.substance_part_seed",
    "seeds": "conversation.substance_part_seed",
    "fruit": "conversation.substance_part_fruit",
    "bark": "conversation.substance_part_bark",
    "whole herb": "conversation.substance_part_whole_herb",
    "aerial parts": "conversation.substance_part_whole_herb",
    "rhizome": "conversation.substance_part_rhizome",
    "essential oil": "conversation.substance_part_essential_oil",
}
ACTIVITY_LABELS: Mapping[str, str] = {
    "antibacterial": "conversation.substance_activity_antibacterial",
    "anti-inflammatory": "conversation.substance_activity_anti_inflammatory",
    "antiviral": "conversation.substance_activity_antiviral",
    "antifungal": "conversation.substance_activity_antifungal",
    "anticancer": "conversation.substance_activity_anticancer",
}


# Three significant digits, with the language's decimal mark.
def number_text(value: float) -> str:
    text = f"{value:.3g}"
    if "e" in text:
        text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") if current_language() == "ro" else text


def range_text(minimum: float, maximum: float) -> str:
    if minimum == maximum:
        return number_text(minimum)
    return f"{number_text(minimum)}-{number_text(maximum)}"


def part_text(part: str) -> str:
    key = PART_LABELS.get(" ".join(part.casefold().split()))
    return tr(key) if key else part


def activity_text(activity: str) -> str:
    return tr(ACTIVITY_LABELS[activity])


def _name(name_ro: str, name_en: str) -> str:
    return name_en if current_language() == "en" else name_ro


# The note under the composition: what the data is and, where the activities (and so their grades)
# are shown, what a grade is.
def _composition_note() -> str:
    note = tr("conversation.knowledge_dossier_composition_note")
    return note if restricted() else f"{note} {tr('conversation.substance_grade_note')}"


# The grades beside the activities, computed from the microbes level's published pairs (plan
# 2026-12-21-note-pe-activitati-substante). Only the full source scope shows activities, so any other
# scope skips the read.
def _grades(connection: Connection) -> Grades:
    return {} if restricted() else read_grades(connection)


# "MIC 100-400 ug/mL, S. aureus": a concentration measured in the laboratory, never a dose.
def effect_texts(effects: Any) -> list[str]:
    texts = []
    for effect in effects or ():
        if not isinstance(effect, dict):
            continue
        low, high = effect.get("min"), effect.get("max")
        if not isinstance(low, (int, float)) or not isinstance(high, (int, float)):
            continue
        texts.append(
            tr(
                "conversation.substance_effect",
                measure=str(effect.get("measure") or ""),
                amount=range_text(float(low), float(high)),
                unit=str(effect.get("unit") or ""),
                test=str(effect.get("test") or ""),
            )
        )
    return texts


def _top_product(rows: list[ActivityRow], in_sources: bool) -> SubstanceTopProduct:
    first = rows[0]
    rows = sorted(rows, key=lambda row: -activity_score([(row.percent_min, row.percent_max)]))
    substances: list[SubstanceTopSubstance] = [
        {
            "name": _name(row.name_ro, row.name_en),
            "part": part_text(row.part),
            "amount": range_text(row.percent_min, row.percent_max),
            "effects": effect_texts(row.effects),
        }
        for row in rows
    ]
    return {
        "name": (first.en or first.latin or first.ro) if current_language() == "en" else first.ro,
        "latin": first.latin,
        "category": cast(HerbCategory, first.category),
        "score": number_text(activity_score((row.percent_min, row.percent_max) for row in rows)),
        "inSources": in_sources,
        "substances": substances,
    }


# The products with the largest score for an activity, one top over every category (decision D5):
# the score sums the central amounts of the substances named for the product (by one answer or both,
# the user 2026-12-18) that have the activity. None when no substances run is published.
def list_substance_top(count: int, activity: TopProperty) -> list[SubstanceTopProduct] | None:
    if type(count) is not int or not 1 <= count <= 10000:
        raise ValueError("INVALID_HERB_TOP_COUNT")
    try:
        with (
            db.get_pool().connection(timeout=remaining_timeout(5.0)) as connection,
            connection.transaction(),
        ):
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(max(1, int(remaining_timeout(10.0) * 1000))),),
            )
            run_id = active_run(connection)
            if run_id is None:
                return None
            rows = activity_rows(connection, run_id, activity)
            named = source_products(connection, activity)
    except (psycopg.Error, PoolTimeout):
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None
    products: dict[int, list[ActivityRow]] = {}
    for row in rows:
        products.setdefault(row.herb_id, []).append(row)
    ranked = sorted(
        products.values(),
        key=lambda found: (
            -activity_score((row.percent_min, row.percent_max) for row in found),
            found[0].ro,
        ),
    )
    return [_top_product(found, found[0].ro in named) for found in ranked[:count]]


# A normalized name without its Romanian ending ("quercetina" and "catechinele" read as "quercetin"
# and "catechin", the English names; "antocianine" as "antocianin").
_ROMANIAN_ENDING = re.compile(r"(?:ului|elor|ele|ul|le|lor|a|e|i)$")


def _stem(normalized: str) -> str:
    normalized = re.sub(r"^acidul\b", "acid", normalized)
    return _ROMANIAN_ENDING.sub("", normalized) if len(normalized) > 5 else normalized


# The keys of the substances a request names: those whose English or Romanian name equals it once
# both are read without Romanian endings. All of them count, not the first: a substance may be
# stored under two spellings ("quercetin" and a misspelled "quercein"). Empty when the run holds
# none (no other near match is guessed). A request may also name a substance by one of its reviewed
# other names (migration 108, "eucalyptol"): it is the kept one.
def _resolve_substances(connection: Connection, run_id: int, asked: str) -> list[str]:
    wanted = _stem(_normalize(asked))
    if not wanted:
        return []
    kept = {
        key
        for name, (key, _) in read_synonyms(connection).items()
        if _stem(_normalize(name)) == wanted
    }
    return [
        key
        for key, name_en, name_ro in substance_names(connection, run_id)
        if key in kept or wanted in {_stem(_normalize(name)) for name in (key, name_en, name_ro)}
    ]


# The order of the products of a substance's top: the larger amount, whether one answer or both
# named the substance (the user, 2026-12-18: one of two is enough).
def _content_order(row: ActivityRow) -> tuple[float]:
    return (-central_amount(row.percent_min, row.percent_max),)


# The products holding most of one substance, over every category or only those of `category` (plan
# 2026-12-21-top-substante-active-pe-categorii), with the substance's display name, by the largest
# central amount; those only one answer named are marked "1 din 2" (the user, 2026-12-18). The name
# is None when the run does not know the substance, the list empty when no such product holds it; the
# whole result None when no substances run is published. For everyone.
def list_substance_content_top(
    count: int, substance: str, category: HerbCategory | None = None
) -> tuple[str | None, list[SubstanceTopProduct]] | None:
    if type(count) is not int or not 1 <= count <= 10000:
        raise ValueError("INVALID_HERB_TOP_COUNT")
    if category is not None and category not in HERB_CATEGORIES:
        raise ValueError("INVALID_HERB_TOP_CATEGORY")
    try:
        with (
            db.get_pool().connection(timeout=remaining_timeout(5.0)) as connection,
            connection.transaction(),
        ):
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(max(1, int(remaining_timeout(10.0) * 1000))),),
            )
            run_id = active_run(connection)
            if run_id is None:
                return None
            keys = _resolve_substances(connection, run_id, substance)
            if not keys:
                return None, []
            rows = content_rows(connection, run_id, keys)
    except (psycopg.Error, PoolTimeout):
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None
    # Two spellings of one substance may hold the same product: the larger amount counts.
    best: dict[int, ActivityRow] = {}
    for row in rows:
        if category is not None and row.category != category:
            continue
        held = best.get(row.herb_id)
        if held is None or _content_order(row) < _content_order(held):
            best[row.herb_id] = row
    ranked = sorted(best.values(), key=lambda row: (*_content_order(row), row.ro))
    # The title names the substance as the request spelled it (the stored Romanian name of a
    # substance is sometimes misspelled, "cvercetina").
    return " ".join(substance.split()), [_top_product([row], False) for row in ranked[:count]]


# The substances the catalog products hold most, by how many products hold each (the user,
# 2026-12-17): every product that holds the substance counts, whether one answer of the model or
# both named it (the user, 2026-12-18), and the spellings of one substance ("quercetin", a
# misspelled "quercein") are one. In the full source scope the largest sum of grades comes first,
# then the largest count; otherwise the largest count. With `category` only its products are counted
# and only its substances listed; names, activities and grades stay those of the whole run, so a
# substance reads the same in every top. None when no substances run is published. For everyone.
def list_active_substances_top(
    count: int, category: HerbCategory | None = None
) -> list[ActiveSubstanceCount] | None:
    if type(count) is not int or not 1 <= count <= 10000:
        raise ValueError("INVALID_HERB_TOP_COUNT")
    if category is not None and category not in HERB_CATEGORIES:
        raise ValueError("INVALID_HERB_TOP_CATEGORY")
    try:
        with (
            db.get_pool().connection(timeout=remaining_timeout(5.0)) as connection,
            connection.transaction(),
        ):
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(max(1, int(remaining_timeout(10.0) * 1000))),),
            )
            run_id = active_run(connection)
            if run_id is None:
                return None
            pairs = substance_products(connection, run_id)
            grades = _grades(connection)
    except (psycopg.Error, PoolTimeout):
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None
    products: dict[str, set[int]] = {}
    names: dict[str, tuple[int, str]] = {}
    per_key: dict[str, set[int]] = {}
    stored: dict[str, set[str]] = {}
    # A group takes the highest grade of its spellings, like the union of their activities.
    graded: dict[str, dict[str, int]] = {}
    for key, name_en, name_ro, herb_id, activities, held_category in pairs:
        group = _stem(_normalize(key))
        if category is None or held_category == category:
            products.setdefault(group, set()).add(herb_id)
        stored.setdefault(group, set()).update(activities)
        for activity in activities:
            grade = grades.get((key, activity))
            if grade is not None:
                held = graded.setdefault(group, {})
                held[activity] = max(held.get(activity, 0), grade)
        per_key.setdefault(key, set()).add(herb_id)
        # The group is shown under the name of its most frequent spelling.
        if len(per_key[key]) >= names.get(group, (0, ""))[0]:
            names[group] = (len(per_key[key]), _name(name_ro, name_en))
    # Both the choice and the order are by the largest sum of grades, then by the number of
    # products (the user, 2026-12-21); without grades (the restricted scope) by the count alone.
    ranked = sorted(
        products.items(),
        key=lambda item: (
            0 if restricted() else -sum(graded.get(item[0], {}).values()),
            -len(item[1]),
            names[item[0]][1],
        ),
    )[:count]
    # The activity labels are the full source scope's, like the dossier's (decision D9).
    return [
        {
            "name": names[group][1],
            "products": len(held),
            "activities": []
            if restricted()
            else [name for name in ACTIVITY_LABELS if name in stored.get(group, ())],
            "grades": {} if restricted() else graded.get(group, {}),
        }
        for group, held in ranked
    ]


# One line per substance of a product: its name, part and content; in the full source scope also
# its activities, with their laboratory concentrations.
def _composition_lines(connection: Connection, run_id: int, herb_id: int) -> list[str]:
    lines = []
    rows = composition(connection, run_id, herb_id)
    grades = _grades(connection) if rows else {}
    for row in rows:
        text = tr(
            "conversation.substance_level_item",
            name=_name(row.name_ro, row.name_en),
            part=part_text(row.part),
            amount=range_text(row.percent_min, row.percent_max),
        )
        activities = _activities_text(row.key, row.activities, grades)
        if activities:
            text += tr("conversation.knowledge_dossier_substance_activities", activities=activities)
        lines.append(text)
    return lines


# One activity with its grade and its laboratory concentrations in a single parenthesis ("antibacteriana
# (7/10; MIC 100-400 ug/mL, S. aureus)"). Without a grade: the concentrations alone, or the plain name.
def activity_entry_text(activity: str, grade: int | None, effects: list[str]) -> str:
    label = activity_text(activity)
    if grade is None:
        return label + "".join(f" ({effect})" for effect in effects)
    return tr(
        "conversation.substance_activity_grade",
        activity=label,
        grade=grade,
        effects="".join(f"; {effect}" for effect in effects),
    )


# The activities the substance was given, with their grades and laboratory concentrations; empty
# outside the full source scope.
def _activities_text(key: str, activities: tuple[dict[str, Any], ...], grades: Grades) -> str:
    if restricted():
        return ""
    return "; ".join(
        activity_entry_text(
            str(entry["activity"]),
            grades.get((key, str(entry["activity"]))),
            effect_texts(entry.get("effects")),
        )
        for entry in activities
    )


# The chat panel of the substances level about a product, laid out like the other levels' panels:
# one card per substance with its content and, in the full source scope, its activities.
def _composition_panel(
    connection: Connection, run_id: int, herb_id: int, name: str
) -> dict[str, Any]:
    rows = composition(connection, run_id, herb_id)
    grades = _grades(connection)
    # The activity filter lists only the activities some substance of the product has (none
    # outside the full source scope, where no activity is shown).
    held = {
        str(entry["activity"]): sum(
            1
            for row in rows
            if any(item["activity"] == entry["activity"] for item in row.activities)
        )
        for row in rows
        for entry in row.activities
    }
    return {
        "kind": "substance_composition",
        "role": "assistant",
        "title": tr("conversation.substance_level_product_panel_title", name=name),
        "note": _composition_note(),
        "activities": []
        if restricted()
        else [
            {"key": key, "label": activity_text(key), "count": held[key]}
            for key in ACTIVITY_LABELS
            if key in held
        ],
        "items": [
            {
                "text": tr(
                    "conversation.substance_level_item",
                    name=_name(row.name_ro, row.name_en),
                    part=part_text(row.part),
                    amount=range_text(row.percent_min, row.percent_max),
                ),
                "activities": _activities_text(row.key, row.activities, grades),
                "activityKeys": []
                if restricted()
                else [str(entry["activity"]) for entry in row.activities],
            }
            for row in rows
        ],
    }


# The composition section of a product's card ("la ce e bun usturoiul"): the lines of the
# substances level about the product. Empty without a published substances run or without data
# for the product, so the card then has no such section.
def product_composition(herb_id: int) -> list[str]:
    try:
        with (
            db.get_pool().connection(timeout=remaining_timeout(5.0)) as connection,
            connection.transaction(),
        ):
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(max(1, int(remaining_timeout(10.0) * 1000))),),
            )
            run_id = active_run(connection)
            return [] if run_id is None else _composition_lines(connection, run_id, herb_id)
    except (psycopg.Error, PoolTimeout):
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None


# What the chat answers to a request for the substances level (the level keeps its data in its own
# tables, so it has no pages): without a subject the figures of the published run and how to ask
# further; with a product its composition. None when no substances run is published.
def substance_knowledge(subject: str | None) -> str | dict[str, Any] | None:
    try:
        with (
            db.get_pool().connection(timeout=remaining_timeout(5.0)) as connection,
            connection.transaction(),
        ):
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(max(1, int(remaining_timeout(10.0) * 1000))),),
            )
            run_id = active_run(connection)
            if run_id is None:
                return None
            if subject:
                herbs = catalog_snapshot(connection).catalog.lookup(subject)
                if len(herbs) != 1:
                    return tr("conversation.substance_level_product_unknown", name=subject)
                name = _name(herbs[0].ro, herbs[0].en or herbs[0].latin or herbs[0].ro)
                panel = _composition_panel(connection, run_id, herbs[0].id, name)
                if not panel["items"]:
                    return tr("conversation.substance_level_product_empty", name=name)
                return panel
            asked, with_data, substances = run_figures(connection, run_id)
            by_activity = {} if restricted() else activity_counts(connection, run_id)
    except (psycopg.Error, PoolTimeout):
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None
    return {
        "kind": "substance_level",
        "role": "assistant",
        "version": str(run_id),
        "language": current_language(),
        "title": tr("conversation.substance_level_panel_title"),
        "note": _composition_note(),
        "summary": tr(
            "conversation.substance_level_counts",
            products=with_data,
            asked=asked,
            substances=substances,
        ),
        "hints": [
            tr("conversation.substance_level_hint"),
            *([] if restricted() else [tr("conversation.substance_level_hint_top")]),
        ],
        "activities": [
            {"key": key, "label": activity_text(key), "count": count}
            for key, count in by_activity.items()
        ],
    }


PRODUCTS_PER_SUBSTANCE = 5
SUBSTANCES_PAGE_SIZE = 20


def _substance_card(
    summary: SubstanceSummary, products: list[ActivityRow], grades: Grades
) -> dict[str, Any]:
    ranked = sorted(products, key=_content_order)
    return {
        "key": summary.key,
        "name": _name(summary.name_ro, summary.name_en),
        "products": tr("conversation.substance_level_product_counts", count=summary.products),
        "activities": _activities_text(summary.key, summary.activities, grades),
        "top": [
            tr(
                "conversation.substance_level_item",
                name=(row.en or row.latin or row.ro) if current_language() == "en" else row.ro,
                part=part_text(row.part),
                amount=range_text(row.percent_min, row.percent_max),
            )
            for row in ranked[:PRODUCTS_PER_SUBSTANCE]
        ],
        "more": tr(
            "conversation.substance_level_more_products",
            count=len(ranked) - PRODUCTS_PER_SUBSTANCE,
        )
        if len(ranked) > PRODUCTS_PER_SUBSTANCE
        else "",
    }


# One page of the substances panel's substances (the chat message names the run it was opened on; a
# newer publication answers KNOWLEDGE_STALE), the ones held by most products first. `activity`
# (full source scope only) keeps the substances given the activity; `query` those whose name holds
# the text, without diacritics and case.
def substance_level_page(
    version: str,
    *,
    offset: int,
    activity: str | None,
    query: str | None,
) -> dict[str, Any]:
    try:
        with (
            db.get_pool().connection(timeout=remaining_timeout(5.0)) as connection,
            connection.transaction(),
        ):
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (str(max(1, int(remaining_timeout(10.0) * 1000))),),
            )
            run_id = active_run(connection)
            if run_id is None or str(run_id) != version:
                raise ApplicationError("KNOWLEDGE_STALE", tr("errors.knowledge_stale"), 409)
            summaries = substance_summaries(connection, run_id)
            wanted = _normalize(query) if query else ""
            chosen = [
                summary
                for summary in summaries
                if (
                    activity is None
                    or restricted()
                    or any(entry["activity"] == activity for entry in summary.activities)
                )
                and (
                    not wanted
                    or any(
                        wanted in _normalize(name)
                        for name in (summary.key, summary.name_en, summary.name_ro)
                    )
                )
            ]
            chosen.sort(
                key=lambda summary: (
                    -summary.products,
                    _name(summary.name_ro, summary.name_en),
                )
            )
            shown = chosen[offset : offset + SUBSTANCES_PAGE_SIZE]
            products = products_of_substances(connection, run_id, [s.key for s in shown])
            grades = _grades(connection)
    except (psycopg.Error, PoolTimeout):
        raise IndexUnavailable("INDEX_UNAVAILABLE") from None
    end = offset + len(shown)
    return {
        "total": len(chosen),
        "nextOffset": end if end < len(chosen) else None,
        "items": [
            _substance_card(summary, products.get(summary.key, []), grades) for summary in shown
        ],
    }


# The composition section the chat attaches to a product's dossier when it is read, like its
# warnings: every substance the published substances run holds for the product, with its content.
# The activities (and their laboratory concentrations) are added only in the full source scope. None
# for another item, without a published run or for a product without data.
def dossier_composition(connection: Connection, attributes: Mapping[str, Any]) -> list[Section]:
    herb_id = attributes.get("herb_id")
    if attributes.get("subject_type") != "herb" or not isinstance(herb_id, int):
        return []
    run_id = active_run(connection)
    if run_id is None:
        return []
    nodes = [text_node(text) for text in _composition_lines(connection, run_id, herb_id)]
    if not nodes:
        return []
    return [
        section(
            tr("conversation.knowledge_dossier_composition"),
            nodes,
            part="composition",
            origin="model",
            note=_composition_note(),
        )
    ]
