"""SQL of the search formula evaluation (migration 059 and the citation log of 046): the host's build
reads the reports' citation logs and writes its runs; the learning window reads the newest run."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
import psycopg
from psycopg.types.json import Jsonb

from backend.ai.search_formula_learning import ReportLog
from backend.core.admin_notices import validated_params
from backend.core.learning import FormulaSnapshot
from backend.persistence.admin_notices import add_notice

_LOGS_SQL = """
SELECT report_id, p1, p2, l_rank, v_rank, q_rank, sent, cited
FROM report_evidence_log
ORDER BY report_id, text_sha256
"""
# The newest finished evaluation and the run in progress (if any): two small statements read in one
# short transaction by the learning window.
_READY_SQL = (
    "SELECT finished_utc, counters, extract(epoch FROM finished_utc - started_utc) "
    "FROM search_formula_runs WHERE status = 'ready' ORDER BY run_id DESC LIMIT 1"
)
_RUNNING_SQL = (
    "SELECT phase, units_done, units_total, (counters->>'seconds_per_unit')::float8 "
    "FROM search_formula_runs WHERE status = 'running' ORDER BY run_id DESC LIMIT 1"
)
# What the newest finished evaluation on all the queries proposed (nothing when it found no better
# formula), with its K. An evaluation on part of them is a probe (counters.dataset_size): it never
# proposes, and the proposals such runs wrote before 2026-12-10 are not shown either.
_PROPOSED_SQL = (
    "SELECT counters->>'proposed_formula', counters->'proposed_k' FROM search_formula_runs "
    "WHERE status = 'ready' AND counters->>'dataset_size' IS NULL "
    "ORDER BY run_id DESC LIMIT 1"
)
# The newest run that is not running: when the admin stopped it, the window shows the evaluation as
# stopped, with the queries it kept and the dataset size a start must keep to continue it.
_LAST_SQL = (
    "SELECT status, counters->'dataset_size', "
    "jsonb_array_length(counters->'collection'->'queries'), units_total, error "
    "FROM search_formula_runs WHERE status <> 'running' ORDER BY run_id DESC LIMIT 1"
)
_COLLECTION_SQL = (
    "SELECT status, counters->'collection' FROM search_formula_runs "
    "WHERE status <> 'running' ORDER BY run_id DESC LIMIT 1"
)


def _rank(value: object) -> float:
    return math.inf if value is None else float(value)  # type: ignore[arg-type]


# The learning window's view of the evaluation. A schema without migration 059 is no failure: the
# row then reads "not evaluated" and the levels' state stays available.
def read_formula_snapshot(connection: psycopg.Connection[Any]) -> FormulaSnapshot | None:
    try:
        with connection.transaction():
            ready = connection.execute(_READY_SQL).fetchone()
            running = connection.execute(_RUNNING_SQL).fetchone()
            proposed = connection.execute(_PROPOSED_SQL).fetchone()
            last = connection.execute(_LAST_SQL).fetchone()
    except psycopg.errors.UndefinedTable:
        return None
    counters = dict(ready[1]) if ready is not None else {}
    stopped = last is not None and last[0] == "stopped"
    return FormulaSnapshot(
        evaluated_utc=ready[0] if ready is not None else None,
        outcome=str(counters["outcome"]) if "outcome" in counters else None,
        duration_seconds=(
            round(float(ready[2])) if ready is not None and ready[2] is not None else None
        ),
        phase=str(running[0]) if running is not None and running[0] else None,
        units_done=int(running[1]) if running is not None else 0,
        units_total=int(running[2]) if running is not None and running[2] is not None else None,
        seconds_per_unit=float(running[3]) if running is not None and running[3] else None,
        queries=_count(counters.get("queries")),
        dataset_size=_count(counters.get("dataset_size")),
        dataset_total=_count(counters.get("dataset_total")),
        proposed_formula=(
            str(proposed[0]) if proposed is not None and proposed[0] is not None else None
        ),
        proposed_k=_count(proposed[1]) if proposed is not None else None,
        stopped=stopped,
        stopped_size=_count(last[1]) if stopped and last is not None else None,
        stopped_done=int(last[2] or 0) if stopped and last is not None else None,
        stopped_total=_count(last[3]) if stopped and last is not None else None,
        error=dict(last[4]) if last is not None and last[0] == "failed" and last[4] else None,
    )


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


class SearchFormulaRepository:
    def __init__(self, database_url: str) -> None:
        self._connection = psycopg.connect(database_url, autocommit=True)

    def close(self) -> None:
        self._connection.close()

    # A message for the admin's chat; the evaluation never fails because one could not be written.
    def notify(self, kind: str, params: Mapping[str, Any], dedup_key: str | None = None) -> None:
        validated_params(kind, params)
        add_notice(self._connection, kind, params, dedup_key)

    # The citation log of every report, as matrices of signals (P1, P2, L, V, Q; an absent rank is
    # infinite) with the flags the model got and cited.
    def report_logs(self) -> list[ReportLog]:
        grouped: dict[int, list[Sequence[Any]]] = {}
        for row in self._connection.execute(_LOGS_SQL):
            grouped.setdefault(int(row[0]), []).append(row)
        logs: list[ReportLog] = []
        for rows in grouped.values():
            signals = np.array(
                [
                    (
                        float(row[1] or 0),
                        float(row[2] or 0),
                        _rank(row[3]),
                        _rank(row[4]),
                        _rank(row[5]),
                        # The reports' logs carry no dreams question rank (H): infinite, no
                        # contribution.
                        math.inf,
                    )
                    for row in rows
                ],
                dtype=np.float64,
            )
            logs.append(
                ReportLog(
                    signals,
                    np.array([bool(row[6]) for row in rows]),
                    np.array([bool(row[7]) for row in rows]),
                )
            )
        return logs

    # The queries the newest run kept when the admin stopped it, for the next start to continue.
    def stopped_collection(self) -> Mapping[str, Any] | None:
        row = self._connection.execute(_COLLECTION_SQL).fetchone()
        if row is None or row[0] != "stopped" or not isinstance(row[1], dict):
            return None
        return dict(row[1])

    # Runs left "running" by a process that died are closed first, so only the new one is running.
    def start_run(self) -> int:
        self._connection.execute(
            "UPDATE search_formula_runs SET status = 'stopped', finished_utc = now() "
            "WHERE status = 'running'"
        )
        row = self._connection.execute(
            "INSERT INTO search_formula_runs (status) VALUES ('running') RETURNING run_id"
        ).fetchone()
        assert row is not None
        return int(row[0])

    def update_run(
        self,
        run_id: int,
        phase: str,
        done: int,
        total: int | None,
        counters: Mapping[str, Any] | None = None,
    ) -> None:
        self._connection.execute(
            "UPDATE search_formula_runs SET phase = %s, units_done = %s, units_total = %s, "
            "counters = counters || %s WHERE run_id = %s",
            (phase, done, total, Jsonb(dict(counters or {})), run_id),
        )

    def finish_run(self, run_id: int, status: str, counters: Mapping[str, Any]) -> None:
        self._connection.execute(
            "UPDATE search_formula_runs SET status = %s, finished_utc = now(), "
            "counters = counters || %s WHERE run_id = %s",
            (status, Jsonb(dict(counters)), run_id),
        )
