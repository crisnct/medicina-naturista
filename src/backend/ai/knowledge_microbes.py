"""The microbe catalog of the facts (plan 2026-12-18-catalog-microorganisme-si-legare-l3.md).

The bacteria, fungi and viruses of the `microorganisms` table (migration 096) with the names the corpus
uses for them (`microorganism_aliases`, migration 097). Their names join the reviewed synonyms of the
consolidation, so every form of a name is one node, and their kind in the graph is `microbe`. The
bacteriophages are left out: a phage is no germ that harms.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

import psycopg

from backend.ai.knowledge_consolidation import term_name
from backend.ai.knowledge_text import root_key

# The kinds of the table that name a germ.
GERM_KINDS = ("bacterium", "fungus", "virus")


@dataclass(frozen=True)
class MicrobeEntry:
    """A catalog microorganism: its scientific name and the other names the corpus uses for it."""

    name: str
    aliases: tuple[str, ...] = ()


def read_microbe_entries(connection: psycopg.Connection) -> list[MicrobeEntry]:
    rows = connection.execute(
        """
        SELECT m.name,
               COALESCE(array_agg(a.name ORDER BY a.name) FILTER (WHERE a.name IS NOT NULL),
                        ARRAY[]::text[])
        FROM microorganisms m LEFT JOIN microorganism_aliases a ON a.microorganism_id = m.id
        WHERE m.kind = ANY(%s)
        GROUP BY m.id
        ORDER BY m.id
        """,
        (list(GERM_KINDS),),
    ).fetchall()
    return [MicrobeEntry(str(name), tuple(aliases)) for name, aliases in rows]


def microbe_names(entries: Iterable[MicrobeEntry]) -> dict[str, str]:
    """The canonical name (the catalog's, normalized) of every name and alias, by root, in the shape of
    knowledge_consolidation.term_synonyms. A root that two entries share names none of them."""
    found: dict[str, set[str]] = {}
    for entry in entries:
        canonical = term_name(entry.name)
        for name in (canonical, *(term_name(alias) for alias in entry.aliases)):
            found.setdefault(root_key(name) or name, set()).add(canonical)
    return {root: next(iter(names)) for root, names in found.items() if len(names) == 1 and root}


def catalog_hash(entries: Sequence[MicrobeEntry]) -> str:
    """The entries and their aliases as one hash: a change makes the published facts outdated."""
    lines = sorted([entry.name, *sorted(entry.aliases)] for entry in entries)
    return hashlib.sha256(json.dumps(lines, ensure_ascii=False).encode("utf-8")).hexdigest()
