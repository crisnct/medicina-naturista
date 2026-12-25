"""The substances' storage (migration 095): the cache of the model's answers, the tables of a run
and the readers of the published run.

A run's rows and its model edges are written in one transaction and belong to its knowledge_runs
row, so they are published with it and leave with it. The cache is keyed by what the model saw and
holds only validated raw answers, never a merged or judged result.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from backend.ai import db
from backend.ai.cloud_cost import Usage
from backend.ai.duke_contents import SOURCE as DUKE_SOURCE
from backend.ai.duke_contents import DukeRow
from backend.ai.herb_repository import read_herbs
from backend.ai.herb_substances import (
    ACTIVITY_PROPERTIES,
    ProductResult,
    SubstanceResult,
    central_amount,
    covered,
)
from backend.ai.herbs import Herb
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import FACTS_LEVEL, SUBSTANCES_LEVEL, Level

# One cached answer: (cache key, kind, subject, sample, response).
CachedAnswer = tuple[str, str, str, int, dict[str, Any]]


# The published substances run; its one control row is Romanian and English reads it (A8).
def active_run(connection: Connection) -> int | None:
    row = connection.execute(
        "SELECT run_id FROM knowledge_runs WHERE is_active AND level = %s AND language = %s",
        (SUBSTANCES_LEVEL, RANKING_LANGUAGE),
    ).fetchone()
    return int(row[0]) if row else None


@dataclass(frozen=True)
class CompositionRow:
    """One substance of a product in the published run, with the activities it was given."""

    key: str
    name_en: str
    name_ro: str
    part: str
    percent_min: float
    percent_max: float
    activities: tuple[dict[str, Any], ...]
    # Where the amount comes from: model, or duke (Dr. Duke's databases).
    origin: str = "model"


# The activities a substance has, whatever the number of answers that gave them (the user,
# 2026-12-18: a run once asked twice keeps its counts, none of them is read).
def _given(activities: Any) -> tuple[dict[str, Any], ...]:
    return tuple(
        entry
        for entry in activities or ()
        if isinstance(entry, dict) and entry.get("activity") in ACTIVITY_PROPERTIES
    )


# SQL for "the substance has the activity" whatever the count of answers that gave it.
HAS_ACTIVITY = (
    "EXISTS (SELECT 1 FROM jsonb_array_elements(s.activities) a WHERE a->>'activity' = %s)"
)


# A product's substances, the largest central amount first; empty for a product without data.
def composition(connection: Connection, run_id: int, herb_id: int) -> list[CompositionRow]:
    rows = connection.execute(
        """
        SELECT s.name_en, s.name_ro, c.part, c.product_percent_min, c.product_percent_max,
               s.activities, c.substance_key, c.origin
        FROM herb_substance_contents c
        JOIN herb_substances s USING (run_id, substance_key)
        WHERE c.run_id = %s AND c.herb_id = %s
        """,
        (run_id, herb_id),
    ).fetchall()
    rows.sort(key=lambda row: (-central_amount(float(row[3]), float(row[4])), row[0]))
    return [
        CompositionRow(
            str(key),
            str(name_en),
            str(name_ro),
            str(part),
            float(low),
            float(high),
            _given(activities),
            str(origin),
        )
        for name_en, name_ro, part, low, high, activities, key, origin in rows
    ]


# The hash of the public archives the amounts come from (migration 117), empty while none is loaded; part
# of the substances' prompt hash, so a new archive outdates the level.
def sources_hash(connection: Connection) -> str:
    rows = connection.execute(
        "SELECT source, file_sha256 FROM source_files ORDER BY source"
    ).fetchall()
    return "|".join(f"{source}:{digest}" for source, digest in rows)


# Dr. Duke's rows by the genus and species of the plant; None while no archive is loaded.
def read_duke(connection: Connection) -> dict[str, list[DukeRow]] | None:
    if (
        connection.execute(
            "SELECT 1 FROM source_files WHERE source = %s", (DUKE_SOURCE,)
        ).fetchone()
        is None
    ):
        return None
    rows = connection.execute(
        """
        SELECT p.binomial, c.chem_key, c.name, c.part, c.basis, c.ppm_min, c.ppm_max
        FROM duke_contents c JOIN duke_plants p USING (fnf_num)
        """
    ).fetchall()
    found: dict[str, list[DukeRow]] = {}
    for plant, key, name, part, basis, low, high in rows:
        found.setdefault(str(plant), []).append(
            DukeRow(str(key), str(name), str(part), str(basis), float(low), float(high))
        )
    return found


# The reviewed plant of each essential-oil product (migration 117): its Romanian name -> the plant.
def read_oil_sources(connection: Connection) -> dict[str, str]:
    rows = connection.execute("SELECT herb_ro, binomial FROM essential_oil_sources").fetchall()
    return {str(name): str(plant) for name, plant in rows}


@dataclass(frozen=True)
class ActivityRow:
    """One substance of one product with the asked activity."""

    herb_id: int
    ro: str
    en: str
    latin: str
    category: str
    name_en: str
    name_ro: str
    part: str
    percent_min: float
    percent_max: float
    effects: tuple[dict[str, Any], ...]


# Every substance a product holds that has the activity, with its product; the caller scores and
# ranks.
def activity_rows(connection: Connection, run_id: int, activity: str) -> list[ActivityRow]:
    rows = connection.execute(
        f"""
        SELECT c.herb_id, h.ro, h.en, COALESCE(h.latin, ''), h.category, s.name_en, s.name_ro,
               c.part, c.product_percent_min, c.product_percent_max, s.activities
        FROM herb_substance_contents c
        JOIN herb_substances s USING (run_id, substance_key)
        JOIN herbs h ON h.id = c.herb_id
        WHERE c.run_id = %s AND {HAS_ACTIVITY}
        """,
        (run_id, activity),
    ).fetchall()
    found: list[ActivityRow] = []
    for (
        herb_id,
        ro,
        en,
        latin,
        category,
        name_en,
        name_ro,
        part,
        low,
        high,
        activities,
    ) in rows:
        entry = next(item for item in activities if item.get("activity") == activity)
        found.append(
            ActivityRow(
                int(herb_id),
                str(ro),
                str(en),
                str(latin),
                str(category),
                str(name_en),
                str(name_ro),
                str(part),
                float(low),
                float(high),
                tuple(entry.get("effects") or ()),
            )
        )
    return found


# The reviewed other names of the substances (migration 108): another name's key -> (the key of the
# kept substance, its English name).
def read_synonyms(connection: Connection) -> dict[str, tuple[str, str]]:
    rows = connection.execute(
        "SELECT name_key, substance_key, name_en FROM substance_synonyms"
    ).fetchall()
    return {str(name): (str(key), str(name_en)) for name, key, name_en in rows}


# The distinct substances of a run as (key, English name, Romanian name); the key is the normalized
# English name.
def substance_names(connection: Connection, run_id: int) -> list[tuple[str, str, str]]:
    rows = connection.execute(
        "SELECT substance_key, name_en, name_ro FROM herb_substances WHERE run_id = %s", (run_id,)
    ).fetchall()
    return [(str(key), str(name_en), str(name_ro)) for key, name_en, name_ro in rows]


# Every (substance key, English name, Romanian name, product id, activities, product category) the
# published run holds, whether one answer or both named the substance for the product; the caller
# counts the products per substance. The activities are the ones the substance was given, as stored.
def substance_products(
    connection: Connection, run_id: int
) -> list[tuple[str, str, str, int, tuple[str, ...], str]]:
    rows = connection.execute(
        """
        SELECT c.substance_key, s.name_en, s.name_ro, c.herb_id, s.activities, h.category
        FROM herb_substance_contents c
        JOIN herb_substances s USING (run_id, substance_key)
        JOIN herbs h ON h.id = c.herb_id
        WHERE c.run_id = %s
        """,
        (run_id,),
    ).fetchall()
    return [
        (
            str(key),
            str(name_en),
            str(name_ro),
            int(herb),
            tuple(str(entry["activity"]) for entry in _given(activities)),
            str(category),
        )
        for key, name_en, name_ro, herb, activities, category in rows
    ]


# Every product that holds one of the given substances (a product holds a substance once, in one
# part); the caller ranks. No activity is asked, so `effects` is empty.
def content_rows(
    connection: Connection, run_id: int, substance_keys: Sequence[str]
) -> list[ActivityRow]:
    rows = connection.execute(
        """
        SELECT c.herb_id, h.ro, h.en, COALESCE(h.latin, ''), h.category, s.name_en, s.name_ro,
               c.part, c.product_percent_min, c.product_percent_max
        FROM herb_substance_contents c
        JOIN herb_substances s USING (run_id, substance_key)
        JOIN herbs h ON h.id = c.herb_id
        WHERE c.run_id = %s AND c.substance_key = ANY(%s)
        """,
        (run_id, list(substance_keys)),
    ).fetchall()
    return [
        ActivityRow(
            int(herb_id),
            str(ro),
            str(en),
            str(latin),
            str(category),
            str(name_en),
            str(name_ro),
            str(part),
            float(low),
            float(high),
            (),
        )
        for herb_id, ro, en, latin, category, name_en, name_ro, part, low, high in rows
    ]


@dataclass(frozen=True)
class SubstanceSummary:
    """One distinct substance of a run: the activities it was given and how many products hold it."""

    key: str
    name_en: str
    name_ro: str
    activities: tuple[dict[str, Any], ...]
    products: int


# Every substance of a run with its product count, for the level's panel (filtered and paged by the
# caller: a run holds some two thousand).
def substance_summaries(connection: Connection, run_id: int) -> list[SubstanceSummary]:
    rows = connection.execute(
        """
        SELECT s.substance_key, s.name_en, s.name_ro, s.activities, count(c.herb_id)
        FROM herb_substances s
        LEFT JOIN herb_substance_contents c USING (run_id, substance_key)
        WHERE s.run_id = %s
        GROUP BY s.substance_key, s.name_en, s.name_ro, s.activities
        """,
        (run_id,),
    ).fetchall()
    return [
        SubstanceSummary(str(key), str(name_en), str(name_ro), _given(activities), int(products))
        for key, name_en, name_ro, activities, products in rows
    ]


# The products holding each of the given substances, as ActivityRow without effects; the caller
# orders them.
def products_of_substances(
    connection: Connection, run_id: int, substance_keys: Sequence[str]
) -> dict[str, list[ActivityRow]]:
    rows = connection.execute(
        """
        SELECT c.substance_key, c.herb_id, h.ro, h.en, COALESCE(h.latin, ''), h.category,
               s.name_en, s.name_ro, c.part, c.product_percent_min, c.product_percent_max
        FROM herb_substance_contents c
        JOIN herb_substances s USING (run_id, substance_key)
        JOIN herbs h ON h.id = c.herb_id
        WHERE c.run_id = %s AND c.substance_key = ANY(%s)
        """,
        (run_id, list(substance_keys)),
    ).fetchall()
    found: dict[str, list[ActivityRow]] = {}
    for key, herb_id, ro, en, latin, category, name_en, name_ro, part, low, high in rows:
        found.setdefault(str(key), []).append(
            ActivityRow(
                int(herb_id),
                str(ro),
                str(en),
                str(latin),
                str(category),
                str(name_en),
                str(name_ro),
                str(part),
                float(low),
                float(high),
                (),
            )
        )
    return found


# A run's figures: the products it asked about, those with at least one substance and the distinct
# substances.
def run_figures(connection: Connection, run_id: int) -> tuple[int, int, int]:
    row = connection.execute(
        """
        SELECT (SELECT count(*) FROM herb_substance_products WHERE run_id = %(run)s),
               (SELECT count(DISTINCT herb_id) FROM herb_substance_contents WHERE run_id = %(run)s),
               (SELECT count(*) FROM herb_substances WHERE run_id = %(run)s)
        """,
        {"run": run_id},
    ).fetchone()
    assert row is not None
    return int(row[0]), int(row[1]), int(row[2])


# How many substances of a run have each activity, given by one answer or both; the activities in
# their order.
def activity_counts(connection: Connection, run_id: int) -> dict[str, int]:
    counts: dict[str, int] = {}
    for activity in ACTIVITY_PROPERTIES:
        row = connection.execute(
            f"SELECT count(*) FROM herb_substances s WHERE s.run_id = %s AND {HAS_ACTIVITY}",
            (run_id, activity),
        ).fetchone()
        counts[activity] = int(row[0]) if row else 0
    return counts


# The products (their Romanian catalog names) the sources themselves give the activity's property:
# an edge of the published facts' graph from the product to the property node.
def source_products(connection: Connection, activity: str) -> frozenset[str]:
    rows = connection.execute(
        """
        SELECT DISTINCT e.src_key FROM kg_edges e JOIN knowledge_runs r USING (run_id)
        WHERE r.is_active AND r.level = %s AND r.language = %s AND e.origin = 'corpus'
          AND e.dst_key = %s AND e.src_key LIKE 'herb:%%' AND e.support_count > 0
        """,
        (FACTS_LEVEL, RANKING_LANGUAGE, "property:" + ACTIVITY_PROPERTIES[activity]),
    ).fetchall()
    return frozenset(str(key).split(":", 1)[1] for (key,) in rows)


@dataclass(frozen=True)
class SubstanceRepository:
    pool: Callable[[], ConnectionPool] = db.get_pool

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        with self.pool().connection(timeout=5.0) as connection, connection.transaction():
            connection.execute("SELECT set_config('statement_timeout', '60000', true)")
            connection.execute("SELECT set_config('lock_timeout', '5000', true)")
            yield connection

    # One paid request of the substances or the microbes (migration 104); `usd_per_eur` and
    # `cost_eur` are None while no rate could be read, and `fill_missing_euro` completes them later.
    def save_cost(
        self,
        level: Level,
        run_id: int,
        model: str,
        sent_utc: datetime,
        peak: bool,
        usage: Usage,
        cost_usd: Decimal,
        usd_per_eur: Decimal | None,
        cost_eur: Decimal | None,
    ) -> None:
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO knowledge_cloud_costs (level, run_id, model, sent_utc, peak, "
                "input_tokens, cached_tokens, output_tokens, cost_usd, usd_per_eur, cost_eur) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    level,
                    run_id,
                    model,
                    sent_utc,
                    peak,
                    usage.input_tokens,
                    usage.cached_tokens,
                    usage.output_tokens,
                    cost_usd,
                    usd_per_eur,
                    cost_eur,
                ),
            )

    # The newest rate a row stored (US dollars for one euro), for when the ECB does not answer.
    def last_rate(self) -> Decimal | None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT usd_per_eur FROM knowledge_cloud_costs WHERE usd_per_eur IS NOT NULL "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return Decimal(row[0]) if row else None

    # Gives the rows that have no euro amount yet (their rate was missing) the rate of this start.
    def fill_missing_euro(self, usd_per_eur: Decimal) -> int:
        with self._transaction() as connection:
            return connection.execute(
                "UPDATE knowledge_cloud_costs SET usd_per_eur = %s, "
                "cost_eur = round(cost_usd / %s, 6) WHERE cost_eur IS NULL",
                (usd_per_eur, usd_per_eur),
            ).rowcount

    # The catalog products the level covers, by id.
    def read_products(self) -> tuple[Herb, ...]:
        with self._transaction() as connection:
            herbs = read_herbs(connection)
        return tuple(sorted((herb for herb in herbs if covered(herb)), key=lambda herb: herb.id))

    def read_synonyms(self) -> dict[str, tuple[str, str]]:
        with self._transaction() as connection:
            return read_synonyms(connection)

    # The public archives the amounts come from: their hash, Dr. Duke's rows (None while it is not
    # loaded) and the essential-oil products' plants.
    def read_sources_hash(self) -> str:
        with self._transaction() as connection:
            return sources_hash(connection)

    def read_duke(self) -> dict[str, list[DukeRow]] | None:
        with self._transaction() as connection:
            return read_duke(connection)

    def read_oil_sources(self) -> dict[str, str]:
        with self._transaction() as connection:
            return read_oil_sources(connection)

    def cached(self, keys: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not keys:
            return {}
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT cache_key, response FROM herb_substance_answers WHERE cache_key = ANY(%s)",
                (list(keys),),
            ).fetchall()
        return {str(key): dict(response) for key, response in rows}

    # A key is asked again only when its stored answer no longer passes the validation, so the new
    # answer replaces it.
    def save_answers(self, model: str, answers: Sequence[CachedAnswer]) -> None:
        if not answers:
            return
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO herb_substance_answers (cache_key, kind, subject, sample, model, "
                "response) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (cache_key) DO UPDATE "
                "SET response = excluded.response, created_utc = now()",
                [
                    (key, kind, subject, sample, model, Jsonb(response))
                    for key, kind, subject, sample, response in answers
                ],
            )

    # Everything a run publishes, replaced as a whole (a resumed run writes it again): the products
    # it asked about, the substances, their contents and the model edges under the run's own id.
    def write_run(
        self,
        run_id: int,
        products: Sequence[ProductResult],
        substances: Mapping[str, SubstanceResult],
        edges: Sequence[tuple[str, str, str, int]],
    ) -> None:
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM kg_edges WHERE run_id = %s", (run_id,))
            cursor.execute("DELETE FROM herb_substance_products WHERE run_id = %s", (run_id,))
            cursor.execute("DELETE FROM herb_substances WHERE run_id = %s", (run_id,))
            cursor.executemany(
                "INSERT INTO herb_substance_products (run_id, herb_id, answers, "
                "essential_oil_percent_min, essential_oil_percent_max) VALUES (%s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        product.herb_id,
                        product.answers,
                        product.oil[0] if product.oil else None,
                        product.oil[1] if product.oil else None,
                    )
                    for product in products
                ],
            )
            cursor.executemany(
                "INSERT INTO herb_substances (run_id, substance_key, name_en, name_ro, answers, "
                "activities) VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        substance.key,
                        substance.name_en,
                        substance.name_ro,
                        substance.answers,
                        Jsonb(list(substance.activities)),
                    )
                    for substance in substances.values()
                ],
            )
            cursor.executemany(
                "INSERT INTO herb_substance_contents (run_id, herb_id, substance_key, part, basis, "
                "percent_min, percent_max, product_percent_min, product_percent_max, answers, "
                "origin) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        product.herb_id,
                        content.key,
                        content.part,
                        content.basis,
                        content.percent_min,
                        content.percent_max,
                        content.product_min,
                        content.product_max,
                        content.answers,
                        content.origin,
                    )
                    for product in products
                    for content in product.contents
                ],
            )
            cursor.executemany(
                "INSERT INTO kg_edges (run_id, src_key, relation, dst_key, support_count, "
                "against_count, origin) VALUES (%s, %s, %s, %s, %s, 0, 'model')",
                [(run_id, src, relation, dst, support) for src, relation, dst, support in edges],
            )
