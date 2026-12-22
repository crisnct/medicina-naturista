"""The download of ChEMBL's indications, started from the Administration page (plan 2026-12-22-indicatii-
chembl-detalii-substanta.md).

It runs on a thread of the web process, not in the learning pool: it needs no GPU and no build, and it
writes only its own tables. One at a time, by a database lock that leaves with the process; the new data
replaces the old in one transaction at the end, so a failed or cut download leaves the old data.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg import Connection
from psycopg_pool import PoolTimeout

from backend.ai.chembl_indications import clean, mentioned_molecules
from backend.ai.chembl_repository import DOWNLOAD_LOCK, read_state, replace, save_error
from backend.core.contracts import ChemblProgress, ChemblState
from backend.core.errors import ApplicationError
from backend.core.texts import tr
from backend.integrations.chembl import ChemblClient, ChemblError

logger = logging.getLogger("naturist.chembl")

Report = Callable[[str, int, int], None]


def _checkpoint() -> None:
    """Nothing abandons a download: there is no stop button (A15)."""


# Reads ChEMBL and writes what it holds; "current" when the stored version is ChEMBL's and the last
# attempt did not fail, so nothing is downloaded.
def download(connection: Connection, client: ChemblClient, report: Report) -> str:
    version, released = client.version(_checkpoint)
    state = read_state(connection)
    if state.version == version and state.error is None:
        return "current"
    rows = client.indications(_checkpoint, lambda done, total: report("indications", done, total))
    records = client.molecules(
        sorted(mentioned_molecules(rows)),
        _checkpoint,
        lambda done, total: report("molecules", done, total),
    )
    report("saving", 0, 0)
    data = clean(rows, records)
    with connection.transaction():
        replace(connection, version, released, data.molecules, data.names, data.indications)
    logger.info(
        "chembl_downloaded version=%s indications=%s molecules=%s names=%s",
        version,
        len(data.indications),
        len(data.molecules),
        len(data.names),
    )
    return "downloaded"


class ChemblDownload:
    def __init__(
        self,
        database_url: str,
        pool: Callable[[], Any],
        client: Callable[[], ChemblClient] = ChemblClient,
    ) -> None:
        self._database_url = database_url
        self._pool = pool
        self._client = client
        # Also keeps a state read from holding the database lock while a start asks for it.
        self._guard = threading.Lock()
        self._progress: ChemblProgress | None = None
        # How the last download of this process ended.
        self._result: str | None = None

    def state(self) -> ChemblState:
        try:
            with self._guard, self._pool().connection() as connection, connection.transaction():
                row = connection.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtext(%s))", (DOWNLOAD_LOCK,)
                ).fetchone()
                running = row is None or not row[0]
                state = read_state(connection)
        except (psycopg.Error, PoolTimeout) as error:
            logger.error("chembl_state_failed type=%s", type(error).__name__)
            raise ApplicationError(
                "CHEMBL_UNAVAILABLE", tr("errors.chembl_unavailable"), 503
            ) from (None)
        return {
            "version": state.version,
            "released": state.released,
            "downloadedAt": state.downloaded_at.isoformat() if state.downloaded_at else None,
            "indications": state.indications,
            "molecules": state.molecules,
            "names": state.names,
            "error": state.error,
            "errorAt": state.error_at.isoformat() if state.error_at else None,
            "running": running,
            "progress": self._progress if running else None,
            "result": None if running else self._result,
        }

    # Starts the download and answers at once.
    def start(self) -> ChemblState:
        connection = None
        try:
            with self._guard:
                connection = psycopg.connect(self._database_url, autocommit=True)
                row = connection.execute(
                    "SELECT pg_try_advisory_lock(hashtext(%s))", (DOWNLOAD_LOCK,)
                ).fetchone()
                if row is None or not row[0]:
                    raise ApplicationError(
                        "CHEMBL_DOWNLOAD_RUNNING", tr("errors.chembl_running"), 409
                    )
                self._progress = None
                self._result = None
                threading.Thread(
                    target=self._run, args=(connection,), name="chembl-download", daemon=True
                ).start()
                # The thread owns the connection, and with it the lock.
                connection = None
        except psycopg.Error as error:
            logger.error("chembl_start_failed type=%s", type(error).__name__)
            raise ApplicationError(
                "CHEMBL_UNAVAILABLE", tr("errors.chembl_unavailable"), 503
            ) from (None)
        finally:
            if connection is not None:
                connection.close()
        return self.state()

    def _report(self, phase: str, done: int, total: int) -> None:
        self._progress = {"phase": phase, "done": done, "total": total}

    def _run(self, connection: Connection) -> None:
        client = None
        try:
            client = self._client()
            self._result = download(connection, client, self._report)
        except Exception as error:
            # The admin sees the code; nothing of a request is in it.
            code = str(error) if isinstance(error, ChemblError | ValueError) else ""
            code = code or type(error).__name__
            logger.error("chembl_download_failed type=%s code=%s", type(error).__name__, code)
            self._result = "failed"
            try:
                save_error(connection, code[:200])
            except psycopg.Error as failure:
                logger.error("chembl_error_not_saved type=%s", type(failure).__name__)
        finally:
            self._progress = None
            if client is not None:
                client.close()
            connection.close()
