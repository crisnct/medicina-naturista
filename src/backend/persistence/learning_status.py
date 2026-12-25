"""Read-only snapshot of the multilevel knowledge runs for the learning control, in one short
transaction; it never writes and never waits for the index or build locks."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal

import psycopg
from psycopg_pool import ConnectionPool

from backend.ai import index_constants
from backend.ai.herb_positive_repository import published_drift
from backend.ai.herb_repository import HerbCatalogUnavailable, read_herbs
from backend.ai.herb_substance_repository import sources_hash
from backend.ai.herb_substances import catalog_hash
from backend.ai.index_state import INDEX_LOCK
from backend.ai.knowledge_microbes import catalog_hash as microbe_catalog_hash
from backend.ai.knowledge_microbes import read_microbe_entries
from backend.ai.knowledge_repository import (
    INDEX_CHANGES_SQL,
    KNOWLEDGE_LOCK,
    RUN_COLUMNS,
    run_from_row,
)
from backend.ai.search_formula_repository import read_formula_snapshot
from backend.core.errors import ApplicationError
from backend.core.language import RANKING_LANGUAGE, language_scope
from backend.core.learning import (
    FACTS_LEVEL,
    LEVEL_ORDER,
    IndexChanges,
    LearningSnapshot,
    Level,
    dataset_size,
    stored_level,
)
from backend.core.texts import tr

# Built once from constants: no value ever enters the statement text.
_LATEST_SQL = (
    "SELECT DISTINCT ON (language, level) "
    + RUN_COLUMNS
    + " FROM knowledge_runs WHERE NOT counters ? 'sample' "
    "ORDER BY language, level, created_utc DESC, run_id DESC"
)
_ACTIVE_SQL = "SELECT " + RUN_COLUMNS + " FROM knowledge_runs WHERE is_active"
# A bigint advisory key shows in pg_locks as its high (classid) and low (objid) halves.
_BUILD_LOCK_SQL = (
    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
    "AND classid::bigint = %s AND objid::bigint = %s AND objsubid = 1)"
)
_SPEED_SQL = (
    "SELECT (counters->>'seconds_per_unit')::float8 FROM knowledge_runs "
    "WHERE level = %s AND model = %s AND status = 'ready' AND counters ? 'seconds_per_unit' "
    "ORDER BY finished_utc DESC NULLS LAST LIMIT 1"
)


@dataclass(frozen=True)
class PostgresLearningSnapshot:
    pool: Callable[[], ConnectionPool]
    # The configured model of each level, for the speed of its previous run.
    models: Mapping[Level, str]

    # Any database failure, a schema without migration 047 included, is one "unavailable" for the
    # admin; the log has its type.
    def __call__(self) -> LearningSnapshot:
        try:
            return self._read()
        except psycopg.Error as exc:
            raise ApplicationError(
                "KNOWLEDGE_STATE_UNAVAILABLE", tr("errors.knowledge_state_unavailable"), 503
            ) from exc

    def _read(self) -> LearningSnapshot:
        with self.pool().connection(timeout=1.0) as connection, connection.transaction():
            connection.execute("SELECT set_config('statement_timeout', '3000', true)")
            shared = connection.execute(
                "SELECT pg_try_advisory_xact_lock_shared(%s)", (INDEX_LOCK,)
            ).fetchone()
            held = connection.execute(
                _BUILD_LOCK_SQL, (KNOWLEDGE_LOCK >> 32, KNOWLEDGE_LOCK & 0xFFFFFFFF)
            ).fetchone()
            latest = tuple(run_from_row(row) for row in connection.execute(_LATEST_SQL))
            active = tuple(run_from_row(row) for row in connection.execute(_ACTIVE_SQL))
            fragments = {
                str(language): int(count)
                for language, count in connection.execute(
                    "SELECT language, count(DISTINCT text_sha256) FROM chunks GROUP BY language"
                )
            }
            generation = connection.execute(
                "SELECT value FROM sync_metadata WHERE key = 'index_generation'"
            ).fetchone()
            incomplete = connection.execute(
                "SELECT EXISTS (SELECT 1 FROM sync_metadata WHERE key = %s)",
                (index_constants.PUBLICATION_MARKER_KEY,),
            ).fetchone()
            speeds: dict[Level, float] = {}
            for level in LEVEL_ORDER:
                row = connection.execute(_SPEED_SQL, (level, self.models[level])).fetchone()
                if row and row[0] and row[0] > 0:
                    speeds[level] = float(row[0])
            # Milliseconds: two sets of about 12,000 hashes per language.
            changes: dict[str, IndexChanges] = {}
            for run in active:
                if run.level == FACTS_LEVEL:
                    counts = connection.execute(
                        INDEX_CHANGES_SQL, {"language": run.language, "run_id": run.run_id}
                    ).fetchone()
                    if counts is not None:
                        new, removed, processed = (int(value) for value in counts)
                        # A run on part of the fragments left the others out on purpose: only
                        # the fragments that left the index count as changes (plan 2026-12-08).
                        if dataset_size(run.counters) is not None:
                            new = 0
                        changes[run.language] = IndexChanges(new, removed, processed)
            # A catalog the app refuses leaves the substances' prompt unknown, never the window closed.
            try:
                catalog: str | None = catalog_hash(read_herbs(connection), sources_hash(connection))
            except HerbCatalogUnavailable:
                catalog = None
            microbes = microbe_catalog_hash(read_microbe_entries(connection))
            # What the chat's reader of the rankings would refuse, from the catalogs alone.
            with language_scope(RANKING_LANGUAGE):
                drift = published_drift(connection)
            # Euro paid to the cloud model (migration 104), per level over all the runs and per
            # run; rows still without a rate add nothing yet.
            costs: dict[Level, Decimal] = {}
            run_costs: dict[int, Decimal] = {}
            for stored, run_id, total in connection.execute(
                "SELECT level, run_id, sum(cost_eur) FROM knowledge_cloud_costs "
                "GROUP BY level, run_id"
            ):
                paid = Decimal(total or 0)
                payer = stored_level(stored)
                costs[payer] = costs.get(payer, Decimal(0)) + paid
                run_costs[int(run_id)] = paid
        return LearningSnapshot(
            latest,
            active,
            fragments,
            str(generation[0]) if generation else None,
            not (shared and shared[0]),
            bool(held and held[0]),
            speeds,
            changes,
            read_formula_snapshot(connection),
            bool(incomplete and incomplete[0]),
            catalog,
            microbes,
            costs,
            run_costs,
            drift or frozenset(),
        )


@dataclass(frozen=True)
class PostgresIndexedSources:
    """The path and SHA-256 of every indexed document (ro/…, en/…), as the index stored them."""

    pool: Callable[[], ConnectionPool]

    def __call__(self) -> dict[str, str]:
        try:
            with self.pool().connection(timeout=1.0) as connection, connection.transaction():
                connection.execute("SELECT set_config('statement_timeout', '3000', true)")
                return {
                    str(path): str(digest)
                    for path, digest in connection.execute(
                        "SELECT relative_path, sha256 FROM documents"
                    )
                }
        except psycopg.Error as exc:
            raise ApplicationError(
                "KNOWLEDGE_STATE_UNAVAILABLE", tr("errors.knowledge_state_unavailable"), 503
            ) from exc
