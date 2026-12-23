"""The antimicrobial formula (plan 2026-12-18-formula-antimicrobiana.md, changed by the user on
2026-12-19): the shortest list of active substances that covers the catalog's bacteria, fungi or
viruses (pairs scored 5 or less do not count), each chosen substance listing all the microorganisms it
acts against and coming in the order of its index BACT x NOTA, and for each substance the products that
hold most of it. The anticancer and the anti-inflammatory
formulas (plan 2026-12-19-formule-antiinflamatoare-si-anticancerigena.md) are the same computation
over the target conditions of the catalog and the microbes level's pass per condition.

The administrator's alone (the caller refuses everyone else). It asks no model and stores nothing: it
reads the published substances and microbes and computes. Everything it says is a model's
knowledge, never evidence, and the answer is labelled so where it is shown.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from psycopg import Connection

from backend.ai.herb_substance_repository import active_run as substances_active_run
from backend.ai.herb_substances import central_amount
from backend.ai.substance_microbe_repository import (
    MicrobeSubstanceLink,
    active_run,
    evidence_checked,
    pubchem_checked,
)
from backend.ai.substance_microbe_view import (
    held_condition_links,
    held_links,
    measure_label,
    pair_ref,
    read_transaction,
)
from backend.core.contracts import MicrobeFormula, MicrobeFormulaProduct, MicrobeFormulaSubstance
from backend.core.language import current_language

KINDS = ("bacterium", "fungus", "virus")
# The formulas over catalog conditions instead of microorganisms (plan
# 2026-12-19-formule-antiinflamatoare-si-anticancerigena.md): the targets are the reviewed list of
# migration 107 and the links those of the microbes level's pass per condition.
CONDITION_KINDS = ("cancer", "inflammation")
# A substance enters only when it acts against at least this many microorganisms of the kind (the
# user, 2026-12-19: 2; 2026-12-20: 3, in every formula). A microorganism only narrower substances act
# against is left without data.
MIN_MICROBES = 3
# Every formula ignores a pair with this score or less: a substance that acts weakly is no formula's
# choice (the user, 2026-12-20). It is read at answer time, so no level has to run again.
MIN_SCORE = 5
# The products shown for a substance: the ones that hold most of it.
PRODUCTS = 3
# The search for the shortest lists gives up after this many steps; the greedy list answers then.
SEARCH_STEPS = 200_000

# Microorganism -> substance key -> the score of the microbes level (the potency of the isolated
# substance against that microorganism: the higher, the less of it is needed).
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


# The index of a substance (the user, 2026-12-20): BACT x NOTA, BACT being all the microorganisms of the
# kind it acts against (above the threshold, not only the ones the formula "gave" it) and NOTA its mean
# score against them, which is the sum of its scores. A microorganism is not given to one substance:
# every chosen substance lists all the microorganisms it acts against.
def index_of(scores: Sequence[int]) -> int:
    return sum(scores)


# The order of what a substance acts against, in every formula (the user, 2026-12-23): SCORE x
# RESULTS, the highest first, the results of PubMed, Europe PMC and ClinicalTrials.gov added up with
# the duplicates inside (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md, A3); a pair no
# source was asked about counts 0 results, so a run without the evidence phase falls back to the
# score alone.
def _weight(articles: int | None, score: int) -> int:
    return score * (articles or 0)


# The formula over the usable scores: of the shortest lists that cover every microorganism, the one
# whose substances have the highest sum of indices, then the names. Every substance keeps all its
# microorganisms; the one with the highest index comes first. Pure logic.
def plan_formula(scores: Scores) -> list[Chosen]:
    if not scores:
        return []
    cover: dict[str, set[int]] = defaultdict(set)
    for microbe, offered in scores.items():
        for key in offered:
            cover[key].add(microbe)
    indices = {
        key: index_of([scores[microbe][key] for microbe in found]) for key, found in cover.items()
    }
    best: tuple[int, list[str]] | None = None
    for chosen in shortest_lists({key: frozenset(found) for key, found in cover.items()}):
        order = (-sum(indices[key] for key in chosen), sorted(chosen))
        if best is None or order < best:
            best = order
    assert best is not None
    return [
        Chosen(key, tuple((microbe, scores[microbe][key]) for microbe in sorted(cover[key])))
        for key in sorted(best[1], key=lambda key: (-indices[key], key))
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
        "pubchem": False,
        "minScore": 0,
        "minMicrobes": 0,
        "withoutData": [],
    }


# The formula of one kind for all its catalog, from the published substances and microbes. Those
# without data stay in the count and are said by name, in alphabetical order.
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
            # A microbes run from before the pass per condition asked about no condition.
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
        # A pair with a score of MIN_SCORE or less does not count, in every formula (the user,
        # 2026-12-20): a microorganism or condition with no other pair is left without data.
        links = [link for link in links if link.score > MIN_SCORE]
        wide = Counter(link.substance_key for link in links)
        links = [link for link in links if wide[link.substance_key] >= MIN_MICROBES]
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
        pubchem = pubchem_checked(connection, run_id)
        products = _products(connection, substances_run_id, [item.key for item in plan])
    names = {link.substance_key: _display(link) for link in links}
    microbes = {link.microorganism_id: link.microorganism for link in links}
    pairs = {(link.substance_key, link.microorganism_id): link for link in links}
    # A microorganism several chosen substances act against counts once, through the strongest.
    through: dict[int, int] = {}
    for item in plan:
        for microbe, score in item.microbes:
            through[microbe] = max(through.get(microbe, 0), score)
    scores = list(through.values())
    substances: list[MicrobeFormulaSubstance] = [
        {
            "name": names[item.key],
            "microbes": [
                {
                    "name": microbes[microbe],
                    "score": score,
                    "articles": pairs[item.key, microbe].articles,
                    "ref": pair_ref(pairs[item.key, microbe]),
                    "measure": measure_label(pairs[item.key, microbe]),
                }
                for microbe, score in sorted(
                    item.microbes,
                    key=lambda found: (
                        -_weight(pairs[item.key, found[0]].articles, found[1]),
                        -found[1],
                        microbes[found[0]].casefold(),
                    ),
                )
            ],
            "meanScore": _mean(item.scores),
            "products": products.get(item.key, []),
        }
        # The highest index (BACT x NOTA) first, the mean score deciding between equals (the user,
        # 2026-12-20); `plan` already has them in that order.
        for item in sorted(
            plan,
            key=lambda item: (
                -index_of(item.scores),
                -_mean(item.scores),
                names[item.key],
                item.key,
            ),
        )
    ]
    return {
        **result,
        "pubchem": pubchem,
        "minScore": MIN_SCORE,
        "minMicrobes": MIN_MICROBES,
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
