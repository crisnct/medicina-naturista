"""Postgres cache of the study check (migrations 067, 068): the articles, and per AI model, medical
condition and natural product what the search found and what the report says about each article.
A cache failure is a miss, never an error: the check then asks Europe PMC or the model again."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg_pool import ConnectionPool, PoolTimeout

from backend.core.contracts import StudyCacheState
from backend.core.errors import ApplicationError
from backend.core.language import Language
from backend.core.texts import tr
from backend.integrations.europe_pmc import SearchHit

logger = logging.getLogger("naturist.studies")


@dataclass(frozen=True)
class CachedArticle:
    pmcid: str
    title: str
    authors: str
    journal: str
    year: str
    abstract: str
    # None until the full text was read.
    body: str | None = None
    source_kind: str | None = None


@dataclass(frozen=True)
class CachedVerdict:
    support_percent: int
    relevant: bool
    summary: str
    # Judged from the abstract: the article has no Discussion or Conclusions section.
    from_abstract: bool = False


# What the findings of the study check are stored under.
@dataclass(frozen=True)
class StudyKey:
    model: str
    condition_id: int
    herb_id: int


class PostgresStudyCache:
    def __init__(self, get_pool: Callable[[], ConnectionPool]) -> None:
        self.get_pool = get_pool

    # The admin's reads and deletions, unlike the report's, must say when they fail.
    def _admin(self, operation: Callable[[Any], Any]) -> Any:
        try:
            with self.get_pool().connection() as connection, connection.transaction():
                return operation(connection)
        except (psycopg.Error, PoolTimeout) as error:
            logger.error(
                "study_cache_admin_failed type=%s sqlstate=%s",
                type(error).__name__,
                getattr(error, "sqlstate", None),
            )
            raise ApplicationError(
                "STUDY_CACHE_UNAVAILABLE", tr("errors.study_cache_unavailable"), 503
            ) from None

    def state(self, language: Language) -> StudyCacheState:
        def read(connection: Any) -> StudyCacheState:
            # Only the conditions the cache holds something for.
            rows = connection.execute(
                "SELECT c.id, CASE WHEN %s = 'en' THEN c.en ELSE c.name END AS shown, "
                "p.products, coalesce(f.findings, 0) FROM medical_conditions c "
                "JOIN (SELECT condition_id, count(DISTINCT herb_id) AS products "
                "FROM study_pairs GROUP BY condition_id) p ON p.condition_id = c.id "
                "LEFT JOIN (SELECT condition_id, count(*) AS findings "
                "FROM study_findings GROUP BY condition_id) f ON f.condition_id = c.id "
                "ORDER BY shown, c.id",
                (language,),
            ).fetchall()
            totals = connection.execute(
                "SELECT (SELECT count(*) FROM study_pairs), "
                "(SELECT count(*) FROM europe_pmc_articles)"
            ).fetchone()
            return {
                "conditions": [
                    {"id": row[0], "name": row[1], "products": row[2], "findings": row[3]}
                    for row in rows
                ],
                "searches": totals[0],
                "articles": totals[1],
            }

        return self._admin(read)

    # Deleting a search takes its findings with it. For one condition, an article goes only when
    # no other search found it.
    def clear(self, condition_id: int | None) -> None:
        def delete(connection: Any) -> None:
            if condition_id is None:
                connection.execute("DELETE FROM study_pairs")
                connection.execute("DELETE FROM europe_pmc_articles")
                return
            rows = connection.execute(
                "DELETE FROM study_pairs WHERE condition_id = %s RETURNING pmcids",
                (condition_id,),
            ).fetchall()
            found = sorted({pmcid for row in rows for pmcid in row[0]})
            connection.execute(
                "DELETE FROM europe_pmc_articles a WHERE a.pmcid = ANY(%s) AND NOT EXISTS "
                "(SELECT 1 FROM study_pairs p WHERE a.pmcid = ANY(p.pmcids))",
                (found,),
            )

        self._admin(delete)
        logger.info("study_cache_cleared whole=%s", condition_id is None)

    def _run(self, operation: Callable[[Any], Any], default: Any) -> Any:
        try:
            with self.get_pool().connection() as connection, connection.transaction():
                return operation(connection)
        except (psycopg.Error, PoolTimeout) as error:
            logger.warning(
                "study_cache_failed type=%s sqlstate=%s",
                type(error).__name__,
                getattr(error, "sqlstate", None),
            )
            return default

    # The articles found under a key, or None when it was never searched.
    def pair(self, key: StudyKey) -> list[str] | None:
        def read(connection: Any) -> list[str] | None:
            row = connection.execute(
                "SELECT pmcids FROM study_pairs WHERE model=%s AND condition_id=%s AND herb_id=%s",
                (key.model, key.condition_id, key.herb_id),
            ).fetchone()
            return None if row is None else list(row[0])

        return self._run(read, None)

    def save_articles(self, hits: Sequence[SearchHit]) -> None:
        def write(connection: Any) -> None:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO europe_pmc_articles "
                    "(pmcid, title, authors, journal, year, abstract) "
                    "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (pmcid) DO UPDATE SET "
                    "title=excluded.title, authors=excluded.authors, journal=excluded.journal, "
                    "year=excluded.year, abstract=excluded.abstract",
                    [
                        (h.pmcid, h.title, h.authors, h.journal, h.year, h.abstract)
                        for h in sorted(hits, key=lambda hit: hit.pmcid)
                    ],
                )

        self._run(write, None)

    def save_pair(self, key: StudyKey, pmcids: Sequence[str]) -> None:
        self._run(
            lambda connection: connection.execute(
                "INSERT INTO study_pairs (model, condition_id, herb_id, pmcids) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (model, condition_id, herb_id) "
                "DO UPDATE SET pmcids=excluded.pmcids, searched_at=now()",
                (key.model, key.condition_id, key.herb_id, list(pmcids)),
            ),
            None,
        )

    def articles(self, pmcids: Sequence[str]) -> dict[str, CachedArticle]:
        def read(connection: Any) -> dict[str, CachedArticle]:
            rows = connection.execute(
                "SELECT pmcid, title, authors, journal, year, abstract, body, source_kind "
                "FROM europe_pmc_articles WHERE pmcid = ANY(%s)",
                (list(pmcids),),
            ).fetchall()
            return {row[0]: CachedArticle(*row) for row in rows}

        return self._run(read, {})

    def save_text(self, pmcid: str, body: str, source_kind: str) -> None:
        self._run(
            lambda connection: connection.execute(
                "UPDATE europe_pmc_articles SET body=%s, source_kind=%s, fetched_at=now() "
                "WHERE pmcid=%s",
                (body, source_kind, pmcid),
            ),
            None,
        )

    # The stored findings under a key in one language, by article.
    def findings(self, key: StudyKey, language: str) -> dict[str, CachedVerdict]:
        def read(connection: Any) -> dict[str, CachedVerdict]:
            rows = connection.execute(
                "SELECT pmcid, support_percent, relevant, summary, from_abstract "
                "FROM study_findings "
                "WHERE model=%s AND condition_id=%s AND herb_id=%s AND language=%s",
                (key.model, key.condition_id, key.herb_id, language),
            ).fetchall()
            return {row[0]: CachedVerdict(*row[1:]) for row in rows}

        return self._run(read, {})

    def save_finding(
        self, key: StudyKey, language: str, pmcid: str, verdict: CachedVerdict
    ) -> None:
        self._run(
            lambda connection: connection.execute(
                "INSERT INTO study_findings (model, condition_id, herb_id, language, pmcid, "
                "support_percent, relevant, summary, from_abstract) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (model, condition_id, herb_id, language, pmcid) DO NOTHING",
                (
                    key.model,
                    key.condition_id,
                    key.herb_id,
                    language,
                    pmcid,
                    verdict.support_percent,
                    verdict.relevant,
                    verdict.summary,
                    verdict.from_abstract,
                ),
            ),
            None,
        )
