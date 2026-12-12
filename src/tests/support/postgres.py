"""Shared ephemeral Postgres fixture for tests that exercise the hybrid
index (scripts/build_hybrid_index.py, ai/search.py, ai/categories.py,
ai/retrieval.py). One container is meant to be started per test module
(setUpModule/tearDownModule) and reset between individual tests (reset()) —
starting a container per test is too slow to be practical."""

from __future__ import annotations

import os
from contextlib import nullcontext
from dataclasses import replace
from unittest import mock

from psycopg import sql
from testcontainers.postgres import PostgresContainer

from backend.ai import db as db_module
from backend.config import Settings
from scripts.migrate_database import migrate
from tests.support.conditions import conditions_from_rows, replace_catalog


class ExternalTestPostgres:
    """An explicitly supplied disposable test database; never read DATABASE_URL/.env."""

    def __init__(self, url: str):
        self.url = url

    def start(self):
        pass

    def stop(self):
        pass  # The test harness owns this disposable database/container.

    def get_connection_url(self):
        return self.url


class PostgresFixture:
    def __init__(self) -> None:
        self._container: PostgresContainer | ExternalTestPostgres | None = None
        self._patch: mock._patch | None = None
        self._embeddings: mock._patch | None = None

    # Start a ParadeDB (pgvector + pg_search) container and point backend.ai.db at it.
    def start(self) -> None:
        test_url = os.getenv("TEST_POSTGRES_URL")
        self._container = (
            ExternalTestPostgres(test_url)
            if test_url
            else PostgresContainer("paradedb/paradedb:0.26.6-pg16", driver=None)
        )
        self._container.start()
        # db_module._pool is a process-wide global. If anything already
        # called get_pool() with the real settings before this fixture ran
        # (e.g. importing backend.web.main, whose module-level
        # code builds a Retriever() against the real database), that pool is
        # already cached — patching `settings` alone would NOT stop it from
        # being reused, silently pointing every "isolated" test write at the
        # real production database. Force a fresh pool after patching.
        db_module.close_pool()
        self._patch = mock.patch.object(
            db_module,
            "settings",
            replace(Settings(), database_url=self._container.get_connection_url()),
        )
        self._patch.start()
        db_module.close_pool()
        # Every index build in these tests fakes the embeddings, so it must not start the real
        # vllm-embed container: loading its model takes about 100 s per build.
        self._embeddings = mock.patch("scripts.build_hybrid_index._embedding_runtime", nullcontext)
        self._embeddings.start()
        migrate(self._container.get_connection_url())
        self.reset()

    # Snapshot the final schema so tests never replay historical seeds against it.
    def snapshot_herbs(self) -> None:
        with db_module.get_pool().connection() as connection:
            self._herbs = connection.execute("SELECT * FROM herbs ORDER BY id").fetchall()
            self._aliases = connection.execute("SELECT * FROM herb_aliases ORDER BY id").fetchall()

    def restore_herbs(self) -> None:
        with db_module.get_pool().connection() as connection:
            connection.execute("TRUNCATE herbs RESTART IDENTITY CASCADE")
            for table, columns, rows in (
                ("herbs", "id,category,family,latin,ro,en,ranking", self._herbs),
                ("herb_aliases", "id,herb_id,name,kind", self._aliases),
            ):
                with connection.cursor() as cursor:
                    cursor.executemany(
                        sql.SQL("INSERT INTO {} ({}) OVERRIDING SYSTEM VALUE VALUES ({})").format(
                            sql.Identifier(table),
                            sql.SQL(columns),
                            sql.SQL(",").join(sql.Placeholder() for _ in columns.split(",")),
                        ),
                        rows,
                    )
                connection.execute(
                    sql.SQL(
                        "SELECT setval(pg_get_serial_sequence(%s,'id'), "
                        "COALESCE(max(id),1),count(*)>0) FROM {}"
                    ).format(sql.Identifier(table)),
                    (table,),
                )

    # Stop the container and undo the settings patch.
    def stop(self) -> None:
        db_module.close_pool()
        if self._embeddings is not None:
            self._embeddings.stop()
        if self._patch is not None:
            self._patch.stop()
        if self._container is not None:
            self._container.stop()

    # Empty every table between tests without tearing down the container.
    def reset(self) -> None:
        with db_module.get_pool().connection() as connection:
            connection.execute(
                "TRUNCATE TABLE chunks, documents, sync_metadata, herb_positive_runs, "
                "herb_positive_cache, herb_positive_answers RESTART IDENTITY CASCADE"
            )
            replace_catalog(
                connection,
                conditions_from_rows("Zorbita,zorbitoza,zorbit disease\nVertigo,ameteala\n"),
            )
            connection.commit()
