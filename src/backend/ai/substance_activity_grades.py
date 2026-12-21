"""The grade (1-10) beside each activity of a substance (plan 2026-12-21-note-pe-activitati-substante).

Computed at read from the pairs the microbes level published (the formula's readers, so the grade, the
formula and the tops never differ): nothing is stored and no model is asked. The scale is relative
per kind of pair: 10 is the substance with the largest effect of that kind in the database.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping

from psycopg import Connection

from backend.ai.substance_microbe_repository import (
    MicrobeSubstanceLink,
    active_run,
    read_condition_links,
    read_links,
)
from backend.ai.substance_microbes import CONDITION_KINDS

# The kind of pair each activity of the substances level is read from.
PAIR_KIND: Mapping[str, str] = {
    "antibacterial": "bacterium",
    "antifungal": "fungus",
    "antiviral": "virus",
    "anticancer": "cancer",
    "anti-inflammatory": "inflammation",
}
# A substance's effect is the mean of this many of its highest pair scores (the user, 2026-12-21).
BEST_SCORES = 5
LOWEST, HIGHEST = 1, 10

# (substance key, activity) -> grade; a pair without an entry has no grade.
Grades = dict[tuple[str, str], int]


# The mean of the highest scores of a substance's pairs of one kind, of those it has when fewer. A pair
# tested without effect (score 0) is no small effect, so it does not count; None when none is left.
def effect(scores: Iterable[int]) -> float | None:
    best = sorted((score for score in scores if score > 0), reverse=True)[:BEST_SCORES]
    return sum(best) / len(best) if best else None


# Every effect of one kind spread over 1-10: the smallest found is 1, the largest 10, the rest by
# interpolation and rounded to a whole number; 10 for all when they are equal.
def interpolate(effects: Mapping[str, float]) -> dict[str, int]:
    if not effects:
        return {}
    low, high = min(effects.values()), max(effects.values())
    span = HIGHEST - LOWEST
    return {
        key: HIGHEST if high == low else round(LOWEST + span * (value - low) / (high - low))
        for key, value in effects.items()
    }


def grade_links(links: Iterable[MicrobeSubstanceLink]) -> Grades:
    scores: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for link in links:
        scores[link.kind][link.substance_key].append(link.score)
    grades: Grades = {}
    for activity, kind in PAIR_KIND.items():
        effects = {
            key: found
            for key, held in scores.get(kind, {}).items()
            if (found := effect(held)) is not None
        }
        for key, grade in interpolate(effects).items():
            grades[key, activity] = grade
    return grades


# The grades of the published microbes run, over every substance that has pairs (labelled or not); empty
# without a published run. About half a second: call it only where a grade is shown.
def read_grades(connection: Connection) -> Grades:
    run_id = active_run(connection)
    if run_id is None:
        return {}
    links = read_links(connection, run_id)
    for kind in CONDITION_KINDS:
        links += read_condition_links(connection, run_id, kind, english=True)
    return grade_links(links)
