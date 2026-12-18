"""Level 9 storage (migration 100): the tables of a run and the readers of the published run.

A run's rows belong to its knowledge_runs row, so they are published with it and leave with it. The
cache of the model's answers is level 8's (`herb_substance_answers`, kind `microbes`); see
`SubstanceRepository.cached` and `save_answers`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from psycopg import Connection
from psycopg_pool import ConnectionPool

from backend.ai import db
from backend.ai.herb_substance_repository import active_run as substances_active_run
from backend.ai.knowledge_microbes import GERM_KINDS
from backend.ai.substance_microbes import CatalogMicrobe, MicrobeSubstances, SubstanceMicrobes
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import MICROBES_LEVEL


# The published level 9 run; its one control row is Romanian and English reads it.
def active_run(connection: Connection) -> int | None:
    row = connection.execute(
        "SELECT run_id FROM knowledge_runs WHERE is_active AND level = %s AND language = %s",
        (MICROBES_LEVEL, RANKING_LANGUAGE),
    ).fetchone()
    return int(row[0]) if row else None


@dataclass(frozen=True)
class MicrobeSubstanceLink:
    """A substance of level 8 and a catalog microorganism that a run links, from either pass."""

    substance_key: str
    name_en: str
    name_ro: str
    microorganism_id: int
    kind: str
    microorganism: str
    score: int


# The links of a published level 9 run from both passes (A19): one per substance and
# microorganism, with the higher score when both passes found the pair. The one reader of the
# panel, the top, the details and the formula, so they never differ. `microorganism_id` narrows it
# to one microorganism.
def read_links(
    connection: Connection, run_id: int, microorganism_id: int | None = None
) -> list[MicrobeSubstanceLink]:
    rows = connection.execute(
        """
        SELECT l.substance_key, max(l.name_en), max(l.name_ro), m.id, m.kind, m.name, max(l.score)
        FROM (
            SELECT e.substance_key, s.name_en, s.name_ro, e.microorganism_id, e.score
            FROM substance_microbe_effects e
            JOIN substance_microbe_subjects s USING (run_id, substance_key)
            WHERE e.run_id = %(run)s
            UNION ALL
            SELECT substance_key, name_en, name_ro, microorganism_id, score
            FROM microbe_substance_effects
            WHERE run_id = %(run)s
        ) l
        JOIN microorganisms m ON m.id = l.microorganism_id
        WHERE %(microbe)s::bigint IS NULL OR m.id = %(microbe)s::bigint
        GROUP BY l.substance_key, m.id
        """,
        {"run": run_id, "microbe": microorganism_id},
    ).fetchall()
    return [
        MicrobeSubstanceLink(str(key), str(en), str(ro), int(mid), str(kind), str(name), int(score))
        for key, en, ro, mid, kind, name, score in rows
    ]


@dataclass(frozen=True)
class AskedSubstance:
    """A substance of the published level 8 that level 9 asks about: its key and its names, which
    the level's rows copy (a new level 8 deletes the run they come from)."""

    key: str
    name_en: str
    name_ro: str


@dataclass(frozen=True)
class MicrobeRepository:
    pool: Callable[[], ConnectionPool] = db.get_pool

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        with self.pool().connection(timeout=5.0) as connection, connection.transaction():
            connection.execute("SELECT set_config('statement_timeout', '60000', true)")
            connection.execute("SELECT set_config('lock_timeout', '5000', true)")
            yield connection

    # The published level 8 run and its substances, by key; (None, []) without a published one.
    def read_substances(self) -> tuple[int | None, list[AskedSubstance]]:
        with self._transaction() as connection:
            run_id = substances_active_run(connection)
            if run_id is None:
                return None, []
            rows = connection.execute(
                "SELECT substance_key, name_en, name_ro FROM herb_substances WHERE run_id = %s "
                "ORDER BY substance_key",
                (run_id,),
            ).fetchall()
        return run_id, [AskedSubstance(str(key), str(en), str(ro)) for key, en, ro in rows]

    # The bacteria, fungi and viruses of the catalog with their aliases; the phages are no germ.
    def read_catalog(self) -> list[CatalogMicrobe]:
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT m.id, m.kind, m.name,
                       COALESCE(array_agg(a.name ORDER BY a.name) FILTER (WHERE a.name IS NOT NULL),
                                ARRAY[]::text[])
                FROM microorganisms m LEFT JOIN microorganism_aliases a ON a.microorganism_id = m.id
                WHERE m.kind = ANY(%s)
                GROUP BY m.id
                ORDER BY m.id
                """,
                (list(GERM_KINDS),),
            ).fetchall()
        return [CatalogMicrobe(int(i), str(kind), str(name), tuple(a)) for i, kind, name, a in rows]

    # Everything a run publishes, replaced as a whole (a resumed run writes it again): one subject
    # per asked substance, `answered` or not, and its links (`results` holds the substances that
    # have a valid answer); then, from the second pass, one subject per asked microorganism and its
    # links to the substances of level 8 (`names` copies their names, `microbe_results` holds the
    # microorganisms that have a valid answer).
    def write_run(
        self,
        run_id: int,
        substances_run_id: int,
        asked: Sequence[AskedSubstance],
        results: Mapping[str, SubstanceMicrobes],
        asked_microbes: Sequence[CatalogMicrobe],
        microbe_results: Mapping[int, MicrobeSubstances],
        names: Mapping[str, AskedSubstance],
    ) -> None:
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM microbe_substance_subjects WHERE run_id = %s", (run_id,))
            cursor.executemany(
                "INSERT INTO microbe_substance_subjects (run_id, microorganism_id, answered, named) "
                "VALUES (%s, %s, %s, %s)",
                [
                    (
                        run_id,
                        microbe.id,
                        microbe.id in microbe_results,
                        microbe_results[microbe.id].named if microbe.id in microbe_results else 0,
                    )
                    for microbe in asked_microbes
                ],
            )
            cursor.executemany(
                "INSERT INTO microbe_substance_effects (run_id, microorganism_id, substance_key, "
                "name_en, name_ro, score) VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        microbe_id,
                        key,
                        names[key].name_en,
                        names[key].name_ro,
                        score,
                    )
                    for microbe_id, result in microbe_results.items()
                    for key, score in sorted(result.effects.items())
                ],
            )
            cursor.execute("DELETE FROM substance_microbe_subjects WHERE run_id = %s", (run_id,))
            cursor.executemany(
                "INSERT INTO substance_microbe_subjects (run_id, substances_run_id, substance_key, "
                "name_en, name_ro, answered, antibacterial, antifungal, antiviral) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        substances_run_id,
                        substance.key,
                        substance.name_en,
                        substance.name_ro,
                        substance.key in results,
                        "bacteria" in results[substance.key].listed
                        if substance.key in results
                        else False,
                        "fungi" in results[substance.key].listed
                        if substance.key in results
                        else False,
                        "viruses" in results[substance.key].listed
                        if substance.key in results
                        else False,
                    )
                    for substance in asked
                ],
            )
            cursor.executemany(
                "INSERT INTO substance_microbe_effects (run_id, substance_key, microorganism_id, "
                "score) VALUES (%s, %s, %s, %s)",
                [
                    (run_id, key, microbe_id, score)
                    for key, result in results.items()
                    for microbe_id, score in sorted(result.effects.items())
                ],
            )
