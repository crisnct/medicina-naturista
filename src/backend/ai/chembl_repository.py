"""The stored indications of ChEMBL (migration 115): replaced as a whole by a download, read by name."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from psycopg import Connection

# The name of the advisory lock that lets one download run at a time.
DOWNLOAD_LOCK = "chembl_download"


@dataclass(frozen=True)
class Molecule:
    chembl_id: str
    pref_name: str
    molecule_type: str


@dataclass(frozen=True)
class Indication:
    chembl_id: str
    mesh_id: str
    mesh_heading: str
    efo_id: str
    efo_term: str
    max_phase: float
    label_refs: int
    trial_refs: int


@dataclass(frozen=True)
class State:
    version: str | None
    released: str | None
    downloaded_at: datetime | None
    indications: int
    molecules: int
    names: int
    error: str | None
    error_at: datetime | None


def read_state(connection: Connection) -> State:
    row = connection.execute(
        "SELECT version, released, downloaded_at, indications, molecules, names, error, error_at "
        "FROM chembl_state"
    ).fetchone()
    if row is None:
        return State(None, None, None, 0, 0, 0, None, None)
    return State(*row)


def save_error(connection: Connection, code: str) -> None:
    connection.execute(
        "INSERT INTO chembl_state (error, error_at) VALUES (%s, now()) "
        "ON CONFLICT (singleton) DO UPDATE SET error = excluded.error, error_at = excluded.error_at",
        (code,),
    )


# The new data in the place of the old, in the caller's transaction.
def replace(
    connection: Connection,
    version: str,
    released: str,
    molecules: Sequence[Molecule],
    names: Sequence[tuple[str, str]],
    indications: Sequence[Indication],
) -> None:
    for table in ("chembl_molecules", "chembl_names", "chembl_indications"):
        connection.execute(f"DELETE FROM {table}")
    with connection.cursor() as cursor:
        with cursor.copy(
            "COPY chembl_molecules (chembl_id, pref_name, molecule_type) FROM STDIN"
        ) as copy:
            for molecule in molecules:
                copy.write_row((molecule.chembl_id, molecule.pref_name, molecule.molecule_type))
        with cursor.copy("COPY chembl_names (name_key, chembl_id) FROM STDIN") as copy:
            for name in names:
                copy.write_row(name)
        with cursor.copy(
            "COPY chembl_indications (chembl_id, mesh_id, mesh_heading, efo_id, efo_term, "
            "max_phase, label_refs, trial_refs) FROM STDIN"
        ) as copy:
            for row in indications:
                copy.write_row(
                    (
                        row.chembl_id,
                        row.mesh_id,
                        row.mesh_heading,
                        row.efo_id,
                        row.efo_term,
                        row.max_phase,
                        row.label_refs,
                        row.trial_refs,
                    )
                )
    connection.execute(
        "INSERT INTO chembl_state (version, released, downloaded_at, indications, molecules, names, "
        "error, error_at) VALUES (%s, %s, now(), %s, %s, %s, NULL, NULL) "
        "ON CONFLICT (singleton) DO UPDATE SET version = excluded.version, "
        "released = excluded.released, downloaded_at = excluded.downloaded_at, "
        "indications = excluded.indications, molecules = excluded.molecules, "
        "names = excluded.names, error = NULL, error_at = NULL",
        (version, released, len(indications), len(molecules), len(names)),
    )


# The molecules that carry one of the names, as (identifier, main name), by identifier.
def molecules_named(connection: Connection, keys: Sequence[str]) -> list[tuple[str, str]]:
    rows = connection.execute(
        "SELECT DISTINCT m.chembl_id, m.pref_name FROM chembl_names n "
        "JOIN chembl_molecules m USING (chembl_id) WHERE n.name_key = ANY(%s) ORDER BY m.chembl_id",
        (list(keys),),
    ).fetchall()
    return [(str(chembl_id), str(pref_name)) for chembl_id, pref_name in rows]


# The diseases of the molecules, as (MeSH heading, EFO term, phase, label references).
def indications_of(
    connection: Connection, chembl_ids: Sequence[str]
) -> list[tuple[str, str, float, int]]:
    rows = connection.execute(
        "SELECT mesh_heading, efo_term, max_phase, label_refs FROM chembl_indications "
        "WHERE chembl_id = ANY(%s)",
        (list(chembl_ids),),
    ).fetchall()
    return [(str(mesh), str(efo), float(phase), int(labels)) for mesh, efo, phase, labels in rows]
