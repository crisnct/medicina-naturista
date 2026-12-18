"""Reads of the bacteriophage targets (migration 103): which phages a bacterium has, and which bacteria
a phage attacks.

The table is a reviewed list of names, not evidence (plan 2026-12-18-bacteriofagi-si-bacteriile-tinta.md);
it is fixed by the migration and no level of the learning writes or ages it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from psycopg import Connection

from backend.ai.knowledge_text import strip_diacritics


@dataclass(frozen=True)
class PhageRow:
    """A phage that attacks a bacterium: how many bacteria of the catalog it attacks in all, and
    whether the list says it is temperate (it can integrate into the bacterium, A4)."""

    name: str
    hosts: int
    temperate: bool
    note: str


# The phages of one bacterium, the most targeted first (A7): one that attacks a single bacterium
# before one that attacks several, the temperate ones at the tail, the name deciding between equals.
def phages_against(connection: Connection, bacterium_id: int) -> list[PhageRow]:
    rows = connection.execute(
        """
        SELECT p.name,
               (SELECT count(*) FROM microorganism_targets o WHERE o.phage_id = p.id),
               p.lifecycle = 'temperate',
               p.note
        FROM microorganism_targets t JOIN microorganisms p ON p.id = t.phage_id
        WHERE t.bacterium_id = %s
        """,
        (bacterium_id,),
    ).fetchall()
    found = [
        PhageRow(str(name), int(hosts), bool(temperate), str(note))
        for name, hosts, temperate, note in rows
    ]
    found.sort(key=lambda row: (row.temperate, row.hosts > 1, row.name))
    return found


# A name as the chat's normalized text writes it: lower case, no diacritics, punctuation (the
# hyphen of "SAP-2") read as a space.
def _key(name: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", strip_diacritics(name).casefold()))


# The phage of the catalog a name is, as (id, name); None when `phage_name` is no phage of the
# catalog (the name matches ignoring case, diacritics and punctuation).
def find_phage(connection: Connection, phage_name: str) -> tuple[int, str] | None:
    wanted = _key(phage_name)
    return next(
        (
            (int(row[0]), str(row[1]))
            for row in connection.execute(
                "SELECT id, name FROM microorganisms WHERE kind = 'phage'"
            ).fetchall()
            if _key(str(row[1])) == wanted
        ),
        None,
    )


# The bacteria one phage attacks, by name, alphabetically.
def hosts_of(connection: Connection, phage_id: int) -> list[str]:
    return [
        str(row[0])
        for row in connection.execute(
            """
            SELECT b.name
            FROM microorganism_targets t JOIN microorganisms b ON b.id = t.bacterium_id
            WHERE t.phage_id = %s
            ORDER BY b.name
            """,
            (phage_id,),
        ).fetchall()
    ]


# The bacteria one phage attacks, by name; None when `phage_name` is no phage of the catalog, an
# empty list when the list gives it no bacterium of the catalog.
def phage_hosts(connection: Connection, phage_name: str) -> tuple[str, list[str]] | None:
    phage = find_phage(connection, phage_name)
    return None if phage is None else (phage[1], hosts_of(connection, phage[0]))
