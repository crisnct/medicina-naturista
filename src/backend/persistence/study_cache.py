"""Postgres cache of the study check (migrations 067-069): the articles, and per AI model, medical
condition and natural product what each source's search found and what the report says about each
article. A cache failure is a miss, never an error: the check then asks the source or the model
again."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg_pool import ConnectionPool, PoolTimeout

from backend.core.contracts import StudyCacheState, StudySource
from backend.core.errors import ApplicationError
from backend.core.language import Language
from backend.core.texts import tr
from backend.integrations.europe_pmc import SearchHit
from backend.integrations.ncbi import PubMedArticle

logger = logging.getLogger("naturist.studies")

# The column of study_pairs that keeps each source's search.
_PAIR_COLUMNS: dict[StudySource, str] = {"europe_pmc": "pmcids", "pubmed": "pmids"}


# An article of either source, as the check reads it.
@dataclass(frozen=True)
class CachedArticle:
    # "" for a PubMed article that PubMed Central does not hold.
    pmcid: str
    title: str
    authors: str
    journal: str
    year: str
    abstract: str
    # None until the full text was read.
    body: str | None = None
    source_kind: str | None = None
    # Set when PubMed found the article.
    pmid: str = ""

    # One article found by both sources has one key.
    @property
    def key(self) -> str:
        return self.pmcid or f"PMID{self.pmid}"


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
            # An article both sources hold counts once.
            totals = connection.execute(
                "SELECT (SELECT count(*) FROM study_pairs), (SELECT count(*) FROM ("
                "SELECT pmcid FROM europe_pmc_articles UNION "
                "SELECT coalesce(pmcid, 'PMID' || pmid) FROM pubmed_articles) AS articles)"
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
                connection.execute("DELETE FROM pubmed_articles")
                return
            rows = connection.execute(
                "DELETE FROM study_pairs WHERE condition_id = %s RETURNING pmcids, pmids",
                (condition_id,),
            ).fetchall()
            pmids = sorted({pmid for row in rows for pmid in row[1] or ()})
            removed = connection.execute(
                "DELETE FROM pubmed_articles a WHERE a.pmid = ANY(%s) AND NOT EXISTS "
                "(SELECT 1 FROM study_pairs p WHERE a.pmid = ANY(p.pmids)) RETURNING a.pmcid",
                (pmids,),
            ).fetchall()
            # A PubMed article's full text is stored under its PMCID, so it goes too.
            pmcids = {pmcid for row in rows for pmcid in row[0] or ()}
            pmcids.update(row[0] for row in removed if row[0])
            connection.execute(
                "DELETE FROM europe_pmc_articles a WHERE a.pmcid = ANY(%s) AND NOT EXISTS "
                "(SELECT 1 FROM study_pairs p WHERE a.pmcid = ANY(p.pmcids)) AND NOT EXISTS "
                "(SELECT 1 FROM pubmed_articles m WHERE m.pmcid = a.pmcid)",
                (sorted(pmcids),),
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

    # The IDs a source found under a key, or None when it was never asked.
    def pair(self, key: StudyKey, source: StudySource) -> list[str] | None:
        def read(connection: Any) -> list[str] | None:
            row = connection.execute(
                f"SELECT {_PAIR_COLUMNS[source]} FROM study_pairs "
                "WHERE model=%s AND condition_id=%s AND herb_id=%s",
                (key.model, key.condition_id, key.herb_id),
            ).fetchone()
            return None if row is None or row[0] is None else list(row[0])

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

    # Writes one source's search and leaves the other's.
    def save_pair(self, key: StudyKey, source: StudySource, ids: Sequence[str]) -> None:
        column = _PAIR_COLUMNS[source]
        self._run(
            lambda connection: connection.execute(
                f"INSERT INTO study_pairs (model, condition_id, herb_id, {column}) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (model, condition_id, herb_id) "
                f"DO UPDATE SET {column}=excluded.{column}, searched_at=now()",
                (key.model, key.condition_id, key.herb_id, list(ids)),
            ),
            None,
        )

    def save_pubmed_articles(self, articles: Sequence[PubMedArticle]) -> None:
        def write(connection: Any) -> None:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO pubmed_articles "
                    "(pmid, pmcid, title, authors, journal, year, abstract) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (pmid) DO UPDATE SET "
                    "pmcid=excluded.pmcid, title=excluded.title, authors=excluded.authors, "
                    "journal=excluded.journal, year=excluded.year, abstract=excluded.abstract",
                    [
                        (a.pmid, a.pmcid or None, a.title, a.authors, a.journal, a.year, a.abstract)
                        for a in sorted(articles, key=lambda article: article.pmid)
                    ],
                )

        self._run(write, None)

    def pubmed_articles(self, pmids: Sequence[str]) -> dict[str, PubMedArticle]:
        def read(connection: Any) -> dict[str, PubMedArticle]:
            rows = connection.execute(
                "SELECT pmid, coalesce(pmcid, ''), title, authors, journal, year, abstract "
                "FROM pubmed_articles WHERE pmid = ANY(%s)",
                (list(pmids),),
            ).fetchall()
            return {row[0]: PubMedArticle(*row) for row in rows}

        return self._run(read, {})

    def articles(self, pmcids: Sequence[str]) -> dict[str, CachedArticle]:
        def read(connection: Any) -> dict[str, CachedArticle]:
            rows = connection.execute(
                "SELECT pmcid, title, authors, journal, year, abstract, body, source_kind "
                "FROM europe_pmc_articles WHERE pmcid = ANY(%s)",
                (list(pmcids),),
            ).fetchall()
            return {row[0]: CachedArticle(*row) for row in rows}

        return self._run(read, {})

    # Keeps the text read for an article; one that only PubMed found gets its row here.
    def save_text(self, article: CachedArticle, body: str, source_kind: str) -> None:
        self._run(
            lambda connection: connection.execute(
                "INSERT INTO europe_pmc_articles "
                "(pmcid, title, authors, journal, year, abstract, body, source_kind) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (pmcid) DO UPDATE SET "
                "body=excluded.body, source_kind=excluded.source_kind, fetched_at=now()",
                (
                    article.pmcid,
                    article.title,
                    article.authors,
                    article.journal,
                    article.year,
                    article.abstract,
                    body,
                    source_kind,
                ),
            ),
            None,
        )

    # The stored findings under a key in one language, by article.
    def findings(self, key: StudyKey, language: str) -> dict[str, CachedVerdict]:
        def read(connection: Any) -> dict[str, CachedVerdict]:
            rows = connection.execute(
                "SELECT article_id, support_percent, relevant, summary, from_abstract "
                "FROM study_findings "
                "WHERE model=%s AND condition_id=%s AND herb_id=%s AND language=%s",
                (key.model, key.condition_id, key.herb_id, language),
            ).fetchall()
            return {row[0]: CachedVerdict(*row[1:]) for row in rows}

        return self._run(read, {})

    def save_finding(
        self, key: StudyKey, language: str, article_id: str, verdict: CachedVerdict
    ) -> None:
        self._run(
            lambda connection: connection.execute(
                "INSERT INTO study_findings (model, condition_id, herb_id, language, article_id, "
                "support_percent, relevant, summary, from_abstract) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (model, condition_id, herb_id, language, article_id) DO NOTHING",
                (
                    key.model,
                    key.condition_id,
                    key.herb_id,
                    language,
                    article_id,
                    verdict.support_percent,
                    verdict.relevant,
                    verdict.summary,
                    verdict.from_abstract,
                ),
            ),
            None,
        )
