"""The microbes level's PubChem storage (migration 109): what PubChem answered, kept outside the runs so that a new run
asks only what is new, and the pairs a run measured, which belong to the run.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from psycopg import Connection, Cursor
from psycopg_pool import ConnectionPool

from backend.ai import db
from backend.ai.pubchem_effects import Candidate, Effect, Measurement

# What PubChem answered is asked again after this long: its data grows slowly.
RECHECK = timedelta(days=180)
MICROORGANISM, CONDITION = "microorganism", "condition"


@dataclass(frozen=True)
class StoredCompound:
    """A substance's compound as PubChem answered: `cid` is None when the name is unknown."""

    substance_key: str
    name_en: str
    cid: int | None
    form_cids: tuple[int, ...]
    checked: datetime


@dataclass(frozen=True)
class PendingAssay:
    """A test of a compound waiting to be read: the substance records of the compound in it."""

    cid: int
    aid: int
    title: str
    sids: tuple[int, ...]
    pmid: int | None


# What a run measured in PubChem for one kind of target: (substance key, microorganism or condition)
# -> its effect. A pair absent here is untested.
def read_effects(
    connection: Connection, run_id: int, target_kind: str
) -> dict[tuple[str, int], Effect]:
    rows = connection.execute(
        "SELECT substance_key, target_id, state, score, concentration, unit, measurements, pmids, "
        "form_cid FROM pubchem_effects WHERE run_id = %s AND target_kind = %s",
        (run_id, target_kind),
    ).fetchall()
    return {
        (str(key), int(target)): Effect(
            str(state),
            int(score),
            float(concentration) if concentration is not None else None,
            str(unit),
            int(count),
            tuple(int(pmid) for pmid in pmids),
            int(form) if form is not None else None,
        )
        for key, target, state, score, concentration, unit, count, pmids, form in rows
    }


@dataclass(frozen=True)
class PubChemRepository:
    pool: Callable[[], ConnectionPool] = db.get_pool

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        with self.pool().connection(timeout=5.0) as connection, connection.transaction():
            connection.execute("SELECT set_config('statement_timeout', '120000', true)")
            connection.execute("SELECT set_config('lock_timeout', '5000', true)")
            yield connection

    def read_compounds(self, keys: Sequence[str]) -> dict[str, StoredCompound]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT substance_key, name_en, cid, form_cids, checked_utc FROM pubchem_compounds "
                "WHERE substance_key = ANY(%s)",
                (list(keys),),
            ).fetchall()
        return {
            str(key): StoredCompound(
                str(key),
                str(name),
                int(cid) if cid is not None else None,
                tuple(int(form) for form in forms),
                checked,
            )
            for key, name, cid, forms, checked in rows
        }

    def save_compound(
        self, key: str, name_en: str, cid: int | None, form_cids: Sequence[int]
    ) -> None:
        with self._transaction() as connection:
            connection.execute(
                """
                INSERT INTO pubchem_compounds (substance_key, name_en, cid, form_cids, checked_utc)
                VALUES (%s, %s, %s, %s, now())
                ON CONFLICT (substance_key) DO UPDATE
                SET name_en = EXCLUDED.name_en, cid = EXCLUDED.cid, form_cids = EXCLUDED.form_cids,
                    checked_utc = EXCLUDED.checked_utc
                """,
                (key, name_en, cid, list(form_cids)),
            )

    def read_weights(self, cids: Collection[int]) -> dict[int, float]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT cid, molecular_weight FROM pubchem_weights WHERE cid = ANY(%s)",
                (sorted(cids),),
            ).fetchall()
        return {int(cid): float(weight) for cid, weight in rows}

    def save_weights(self, weights: Mapping[int, float]) -> None:
        if not weights:
            return
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO pubchem_weights (cid, molecular_weight, checked_utc) VALUES (%s, %s, now())
                ON CONFLICT (cid) DO UPDATE SET molecular_weight = EXCLUDED.molecular_weight,
                                                checked_utc = EXCLUDED.checked_utc
                """,
                sorted(weights.items()),
            )

    # The compounds whose list of tests was read against this catalog hash, and not too long ago.
    def read_lists(self, cids: Collection[int], catalog_hash: str, now: datetime) -> set[int]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT cid FROM pubchem_reads WHERE cid = ANY(%s) AND catalog_hash = %s "
                "AND checked_utc > %s",
                (sorted(cids), catalog_hash, now - RECHECK),
            ).fetchall()
        return {int(cid) for (cid,) in rows}

    # A compound's list of tests, read: its candidate tests (a test already read stays so) and its
    # cell-line values, which replace the earlier ones.
    def save_list(
        self,
        cid: int,
        catalog_hash: str,
        candidates: Mapping[int, Candidate],
        cells: Sequence[Measurement],
    ) -> None:
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM pubchem_measurements WHERE cid = %s AND target_kind = 'cell'", (cid,)
            )
            self._insert(cursor, cells)
            cursor.executemany(
                """
                INSERT INTO pubchem_assay_reads (cid, aid, title, sids, pmid)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (cid, aid) DO UPDATE
                SET title = EXCLUDED.title, sids = EXCLUDED.sids, pmid = EXCLUDED.pmid
                """,
                [
                    (cid, aid, found.title, list(found.sids), found.pmid)
                    for aid, found in sorted(candidates.items())
                ],
            )
            cursor.execute(
                """
                INSERT INTO pubchem_reads (cid, catalog_hash, checked_utc) VALUES (%s, %s, now())
                ON CONFLICT (cid) DO UPDATE SET catalog_hash = EXCLUDED.catalog_hash,
                                                checked_utc = EXCLUDED.checked_utc
                """,
                (cid, catalog_hash),
            )

    # The candidate tests of these compounds whose record was never read, or not for long.
    def pending_assays(self, cids: Collection[int], now: datetime) -> list[PendingAssay]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT cid, aid, title, sids, pmid FROM pubchem_assay_reads WHERE cid = ANY(%s) "
                "AND (read_utc IS NULL OR read_utc < %s) ORDER BY aid, cid",
                (sorted(cids), now - RECHECK),
            ).fetchall()
        return [
            PendingAssay(
                int(cid),
                int(aid),
                str(title),
                tuple(int(sid) for sid in sids),
                int(pmid) if pmid is not None else None,
            )
            for cid, aid, title, sids, pmid in rows
        ]

    # One test's record read: the measurements of each of its compounds replace the earlier ones.
    def save_record(
        self, aid: int, cids: Collection[int], measurements: Sequence[Measurement]
    ) -> None:
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM pubchem_measurements WHERE aid = %s AND cid = ANY(%s) "
                "AND target_kind = 'organism'",
                (aid, sorted(cids)),
            )
            self._insert(cursor, measurements)
            cursor.execute(
                "UPDATE pubchem_assay_reads SET read_utc = now() WHERE aid = %s AND cid = ANY(%s)",
                (aid, sorted(cids)),
            )

    @staticmethod
    def _insert(cursor: Cursor, measurements: Sequence[Measurement]) -> None:
        cursor.executemany(
            "INSERT INTO pubchem_measurements (cid, aid, target_kind, target_name, assay_name, "
            "measure, relation, value, unit, pmid) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    m.cid,
                    m.aid,
                    m.kind,
                    m.target_name,
                    m.assay_name,
                    m.measure,
                    m.relation,
                    m.value,
                    m.unit,
                    m.pmid,
                )
                for m in measurements
            ],
        )

    # Every measurement of these compounds.
    def read_measurements(self, cids: Collection[int]) -> list[Measurement]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT cid, aid, target_kind, target_name, assay_name, measure, relation, value, "
                "unit, pmid FROM pubchem_measurements WHERE cid = ANY(%s) ORDER BY id",
                (sorted(cids),),
            ).fetchall()
        return [
            Measurement(
                int(cid),
                int(aid),
                str(kind),
                str(target),
                str(assay),
                str(measure),
                str(relation),
                float(value),
                str(unit),
                int(pmid) if pmid is not None else None,
            )
            for cid, aid, kind, target, assay, measure, relation, value, unit, pmid in rows
        ]

    # The reviewed cancer cell lines: line -> the catalog cancers it stands for.
    def read_cell_lines(self) -> dict[str, tuple[int, ...]]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT cell_line, array_agg(condition_id ORDER BY condition_id) "
                "FROM cancer_cell_lines GROUP BY cell_line"
            ).fetchall()
        return {str(line): tuple(int(i) for i in ids) for line, ids in rows}

    # The pairs a run measured, replaced as a whole (a resumed run writes them again).
    def write_effects(
        self,
        run_id: int,
        microorganisms: Mapping[tuple[str, int], Effect],
        conditions: Mapping[tuple[str, int], Effect],
    ) -> None:
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM pubchem_effects WHERE run_id = %s", (run_id,))
            cursor.executemany(
                "INSERT INTO pubchem_effects (run_id, substance_key, target_kind, target_id, state, "
                "score, concentration, unit, measurements, pmids, form_cid) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        key,
                        kind,
                        target,
                        effect.state,
                        effect.score,
                        effect.concentration,
                        effect.unit,
                        effect.measurements,
                        list(effect.pmids),
                        effect.form_cid,
                    )
                    for kind, found in ((MICROORGANISM, microorganisms), (CONDITION, conditions))
                    for (key, target), effect in sorted(found.items())
                ],
            )
