"""Postgres cache of the study check (migrations 067-069, 113 and 114): the articles, clinical trials
and EMA documents, and per AI model, medical condition and natural product what each source found
and what the report says about each article. Nothing expires: the admin empties a source's cache. A
cache failure is a miss, never an error: the check then asks the source or the model again."""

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
from backend.integrations.clinical_trials import ClinicalTrial
from backend.integrations.ema import EMADocument, EMAEntry
from backend.integrations.europe_pmc import SearchHit
from backend.integrations.ncbi import PubMedArticle

logger = logging.getLogger("naturist.studies")

# The column of study_pairs that keeps each source's search.
_PAIR_COLUMNS: dict[StudySource, str] = {
    "europe_pmc": "pmcids",
    "pubmed": "pmids",
    "clinicaltrials": "nct_ids",
    "ema": "ema_ids",
}
# The table of each source's own articles. Europe PMC's also holds the full text of the PubMed
# articles that have a PMCID, and PubMed's the articles with a trial's results.
_ARTICLE_TABLES: dict[StudySource, str] = {
    "europe_pmc": "europe_pmc_articles",
    "pubmed": "pubmed_articles",
    "clinicaltrials": "clinical_trials",
    "ema": "ema_entries",
}
# What the admin's page counts as a source's articles. EMA's lists bring every entry at once, so
# only the documents read count: the monographs with their text and the medicines of some search.
_ARTICLE_COUNTS: dict[StudySource, str] = {
    **{source: f"SELECT count(*) FROM {table}" for source, table in _ARTICLE_TABLES.items()},
    "ema": "SELECT count(*) FROM ema_entries e WHERE e.body <> '' AND (e.kind = 'herbal' OR "
    "EXISTS (SELECT 1 FROM study_pairs p WHERE e.ema_id = ANY(p.ema_ids)))",
}
# True when a finding `f` of the search `p` is about an article this source listed. The key of a
# finding is the article's PMCID, or "PMID<n>" when it has none, or a trial's own NCT ID, or
# "EMA:<document>".
_REACHABLE: dict[StudySource, str] = {
    "europe_pmc": "f.article_id = ANY(coalesce(p.pmcids, '{}'))",
    "pubmed": "f.article_id IN (SELECT coalesce(a.pmcid, 'PMID' || a.pmid) "
    "FROM pubmed_articles a WHERE a.pmid = ANY(p.pmids))",
    "clinicaltrials": "(f.article_id = ANY(coalesce(p.nct_ids, '{}')) OR f.article_id IN "
    "(SELECT coalesce(a.pmcid, 'PMID' || a.pmid) FROM clinical_trials t "
    "JOIN pubmed_articles a ON a.pmid = ANY(t.result_pmids) WHERE t.nct_id = ANY(p.nct_ids)))",
    "ema": "(starts_with(f.article_id, 'EMA:') AND substr(f.article_id, 5) = "
    "ANY(coalesce(p.ema_ids, '{}')))",
}
# True when some search still lists a trial whose results the PubMed article `a` reports.
_TRIAL_LISTS = (
    "EXISTS (SELECT 1 FROM study_pairs p JOIN clinical_trials t ON t.nct_id = ANY(p.nct_ids) "
    "WHERE a.pmid = ANY(t.result_pmids))"
)


# An article of any source, as the check reads it: a trial with posted results is one too, and so
# is an EMA document.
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
    # The trial itself, or the trials whose results the article reports.
    nct_ids: tuple[str, ...] = ()
    # Set for an EMA document: its page.
    ema_id: str = ""

    # One article found by several sources has one key.
    @property
    def key(self) -> str:
        if self.pmcid:
            return self.pmcid
        if self.ema_id:
            return f"EMA:{self.ema_id}"
        return f"PMID{self.pmid}" if self.pmid else self.nct_ids[0]


@dataclass(frozen=True)
class CachedVerdict:
    support_percent: int
    relevant: bool
    summary: str
    # Judged from the abstract: the article has no Discussion or Conclusions section.
    from_abstract: bool = False
    # A monograph's indication: "well_established" or "traditional"; "" for anything else.
    use: str = ""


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

    # What one source's cache holds: the searches it answered (a NULL column means it was never
    # asked), its own articles and, per condition, the findings still reachable through it.
    def state(self, language: Language, source: StudySource) -> StudyCacheState:
        column, count = _PAIR_COLUMNS[source], _ARTICLE_COUNTS[source]

        def read(connection: Any) -> StudyCacheState:
            # Only the conditions this source holds something for. The column, the count and the
            # reachability test are constants of this module, never request text.
            rows = connection.execute(
                "SELECT c.id, CASE WHEN %s = 'en' THEN c.en ELSE c.name END AS shown, "
                "p.products, coalesce(f.findings, 0) FROM medical_conditions c "
                "JOIN (SELECT condition_id, count(DISTINCT herb_id) AS products "
                f"FROM study_pairs WHERE {column} IS NOT NULL GROUP BY condition_id) p "
                "ON p.condition_id = c.id "
                "LEFT JOIN (SELECT p.condition_id, count(*) AS findings FROM study_findings f "
                "JOIN study_pairs p ON p.model = f.model AND p.condition_id = f.condition_id "
                f"AND p.herb_id = f.herb_id WHERE p.{column} IS NOT NULL "
                f"AND {_REACHABLE[source]} GROUP BY p.condition_id) f ON f.condition_id = c.id "
                "ORDER BY shown, c.id",
                (language,),
            ).fetchall()
            totals = connection.execute(
                f"SELECT (SELECT count(*) FROM study_pairs WHERE {column} IS NOT NULL), ({count})"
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

    # Empties one source's cache, whole (None) or for one condition, and leaves the others'. A
    # search left without any source is deleted, and a finding goes when no remaining search
    # reaches its article. An article goes only when no search and no listed trial still needs it
    # (a whole clear of Europe PMC drops every full text).
    def clear(self, condition_id: int | None, source: StudySource) -> None:
        column = _PAIR_COLUMNS[source]
        scope = "" if condition_id is None else " AND condition_id = %s"
        params: tuple[int, ...] = () if condition_id is None else (condition_id,)

        def delete(connection: Any) -> None:
            earlier = connection.execute(
                f"SELECT {column} FROM study_pairs WHERE {column} IS NOT NULL{scope}", params
            ).fetchall()
            ids = sorted({article for row in earlier for article in row[0]})
            connection.execute(f"UPDATE study_pairs SET {column} = NULL WHERE TRUE{scope}", params)
            connection.execute(
                "DELETE FROM study_pairs WHERE pmcids IS NULL AND pmids IS NULL "
                f"AND nct_ids IS NULL AND ema_ids IS NULL{scope}",
                params,
            )
            connection.execute(
                "DELETE FROM study_findings f USING study_pairs p WHERE p.model = f.model "
                "AND p.condition_id = f.condition_id AND p.herb_id = f.herb_id"
                f"{scope.replace('condition_id', 'p.condition_id')} AND NOT "
                f"({' OR '.join(_REACHABLE.values())})",
                params,
            )
            whole = condition_id is None
            if source == "europe_pmc":
                self._drop_full_texts(connection, None if whole else ids)
            elif source == "pubmed":
                self._drop_pubmed_articles(connection, None if whole else ids)
            elif source == "clinicaltrials":
                self._drop_trials(connection, None if whole else ids)
            elif whole:
                # EMA's lists and monographs belong to no condition: only a whole clear drops
                # them.
                connection.execute("DELETE FROM ema_entries")

        self._admin(delete)
        logger.info("study_cache_cleared whole=%s source=%s", condition_id is None, source)

    # A PubMed article's full text sits under its PMCID: it stays while a PubMed search or a trial
    # still lists that article. None drops every one.
    def _drop_full_texts(self, connection: Any, pmcids: list[str] | None) -> None:
        if pmcids is None:
            connection.execute("DELETE FROM europe_pmc_articles")
            return
        connection.execute(
            "DELETE FROM europe_pmc_articles e WHERE e.pmcid = ANY(%s) AND NOT EXISTS "
            "(SELECT 1 FROM study_pairs p WHERE e.pmcid = ANY(p.pmcids)) AND NOT EXISTS "
            "(SELECT 1 FROM pubmed_articles a WHERE a.pmcid = e.pmcid AND (EXISTS "
            f"(SELECT 1 FROM study_pairs p WHERE a.pmid = ANY(p.pmids)) OR {_TRIAL_LISTS}))",
            (pmcids,),
        )

    # The PubMed articles (of `pmids`, or every one) that no PubMed search and no listed trial
    # needs; returns the PMCIDs of those removed.
    def _drop_pubmed_articles(self, connection: Any, pmids: list[str] | None) -> list[str]:
        only = "" if pmids is None else "a.pmid = ANY(%s) AND "
        rows = connection.execute(
            f"DELETE FROM pubmed_articles a WHERE {only}NOT EXISTS "
            f"(SELECT 1 FROM study_pairs p WHERE a.pmid = ANY(p.pmids)) AND NOT {_TRIAL_LISTS} "
            "RETURNING a.pmcid",
            () if pmids is None else (pmids,),
        ).fetchall()
        return [row[0] for row in rows if row[0]]

    # The trials no search lists any more, with the articles of their results that nothing else
    # needs.
    def _drop_trials(self, connection: Any, nct_ids: list[str] | None) -> None:
        only = "" if nct_ids is None else "t.nct_id = ANY(%s) AND "
        rows = connection.execute(
            f"DELETE FROM clinical_trials t WHERE {only}NOT EXISTS "
            "(SELECT 1 FROM study_pairs p WHERE t.nct_id = ANY(p.nct_ids)) RETURNING result_pmids",
            () if nct_ids is None else (nct_ids,),
        ).fetchall()
        pmids = sorted({pmid for row in rows for pmid in row[0]})
        pmcids = self._drop_pubmed_articles(connection, pmids)
        connection.execute(
            "DELETE FROM europe_pmc_articles e WHERE e.pmcid = ANY(%s) AND NOT EXISTS "
            "(SELECT 1 FROM study_pairs p WHERE e.pmcid = ANY(p.pmcids)) AND NOT EXISTS "
            "(SELECT 1 FROM pubmed_articles a WHERE a.pmcid = e.pmcid)",
            (pmcids,),
        )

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

    # The stored searches of many (condition ID, herb ID) pairs at once, for a page of hypotheses:
    # per pair the IDs of each source that was asked. A source never asked has no entry.
    def searches(
        self, model: str, pairs: Sequence[tuple[int, int]]
    ) -> dict[tuple[int, int], dict[StudySource, list[str]]]:
        columns = ", ".join(_PAIR_COLUMNS.values())

        def read(connection: Any) -> dict[tuple[int, int], dict[StudySource, list[str]]]:
            rows = connection.execute(
                f"SELECT condition_id, herb_id, {columns} FROM study_pairs WHERE model=%s AND "
                "(condition_id, herb_id) IN (SELECT * FROM unnest(%s::bigint[], %s::bigint[]))",
                (model, [pair[0] for pair in pairs], [pair[1] for pair in pairs]),
            ).fetchall()
            return {
                (row[0], row[1]): {
                    source: list(ids)
                    for source, ids in zip(_PAIR_COLUMNS, row[2:], strict=True)
                    if ids is not None
                }
                for row in rows
            }

        return self._run(read, {}) if pairs else {}

    # The findings of many (condition ID, herb ID) pairs in one language, per pair and article.
    def findings_of(
        self, model: str, pairs: Sequence[tuple[int, int]], language: str
    ) -> dict[tuple[int, int], dict[str, CachedVerdict]]:
        def read(connection: Any) -> dict[tuple[int, int], dict[str, CachedVerdict]]:
            rows = connection.execute(
                "SELECT condition_id, herb_id, article_id, support_percent, relevant, summary, "
                "from_abstract, coalesce(ema_use, '') FROM study_findings "
                "WHERE model=%s AND language=%s AND (condition_id, herb_id) IN "
                "(SELECT * FROM unnest(%s::bigint[], %s::bigint[]))",
                (model, language, [pair[0] for pair in pairs], [pair[1] for pair in pairs]),
            ).fetchall()
            found: dict[tuple[int, int], dict[str, CachedVerdict]] = {}
            for condition_id, herb_id, article_id, *verdict in rows:
                found.setdefault((condition_id, herb_id), {})[article_id] = CachedVerdict(*verdict)
            return found

        return self._run(read, {}) if pairs else {}

    # The trials read just now replace the stored ones; a trial the registry changed loses its
    # verdicts, so that it is judged again.
    def save_trials(self, trials: Sequence[ClinicalTrial]) -> None:
        if not trials:
            return
        ordered = sorted(trials, key=lambda trial: trial.nct_id)

        def write(connection: Any) -> None:
            stored = dict(
                connection.execute(
                    "SELECT nct_id, last_update FROM clinical_trials WHERE nct_id = ANY(%s) "
                    "ORDER BY nct_id FOR UPDATE",
                    ([trial.nct_id for trial in ordered],),
                ).fetchall()
            )
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO clinical_trials "
                    "(nct_id, title, sponsor, year, body, result_pmids, last_update) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (nct_id) DO UPDATE SET "
                    "title=excluded.title, sponsor=excluded.sponsor, year=excluded.year, "
                    "body=excluded.body, result_pmids=excluded.result_pmids, "
                    "last_update=excluded.last_update, fetched_at=now()",
                    [
                        (
                            t.nct_id,
                            t.title,
                            t.sponsor,
                            t.year,
                            t.body,
                            list(t.result_pmids),
                            t.last_update,
                        )
                        for t in ordered
                    ],
                )
            changed = [
                t.nct_id
                for t in ordered
                if t.nct_id in stored and stored[t.nct_id] != t.last_update
            ]
            if changed:
                connection.execute(
                    "DELETE FROM study_findings WHERE article_id = ANY(%s)", (changed,)
                )

        self._run(write, None)

    def trials(self, nct_ids: Sequence[str]) -> dict[str, ClinicalTrial]:
        def read(connection: Any) -> dict[str, ClinicalTrial]:
            rows = connection.execute(
                "SELECT nct_id, title, sponsor, year, body, result_pmids, last_update "
                "FROM clinical_trials WHERE nct_id = ANY(%s)",
                (list(nct_ids),),
            ).fetchall()
            return {
                nct_id: ClinicalTrial(nct_id, title, sponsor, year, body, tuple(pmids), updated)
                for nct_id, title, sponsor, year, body, pmids, updated in rows
            }

        return self._run(read, {})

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

    # Writes one source's search and leaves the others'. A trial the registry no longer lists
    # under the key loses the key's verdicts.
    def save_pair(self, key: StudyKey, source: StudySource, ids: Sequence[str]) -> None:
        column = _PAIR_COLUMNS[source]

        def write(connection: Any) -> None:
            connection.execute(
                f"INSERT INTO study_pairs (model, condition_id, herb_id, {column}) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (model, condition_id, herb_id) "
                f"DO UPDATE SET {column}=excluded.{column}, searched_at=now()",
                (key.model, key.condition_id, key.herb_id, list(ids)),
            )
            if source == "clinicaltrials":
                connection.execute(
                    "DELETE FROM study_findings WHERE model=%s AND condition_id=%s "
                    "AND herb_id=%s AND starts_with(article_id, 'NCT') "
                    "AND NOT article_id = ANY(%s)",
                    (key.model, key.condition_id, key.herb_id, list(ids)),
                )

        self._run(write, None)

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

    # EMA's entries: every one, or those asked for.
    def ema_entries(self, ema_ids: Sequence[str] | None = None) -> list[EMAEntry]:
        where = "" if ema_ids is None else " WHERE ema_id = ANY(%s)"

        def read(connection: Any) -> list[EMAEntry]:
            rows = connection.execute(
                "SELECT ema_id, kind, name, english_name, substance, combination, outcome, "
                f"title, reference, body FROM ema_entries{where} ORDER BY ema_id",
                () if ema_ids is None else (list(ema_ids),),
            ).fetchall()
            return [EMAEntry(*row) for row in rows]

        return self._run(read, [])

    # The lists as downloaded; an entry already stored keeps what was read for it.
    def save_ema_entries(self, entries: Sequence[EMAEntry]) -> None:
        def write(connection: Any) -> None:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO ema_entries (ema_id, kind, name, english_name, substance, "
                    "combination, outcome, body) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (ema_id) DO NOTHING",
                    [
                        (
                            e.ema_id,
                            e.kind,
                            e.name,
                            e.english_name,
                            e.substance,
                            e.combination,
                            e.outcome,
                            e.body,
                        )
                        for e in sorted(entries, key=lambda entry: entry.ema_id)
                    ],
                )

        self._run(write, None)

    # None: the plant's page holds no final monograph, and it is not asked again.
    def save_ema_document(self, ema_id: str, document: EMADocument | None) -> None:
        self._run(
            lambda connection: connection.execute(
                "UPDATE ema_entries SET title=%s, reference=%s, body=%s, fetched_at=now() "
                "WHERE ema_id=%s",
                (
                    document.title if document else "",
                    document.reference if document else "",
                    document.text if document else "",
                    ema_id,
                ),
            ),
            None,
        )

    # The stored findings under a key in one language, by article.
    def findings(self, key: StudyKey, language: str) -> dict[str, CachedVerdict]:
        def read(connection: Any) -> dict[str, CachedVerdict]:
            rows = connection.execute(
                "SELECT article_id, support_percent, relevant, summary, from_abstract, "
                "coalesce(ema_use, '') FROM study_findings "
                "WHERE model=%s AND condition_id=%s AND herb_id=%s AND language=%s",
                (key.model, key.condition_id, key.herb_id, language),
            ).fetchall()
            return {row[0]: CachedVerdict(*row[1:]) for row in rows}

        return self._run(read, {})

    # The second check's verdict on an article of a hypothesis. A finding hangs on a search of its
    # model and the second model makes none, so its pair gets a row without any source's list: a
    # clear of the cache drops that row, and these verdicts with it.
    def save_confirmation(
        self, key: StudyKey, language: str, article_id: str, verdict: CachedVerdict
    ) -> None:
        self._run(
            lambda connection: connection.execute(
                "INSERT INTO study_pairs (model, condition_id, herb_id) VALUES (%s, %s, %s) "
                "ON CONFLICT (model, condition_id, herb_id) DO NOTHING",
                (key.model, key.condition_id, key.herb_id),
            ),
            None,
        )
        self.save_finding(key, language, article_id, verdict)

    def save_finding(
        self, key: StudyKey, language: str, article_id: str, verdict: CachedVerdict
    ) -> None:
        self._run(
            lambda connection: connection.execute(
                "INSERT INTO study_findings (model, condition_id, herb_id, language, article_id, "
                "support_percent, relevant, summary, from_abstract, ema_use) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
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
                    verdict.use or None,
                ),
            ),
            None,
        )
