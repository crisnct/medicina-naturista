"""The antimicrobial formula (plan 2026-12-18-formula-antimicrobiana.md): the shortest list of catalog
products that covers the catalog's bacteria, fungi or viruses, each microorganism through
the substance a model says is strongest against it and the product that holds most of that substance.

The administrator's alone (the caller refuses everyone else). It asks no model and stores nothing: it
reads the published levels 8 and 9 and computes. Everything it says is a model's knowledge, never
evidence, and the answer is labelled so where it is shown.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from psycopg import Connection

from backend.ai.herb_substance_repository import active_run as substances_active_run
from backend.ai.herb_substances import central_amount
from backend.ai.substance_microbe_repository import MicrobeSubstanceLink, active_run
from backend.ai.substance_microbe_view import held_links, read_transaction
from backend.core.contracts import MicrobeFormula, MicrobeFormulaProduct
from backend.core.language import current_language

KINDS = ("bacterium", "fungus", "virus")
# A microorganism offers at most this many substances (A4: top 3), none more than this many points
# under its best one: a weak substance never replaces a strong one.
CANDIDATES = 3
MAX_GAP = 1


@dataclass(frozen=True)
class Candidate:
    """A substance a microorganism may be covered through, with its score."""

    key: str
    name: str
    score: int


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    latin: str


@dataclass(frozen=True)
class Assigned:
    """One microorganism of the formula: the substance and the score it is covered with."""

    microbe: int
    substance: str
    score: int


@dataclass(frozen=True)
class ChosenProduct:
    product: Product
    assigned: tuple[Assigned, ...]


def _display(link: MicrobeSubstanceLink) -> str:
    return link.name_ro or link.name_en


# The candidates of one microorganism (A4): the first three substances by score, none more than a
# point under the best; the name decides between equal scores.
def candidates_of(links: Sequence[MicrobeSubstanceLink]) -> list[Candidate]:
    ranked = sorted(links, key=lambda link: (-link.score, _display(link), link.substance_key))
    if not ranked:
        return []
    floor = ranked[0].score - MAX_GAP
    return [
        Candidate(link.substance_key, _display(link), link.score)
        for link in ranked[:CANDIDATES]
        if link.score >= floor
    ]


# The shortest list the greedy search finds (A6, A7): at each step the product that covers the most
# microorganisms still open, the larger sum of scores deciding, then the name; then every product the
# rest cover without it is dropped, and each microorganism goes to the product of the list that gives
# it the highest score. Pure logic over the candidates and the product of each substance.
def plan_formula(
    candidates: Mapping[int, Sequence[Candidate]], product_of: Mapping[str, Product]
) -> list[ChosenProduct]:
    # What each product gives each microorganism: its best candidate through a substance it holds.
    serves: dict[int, dict[int, Candidate]] = defaultdict(dict)
    products: dict[int, Product] = {}
    for microbe, offered in candidates.items():
        for candidate in offered:
            product = product_of[candidate.key]
            products[product.id] = product
            held = serves[product.id].get(microbe)
            if held is None or candidate.score > held.score:
                serves[product.id][microbe] = candidate
    open_: set[int] = set(candidates)
    picked: list[int] = []
    while open_:
        best = min(
            serves,
            key=lambda pid: (
                -len(open_ & serves[pid].keys()),
                -sum(serves[pid][m].score for m in open_ & serves[pid].keys()),
                products[pid].name,
                pid,
            ),
        )
        picked.append(best)
        open_ -= serves[best].keys()
    everything = set(candidates)
    for pid in reversed(list(picked)):
        rest = [other for other in picked if other != pid]
        if rest and everything <= set().union(*(serves[other].keys() for other in rest)):
            picked.remove(pid)
    assigned: dict[int, list[Assigned]] = {pid: [] for pid in picked}
    for microbe in sorted(candidates):
        pid = max(
            (p for p in picked if microbe in serves[p]),
            key=lambda p: (serves[p][microbe].score, -picked.index(p)),
        )
        given = serves[pid][microbe]
        assigned[pid].append(Assigned(microbe, given.name, given.score))
    chosen = [
        ChosenProduct(products[pid], tuple(found)) for pid, found in assigned.items() if found
    ]
    return sorted(
        chosen, key=lambda item: (-len(item.assigned), item.product.name, item.product.id)
    )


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
        "products": [],
        "withoutData": [],
    }


# The formula of one kind for all its catalog, from the published levels 8 and 9. Those without
# data stay in the count and are said by name, in alphabetical order.
def microbe_formula(kind: str) -> MicrobeFormula:
    if kind not in KINDS:
        raise ValueError("INVALID_MICROBE_KIND")
    with read_transaction() as connection:
        run_id, substances_run_id = active_run(connection), substances_active_run(connection)
        catalog = connection.execute(
            "SELECT id, name FROM microorganisms WHERE kind = %s ORDER BY id", (kind,)
        ).fetchall()
        if run_id is None or substances_run_id is None:
            return {**_empty(kind, len(catalog), 0), "status": "not_built"}
        links: dict[int, list[MicrobeSubstanceLink]] = defaultdict(list)
        for link in held_links(connection, run_id, None, substances_run_id):
            if link.kind == kind:
                links[link.microorganism_id].append(link)
        names = {int(microbe_id): str(name) for microbe_id, name in catalog}
        candidates = {mid: candidates_of(links[mid]) for mid in names if mid in links}
        result = {
            **_empty(kind, len(catalog), len(links)),
            "withoutData": sorted(
                (name for mid, name in names.items() if mid not in candidates), key=str.casefold
            ),
        }
        if not candidates:
            return {**result, "status": "no_data"}
        keys = sorted({candidate.key for offered in candidates.values() for candidate in offered})
        product_of = _products(connection, substances_run_id, keys)
        best_mean = _mean([offered[0].score for offered in candidates.values()])
    plan = plan_formula(candidates, product_of)
    scores = [found.score for item in plan for found in item.assigned]
    return {
        **result,
        "covered": len(scores),
        "meanScore": _mean(scores),
        "bestMeanScore": best_mean,
        "products": [_product(item, names) for item in plan],
    }


# The product of each substance (A5): the first of the top of the plants that hold most of it, as
# `list_substance_content_top` orders them: the larger central amount, then the name. A product
# only one answer of level 8 named counts like one both named (the user, 2026-12-18).
def _products(connection: Connection, run_id: int, keys: Sequence[str]) -> dict[str, Product]:
    rows = connection.execute(
        """
        SELECT c.substance_key, h.id, h.ro, h.en, COALESCE(h.latin, ''),
               c.product_percent_min, c.product_percent_max
        FROM herb_substance_contents c JOIN herbs h ON h.id = c.herb_id
        WHERE c.run_id = %s AND c.substance_key = ANY(%s)
        """,
        (run_id, list(keys)),
    ).fetchall()
    ranked: dict[str, tuple[tuple[float, str], Product]] = {}
    for key, herb_id, ro, en, latin, low, high in rows:
        order = (-central_amount(float(low), float(high)), str(ro))
        shown = str(en or latin or ro) if current_language() == "en" else str(ro)
        held = ranked.get(str(key))
        if held is None or order < held[0]:
            ranked[str(key)] = (order, Product(int(herb_id), shown, str(latin)))
    return {key: product for key, (_, product) in ranked.items()}


def _product(item: ChosenProduct, names: Mapping[int, str]) -> MicrobeFormulaProduct:
    by_substance: dict[str, int] = defaultdict(int)
    for found in item.assigned:
        by_substance[found.substance] += 1
    return {
        "name": item.product.name,
        "latin": item.product.latin,
        "substances": sorted(by_substance, key=lambda name: (-by_substance[name], name)),
        "microbes": [
            names[found.microbe]
            for found in sorted(item.assigned, key=lambda a: (-a.score, names[a.microbe]))
        ],
        "meanScore": _mean([found.score for found in item.assigned]),
    }
