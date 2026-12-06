"""The admin's messages table (migration 057): the build scripts write, the admin's chat reads."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from backend.core.admin_notices import AdminNotice, validated_params
from backend.core.errors import ApplicationError
from backend.core.texts import tr

_INSERT_SQL = (
    "INSERT INTO admin_notices (kind, params, dedup_key) VALUES (%s, %s, %s) "
    "ON CONFLICT (dedup_key) DO NOTHING"
)


# One message; the same dedup_key a second time is ignored. For the build scripts, which hold their
# own connection.
def add_notice(
    connection: psycopg.Connection[Any],
    kind: str,
    params: Mapping[str, Any],
    dedup_key: str | None = None,
) -> None:
    connection.execute(_INSERT_SQL, (kind, Jsonb(validated_params(kind, params)), dedup_key))


@dataclass(frozen=True)
class PostgresAdminNotices:
    pool: Callable[[], ConnectionPool]

    # The messages the admin's chat has not received yet, oldest first, marked delivered in the same
    # statement so two tabs never both show one.
    def take(self) -> list[AdminNotice]:
        try:
            with self.pool().connection(timeout=1.0) as connection, connection.transaction():
                connection.execute("SELECT set_config('statement_timeout', '2000', true)")
                rows = connection.execute(
                    "UPDATE admin_notices SET delivered_utc = now() "
                    "WHERE notice_id IN (SELECT notice_id FROM admin_notices "
                    "WHERE delivered_utc IS NULL ORDER BY notice_id LIMIT 20 FOR UPDATE SKIP LOCKED) "
                    "RETURNING notice_id, kind, params, created_utc"
                ).fetchall()
        except psycopg.Error as exc:
            raise ApplicationError(
                "ADMIN_NOTICES_UNAVAILABLE", tr("errors.admin_notices_unavailable"), 503
            ) from exc
        return [
            AdminNotice(int(notice_id), str(kind), params, created.isoformat())
            for notice_id, kind, params, created in sorted(rows, key=lambda row: row[0])
        ]

    def mark_read(self, notice_id: int) -> None:
        try:
            with self.pool().connection(timeout=1.0) as connection, connection.transaction():
                connection.execute("SELECT set_config('statement_timeout', '2000', true)")
                connection.execute(
                    "UPDATE admin_notices SET read_utc = coalesce(read_utc, now()), "
                    "delivered_utc = coalesce(delivered_utc, now()) WHERE notice_id = %s",
                    (notice_id,),
                )
        except psycopg.Error as exc:
            raise ApplicationError(
                "ADMIN_NOTICES_UNAVAILABLE", tr("errors.admin_notices_unavailable"), 503
            ) from exc
