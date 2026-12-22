"""The published links run as "Vizualizare graf" of the Administrare page draws it (plan 2026-12-22,
vizualizare-graf-conexiuni-si-ipoteze): the pairs product -> condition (hypotheses and connections)
and the chains they stand on; the whole graph, or the pairs of one product or condition.

Read only and the administrator's alone: the callers refuse everyone else before they get here. No
document, passage or score is read.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Literal, LiteralString, TypedDict

from psycopg import Connection

from backend.ai.knowledge_graph_export import published_run, subject_key
from backend.ai.knowledge_link_chains import ANALOG
from backend.ai.knowledge_view import model_agreement
from backend.ai.substance_microbe_view import read_transaction
from backend.core.errors import ApplicationError
from backend.core.herb_categories import category_labels
from backend.core.language import Language
from backend.core.learning import LINKS_LEVEL
from backend.core.texts import tr

Show = Literal["all", "hypotheses", "connections"]
# Where a link of the picture comes from: a pair, a fact of the books, a step of the substances'
# model composition, a resemblance of two products or a step of a rule of the themes.
Origin = Literal["pair", "fact", "model", "analog", "rule"]
_KINDS: dict[Show, list[str]] = {
    "all": ["hypothesis", "connection"],
    "hypotheses": ["hypothesis"],
    "connections": ["connection"],
}
# A link that several chains give takes the first of these origins.
_ORIGIN_ORDER: tuple[Origin, ...] = ("pair", "fact", "model", "analog", "rule")


class LinksRun(TypedDict):
    id: int
    publishedUtc: str | None
    hypotheses: int
    connections: int


class LinksSubject(TypedDict):
    id: int
    name: str
    # The pairs it is an end of; a subject that is only a link of other pairs' chains has none.
    hypotheses: int
    connections: int


class LinksProduct(LinksSubject):
    category: str


class LinksSubjects(TypedDict):
    run: LinksRun
    products: list[LinksProduct]
    conditions: list[LinksSubject]


class LinksPair(TypedDict):
    # The pair's place in `edges`.
    edge: int
    status: str
    # [the model's answers that agree, of how many]; None when there is nothing to show.
    agreement: tuple[int, int] | None
    labels: list[str]
    # Each chain as places in `edges`, in its order.
    chains: list[list[int]]
    statement: str


class LinksGraph(TypedDict):
    runId: int
    publishedUtc: str | None
    nodes: list[tuple[str, str]]
    relations: list[str]
    # [source, target, relation, sources for, sources against, origin]
    edges: list[tuple[int, int, int, int, int, Origin]]
    centre: int | None
    # The pairs' details, in the graph of one node only: the whole graph shows the links alone.
    pairs: list[LinksPair]


def _run(connection: Connection) -> tuple[int, str | None, dict[str, Any]]:
    found = published_run(connection, LINKS_LEVEL)
    if found is None:
        raise ApplicationError(
            "KNOWLEDGE_LINKS_UNAVAILABLE", tr("errors.graph_links_unpublished"), 409
        )
    return found


def links_graph_subjects(language: Language) -> LinksSubjects:
    """The published run and what can be chosen from it: every product and condition of the catalog
    with the number of its hypotheses and connections, named in the interface language."""
    with read_transaction() as connection:
        run_id, published, _ = _run(connection)
        counted = connection.execute(
            "SELECT kind, attributes->>'a_key', attributes->>'c_key', count(*) "
            "FROM knowledge_items WHERE run_id = %s AND kind = ANY(%s) GROUP BY 1, 2, 3",
            (run_id, _KINDS["all"]),
        ).fetchall()
        herbs = connection.execute("SELECT id, ro, en, category FROM herbs").fetchall()
        conditions = connection.execute("SELECT id, name, en FROM medical_conditions").fetchall()
    total: defaultdict[str, int] = defaultdict(int)
    own: defaultdict[tuple[str, str], int] = defaultdict(int)
    for kind, product, condition, count in counted:
        total[str(kind)] += int(count)
        own[str(product), str(kind)] += int(count)
        own[str(condition), str(kind)] += int(count)
    labels = {str(key): label for key, label in category_labels().items()}
    english = language == "en"
    return {
        "run": {
            "id": run_id,
            "publishedUtc": published,
            "hypotheses": total["hypothesis"],
            "connections": total["connection"],
        },
        "products": [
            {
                "id": int(herb_id),
                "name": str(en if english and en else ro),
                "category": labels.get(str(category), str(category)),
                "hypotheses": own.get((f"herb:{ro}", "hypothesis"), 0),
                "connections": own.get((f"herb:{ro}", "connection"), 0),
            }
            for herb_id, ro, en, category in herbs
        ],
        "conditions": [
            {
                "id": int(condition_id),
                "name": str(en if english and en else name),
                "hypotheses": own.get((f"condition:{name}", "hypothesis"), 0),
                "connections": own.get((f"condition:{name}", "connection"), 0),
            }
            for condition_id, name, en in conditions
        ],
    }


def _items(
    connection: Connection, run_id: int, show: Show, centre: str | None
) -> list[tuple[Any, ...]]:
    query: LiteralString = (
        "SELECT kind, verification_status, attributes->>'a_key', attributes->>'c_key', "
        "attributes->'chains', attributes->'agreement', attributes->'validation'->'labels', "
        # The statement is read only for the graph of one node.
        "CASE WHEN %s THEN body ELSE '' END "
        "FROM knowledge_items WHERE run_id = %s AND kind = ANY(%s)"
    )
    params: list[Any] = [centre is not None, run_id, _KINDS[show]]
    if centre is not None:
        # The condition of a pair is the item's subject; the product is in its attributes.
        query += (
            " AND subject_key = %s"
            if centre.startswith("condition:")
            else " AND attributes->>'a_key' = %s"
        )
        params.append(centre)
    return connection.execute(query + " ORDER BY item_id", params).fetchall()


# The origin of the link at `place` of a saved chain (knowledge_link_chains.Chain.row): a rule of
# the themes is the last link of its chain and has no fact.
def _origin(chain: dict[str, Any], place: int) -> Origin:
    _, relation, _, fact_id = chain["links"][place]
    if fact_id is not None:
        return "fact"
    if relation == ANALOG:
        return "analog"
    if place in chain.get("model_links", ()):
        return "model"
    if chain["pattern"] == "R" and place == len(chain["links"]) - 1:
        return "rule"
    return "fact"


# The sources of the chains' facts, from the facts run the links were built on; a run that is gone
# leaves them without a number.
def _sources(
    connection: Connection, facts_run_id: object, links: list[tuple[str, str, str]]
) -> dict[tuple[str, str, str], tuple[int, int]]:
    if not isinstance(facts_run_id, int) or not links:
        return {}
    rows = connection.execute(
        "SELECT src_key, relation, dst_key, support_count, against_count FROM kg_edges "
        "WHERE run_id = %s AND src_key = ANY(%s) AND dst_key = ANY(%s)",
        (
            facts_run_id,
            list({source for source, _, _ in links}),
            list({target for _, _, target in links}),
        ),
    ).fetchall()
    return {
        (str(source), str(relation), str(target)): (int(support), int(against))
        for source, relation, target, support, against in rows
    }


def links_graph(subject: str | None, show: Show) -> LinksGraph:
    """The whole graph of the pairs `show` keeps (`subject` None), or the pairs of the subject's node,
    each with its statement and the chains it stands on. Another pair in whose chains the node is
    only a link stays out."""
    with read_transaction() as connection:
        run_id, published, counters = _run(connection)
        centre = None if subject is None else subject_key(connection, subject)
        items = _items(connection, run_id, show, centre)
        origins: dict[tuple[str, str, str], Origin] = {}
        for kind, _, product, condition, chains, *_ in items:
            origins[product, kind, condition] = "pair"
            for chain in chains:
                for place, (source, relation, target, _) in enumerate(chain["links"]):
                    link = (source, relation, target)
                    origin = _origin(chain, place)
                    previous = origins.get(link, origin)
                    origins[link] = min(origin, previous, key=_ORIGIN_ORDER.index)
        sources = _sources(
            connection,
            counters.get("facts_run_id"),
            [link for link, origin in origins.items() if origin == "fact"],
        )
    links = sorted(origins)
    names = {centre} if centre else set()
    names.update(key for source, _, target in links for key in (source, target))
    ordered = sorted(names)
    place_of = {key: index for index, key in enumerate(ordered)}
    relations = sorted({relation for _, relation, _ in links})
    relation_place = {name: index for index, name in enumerate(relations)}
    edge_place = {link: index for index, link in enumerate(links)}
    nodes: list[tuple[str, str]] = []
    for key in ordered:
        kind, _, name = key.partition(":")
        nodes.append((kind, name))
    pairs: list[LinksPair] = []
    if centre is not None:
        for kind, status, product, condition, chains, agreement, labels, body in items:
            agreed = model_agreement({"agreement": agreement})
            pairs.append(
                {
                    "edge": edge_place[product, kind, condition],
                    "status": str(status),
                    "agreement": (agreed["agreeing"], agreed["samples"]) if agreed else None,
                    "labels": [str(label) for label in labels or ()],
                    "chains": [
                        [
                            edge_place[source, relation, target]
                            for source, relation, target, _ in row
                        ]
                        for row in (chain["links"] for chain in chains)
                    ],
                    "statement": str(body),
                }
            )
    edges: list[tuple[int, int, int, int, int, Origin]] = []
    for link in links:
        source, relation, target = link
        origin = origins[link]
        support, against = sources.get(link, (0, 0)) if origin == "fact" else (0, 0)
        edges.append(
            (
                place_of[source],
                place_of[target],
                relation_place[relation],
                support,
                against,
                origin,
            )
        )
    return {
        "runId": run_id,
        "publishedUtc": published,
        "nodes": nodes,
        "relations": relations,
        "edges": edges,
        "centre": None if centre is None else place_of[centre],
        "pairs": pairs,
    }
