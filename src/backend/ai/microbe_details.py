"""What the database holds about one catalog microorganism (plan 2026-12-18-detalii-despre-microorganism.md).

The chat's "Detalii despre <microorganism>" is the administrator's alone (decision D3): the caller
refuses everyone else before it gets here. Nothing here asks a model or searches; it reads the
catalog, the phage targets, the published facts' graph, the condition dictionary and the published
run of the links. The substances of the microbes level and the phages of a bacterium are not read
here: they come from `list_microbe_top`, so the details and the top never differ (A5).
"""

from __future__ import annotations

from psycopg import Connection

from backend.ai.conditions import _normalize, load_dictionary
from backend.ai.knowledge_consolidation import term_name
from backend.ai.phage_repository import find_phage, hosts_of
from backend.ai.substance_microbe_view import find_microbe, read_transaction
from backend.core.contracts import MicrobeDetails, MicrobeEdge
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import FACTS_LEVEL, LINKS_LEVEL, Level

_LINK_KINDS = ("connection", "hypothesis")
# Catalog conditions (their Romanian names, normalized) that a microorganism's alias matches by
# chance: the alias "marburg" is also the name of a variant of multiple sclerosis (the user,
# 2026-12-18).
_NOT_THE_MICROBE = frozenset({"scleroza multipla varianta marburg"})


def _active_run(connection: Connection, level: Level) -> int | None:
    row = connection.execute(
        "SELECT run_id FROM knowledge_runs WHERE is_active AND level = %s AND language = %s",
        (level, RANKING_LANGUAGE),
    ).fetchone()
    return int(row[0]) if row else None


# The nodes of the facts' graph that stand for the microorganism: its name and each alias (A7).
# Before the facts are rebuilt on the catalog the graph keeps a microorganism on its alias nodes
# ("microbe:e coli"); after it, on one node; looking up all of them reads both.
def _node_keys(names: list[str]) -> list[str]:
    return sorted({f"microbe:{key}" for name in names if (key := term_name(name))})


# What the facts say: one entry per edge, with the claims for and against it summed over the nodes.
def _edges(connection: Connection, keys: list[str]) -> list[MicrobeEdge]:
    run_id = _active_run(connection, FACTS_LEVEL)
    if run_id is None or not keys:
        return []
    found: dict[tuple[str, str, str], list[int]] = {}
    for src, relation, dst, support, against in connection.execute(
        """
        SELECT src_key, relation, dst_key, support_count, against_count
        FROM kg_edges
        WHERE run_id = %s AND (src_key = ANY(%s) OR dst_key = ANY(%s))
        """,
        (run_id, keys, keys),
    ).fetchall():
        # An edge between two nodes of the same microorganism says nothing.
        if src in keys and dst in keys:
            continue
        direction, other = ("out", dst) if src in keys else ("in", src)
        totals = found.setdefault((str(relation), direction, other.split(":", 1)[-1]), [0, 0])
        totals[0] += int(support)
        totals[1] += int(against)
    return [
        {
            "relation": relation,
            "direction": "out" if direction == "out" else "in",
            "other": other,
            "support": totals[0],
            "against": totals[1],
        }
        for (relation, direction, other), totals in sorted(
            found.items(), key=lambda item: (item[0][0], item[0][1], -item[1][0], item[0][2])
        )
    ]


# The catalog conditions whose name, in the language of the chat, holds the microorganism's name or
# an alias as whole words, after the normalization of the condition dictionary (A10). A name match,
# not a stored link.
def _conditions(names: list[str]) -> list[str]:
    wanted = [f" {key} " for name in names if (key := _normalize(name))]
    found: set[str] = set()
    for condition in load_dictionary().conditions:
        shown = condition.display_name
        if _normalize(condition.name) in _NOT_THE_MICROBE:
            continue
        if any(key in f" {_normalize(shown)} " for key in wanted):
            found.add(shown)
    return sorted(found, key=str.casefold)


def _like_patterns(keys: list[str]) -> list[str]:
    return [
        '%"' + key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + '"%'
        for key in keys
    ]


# The links' connections and hypotheses whose chain passes through one of the nodes. The links keep
# the nodes only in `attributes`, so the count is the items naming a key there, a different set
# from the items that name the microorganism in their text (A9).
def _links(connection: Connection, keys: list[str]) -> tuple[int | None, int | None]:
    run_id = _active_run(connection, LINKS_LEVEL)
    if run_id is None:
        return None, None
    counts = {
        str(kind): int(count)
        for kind, count in connection.execute(
            """
            SELECT kind, count(*) FROM knowledge_items
            WHERE run_id = %s AND kind = ANY(%s) AND attributes::text LIKE ANY(%s)
            GROUP BY kind
            """,
            (run_id, list(_LINK_KINDS), _like_patterns(keys)),
        ).fetchall()
    }
    return int(counts.get("connection", 0)), int(counts.get("hypothesis", 0))


# The details of the catalog microorganism a name is (bacterium, fungus, virus or phage, by the same
# rules as the top of the substances, A4), or None for any other name.
def microbe_details(name: str) -> MicrobeDetails | None:
    with read_transaction() as connection:
        found = find_microbe(connection, name)
        if found is None:
            phage = find_phage(connection, name)
            if phage is None:
                return None
            found = (phage[0], phage[1], "phage")
        microbe_id, canonical, kind = found
        names = [canonical]
        names += [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM microorganism_aliases WHERE microorganism_id = %s ORDER BY name",
                (microbe_id,),
            ).fetchall()
        ]
        uses, habitats, note, lifecycle = connection.execute(
            "SELECT uses, habitats, note, lifecycle FROM microorganisms WHERE id = %s",
            (microbe_id,),
        ).fetchone() or ([], [], "", "unknown")
        # A phage has no node in the facts and the links: their catalog reads bacteria, fungi and
        # viruses.
        keys = [] if kind == "phage" else _node_keys(names)
        connections, hypotheses = _links(connection, keys) if keys else (None, None)
        details: MicrobeDetails = {
            "name": canonical,
            "kind": kind,
            "aliases": names[1:],
            "uses": [str(use) for use in uses],
            "habitats": [str(habitat) for habitat in habitats],
            "note": str(note),
            "lifecycle": str(lifecycle),
            "hosts": hosts_of(connection, microbe_id) if kind == "phage" else [],
            "edges": _edges(connection, keys),
            "conditions": [],
            "connections": connections,
            "hypotheses": hypotheses,
        }
    # The condition dictionary is in memory (or loads on its own connection): not read inside the
    # transaction above.
    if kind != "phage":
        details["conditions"] = _conditions(names)
    return details
