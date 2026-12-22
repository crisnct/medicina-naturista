"""The published facts graph as "Vizualizare graf" of the Administrare page draws it (plan 2026-12-22):
the whole graph, or a product's or a condition's node with its direct neighbours and the edges
between them.

Read only and the administrator's alone: the callers refuse everyone else before they get here. The
warning relations are left out, as in KnowledgeRepository.graph_edges; no document is read.
"""

from __future__ import annotations

from typing import Any, LiteralString, TypedDict

from psycopg import Connection

from backend.ai.knowledge_relations import SAFETY_RELATIONS
from backend.ai.substance_microbe_view import read_transaction
from backend.core.errors import ApplicationError
from backend.core.herb_categories import category_labels
from backend.core.language import RANKING_LANGUAGE, Language
from backend.core.learning import FACTS_LEVEL, Level
from backend.core.texts import tr

# A subject is "herb:<id of herbs>" or "condition:<id of medical_conditions>"; its node is named by
# the Romanian name of the catalog.
_NAMES: dict[str, LiteralString] = {
    "herb": "SELECT ro FROM herbs WHERE id = %s",
    "condition": "SELECT name FROM medical_conditions WHERE id = %s",
}


class GraphRun(TypedDict):
    id: int
    publishedUtc: str | None
    nodes: int
    edges: int


class GraphSubject(TypedDict):
    id: int
    name: str
    # The edges of its node; 0: it has none, so there is nothing to export.
    edges: int


class GraphProduct(GraphSubject):
    category: str


class GraphSubjects(TypedDict):
    run: GraphRun
    products: list[GraphProduct]
    conditions: list[GraphSubject]


class FactsGraph(TypedDict):
    runId: int
    publishedUtc: str | None
    # [kind, Romanian name] of each node; the edges name their ends by their place here.
    nodes: list[tuple[str, str]]
    relations: list[str]
    # [source, target, relation, sources for, sources against]
    edges: list[tuple[int, int, int, int, int]]
    # The chosen node's place in `nodes`; None for the whole graph.
    centre: int | None


def published_run(
    connection: Connection, level: Level
) -> tuple[int, str | None, dict[str, Any]] | None:
    """The published run of a level: its id, when it was published and its counters."""
    row = connection.execute(
        "SELECT run_id, published_utc, counters FROM knowledge_runs "
        "WHERE is_active AND level = %s AND language = %s",
        (level, RANKING_LANGUAGE),
    ).fetchone()
    if row is None:
        return None
    return int(row[0]), row[1].isoformat() if row[1] else None, row[2] or {}


def _run(connection: Connection) -> tuple[int, str | None]:
    found = published_run(connection, FACTS_LEVEL)
    if found is None:
        raise ApplicationError(
            "KNOWLEDGE_FACTS_UNAVAILABLE", tr("errors.graph_facts_unpublished"), 409
        )
    return found[0], found[1]


def graph_subjects(language: Language) -> GraphSubjects:
    """The published run and what can be chosen from it: every product and condition of the catalog
    with the edges of its node, named in the interface language."""
    warnings = sorted(SAFETY_RELATIONS)
    with read_transaction() as connection:
        run_id, published = _run(connection)
        degrees = {
            str(key): int(count)
            for key, count in connection.execute(
                """
                SELECT key, count(*) FROM (
                    SELECT src_key AS key FROM kg_edges WHERE run_id = %s AND relation <> ALL(%s)
                    UNION ALL
                    SELECT dst_key FROM kg_edges WHERE run_id = %s AND relation <> ALL(%s)
                ) ends GROUP BY key
                """,
                (run_id, warnings, run_id, warnings),
            ).fetchall()
        }
        herbs = connection.execute("SELECT id, ro, en, category FROM herbs").fetchall()
        conditions = connection.execute("SELECT id, name, en FROM medical_conditions").fetchall()
    labels = {str(key): label for key, label in category_labels().items()}
    english = language == "en"
    return {
        "run": {
            "id": run_id,
            "publishedUtc": published,
            "nodes": len(degrees),
            # Every edge has two ends.
            "edges": sum(degrees.values()) // 2,
        },
        "products": [
            {
                "id": int(herb_id),
                "name": str(en if english and en else ro),
                "category": labels.get(str(category), str(category)),
                "edges": degrees.get(f"herb:{ro}", 0),
            }
            for herb_id, ro, en, category in herbs
        ],
        "conditions": [
            {
                "id": int(condition_id),
                "name": str(en if english and en else name),
                "edges": degrees.get(f"condition:{name}", 0),
            }
            for condition_id, name, en in conditions
        ],
    }


def subject_key(connection: Connection, subject: str) -> str:
    """The node of "herb:<id>" or "condition:<id>", named as the graph names it."""
    kind, _, identifier = subject.partition(":")
    row = connection.execute(_NAMES[kind], (int(identifier),)).fetchone()
    if row is None:
        raise ApplicationError("INVALID_REQUEST", tr("errors.request_invalid"), 422)
    return f"{kind}:{row[0]}"


def _edges(connection: Connection, run_id: int, keys: list[str] | None) -> list[tuple[Any, ...]]:
    query: LiteralString = (
        "SELECT src_key, relation, dst_key, support_count, against_count FROM kg_edges "
        "WHERE run_id = %s AND relation <> ALL(%s)"
    )
    params: list[Any] = [run_id, sorted(SAFETY_RELATIONS)]
    if keys is not None:
        query += " AND src_key = ANY(%s) AND dst_key = ANY(%s)"
        params += [keys, keys]
    return connection.execute(query + " ORDER BY src_key, relation, dst_key", params).fetchall()


def facts_graph(subject: str | None) -> FactsGraph:
    """The whole graph (`subject` None), or the subject's node, its direct neighbours and the edges
    between all of them."""
    centre: str | None = None
    with read_transaction() as connection:
        run_id, published = _run(connection)
        keys: list[str] | None = None
        if subject is not None:
            centre = subject_key(connection, subject)
            warnings = sorted(SAFETY_RELATIONS)
            neighbours = connection.execute(
                "SELECT dst_key FROM kg_edges "
                "WHERE run_id = %s AND src_key = %s AND relation <> ALL(%s) "
                "UNION SELECT src_key FROM kg_edges "
                "WHERE run_id = %s AND dst_key = %s AND relation <> ALL(%s)",
                (run_id, centre, warnings, run_id, centre, warnings),
            ).fetchall()
            keys = list(dict.fromkeys([centre, *(str(row[0]) for row in neighbours)]))
        rows = _edges(connection, run_id, keys)
    names = {centre} if centre else set()
    names.update(str(row[0]) for row in rows)
    names.update(str(row[2]) for row in rows)
    ordered = sorted(names)
    place = {key: index for index, key in enumerate(ordered)}
    relations = sorted({str(row[1]) for row in rows})
    relation_place = {name: index for index, name in enumerate(relations)}
    nodes: list[tuple[str, str]] = []
    for key in ordered:
        kind, _, name = key.partition(":")
        nodes.append((kind, name))
    return {
        "runId": run_id,
        "publishedUtc": published,
        "nodes": nodes,
        "relations": relations,
        "edges": [
            (
                place[str(source)],
                place[str(target)],
                relation_place[str(relation)],
                int(support),
                int(against),
            )
            for source, relation, target, support, against in rows
        ],
        "centre": None if centre is None else place[centre],
    }
