"""The antimicrobial formula (plan 2026-12-18-formula-antimicrobiana.md, changed by the user on
2026-12-26): the active substances that no other substance of the database can replace, that is the
ones with at least one microorganism of the kind (a pair with a score) only they act against, in the
order of how many such exclusive microorganisms they have, then of how many they act against in all;
substances with no exclusive microorganism are left out, so a microorganism only such substances
reach stays uncovered. Each chosen substance lists all the microorganisms it acts against, and for
each the products that hold most of it. The anticancer and the anti-inflammatory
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
# user, 2026-12-19: 2; 2026-12-20: 3; 2026-12-26: 1, so no restriction, in every formula). A
# microorganism only narrower substances act against is left without data.
MIN_MICROBES = 1
# Every formula ignores a pair with this score or less (the user, 2026-12-20: 5; 2026-12-26: 0, so
# every pair with a score counts). It is read at answer time, so no level has to run again.
MIN_SCORE = 0
# The products shown for a substance: the ones that hold most of it.
PRODUCTS = 3

# Microorganism -> substance key -> the score of the microbes level (the potency of the isolated
# substance against that microorganism: the higher, the less of it is needed).
Scores = Mapping[int, Mapping[str, int]]


@dataclass(frozen=True)
class Chosen:
    """One substance of the formula with all the microorganisms it acts against and their scores,
    and how many of them no other substance of the database acts against."""

    key: str
    microbes: tuple[tuple[int, int], ...]
    exclusive: int

    @property
    def scores(self) -> tuple[int, ...]:
        return tuple(score for _, score in self.microbes)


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


# The order of what a substance acts against, in every formula (the user, 2026-12-23): SCORE x
# RESULTS, the highest first, the results of PubMed, Europe PMC and ClinicalTrials.gov added up with
# the duplicates inside (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md, A3); a pair no
# source was asked about counts 0 results, so a run without the evidence phase falls back to the
# score alone.
def _weight(articles: int | None, score: int) -> int:
    return score * (articles or 0)


# The formula over the usable scores (the user, 2026-12-26): a substance enters only when it has at
# least one exclusive microorganism, one only that substance of the whole database acts against (a
# substance with none can be replaced, so it is never taken). They come by the number of exclusive
# microorganisms, then by the number they act against in all, then by the key; each keeps all the
# microorganisms it acts against, so the list covers every microorganism that has an exclusive
# substance, the union all of them reach, and it stops there. Pure logic.
def plan_formula(scores: Scores) -> list[Chosen]:
    cover: dict[str, set[int]] = defaultdict(set)
    exclusive: Counter[str] = Counter()
    for microbe, offered in scores.items():
        for key in offered:
            cover[key].add(microbe)
        if len(offered) == 1:
            exclusive[next(iter(offered))] += 1
    return [
        Chosen(
            key,
            tuple((microbe, scores[microbe][key]) for microbe in sorted(cover[key])),
            exclusive[key],
        )
        for key in sorted(exclusive, key=lambda key: (-exclusive[key], -len(cover[key]), key))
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
            "exclusive": item.exclusive,
            "products": products.get(item.key, []),
        }
        # The most exclusive microorganisms first, then the most acted against (the user,
        # 2026-12-26); `plan` already has them in that order.
        for item in plan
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
