"""The antimicrobial formula (plan 2026-12-18-formula-antimicrobiana.md, changed by the user on
2026-12-19): the shortest list of active substances that covers the catalog's bacteria, fungi or
viruses, each microorganism through the chosen substance a model says is most potent against it, and
for each substance the products that hold most of it. The anticancer and the anti-inflammatory
formulas (plan 2026-12-19-formule-antiinflamatoare-si-anticancerigena.md) are the same computation
over the target conditions of the catalog and level 9's pass per condition.

The administrator's alone (the caller refuses everyone else). It asks no model and stores nothing: it
reads the published levels 8 and 9 and computes. Everything it says is a model's knowledge, never
evidence, and the answer is labelled so where it is shown.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from psycopg import Connection

from backend.ai.herb_substance_repository import active_run as substances_active_run
from backend.ai.herb_substances import central_amount
from backend.ai.substance_microbe_repository import (
    MicrobeSubstanceLink,
    active_run,
    evidence_checked,
)
from backend.ai.substance_microbe_view import held_condition_links, held_links, read_transaction
from backend.core.contracts import MicrobeFormula, MicrobeFormulaProduct, MicrobeFormulaSubstance
from backend.core.language import current_language

KINDS = ("bacterium", "fungus", "virus")
# The formulas over catalog conditions instead of microorganisms (plan
# 2026-12-19-formule-antiinflamatoare-si-anticancerigena.md): the targets are the reviewed list of
# migration 107 and the links those of level 9's pass per condition.
CONDITION_KINDS = ("cancer", "inflammation")
# A substance enters only when it acts against at least this many microorganisms of the kind, and
# the formula gives every chosen substance at least as many (the user, 2026-12-19).
MIN_MICROBES = 2
# The products shown for a substance: the ones that hold most of it.
PRODUCTS = 3
# The search for the shortest lists gives up after this many steps; the greedy list answers then.
SEARCH_STEPS = 200_000

# Microorganism -> substance key -> the score of level 9 (the potency of the isolated substance
# against that microorganism: the higher, the less of it is needed).
Scores = Mapping[int, Mapping[str, int]]


@dataclass(frozen=True)
class Chosen:
    """One substance of the formula with the microorganisms it was given and their scores."""

    key: str
    microbes: tuple[tuple[int, int], ...]

    @property
    def scores(self) -> tuple[int, ...]:
        return tuple(score for _, score in self.microbes)


class _SearchTooLong(Exception):
    pass


def _display(link: MicrobeSubstanceLink) -> str:
    return link.name_ro or link.name_en


# What the formula may use: the scores of the substances that act against at least MIN_MICROBES
# microorganisms of the kind. A microorganism only narrower substances act against is left out.
def usable_scores(links: Sequence[MicrobeSubstanceLink]) -> dict[int, dict[str, int]]:
    wide = Counter(link.substance_key for link in links)
    scores: dict[int, dict[str, int]] = defaultdict(dict)
    for link in links:
        if wide[link.substance_key] >= MIN_MICROBES:
            scores[link.microorganism_id][link.substance_key] = link.score
    return dict(scores)


# A list that covers everything, found greedily: at each step the substance with the most
# microorganisms still open, then every substance the rest cover without is dropped.
def _greedy(cover: Mapping[str, frozenset[int]], everything: frozenset[int]) -> frozenset[str]:
    open_ = set(everything)
    picked: list[str] = []
    while open_:
        best = min(cover, key=lambda key: (-len(cover[key] & open_), key))
        picked.append(best)
        open_ -= cover[best]
    for key in reversed(list(picked)):
        rest = [other for other in picked if other != key]
        if rest and everything <= frozenset().union(*(cover[other] for other in rest)):
            picked.remove(key)
    return frozenset(picked)


# Every list of at most `size` substances that covers `open_`: the open microorganism with the
# fewest substances must get one of them, so the search branches only on those.
def _search(
    cover: Mapping[str, frozenset[int]],
    offered: Mapping[int, Sequence[str]],
    open_: frozenset[int],
    size: int,
    chosen: tuple[str, ...],
    found: set[frozenset[str]],
    steps: list[int],
    widest: int,
) -> None:
    if not open_:
        found.add(frozenset(chosen))
        return
    if size * widest < len(open_):
        return
    steps[0] += 1
    if steps[0] > SEARCH_STEPS:
        raise _SearchTooLong
    microbe = min(open_, key=lambda item: (len(offered[item]), item))
    for key in offered[microbe]:
        _search(cover, offered, open_ - cover[key], size - 1, (*chosen, key), found, steps, widest)


# All the shortest lists of substances that cover every microorganism, by trying one substance,
# then two, and so on up to the greedy list's length. When the search takes too long the greedy list
# is the only answer.
def shortest_lists(cover: Mapping[str, frozenset[int]]) -> list[frozenset[str]]:
    everything = frozenset().union(*cover.values())
    greedy = _greedy(cover, everything)
    offered: dict[int, list[str]] = defaultdict(list)
    for key in sorted(cover):
        for microbe in cover[key]:
            offered[microbe].append(key)
    widest = max(len(microbes) for microbes in cover.values())
    steps = [0]
    try:
        for size in range(1, len(greedy) + 1):
            found: set[frozenset[str]] = set()
            _search(cover, offered, everything, size, (), found, steps, widest)
            if found:
                return sorted(found, key=sorted)
    except _SearchTooLong:
        pass
    return [greedy]


# Each microorganism goes to the chosen substance with the highest score against it; between equal
# scores to the substance that has fewer so far, so the list stays even where the scores allow. A
# substance left with fewer than MIN_MICROBES then takes the microorganisms that lose the least
# score, from substances that keep enough.
def assign(chosen: Collection[str], scores: Scores) -> dict[int, str]:
    load: Counter[str] = Counter()
    given: dict[int, str] = {}
    tied: list[tuple[int, list[str]]] = []
    for microbe in sorted(scores):
        offered = {key: score for key, score in scores[microbe].items() if key in chosen}
        if not offered:
            continue
        top = max(offered.values())
        best = sorted(key for key, score in offered.items() if score == top)
        if len(best) == 1:
            given[microbe] = best[0]
            load[best[0]] += 1
        else:
            tied.append((microbe, best))
    for microbe, best in sorted(tied, key=lambda item: (len(item[1]), item[0])):
        key = min(best, key=lambda item: (load[item], item))
        given[microbe] = key
        load[key] += 1
    for key in sorted(chosen):
        while load[key] < MIN_MICROBES:
            movable = [
                microbe
                for microbe, held in given.items()
                if held != key and key in scores[microbe] and load[held] > MIN_MICROBES
            ]
            if not movable:
                break
            moved = min(
                movable, key=lambda item: (scores[item][given[item]] - scores[item][key], item)
            )
            load[given[moved]] -= 1
            given[moved] = key
            load[key] += 1
    return given


# The formula over the usable scores: of the shortest lists that cover every microorganism, the one
# whose substances all get MIN_MICROBES, then the highest sum of scores, then the most even one, then
# the names. The substance with the most microorganisms comes first. Pure logic.
def plan_formula(scores: Scores) -> list[Chosen]:
    if not scores:
        return []
    cover: dict[str, set[int]] = defaultdict(set)
    for microbe, offered in scores.items():
        for key in offered:
            cover[key].add(microbe)
    best: tuple[tuple[bool, int, int, list[str]], dict[int, str]] | None = None
    for chosen in shortest_lists({key: frozenset(found) for key, found in cover.items()}):
        given = assign(chosen, scores)
        load = Counter(given.values())
        order = (
            any(load[key] < MIN_MICROBES for key in chosen),
            -sum(scores[microbe][key] for microbe, key in given.items()),
            max(load.values()),
            sorted(chosen),
        )
        if best is None or order < best[0]:
            best = (order, given)
    assert best is not None
    by_substance: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for microbe, key in sorted(best[1].items()):
        by_substance[key].append((microbe, scores[microbe][key]))
    return [
        Chosen(key, tuple(found))
        for key, found in sorted(by_substance.items(), key=lambda item: (-len(item[1]), item[0]))
    ]


def _mean(scores: Sequence[int]) -> float:
    return round(sum(scores) / len(scores), 1) if scores else 0.0


def _empty(kind: str, catalog: int, with_data: int) -> MicrobeFormula:
    return {
        "status": "ready",
        "kind": kind,
        "catalog": catalog,
        "withData": with_data,
        "covered": 0,
        "meanScore": 0.0,
        "bestMeanScore": 0.0,
        "substances": [],
        "evidence": False,
        "withoutData": [],
    }


# The formula of one kind for all its catalog, from the published levels 8 and 9. Those without
# data stay in the count and are said by name, in alphabetical order.
def microbe_formula(kind: str) -> MicrobeFormula:
    if kind not in KINDS and kind not in CONDITION_KINDS:
        raise ValueError("INVALID_MICROBE_KIND")
    english = current_language() == "en"
    with read_transaction() as connection:
        run_id, substances_run_id = active_run(connection), substances_active_run(connection)
        if kind in CONDITION_KINDS:
            catalog = connection.execute(
                "SELECT c.id, CASE WHEN %s THEN c.en ELSE c.name END "
                "FROM condition_formula_targets t JOIN medical_conditions c ON c.id = t.condition_id "
                "WHERE t.kind = %s ORDER BY c.id",
                (english, kind),
            ).fetchall()
        else:
            catalog = connection.execute(
                "SELECT id, name FROM microorganisms WHERE kind = %s ORDER BY id", (kind,)
            ).fetchall()
        if run_id is None or substances_run_id is None:
            return {**_empty(kind, len(catalog), 0), "status": "not_built"}
        if kind in CONDITION_KINDS:
            # A level 9 run from before the pass per condition asked about no condition.
            if (
                connection.execute(
                    "SELECT 1 FROM condition_substance_subjects WHERE run_id = %s AND kind = %s "
                    "LIMIT 1",
                    (run_id, kind),
                ).fetchone()
                is None
            ):
                return {**_empty(kind, len(catalog), 0), "status": "not_built"}
            links = held_condition_links(
                connection, run_id, kind, substances_run_id, english=english
            )
        else:
            links = [
                link
                for link in held_links(connection, run_id, None, substances_run_id)
                if link.kind == kind
            ]
        strongest: dict[int, int] = {}
        for link in links:
            strongest[link.microorganism_id] = max(
                strongest.get(link.microorganism_id, 0), link.score
            )
        result: MicrobeFormula = {
            **_empty(kind, len(catalog), len(strongest)),
            "evidence": evidence_checked(connection, run_id),
            "withoutData": sorted(
                (str(name) for microbe_id, name in catalog if int(microbe_id) not in strongest),
                key=str.casefold,
            ),
        }
        if not links:
            return {**result, "status": "no_data"}
        plan = plan_formula(usable_scores(links))
        products = _products(connection, substances_run_id, [item.key for item in plan])
    names = {link.substance_key: _display(link) for link in links}
    microbes = {link.microorganism_id: link.microorganism for link in links}
    pairs = {(link.substance_key, link.microorganism_id): link for link in links}
    scores = [score for item in plan for score in item.scores]
    substances: list[MicrobeFormulaSubstance] = [
        {
            "name": names[item.key],
            "microbes": [
                {
                    "name": microbes[microbe],
                    "score": score,
                    "articles": pairs[item.key, microbe].articles,
                    "pmid": next(iter(pairs[item.key, microbe].pmids), None),
                }
                for microbe, score in sorted(
                    item.microbes, key=lambda found: (-found[1], microbes[found[0]].casefold())
                )
            ],
            "meanScore": _mean(item.scores),
            "products": products.get(item.key, []),
        }
        for item in sorted(plan, key=lambda item: (-len(item.scores), names[item.key], item.key))
    ]
    return {
        **result,
        "covered": len(scores),
        "meanScore": _mean(scores),
        "bestMeanScore": _mean(list(strongest.values())),
        "substances": substances,
    }


# The products of each substance: the first PRODUCTS of the top of the plants that hold most of it,
# as `list_substance_content_top` orders them: the larger central amount, then the name.
def _products(
    connection: Connection, run_id: int, keys: Sequence[str]
) -> dict[str, list[MicrobeFormulaProduct]]:
    rows = connection.execute(
        """
        SELECT c.substance_key, h.ro, h.en, COALESCE(h.latin, ''),
               c.product_percent_min, c.product_percent_max
        FROM herb_substance_contents c JOIN herbs h ON h.id = c.herb_id
        WHERE c.run_id = %s AND c.substance_key = ANY(%s)
        """,
        (run_id, list(keys)),
    ).fetchall()
    ranked: dict[str, list[tuple[tuple[float, str], MicrobeFormulaProduct]]] = defaultdict(list)
    for key, ro, en, latin, low, high in rows:
        shown = str(en or latin or ro) if current_language() == "en" else str(ro)
        ranked[str(key)].append(
            (
                (-central_amount(float(low), float(high)), str(ro)),
                {
                    "name": shown,
                    "latin": str(latin),
                    "percentMin": float(low),
                    "percentMax": float(high),
                },
            )
        )
    return {
        key: [product for _, product in sorted(found, key=lambda item: item[0])[:PRODUCTS]]
        for key, found in ranked.items()
    }
