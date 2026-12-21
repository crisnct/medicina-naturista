"""What the database holds about one catalog microorganism (plan 2026-12-18-detalii-despre-microorganism.md).

The chat's "Detalii despre <microorganism>" is the administrator's alone (decision D3): the caller
refuses everyone else before it gets here. Nothing here asks a model or searches; it reads the
catalog, the phage targets, the published facts' graph, the condition dictionary and the published
run of the links. The substances of the microbes level and the phages of a bacterium are not read
here: they come from `list_microbe_top`, so the details and the top never differ (A5).
"""

from __future__ import annotations

from backend.ai.conditions import _normalize, load_dictionary
from backend.ai.knowledge_consolidation import term_name
from backend.ai.node_details import active_run, edges, link_counts
from backend.ai.phage_repository import find_phage, hosts_of
from backend.ai.substance_microbe_view import find_microbe, read_transaction
from backend.core.contracts import MicrobeDetails
from backend.core.learning import FACTS_LEVEL

# Catalog conditions (their Romanian names, normalized) that a microorganism's alias matches by
# chance: the alias "marburg" is also the name of a variant of multiple sclerosis (the user,
# 2026-12-18).
_NOT_THE_MICROBE = frozenset({"scleroza multipla varianta marburg"})


# The nodes of the facts' graph that stand for the microorganism: its name and each alias (A7).
# Before the facts are rebuilt on the catalog the graph keeps a microorganism on its alias nodes
# ("microbe:e coli"); after it, on one node; looking up all of them reads both.
def _node_keys(names: list[str]) -> list[str]:
    return sorted({f"microbe:{key}" for name in names if (key := term_name(name))})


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
        connections, hypotheses = link_counts(connection, keys) if keys else (None, None)
        details: MicrobeDetails = {
            "name": canonical,
            "kind": kind,
            "aliases": names[1:],
            "uses": [str(use) for use in uses],
            "habitats": [str(habitat) for habitat in habitats],
            "note": str(note),
            "lifecycle": str(lifecycle),
            "hosts": hosts_of(connection, microbe_id) if kind == "phage" else [],
            "edges": edges(connection, active_run(connection, FACTS_LEVEL), keys),
            "conditions": [],
            "connections": connections,
            "hypotheses": hypotheses,
        }
    # The condition dictionary is in memory (or loads on its own connection): not read inside the
    # transaction above.
    if kind != "phage":
        details["conditions"] = _conditions(names)
    return details
