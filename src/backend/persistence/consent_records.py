"""The proof of the consents given on the consent screen (migration 089, plan 2026-12-13 G3)."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
from psycopg_pool import ConnectionPool

from backend.core.errors import ApplicationError
from backend.core.texts import tr

# Kept as long as the privacy policy says, then deleted when a new consent is written.
RETENTION = "3 years"


def _unavailable() -> ApplicationError:
    return ApplicationError("CONSENT_UNAVAILABLE", tr("errors.consent_unavailable"), 503)


@dataclass(frozen=True)
class PostgresConsentRecords:
    pool: Callable[[], ConnectionPool]

    # A new row for a consent the person has just given; its random identifier is shown to them.
    def add(self, version: str, language: str) -> str:
        consent_id = secrets.token_hex(8)
        try:
            with self.pool().connection(timeout=2.0) as connection, connection.transaction():
                connection.execute("SELECT set_config('statement_timeout', '2000', true)")
                connection.execute(
                    "DELETE FROM consent_records WHERE accepted_at < CURRENT_TIMESTAMP - %s::interval",
                    (RETENTION,),
                )
                connection.execute(
                    "INSERT INTO consent_records (consent_id, consent_version, language, "
                    "terms_accepted, health_data_accepted, adult_confirmed) "
                    "VALUES (%s, %s, %s, true, true, true)",
                    (consent_id, version, language),
                )
        except psycopg.Error as exc:
            raise _unavailable() from exc
        return consent_id

    # Whether a consent this browser kept was recorded for the given terms version.
    def exists(self, consent_id: str, version: str) -> bool:
        try:
            with self.pool().connection(timeout=2.0) as connection:
                row = connection.execute(
                    "SELECT 1 FROM consent_records WHERE consent_id = %s AND consent_version = %s",
                    (consent_id, version),
                ).fetchone()
        except psycopg.Error as exc:
            raise _unavailable() from exc
        return row is not None
