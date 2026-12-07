"""SQL of the search formula evaluation (migration 059 and the tables of 046): the host's build reads
the reports' citation logs and writes its runs; the learning window reads the newest run."""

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
SELECT e.report_id, f.score, f.comment_categories,
       e.p1, e.p2, e.l_rank, e.v_rank, e.q_rank, e.sent, e.cited
FROM report_evidence_log e
LEFT JOIN report_feedback f USING (report_id)
ORDER BY e.report_id, e.text_sha256
"""
# The newest finished evaluation, the run in progress (if any) and the reports rated now: three
# small statements read in one short transaction by the learning window.
_READY_SQL = (
    "SELECT finished_utc, counters, extract(epoch FROM finished_utc - started_utc) "
    "FROM search_formula_runs WHERE status = 'ready' ORDER BY run_id DESC LIMIT 1"
)
_RUNNING_SQL = (
    "SELECT phase, units_done, units_total, (counters->>'seconds_per_unit')::float8 "
    "FROM search_formula_runs WHERE status = 'running' ORDER BY run_id DESC LIMIT 1"
)
_RATED_SQL = "SELECT count(*) FROM report_feedback"


def _rank(value: object) -> float:
    return math.inf if value is None else float(value)  # type: ignore[arg-type]


# The learning window's view of the evaluation. A schema without migration 059 is no failure: the
# row then reads "not evaluated" and the levels' state stays available.
def read_formula_snapshot(connection: psycopg.Connection[Any]) -> FormulaSnapshot | None:
    try:
        with connection.transaction():
            ready = connection.execute(_READY_SQL).fetchone()
            running = connection.execute(_RUNNING_SQL).fetchone()
            rated = connection.execute(_RATED_SQL).fetchone()
    except psycopg.errors.UndefinedTable:
        return None
    counters = dict(ready[1]) if ready is not None else {}
    return FormulaSnapshot(
        evaluated_utc=ready[0] if ready is not None else None,
        outcome=str(counters["outcome"]) if "outcome" in counters else None,
        reports_at_evaluation=(
            int(counters["reports_rated"]) if "reports_rated" in counters else None
        ),
        duration_seconds=(
            round(float(ready[2])) if ready is not None and ready[2] is not None else None
        ),
        reports_rated=int(rated[0]) if rated is not None else 0,
        phase=str(running[0]) if running is not None and running[0] else None,
        units_done=int(running[1]) if running is not None else 0,
        units_total=int(running[2]) if running is not None and running[2] is not None else None,
        seconds_per_unit=float(running[3]) if running is not None and running[3] else None,
    )


class SearchFormulaRepository:
    def __init__(self, database_url: str) -> None:
        self._connection = psycopg.connect(database_url, autocommit=True)

    def close(self) -> None:
        self._connection.close()

    # A message for the admin's chat; the evaluation never fails because one could not be written.
    def notify(self, kind: str, params: Mapping[str, Any], dedup_key: str | None = None) -> None:
        validated_params(kind, params)
        add_notice(self._connection, kind, params, dedup_key)

    # The ratings' comments no category was given to yet (a new rating clears them), as (report,
    # comment); an empty comment has none to give and is closed with no category.
    def pending_comments(self) -> list[tuple[int, str]]:
        rows = self._connection.execute(
            "SELECT report_id, comment FROM report_feedback "
            "WHERE comment_categories IS NULL ORDER BY report_id"
        ).fetchall()
        return [(int(report_id), str(comment)) for report_id, comment in rows]

    # The ratings stored now, the figure the window compares with the one of the last evaluation.
    def rated_reports(self) -> int:
        row = self._connection.execute(_RATED_SQL).fetchone()
        return int(row[0]) if row else 0

    # Only when the comment is still the one that was read: a rating changed meanwhile is classified
    # at the next evaluation.
    def set_categories(self, report_id: int, comment: str, categories: Sequence[str]) -> None:
        self._connection.execute(
            "UPDATE report_feedback SET comment_categories = %s "
            "WHERE report_id = %s AND comment = %s AND comment_categories IS NULL",
            (list(categories), report_id, comment),
        )

    # The citation log of every report, as matrices of signals (P1, P2, L, V, Q; an absent rank is
    # infinite) with the flags the model got and cited, and the report's rating and categories.
    def report_logs(self) -> list[ReportLog]:
        grouped: dict[int, list[Sequence[Any]]] = {}
        for row in self._connection.execute(_LOGS_SQL):
            grouped.setdefault(int(row[0]), []).append(row)
        logs: list[ReportLog] = []
        for rows in grouped.values():
            signals = np.array(
                [
                    (
                        float(row[3] or 0),
                        float(row[4] or 0),
                        _rank(row[5]),
                        _rank(row[6]),
                        _rank(row[7]),
                    )
                    for row in rows
                ],
                dtype=np.float64,
            )
            logs.append(
                ReportLog(
                    signals,
                    np.array([bool(row[8]) for row in rows]),
                    np.array([bool(row[9]) for row in rows]),
                    int(rows[0][1]) if rows[0][1] is not None else None,
                    frozenset(rows[0][2] or ()),
                )
            )
        return logs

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
