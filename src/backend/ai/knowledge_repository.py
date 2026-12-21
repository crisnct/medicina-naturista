"""Runs, cache, items, sources and atomic publication of the multilevel knowledge (migration 047).

One dedicated connection per build, holding KNOWLEDGE_LOCK for the whole process so two builds never
interleave. Every write is its own short transaction; a level becomes visible only when its run is
switched active, in one transaction, and the previous run stays active until then.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import numpy as np
import psycopg
from psycopg.types.json import Jsonb

from backend.ai import index_constants
from backend.ai.herb_substances import ACTIVITY_PROPERTIES
from backend.ai.index_state import INDEX_LOCK, IndexUnavailable, read_metadata
from backend.ai.knowledge_catalog_linker import CatalogEntry
from backend.ai.knowledge_consolidation import (
    Claim,
    Edge,
    Fact,
    PreviousFact,
    Source,
    carried_attributes,
)
from backend.ai.knowledge_edges import RELATION_REMOVED
from backend.ai.knowledge_link_validation import Passage
from backend.ai.knowledge_microbes import MicrobeEntry, read_microbe_entries
from backend.ai.knowledge_relations import SAFETY_RELATIONS
from backend.ai.knowledge_themes import LINKED, ThemeDossier, read_dossier
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import (
    FACTS_LEVEL,
    SUBSTANCES_LEVEL,
    IndexChanges,
    KnowledgeRun,
    dataset_size,
)
from backend.persistence.admin_notices import add_notice

# Advisory lock of the knowledge builds; distinct from INDEX_LOCK and the migration lock.
KNOWLEDGE_LOCK = 7261040247
# The text search configuration of each language (the stems of the theme keywords).
TEXT_SEARCH_CONFIGS = {"ro": "romanian", "en": "english"}
# Statuses a stopped or crashed full run can be resumed from.
RESUMABLE_STATUSES = ("running", "paused", "stopping", "failed")
# The columns run_from_row reads, in its order.
RUN_COLUMNS = (
    "run_id, language, level, model, prompt_sha256, status, is_active, units_total, units_done, "
    "published_utc, counters, error"
)

# Built once from constants: no value ever enters the statement text.
_ACTIVE_RUN_SQL = (
    "SELECT "
    + RUN_COLUMNS
    + " FROM knowledge_runs WHERE language = %s AND level = %s AND is_active"
)
# The distinct fragments of a language in the index against those a facts run processed: new,
# removed and processed (plan 5.4c). A fragment moved by a reindex keeps its hash and counts in
# neither; a changed one is one removed and one new.
INDEX_CHANGES_SQL = """
WITH current AS (SELECT DISTINCT text_sha256 FROM chunks WHERE language = %(language)s),
     processed AS (SELECT text_sha256 FROM knowledge_run_fragments WHERE run_id = %(run_id)s)
SELECT (SELECT count(*) FROM (SELECT text_sha256 FROM current
                              EXCEPT SELECT text_sha256 FROM processed) n),
       (SELECT count(*) FROM (SELECT text_sha256 FROM processed
                              EXCEPT SELECT text_sha256 FROM current) r),
       (SELECT count(*) FROM processed)
"""


# The section path of a text found under several (plan P13): the levels they all start with and
# those they all end with. A short text repeated under two plants ("Bojor > Afinul > Contraindicatii",
# "Bojor > Coada racului > Contraindicatii") then names neither plant, so the model takes no subject
# from one for the other's occurrence; one listed under two seasons keeps its plant.
def shared_heading(headings: Sequence[str]) -> str:
    if len(set(headings)) == 1:
        return headings[0]
    paths = [heading.split(" > ") for heading in headings]
    shortest = min(len(path) for path in paths)
    start = 0
    while start < shortest and len({path[start] for path in paths}) == 1:
        start += 1
    end = 0
    while end < shortest - start and len({path[-1 - end] for path in paths}) == 1:
        end += 1
    return " > ".join([*paths[0][:start], *paths[0][len(paths[0]) - end :]])


def run_from_row(row: Sequence[Any]) -> KnowledgeRun:
    return KnowledgeRun(
        int(row[0]),
        str(row[1]),
        int(row[2]),
        str(row[3]),
        str(row[4]),
        str(row[5]),
        bool(row[6]),
        None if row[7] is None else int(row[7]),
        int(row[8]),
        row[9],
        dict(row[10]),
        dict(row[11]) if len(row) > 11 and row[11] else None,
    )


@dataclass(frozen=True)
class Location:
    source_relative_path: str
    line_start: int
    line_end: int


@dataclass(frozen=True)
class Fragment:
    """One distinct fragment text of a language, with every place it occurs in the index. The
    first occurrence's section path is the context the model sees, or only the levels all its
    occurrences share when they end in different sections (shared_heading)."""

    text_sha256: str
    text: str
    heading: str
    locations: tuple[Location, ...]


@dataclass(frozen=True)
class IndexSnapshot:
    model_name: str
    model_dimension: int
    index_generation: str
    fragments: tuple[Fragment, ...]


# What an item's attributes say about its evidence before it is written: the raw [start, end] spans
# of its passages ("evidence") and their text ("quote"). Both go to the evidence tables (migration
# 052) instead of the item's attributes.
EVIDENCE_ATTRIBUTES = ("evidence", "quote")
# The kinds every one of which must cite at least one passage.
CITING_KINDS = frozenset({"claim", "question"})


# The id of a passage: its fragment and span.
def evidence_id(text_sha256: str, start: int, end: int) -> str:
    return f"{text_sha256}:{start}-{end}"


# An item's passages as distinct (start, end) spans in citation order; a claim or a question without
# one is a programming error (parse_response drops those), never written.
def evidence_spans(item: NewItem) -> list[tuple[int, int]]:
    spans = list(
        dict.fromkeys(
            (int(start), int(end)) for start, end in item.attributes.get("evidence") or ()
        )
    )
    if item.kind in CITING_KINDS and not spans:
        raise RuntimeError(f"KNOWLEDGE_ITEM_WITHOUT_EVIDENCE: a {item.kind} cites no passage")
    return spans


@dataclass(frozen=True)
class NewItem:
    kind: str
    body: str
    subject_key: str | None
    attributes: dict[str, Any]
    input_sha256: str


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Run:
    run_id: int
    status: str
    counters: dict[str, Any]


class KnowledgeRepository:
    def __init__(self, database_url: str) -> None:
        from pgvector.psycopg import register_vector

        self._connection = psycopg.connect(database_url, autocommit=True)
        register_vector(self._connection)

    def close(self) -> None:
        self._connection.close()

    # A message for the admin's chat (plan 8.3). A build never fails because a message could not
    # be written (a schema without migration 057 included): the log has the reason.
    def notify(self, kind: str, params: Mapping[str, Any], dedup_key: str | None = None) -> None:
        try:
            add_notice(self._connection, kind, params, dedup_key)
        except psycopg.Error:
            logger.warning("admin_notice_not_written kind=%s", kind, exc_info=True)

    # The units done and in total of the latest non-sample run of a language and level.
    def run_progress(self, language: str, level: int) -> tuple[int, int]:
        row = self._connection.execute(
            "SELECT units_done, units_total FROM knowledge_runs "
            "WHERE language = %s AND level = %s AND NOT counters ? 'sample' "
            "ORDER BY created_utc DESC, run_id DESC LIMIT 1",
            (language, level),
        ).fetchone()
        return (int(row[0] or 0), int(row[1] or 0)) if row else (0, 0)

    # The generation the index is published at now, and whether a publication is unfinished (its
    # marker exists: no reader trusts the index until a later index run ends it).
    def index_generation(self) -> str | None:
        row = self._connection.execute(
            "SELECT value FROM sync_metadata WHERE key = 'index_generation'"
        ).fetchone()
        return str(row[0]) if row else None

    def index_publication_incomplete(self) -> bool:
        row = self._connection.execute(
            "SELECT EXISTS (SELECT 1 FROM sync_metadata WHERE key = %s)",
            (index_constants.PUBLICATION_MARKER_KEY,),
        ).fetchone()
        return bool(row and row[0])

    # Session lock for the whole build; False when another build holds it.
    def try_lock(self) -> bool:
        row = self._connection.execute(
            "SELECT pg_try_advisory_lock(%s)", (KNOWLEDGE_LOCK,)
        ).fetchone()
        return bool(row and row[0])

    # The fragments of one language, read under the shared index lock so a running index sync is
    # refused (INDEX_MAINTENANCE) instead of read half-way.
    def index_snapshot(self, language: str) -> IndexSnapshot:
        with self._connection.transaction():
            row = self._connection.execute(
                "SELECT pg_try_advisory_xact_lock_shared(%s)", (INDEX_LOCK,)
            ).fetchone()
            if not (row and row[0]):
                raise IndexUnavailable()
            metadata = read_metadata(self._connection)
            rows = self._connection.execute(
                """
                SELECT text_sha256, text, heading, source_relative_path, line_start, line_end
                FROM chunks
                WHERE language = %s
                ORDER BY text_sha256, source_relative_path, line_start
                """,
                (language,),
            ).fetchall()
        fragments: list[Fragment] = []
        headings: list[list[str]] = []
        for text_sha256, text, heading, path, line_start, line_end in rows:
            location = Location(path, line_start, line_end)
            if fragments and fragments[-1].text_sha256 == text_sha256:
                last = fragments[-1]
                fragments[-1] = Fragment(
                    last.text_sha256, last.text, last.heading, (*last.locations, location)
                )
                headings[-1].append(heading)
            else:
                fragments.append(Fragment(text_sha256, text, heading, (location,)))
                headings.append([heading])
        return IndexSnapshot(
            metadata.model_name,
            metadata.model_dimension,
            metadata.index_generation,
            tuple(
                replace(fragment, heading=shared_heading(found))
                for fragment, found in zip(fragments, headings, strict=True)
            ),
        )

    # Herbs (Romanian name, English and Latin names, aliases) and conditions (canonical name, English
    # name, synonyms), for the catalog names given to the model and for linking claims to keys.
    def catalog_entries(self) -> tuple[list[CatalogEntry], list[CatalogEntry]]:
        herbs = self._connection.execute(
            """
            SELECT h.ro, NULLIF(h.en, ''), h.latin,
                   COALESCE(array_agg(a.name) FILTER (WHERE a.name IS NOT NULL), ARRAY[]::text[]),
                   h.category
            FROM herbs h LEFT JOIN herb_aliases a ON a.herb_id = h.id
            GROUP BY h.id
            """
        ).fetchall()
        conditions = self._connection.execute(
            """
            SELECT c.name, NULLIF(c.en, ''), NULL,
                   COALESCE(array_agg(s.synonym) FILTER (WHERE s.synonym IS NOT NULL),
                            ARRAY[]::text[])
            FROM medical_conditions c
            LEFT JOIN medical_condition_synonyms s ON s.medical_condition_id = c.id
            GROUP BY c.id
            """
        ).fetchall()
        return [
            CatalogEntry(name, en, latin, tuple(aliases), category)
            for name, en, latin, aliases, category in herbs
        ], [
            CatalogEntry(name, en, latin, tuple(aliases)) for name, en, latin, aliases in conditions
        ]

    # The bacteria, fungi and viruses of the microbe catalog with their aliases (migrations 096-097).
    def microbe_entries(self) -> list[MicrobeEntry]:
        return read_microbe_entries(self._connection)

    # The latest stopped or crashed run (not a sample) with the same model and prompt, to continue
    # it; only when it was started on the same dataset size (None: all the data), since a run on
    # another size works on other units. The units it did come from the cache in a new run.
    def resumable_run(
        self, language: str, level: int, model: str, prompt_sha: str, size: int | None = None
    ) -> Run | None:
        row = self._connection.execute(
            """
            SELECT run_id, status, counters FROM knowledge_runs
            WHERE language = %s AND level = %s AND model = %s AND prompt_sha256 = %s
              AND status = ANY(%s) AND NOT counters ? 'sample'
            ORDER BY created_utc DESC LIMIT 1
            """,
            (language, level, model, prompt_sha, list(RESUMABLE_STATUSES)),
        ).fetchone()
        if row is None:
            return None
        run = Run(row[0], row[1], dict(row[2]))
        return run if dataset_size(run.counters) == size else None

    def active_run(self, language: str, level: int) -> KnowledgeRun | None:
        row = self._connection.execute(_ACTIVE_RUN_SQL, (language, level)).fetchone()
        return run_from_row(row) if row else None

    # Seconds per unit of the newest finished run of the level with this model, any language: where
    # the time-left estimate of a new run starts.
    def previous_speed(self, level: int, model: str) -> float | None:
        row = self._connection.execute(
            """
            SELECT (counters->>'seconds_per_unit')::float8 FROM knowledge_runs
            WHERE level = %s AND model = %s AND status = 'ready' AND counters ? 'seconds_per_unit'
            ORDER BY finished_utc DESC NULLS LAST LIMIT 1
            """,
            (level, model),
        ).fetchone()
        return float(row[0]) if row and row[0] and row[0] > 0 else None

    # Sample runs are review material only; a new sample replaces the previous ones.
    def delete_sample_runs(self, language: str, level: int) -> int:
        with self._connection.transaction():
            cursor = self._connection.execute(
                "DELETE FROM knowledge_runs WHERE language = %s AND level = %s "
                "AND counters ? 'sample'",
                (language, level),
            )
            self._delete_orphan_evidence()
        return cursor.rowcount

    def create_run(
        self, language: str, level: int, model: str, prompt_sha: str, counters: dict[str, Any]
    ) -> int:
        row = self._connection.execute(
            """
            INSERT INTO knowledge_runs (language, level, model, prompt_sha256, status, counters)
            VALUES (%s, %s, %s, %s, 'queued', %s) RETURNING run_id
            """,
            (language, level, model, prompt_sha, Jsonb(counters)),
        ).fetchone()
        assert row is not None
        return int(row[0])

    def start_run(self, run_id: int, units_total: int, units_done: int) -> None:
        self._connection.execute(
            """
            UPDATE knowledge_runs
            SET status = 'running', started_utc = COALESCE(started_utc, now()), finished_utc = NULL,
                units_total = %s, units_done = %s, error = NULL
            WHERE run_id = %s
            """,
            (units_total, units_done, run_id),
        )

    # The failure of the newest full run of a level (every language when `language` is None), for the
    # admin's error window; only a run that is in status failed takes it.
    def record_error(self, level: int, language: str | None, error: Mapping[str, Any]) -> int:
        cursor = self._connection.execute(
            """
            UPDATE knowledge_runs SET error = %s::jsonb || jsonb_build_object(
                'runId', run_id, 'language', language, 'unitsDone', units_done,
                'unitsTotal', units_total, 'model', model, 'step', counters->>'phase')
            WHERE status = 'failed' AND run_id IN (
                SELECT DISTINCT ON (language) run_id FROM knowledge_runs
                WHERE level = %s AND (%s::text IS NULL OR language = %s) AND NOT counters ? 'sample'
                ORDER BY language, created_utc DESC, run_id DESC
            )
            """,
            (Jsonb(dict(error)), level, language, language),
        )
        return cursor.rowcount

    # The failure of the search formula's evaluation (its own table).
    def record_formula_error(self, error: Mapping[str, Any]) -> int:
        cursor = self._connection.execute(
            """
            UPDATE search_formula_runs SET error = %s::jsonb || jsonb_build_object(
                'runId', run_id, 'unitsDone', units_done, 'unitsTotal', units_total, 'step', phase)
            WHERE status = 'failed' AND run_id = (SELECT max(run_id) FROM search_formula_runs)
            """,
            (Jsonb(dict(error)),),
        )
        return cursor.rowcount

    def set_status(self, run_id: int, status: str, counters: dict[str, Any]) -> None:
        self._connection.execute(
            """
            UPDATE knowledge_runs
            SET status = %s, counters = %s,
                finished_utc = CASE WHEN %s IN ('ready', 'failed') AND started_utc IS NOT NULL
                                    THEN now() END
            WHERE run_id = %s
            """,
            (status, Jsonb(counters), status, run_id),
        )

    # Fragments the run already processed, with or without items (a resumed run skips them).
    def processed_fragments(self, run_id: int) -> set[str]:
        rows = self._connection.execute(
            "SELECT text_sha256 FROM knowledge_run_fragments WHERE run_id = %s", (run_id,)
        ).fetchall()
        return {sha for (sha,) in rows}

    # A resumed run drops the items of fragments that left the index since it stopped.
    def delete_fragment_items(self, run_id: int, text_sha256s: Iterable[str]) -> int:
        hashes = list(text_sha256s)
        with self._connection.transaction():
            cursor = self._connection.execute(
                """
                DELETE FROM knowledge_items i USING knowledge_links l
                WHERE i.run_id = %s AND l.child_item_id = i.item_id
                  AND l.parent_text_sha256 = ANY(%s)
                """,
                (run_id, hashes),
            )
            self._connection.execute(
                "DELETE FROM knowledge_run_fragments WHERE run_id = %s AND text_sha256 = ANY(%s)",
                (run_id, hashes),
            )
        return cursor.rowcount

    def index_changes(self, run_id: int, language: str) -> IndexChanges:
        row = self._connection.execute(
            INDEX_CHANGES_SQL, {"language": language, "run_id": run_id}
        ).fetchone()
        assert row is not None
        return IndexChanges(int(row[0]), int(row[1]), int(row[2]))

    def cached_outputs(
        self, keys: Sequence[str], prompt_sha: str, model: str
    ) -> dict[str, dict[str, Any]]:
        rows = self._connection.execute(
            """
            SELECT input_sha256, output FROM knowledge_cache
            WHERE prompt_sha256 = %s AND model = %s AND input_sha256 = ANY(%s)
            """,
            (prompt_sha, model, list(keys)),
        ).fetchall()
        return {key: dict(output) for key, output in rows}

    # `replace` overwrites a stored answer (the latest one of a facts window without its names).
    def store_output(
        self,
        key: str,
        prompt_sha: str,
        model: str,
        output: dict[str, Any],
        replace: bool = False,
    ) -> None:
        conflict = (
            "DO UPDATE SET output = EXCLUDED.output, created_utc = now()"
            if replace
            else "DO NOTHING"
        )
        self._connection.execute(
            f"""
            INSERT INTO knowledge_cache (input_sha256, prompt_sha256, model, output)
            VALUES (%s, %s, %s, %s) ON CONFLICT (input_sha256, prompt_sha256, model) {conflict}
            """,
            (key, prompt_sha, model, Jsonb(output)),
        )

    # The items of one fragment of the facts (maybe none) with their sources (every occurrence of
    # the text), their passages and their index fragment parent, the fragment recorded as
    # processed and the run's progress,
    # in one transaction: a crash never leaves half a fragment. The rows go in by COPY (plan X9); a
    # passage is stored once in knowledge_evidence (an existing id is kept: its fragment and span, so
    # its text, are the same) and linked to the item in citation order.
    def write_fragment(
        self,
        run_id: int,
        language: str,
        fragment: Fragment,
        items: Iterable[NewItem],
        units_done: int,
        counters: dict[str, Any],
    ) -> int:
        items = list(items)
        connection = self._connection
        with connection.transaction(), connection.cursor() as cursor:
            if items:
                ids = [
                    int(row[0])
                    for row in cursor.execute(
                        """
                        SELECT nextval(pg_get_serial_sequence('knowledge_items', 'item_id'))
                        FROM generate_series(1, %s)
                        """,
                        (len(items),),
                    ).fetchall()
                ]
                cited = [
                    [
                        (evidence_id(fragment.text_sha256, start, end), start, end)
                        for start, end in evidence_spans(item)
                    ]
                    for item in items
                ]
                with cursor.copy(
                    "COPY knowledge_items (item_id, run_id, kind, subject_key, body, attributes, "
                    "input_sha256, source_count, ancestor_count) FROM STDIN"
                ) as copy:
                    for item_id, item in zip(ids, items, strict=True):
                        attributes = {
                            name: value
                            for name, value in item.attributes.items()
                            if name not in EVIDENCE_ATTRIBUTES
                        }
                        copy.write_row(
                            (
                                item_id,
                                run_id,
                                item.kind,
                                item.subject_key,
                                item.body,
                                json.dumps(attributes, ensure_ascii=False),
                                item.input_sha256,
                                len(fragment.locations),
                                0,
                            )
                        )
                passages = {passage: (start, end) for rows in cited for passage, start, end in rows}
                if passages:
                    cursor.executemany(
                        """
                        INSERT INTO knowledge_evidence (evidence_id, text_sha256, span_start,
                                                        span_end, text)
                        VALUES (%s, %s, %s, %s, %s) ON CONFLICT (evidence_id) DO NOTHING
                        """,
                        [
                            (passage, fragment.text_sha256, start, end, fragment.text[start:end])
                            for passage, (start, end) in passages.items()
                        ],
                    )
                with cursor.copy(
                    "COPY knowledge_item_evidence (item_id, evidence_id, position) FROM STDIN"
                ) as copy:
                    for item_id, rows in zip(ids, cited, strict=True):
                        for position, (passage, _, _) in enumerate(rows):
                            copy.write_row((item_id, passage, position))
                with cursor.copy(
                    "COPY knowledge_item_sources (item_id, language, text_sha256, "
                    "source_relative_path, line_start, line_end) FROM STDIN"
                ) as copy:
                    for item_id in ids:
                        for location in fragment.locations:
                            copy.write_row(
                                (
                                    item_id,
                                    language,
                                    fragment.text_sha256,
                                    location.source_relative_path,
                                    location.line_start,
                                    location.line_end,
                                )
                            )
                with cursor.copy(
                    "COPY knowledge_links (child_item_id, parent_text_sha256) FROM STDIN"
                ) as copy:
                    for item_id in ids:
                        copy.write_row((item_id, fragment.text_sha256))
            cursor.execute(
                """
                INSERT INTO knowledge_run_fragments (run_id, text_sha256) VALUES (%s, %s)
                ON CONFLICT DO NOTHING
                """,
                (run_id, fragment.text_sha256),
            )
            self.progress(run_id, units_done, counters)
        return len(items)

    # The passages no item cites any more (their runs were deleted).
    def _delete_orphan_evidence(self) -> int:
        cursor = self._connection.execute(
            """
            DELETE FROM knowledge_evidence e
            WHERE NOT EXISTS (
                SELECT 1 FROM knowledge_item_evidence l WHERE l.evidence_id = e.evidence_id
            )
            """
        )
        return cursor.rowcount

    def progress(self, run_id: int, units_done: int, counters: dict[str, Any]) -> None:
        self._connection.execute(
            "UPDATE knowledge_runs SET units_done = %s, counters = %s WHERE run_id = %s",
            (units_done, Jsonb(counters), run_id),
        )

    # Embeddings of identical items (same input, kind and text) of the active run of the level,
    # when they have the index model's width and, with `embedding_version`, were embedded from the
    # same text (the run's counters.embedding_text_version); returns how many were copied.
    def reuse_embeddings(
        self,
        run_id: int,
        language: str,
        level: int,
        dimension: int,
        embedding_version: int | None = None,
    ) -> int:
        cursor = self._connection.execute(
            """
            UPDATE knowledge_items n SET embedding = o.embedding
            FROM knowledge_items o
            JOIN knowledge_runs r ON r.run_id = o.run_id
            WHERE n.run_id = %s AND n.embedding IS NULL AND n.vector_item_id IS NULL
              AND r.is_active AND r.language = %s AND r.level = %s
              AND o.embedding IS NOT NULL AND vector_dims(o.embedding) = %s
              AND o.input_sha256 = n.input_sha256 AND o.kind = n.kind AND o.body = n.body
              AND (%s::int IS NULL OR r.counters->>'embedding_text_version' = %s::text)
            """,
            (run_id, language, level, dimension, embedding_version, embedding_version),
        )
        return cursor.rowcount

    def items_without_embedding(self, run_id: int, limit: int) -> list[tuple[int, str]]:
        rows = self._connection.execute(
            """
            SELECT item_id, body FROM knowledge_items
            WHERE run_id = %s AND embedding IS NULL AND vector_item_id IS NULL
            ORDER BY item_id LIMIT %s
            """,
            (run_id, limit),
        ).fetchall()
        return [(int(item_id), body) for item_id, body in rows]

    # Items of the run with a vector (their own or their claim's) and all items of the run.
    def embedding_counts(self, run_id: int) -> tuple[int, int]:
        row = self._connection.execute(
            """
            SELECT count(*) FILTER (WHERE embedding IS NOT NULL OR vector_item_id IS NOT NULL),
                   count(*)
            FROM knowledge_items WHERE run_id = %s
            """,
            (run_id,),
        ).fetchone()
        return (int(row[0]), int(row[1])) if row is not None else (0, 0)

    # The stored vectors of the names the facts embedded (migration 092), by passage text.
    def term_vectors(self, model: str, texts: Sequence[str]) -> dict[str, np.ndarray]:
        rows = self._connection.execute(
            "SELECT text, embedding::real[] FROM knowledge_term_vectors"
            " WHERE model = %s AND text = ANY(%s)",
            (model, list(texts)),
        ).fetchall()
        return {text: np.asarray(vector, dtype=np.float32) for text, vector in rows}

    def store_term_vectors(self, model: str, rows: Sequence[tuple[str, np.ndarray]]) -> None:
        with self._connection.transaction(), self._connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO knowledge_term_vectors (model, text, embedding) VALUES (%s, %s, %s)
                ON CONFLICT (model, text) DO NOTHING
                """,
                [(model, text, vector) for text, vector in rows],
            )

    def store_embeddings(self, rows: Sequence[tuple[int, np.ndarray]]) -> None:
        with self._connection.transaction(), self._connection.cursor() as cursor:
            cursor.executemany(
                "UPDATE knowledge_items SET embedding = %s WHERE item_id = %s",
                [(vector, item_id) for item_id, vector in rows],
            )

    # The run's normal-relevance claims with their sources, for the consolidation; `relevance` "low"
    # reads the others (constituent_subjects).
    def normal_claims(self, run_id: int, relevance: str = "normal") -> list[Claim]:
        rows = self._connection.execute(
            """
            SELECT i.item_id, i.input_sha256, i.body, i.attributes,
                   array_agg(s.text_sha256 ORDER BY s.source_relative_path, s.line_start),
                   array_agg(s.source_relative_path ORDER BY s.source_relative_path, s.line_start),
                   array_agg(s.line_start ORDER BY s.source_relative_path, s.line_start),
                   array_agg(s.line_end ORDER BY s.source_relative_path, s.line_start),
                   (SELECT array_agg(l.evidence_id ORDER BY l.position)
                    FROM knowledge_item_evidence l WHERE l.item_id = i.item_id),
                   (SELECT string_agg(e.text, E'\n' ORDER BY l.position)
                    FROM knowledge_item_evidence l JOIN knowledge_evidence e USING (evidence_id)
                    WHERE l.item_id = i.item_id)
            FROM knowledge_items i JOIN knowledge_item_sources s USING (item_id)
            WHERE i.run_id = %s AND i.kind = 'claim' AND i.attributes->>'relevance' = %s
            GROUP BY i.item_id ORDER BY i.item_id
            """,
            (run_id, relevance),
        ).fetchall()
        return [
            Claim(
                int(item_id),
                str(input_sha),
                str(body),
                {
                    **dict(attributes),
                    "evidence_ids": list(passages or ()),
                    "quote": quote or "",
                },
                tuple(
                    Source(str(sha), str(path), int(start), int(end))
                    for sha, path, start, end in zip(shas, paths, starts, ends, strict=True)
                ),
            )
            for item_id, input_sha, body, attributes, shas, paths, starts, ends, passages, quote in rows
        ]

    # The unlinked objects of a run's `property` claims, one per claim, for the vocabulary review.
    def property_objects(self, run_id: int) -> list[str]:
        rows = self._connection.execute(
            """
            SELECT attributes->>'object' FROM knowledge_items
            WHERE run_id = %s AND kind = 'claim' AND attributes->>'relation' = 'property'
              AND attributes->>'subject_type' IS DISTINCT FROM 'other'
              AND attributes->>'object_key' IS NULL
            """,
            (run_id,),
        ).fetchall()
        return [str(value or "") for (value,) in rows]

    # The node keys of the given kinds ("term", "symptom") on the run's facts, with how many facts
    # use each (plan D18).
    def node_uses(self, run_id: int, kinds: Sequence[str]) -> dict[str, int]:
        rows = self._connection.execute(
            """
            SELECT key, count(*) FROM (
                SELECT attributes->>'src_key' AS key FROM knowledge_items
                WHERE run_id = %(run)s AND kind = 'fact'
                UNION ALL
                SELECT attributes->>'dst_key' FROM knowledge_items
                WHERE run_id = %(run)s AND kind = 'fact'
            ) keys
            WHERE split_part(key, ':', 1) = ANY(%(kinds)s)
            GROUP BY key
            """,
            {"run": run_id, "kinds": list(kinds)},
        ).fetchall()
        return {str(key): int(count) for key, count in rows}

    # The facts of a run with the fragments of their sources (none for a fact carried before).
    def run_facts(self, run_id: int) -> list[PreviousFact]:
        rows = self._connection.execute(
            """
            SELECT i.item_id, i.body, i.subject_key, i.attributes, i.input_sha256,
                   array_remove(array_agg(DISTINCT s.text_sha256), NULL)
            FROM knowledge_items i LEFT JOIN knowledge_item_sources s USING (item_id)
            WHERE i.run_id = %s AND i.kind = 'fact'
            GROUP BY i.item_id ORDER BY i.item_id
            """,
            (run_id,),
        ).fetchall()
        return [
            PreviousFact(
                int(item_id),
                str(body),
                subject_key,
                dict(attributes),
                str(input_sha),
                frozenset(shas),
            )
            for item_id, body, subject_key, attributes, input_sha, shas in rows
        ]

    # The run's facts and graph, replacing any earlier consolidation of the run, in one transaction:
    # each fact with the union of its claims' sources, a link to each claim, and its representative claim (same text), whose vector it reads (vector_item_id, not a copy); a
    # carried fact keeps a copy of its old vector, with no source, link or edge. Bulk COPY: a full run has tens of thousands of facts.
    def write_facts(
        self,
        run_id: int,
        language: str,
        facts: Sequence[Fact],
        edges: Sequence[Edge],
        carried: Sequence[PreviousFact],
    ) -> None:
        connection = self._connection
        with connection.transaction(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM kg_edges WHERE run_id = %s", (run_id,))
            cursor.execute(
                "DELETE FROM knowledge_items WHERE run_id = %s AND kind = 'fact'", (run_id,)
            )
            count = len(facts) + len(carried)
            if count == 0:
                return
            ids = [
                int(row[0])
                for row in cursor.execute(
                    """
                    SELECT nextval(pg_get_serial_sequence('knowledge_items', 'item_id'))
                    FROM generate_series(1, %s)
                    """,
                    (count,),
                ).fetchall()
            ]
            fact_ids, carried_ids = ids[: len(facts)], ids[len(facts) :]
            with cursor.copy(
                "COPY knowledge_items (item_id, run_id, kind, subject_key, body, attributes, "
                "input_sha256, source_count, ancestor_count, vector_item_id) FROM STDIN"
            ) as copy:
                for item_id, fact in zip(fact_ids, facts, strict=True):
                    copy.write_row(
                        (
                            item_id,
                            run_id,
                            "fact",
                            fact.subject_key,
                            fact.body,
                            json.dumps(fact.attributes, ensure_ascii=False),
                            fact.input_sha256,
                            len(fact.sources),
                            0,
                            fact.claims[0],
                        )
                    )
                for item_id, old in zip(carried_ids, carried, strict=True):
                    copy.write_row(
                        (
                            item_id,
                            run_id,
                            "fact",
                            old.subject_key,
                            old.body,
                            json.dumps(carried_attributes(old), ensure_ascii=False),
                            old.input_sha256,
                            0,
                            0,
                            None,
                        )
                    )
            with cursor.copy(
                "COPY knowledge_item_sources (item_id, language, text_sha256, "
                "source_relative_path, line_start, line_end) FROM STDIN"
            ) as copy:
                for item_id, fact in zip(fact_ids, facts, strict=True):
                    for source in fact.sources:
                        copy.write_row(
                            (
                                item_id,
                                language,
                                source.text_sha256,
                                source.document,
                                source.line_start,
                                source.line_end,
                            )
                        )
            with cursor.copy(
                "COPY knowledge_links (child_item_id, parent_item_id) FROM STDIN"
            ) as copy:
                for item_id, fact in zip(fact_ids, facts, strict=True):
                    for claim_id in fact.claims:
                        copy.write_row((item_id, claim_id))
            with cursor.copy(
                "COPY knowledge_item_evidence (item_id, evidence_id, position) FROM STDIN"
            ) as copy:
                for item_id, fact in zip(fact_ids, facts, strict=True):
                    for position, passage in enumerate(fact.evidence):
                        copy.write_row((item_id, passage, position))
            id_of = {fact.key: item_id for item_id, fact in zip(fact_ids, facts, strict=True)}
            with cursor.copy(
                "COPY kg_edges (run_id, src_key, relation, dst_key, support_count, "
                "against_count, fact_item_id, other_fact_ids, document_count, weight, "
                "against_weight) FROM STDIN"
            ) as copy:
                for edge in edges:
                    edge_facts = [id_of[key] for key in edge.fact_keys]
                    copy.write_row(
                        (
                            run_id,
                            edge.src_key,
                            edge.relation,
                            edge.dst_key,
                            edge.support_count,
                            edge.against_count,
                            edge_facts[0] if edge_facts else None,
                            edge_facts[1:],
                            edge.document_count,
                            edge.weight,
                            edge.against_weight,
                        )
                    )
            if not carried:
                return
            cursor.execute(
                "CREATE TEMP TABLE knowledge_fact_vectors (item_id BIGINT, from_item_id BIGINT) "
                "ON COMMIT DROP"
            )
            with cursor.copy("COPY knowledge_fact_vectors FROM STDIN") as copy:
                for item_id, old in zip(carried_ids, carried, strict=True):
                    copy.write_row((item_id, old.item_id))
            cursor.execute(
                """
                UPDATE knowledge_items i SET embedding = COALESCE(s.embedding, c.embedding)
                FROM knowledge_fact_vectors v
                JOIN knowledge_items s ON s.item_id = v.from_item_id
                LEFT JOIN knowledge_items c ON c.item_id = s.vector_item_id
                WHERE i.item_id = v.item_id
                """
            )
            cursor.execute(
                """
                INSERT INTO knowledge_item_evidence (item_id, evidence_id, position)
                SELECT v.item_id, l.evidence_id, l.position
                FROM knowledge_fact_vectors v
                JOIN knowledge_item_evidence l ON l.item_id = v.from_item_id
                """
            )

    # The normal facts of a facts run for the dossiers: id, text, subject key, attributes (without
    # the quotes) and the fragments of their sources.
    def dossier_facts(
        self, run_id: int
    ) -> list[tuple[int, str, str | None, dict[str, Any], list[str]]]:
        rows = self._connection.execute(
            """
            SELECT i.item_id, i.body, i.subject_key, i.attributes - 'quotes',
                   array_remove(array_agg(DISTINCT s.text_sha256), NULL)
            FROM knowledge_items i LEFT JOIN knowledge_item_sources s USING (item_id)
            WHERE i.run_id = %s AND i.kind = 'fact'
              AND COALESCE(i.attributes->>'relevance', 'normal') = 'normal'
            GROUP BY i.item_id ORDER BY i.item_id
            """,
            (run_id,),
        ).fetchall()
        return [
            (int(item_id), str(body), subject_key, dict(attributes), list(shas))
            for item_id, body, subject_key, attributes, shas in rows
        ]

    # The embeddings of the given facts (those of the free dossiers, grouped by them), their own or
    # their representative claim's, by item id; a fact without one is left out.
    def fact_vectors(self, item_ids: Sequence[int]) -> dict[int, np.ndarray]:
        rows = self._connection.execute(
            """
            SELECT i.item_id, COALESCE(i.embedding, c.embedding)::real[]
            FROM knowledge_items i LEFT JOIN knowledge_items c ON c.item_id = i.vector_item_id
            WHERE i.item_id = ANY(%s) AND COALESCE(i.embedding, c.embedding) IS NOT NULL
            """,
            (list(item_ids),),
        ).fetchall()
        return {int(item_id): np.asarray(vector, dtype=np.float32) for item_id, vector in rows}

    # The units (subjects) a dossiers run already wrote a dossier for.
    def dossier_units(self, run_id: int) -> set[str]:
        rows = self._connection.execute(
            """
            SELECT attributes->>'unit' FROM knowledge_items
            WHERE run_id = %s AND kind = 'dossier'
            """,
            (run_id,),
        ).fetchall()
        return {str(unit) for (unit,) in rows if unit}

    # One dossier in one transaction (a crash never leaves half of one): the item; its sources, the
    # union of its facts' sources and of the fragments it used directly (every occurrence); its
    # parents, each fact and each fragment; its ancestors, the facts (whose own ancestors are
    # none); the counts; and the run's progress.
    def write_dossier(
        self,
        run_id: int,
        language: str,
        item: NewItem,
        fact_ids: Sequence[int],
        fragments: Sequence[Fragment],
        units_done: int,
        counters: dict[str, Any],
    ) -> int:
        return self.write_item(
            run_id, language, item, fact_ids, FACTS_LEVEL, fragments, units_done, counters
        )

    # One item of the dossiers or a level after them in one transaction, with the run's progress.
    def write_item(
        self,
        run_id: int,
        language: str,
        item: NewItem,
        parent_ids: Sequence[int],
        parent_level: int,
        fragments: Sequence[Fragment],
        units_done: int,
        counters: dict[str, Any],
        embedding: np.ndarray | None = None,
    ) -> int:
        with self._connection.transaction(), self._connection.cursor() as cursor:
            item_id = self._insert_item(
                cursor, run_id, language, item, parent_ids, parent_level, fragments, embedding
            )
            self.progress(run_id, units_done, counters)
        return item_id

    # The item; its sources, the union of its parents' sources and of the fragments it used
    # directly (every occurrence); its parents, each item and each fragment; its ancestors, the
    # parents (at `parent_level`) and their own ancestors; the counts. `context` holds more parents
    # by level whose own sources are not copied (the links: the dossiers, themes and rules they
    # read, which name hundreds of fragments the item does not rest on); they and their ancestors
    # are its ancestors too.
    def _insert_item(
        self,
        cursor: psycopg.Cursor[Any],
        run_id: int,
        language: str,
        item: NewItem,
        parent_ids: Sequence[int],
        parent_level: int,
        fragments: Sequence[Fragment],
        embedding: np.ndarray | None = None,
        context: Mapping[int, Sequence[int]] | None = None,
        origin: str = "corpus",
        verification: str | None = None,
    ) -> int:
        row = cursor.execute(
            """
            INSERT INTO knowledge_items (run_id, kind, subject_key, body, attributes,
                                         input_sha256, source_count, ancestor_count, embedding,
                                         origin, verification_status)
            VALUES (%s, %s, %s, %s, %s, %s, 0, 0, %s, %s, %s) RETURNING item_id
            """,
            (
                run_id,
                item.kind,
                item.subject_key,
                item.body,
                Jsonb(item.attributes),
                item.input_sha256,
                embedding,
                origin,
                verification,
            ),
        ).fetchone()
        assert row is not None
        item_id = int(row[0])
        for level, ids in (context or {}).items():
            others = [other for other in dict.fromkeys(ids) if other not in parent_ids]
            cursor.executemany(
                "INSERT INTO knowledge_links (child_item_id, parent_item_id) VALUES (%s, %s)",
                [(item_id, other) for other in others],
            )
            cursor.execute(
                """
                INSERT INTO knowledge_item_ancestors (item_id, ancestor_item_id, ancestor_level)
                SELECT %s, parent, %s FROM unnest(%s::bigint[]) AS parent
                UNION
                SELECT %s, ancestor_item_id, ancestor_level FROM knowledge_item_ancestors
                WHERE item_id = ANY(%s)
                ON CONFLICT DO NOTHING
                """,
                (item_id, level, others, item_id, others),
            )
        parents = list(dict.fromkeys(parent_ids))
        cursor.execute(
            """
            INSERT INTO knowledge_item_sources (item_id, language, text_sha256,
                source_relative_path, line_start, line_end)
            SELECT DISTINCT %s, language, text_sha256, source_relative_path, line_start, line_end
            FROM knowledge_item_sources WHERE item_id = ANY(%s)
            ON CONFLICT DO NOTHING
            """,
            (item_id, parents),
        )
        cursor.executemany(
            """
            INSERT INTO knowledge_item_sources (item_id, language, text_sha256,
                source_relative_path, line_start, line_end)
            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
            """,
            [
                (
                    item_id,
                    language,
                    fragment.text_sha256,
                    location.source_relative_path,
                    location.line_start,
                    location.line_end,
                )
                for fragment in fragments
                for location in fragment.locations
            ],
        )
        cursor.executemany(
            "INSERT INTO knowledge_links (child_item_id, parent_item_id) VALUES (%s, %s)",
            [(item_id, parent_id) for parent_id in parents],
        )
        cursor.executemany(
            "INSERT INTO knowledge_links (child_item_id, parent_text_sha256) VALUES (%s, %s)",
            [(item_id, sha) for sha in dict.fromkeys(f.text_sha256 for f in fragments)],
        )
        cursor.execute(
            """
            INSERT INTO knowledge_item_ancestors (item_id, ancestor_item_id, ancestor_level)
            SELECT %s, parent, %s FROM unnest(%s::bigint[]) AS parent
            UNION
            SELECT %s, ancestor_item_id, ancestor_level FROM knowledge_item_ancestors
            WHERE item_id = ANY(%s)
            ON CONFLICT DO NOTHING
            """,
            (item_id, parent_level, parents, item_id, parents),
        )
        cursor.execute(
            """
            UPDATE knowledge_items SET
                source_count = (SELECT count(*) FROM knowledge_item_sources WHERE item_id = %s),
                ancestor_count = (SELECT count(*) FROM knowledge_item_ancestors WHERE item_id = %s)
            WHERE item_id = %s
            """,
            (item_id, item_id, item_id),
        )
        return item_id

    # The published condition and product dossiers of a dossiers run, as the themes read them: the
    # links their body lists (a condition's products, a product's conditions), their terms, the
    # distinct documents of their sources, whether one of their fragments is a chapter dedicated to
    # a condition (R1; for a condition's dossier, to that condition: plan P16) and how many sources
    # they have.
    def theme_dossiers(self, run_id: int) -> list[ThemeDossier]:
        rows = self._connection.execute(
            """
            SELECT i.item_id, i.subject_key, i.attributes->>'subject_type',
                   COALESCE(i.attributes->>'title', i.subject_key), i.body, i.input_sha256,
                   (SELECT count(DISTINCT s.source_relative_path)
                    FROM knowledge_item_sources s WHERE s.item_id = i.item_id),
                   EXISTS (SELECT 1 FROM knowledge_item_sources s
                           JOIN chunks c ON c.language = s.language AND c.text_sha256 = s.text_sha256
                           WHERE s.item_id = i.item_id AND c.business_category = 'R1'
                             AND (i.attributes->>'subject_type' <> 'condition'
                                  OR substring(i.subject_key FROM 11)
                                     = ANY(c.primary_medical_conditions))),
                   i.source_count
            FROM knowledge_items i
            WHERE i.run_id = %s AND i.kind = 'dossier' AND i.subject_key IS NOT NULL
              AND i.attributes->>'subject_type' = ANY(%s)
            ORDER BY i.item_id
            """,
            (run_id, list(LINKED)),
        ).fetchall()
        found: list[ThemeDossier] = []
        for item_id, key, grouping, title, body, input_sha, documents, dedicated, sources in rows:
            if grouping not in LINKED:
                continue
            links, terms = read_dossier(grouping, body)
            found.append(
                ThemeDossier(
                    int(item_id),
                    str(key),
                    str(grouping),
                    str(title),
                    str(body),
                    str(input_sha),
                    links,
                    terms,
                    int(documents),
                    bool(dedicated),
                    int(sources),
                )
            )
        return found

    # The themes of a themes run: grouping, theme id, name and member keys.
    def run_themes(self, run_id: int) -> list[tuple[str, str, str, frozenset[str]]]:
        rows = self._connection.execute(
            """
            SELECT attributes->>'grouping', attributes->>'theme_id', attributes->>'title',
                   attributes->'keys'
            FROM knowledge_items WHERE run_id = %s AND kind = 'theme'
            ORDER BY item_id
            """,
            (run_id,),
        ).fetchall()
        return [
            (str(grouping), str(theme_id), str(title), frozenset(str(key) for key in keys or ()))
            for grouping, theme_id, title, keys in rows
        ]

    # Removes the run's themes whose id or members are not those of `kept` (theme id -> member
    # keys): a resumed run groups again from fresh name vectors (review P18).
    def delete_other_themes(self, run_id: int, kept: Mapping[str, frozenset[str]]) -> int:
        rows = self._connection.execute(
            """
            SELECT item_id, attributes->>'theme_id', attributes->'keys'
            FROM knowledge_items WHERE run_id = %s AND kind = 'theme'
            """,
            (run_id,),
        ).fetchall()
        stale = [
            int(item_id)
            for item_id, theme_id, keys in rows
            if kept.get(str(theme_id)) != frozenset(str(key) for key in keys or ())
        ]
        return self.delete_items(stale) if stale else 0

    # The words' stems in the language's text search configuration (snowball); a stop word has none.
    def stems(self, words: Sequence[str], language: str) -> dict[str, str]:
        rows = self._connection.execute(
            """
            SELECT word, (SELECT lexeme FROM unnest(to_tsvector(%s::regconfig, word)) LIMIT 1)
            FROM unnest(%s::text[]) AS word
            """,
            (TEXT_SEARCH_CONFIGS[language], list(words)),
        ).fetchall()
        return {str(word): str(stem) for word, stem in rows if stem}

    # The patterns and gaps of a themes run, replacing any written before, in one transaction.
    def write_findings(
        self,
        run_id: int,
        language: str,
        findings: Sequence[tuple[NewItem, Sequence[int], int]],
        units_done: int,
        counters: dict[str, Any],
    ) -> None:
        with self._connection.transaction(), self._connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM knowledge_items WHERE run_id = %s AND kind IN ('pattern', 'gap')",
                (run_id,),
            )
            # A finding counts dossiers or, for the rules of a theme, the themes' rules.
            for item, parents, parent_level in findings:
                self._insert_item(cursor, run_id, language, item, parents, parent_level, ())
            self.progress(run_id, units_done, counters)

    # What the facts say about the products as the rules read it (knowledge_rules.rule_edges): the
    # edges that leave a product, each with the distinct documents of its facts' sources, and the
    # warnings, which are facts without an edge.
    def product_edges(self, run_id: int) -> list[tuple[Any, ...]]:
        return [*self.graph_edges(run_id, "herb:%"), *self.safety_facts(run_id, "herb:%")]

    # Every edge of a facts graph (or those whose source matches `source`), conflicts included,
    # as (src, relation, dst, documents, fact id, support, against, weight, against weight): the
    # weights are those of the books for and against (plan N3). The discovery of the links
    # (knowledge_lbd) reads the whole graph. A `form_of` edge has no fact (None) and no document. The
    # warnings a graph built before consolidation 7 held as edges come from safety_facts.
    def graph_edges(self, run_id: int, source: str = "%") -> list[tuple[Any, ...]]:
        return [
            tuple(row)
            for row in self._connection.execute(
                """
                SELECT e.src_key, e.relation, e.dst_key,
                       ARRAY(SELECT DISTINCT s.source_relative_path FROM knowledge_item_sources s
                             WHERE s.item_id = ANY(e.fact_item_id || e.other_fact_ids)),
                       e.fact_item_id, e.support_count, e.against_count, e.weight,
                       e.against_weight
                FROM kg_edges e
                WHERE e.run_id = %s AND e.src_key LIKE %s AND e.relation <> ALL(%s)
                ORDER BY e.src_key, e.relation, e.dst_key
                """,
                (run_id, source, sorted(SAFETY_RELATIONS)),
            ).fetchall()
        ]

    # The published substances run (it has one Romanian row, which English reads too) and when it
    # was published, or None when there is none (plan 2026-12-18, E1).
    def substances_run(self) -> tuple[int, datetime | None] | None:
        row = self._connection.execute(
            "SELECT run_id, published_utc FROM knowledge_runs WHERE is_active AND level = %s "
            "AND language = %s",
            (SUBSTANCES_LEVEL, RANKING_LANGUAGE),
        ).fetchone()
        return (int(row[0]), row[1]) if row else None

    # A substances run's composition for the graph of a language (E1): the products' Romanian
    # catalog names with each substance's key and answers, and each substance's names and its
    # activities with the answers that gave each.
    def substance_rows(
        self, run_id: int
    ) -> tuple[list[tuple[str, str, int]], dict[str, tuple[str, str, list[tuple[str, int]]]]]:
        contents = [
            (str(herb), str(key), int(answers))
            for herb, key, answers in self._connection.execute(
                """
                SELECT h.ro, c.substance_key, c.answers
                FROM herb_substance_contents c JOIN herbs h ON h.id = c.herb_id
                WHERE c.run_id = %s
                """,
                (run_id,),
            ).fetchall()
        ]
        substances = {
            str(key): (
                str(name_en),
                str(name_ro),
                [
                    (str(entry["activity"]), int(entry.get("answers") or 1))
                    for entry in activities or ()
                    if isinstance(entry, dict) and entry.get("activity") in ACTIVITY_PROPERTIES
                ],
            )
            for key, name_en, name_ro, activities in self._connection.execute(
                "SELECT substance_key, name_en, name_ro, activities FROM herb_substances "
                "WHERE run_id = %s",
                (run_id,),
            ).fetchall()
        }
        return contents, substances

    # The edges a substances run wrote from a model's knowledge (plan 2026-12-15, A9), as (src,
    # relation, dst, answers): product contains constituent and constituent has property. They live
    # under the substances run, so graph_edges of a facts run never returns them; the links and the
    # dreams read
    # them apart from the facts (knowledge_model_edges), never as evidence.
    def model_edges(self, run_id: int) -> list[tuple[str, str, str, int]]:
        return [
            (str(src), str(relation), str(dst), int(support))
            for src, relation, dst, support in self._connection.execute(
                """
                SELECT src_key, relation, dst_key, support_count FROM kg_edges
                WHERE run_id = %s AND origin = 'model'
                ORDER BY src_key, relation, dst_key
                """,
                (run_id,),
            ).fetchall()
        ]

    # The warnings and interactions of a facts run between two nodes that passed the signature of
    # their relation, in the format of graph_edges (plan 2026-12-14, 4.5): no edge of the graph says
    # them, and the levels above must not lose them. A fact carried without sources is left out.
    def safety_facts(self, run_id: int, source: str = "%") -> list[tuple[Any, ...]]:
        return [
            tuple(row)
            for row in self._connection.execute(
                """
                SELECT i.attributes->>'src_key', i.attributes->>'relation',
                       i.attributes->>'dst_key',
                       ARRAY(SELECT DISTINCT s.source_relative_path FROM knowledge_item_sources s
                             WHERE s.item_id = i.item_id),
                       i.item_id, (i.attributes->>'support_count')::integer,
                       (i.attributes->>'against_count')::integer,
                       COALESCE((i.attributes->>'weight')::double precision, 0),
                       COALESCE((i.attributes->>'against_weight')::double precision, 0)
                FROM knowledge_items i
                WHERE i.run_id = %s AND i.kind = 'fact' AND i.source_count > 0
                  AND i.attributes->>'relation' = ANY(%s) AND i.attributes->>'src_key' LIKE %s
                  AND (i.attributes->>'edge_rejected' = %s
                       OR EXISTS (SELECT 1 FROM kg_edges e WHERE e.fact_item_id = i.item_id))
                ORDER BY 1, 2, 3
                """,
                (run_id, sorted(SAFETY_RELATIONS), source, RELATION_REMOVED),
            ).fetchall()
        ]

    # The facts of a facts run naming a condition, edge or not (a fact outside its relation's
    # signature has none), with their relation, keys and documents: what the links' novelty filter
    # reads besides the edges.
    def condition_facts(self, run_id: int) -> list[tuple[str, tuple[str | None, ...], list[str]]]:
        rows = self._connection.execute(
            """
            SELECT i.attributes->>'relation',
                   ARRAY[i.attributes->>'subject_key', i.attributes->>'object_key',
                         i.attributes->>'src_key', i.attributes->>'dst_key'],
                   ARRAY(SELECT DISTINCT s.source_relative_path FROM knowledge_item_sources s
                         WHERE s.item_id = i.item_id)
            FROM knowledge_items i
            WHERE i.run_id = %s AND i.kind = 'fact'
              AND (i.attributes->>'object_key' LIKE 'condition:%%'
                   OR i.attributes->>'subject_key' LIKE 'condition:%%'
                   OR i.attributes->>'dst_key' LIKE 'condition:%%'
                   OR i.attributes->>'src_key' LIKE 'condition:%%')
            """,
            (run_id,),
        ).fetchall()
        return [
            (str(relation or ""), tuple(keys), list(documents))
            for relation, keys, documents in rows
        ]

    # The vectors of a dossiers run's condition and product dossiers, by subject key.
    def dossier_vectors(self, run_id: int) -> dict[str, np.ndarray]:
        rows = self._connection.execute(
            """
            SELECT subject_key, embedding::real[] FROM knowledge_items
            WHERE run_id = %s AND kind = 'dossier' AND subject_key IS NOT NULL
              AND embedding IS NOT NULL AND attributes->>'subject_type' = ANY(%s)
            """,
            (run_id, ["condition", "herb"]),
        ).fetchall()
        return {str(key): np.asarray(vector, dtype=np.float32) for key, vector in rows}

    # The passages the given facts cite, in citation order, each with the section path of its
    # fragment (empty once the fragment left the index): what the links' validation reads (plan
    # 6.5).
    def fact_passages(self, item_ids: Sequence[int], language: str) -> dict[int, list[Passage]]:
        rows = self._connection.execute(
            """
            WITH headings AS (
                SELECT DISTINCT ON (text_sha256) text_sha256, heading FROM chunks
                WHERE language = %s
                ORDER BY text_sha256, source_relative_path, line_start
            )
            SELECT l.item_id, e.text, COALESCE(h.heading, ''), e.text_sha256, e.span_start,
                   e.span_end
            FROM knowledge_item_evidence l
            JOIN knowledge_evidence e USING (evidence_id)
            LEFT JOIN headings h ON h.text_sha256 = e.text_sha256
            WHERE l.item_id = ANY(%s)
            ORDER BY l.item_id, l.position
            """,
            (language, list(item_ids)),
        ).fetchall()
        found: dict[int, list[Passage]] = {}
        for item_id, text, heading, sha, start, end in rows:
            found.setdefault(int(item_id), []).append(
                Passage(str(text), str(heading), str(sha), int(start), int(end))
            )
        return found

    def item_bodies(self, item_ids: Sequence[int]) -> dict[int, str]:
        rows = self._connection.execute(
            "SELECT item_id, body FROM knowledge_items WHERE item_id = ANY(%s)", (list(item_ids),)
        ).fetchall()
        return {int(item_id): str(body) for item_id, body in rows}

    # The rules of a themes run, replacing any written before, in one transaction; each rule's
    # parents are the facts of its instances. Returns the item id of every rule by its key.
    def write_rules(
        self,
        run_id: int,
        language: str,
        rules: Sequence[tuple[str, NewItem, Sequence[int]]],
        units_done: int,
        counters: dict[str, Any],
    ) -> dict[str, int]:
        # What _insert_item does for one item, for all the rules at once: the items in one batch,
        # their facts copied in, then one statement each for the sources, the links, the ancestors
        # and the counts (review X11).
        written: dict[str, int] = {}
        with self._connection.transaction(), self._connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM knowledge_items WHERE run_id = %s AND kind = 'rule'", (run_id,)
            )
            if rules:
                cursor.executemany(
                    """
                    INSERT INTO knowledge_items (run_id, kind, subject_key, body, attributes,
                                                 input_sha256, source_count, ancestor_count,
                                                 origin)
                    VALUES (%s, %s, %s, %s, %s, %s, 0, 0, 'corpus') RETURNING item_id
                    """,
                    [
                        (
                            run_id,
                            item.kind,
                            item.subject_key,
                            item.body,
                            Jsonb(item.attributes),
                            item.input_sha256,
                        )
                        for _, item, _ in rules
                    ],
                    returning=True,
                )
                ids: list[int] = []
                while True:
                    row = cursor.fetchone()
                    assert row is not None
                    ids.append(int(row[0]))
                    if not cursor.nextset():
                        break
                written = {key: item_id for (key, _, _), item_id in zip(rules, ids, strict=True)}
                cursor.execute(
                    "CREATE TEMP TABLE rule_facts (item_id BIGINT, fact_id BIGINT) ON COMMIT DROP"
                )
                with cursor.copy("COPY rule_facts (item_id, fact_id) FROM STDIN") as copy:
                    for item_id, (_, _, facts) in zip(ids, rules, strict=True):
                        for fact_id in dict.fromkeys(facts):
                            copy.write_row((item_id, fact_id))
                cursor.execute(
                    """
                    INSERT INTO knowledge_item_sources (item_id, language, text_sha256,
                        source_relative_path, line_start, line_end)
                    SELECT DISTINCT f.item_id, s.language, s.text_sha256, s.source_relative_path,
                           s.line_start, s.line_end
                    FROM rule_facts f JOIN knowledge_item_sources s ON s.item_id = f.fact_id
                    ON CONFLICT DO NOTHING
                    """
                )
                cursor.execute(
                    """
                    INSERT INTO knowledge_links (child_item_id, parent_item_id)
                    SELECT item_id, fact_id FROM rule_facts
                    """
                )
                cursor.execute(
                    """
                    INSERT INTO knowledge_item_ancestors (item_id, ancestor_item_id, ancestor_level)
                    SELECT item_id, fact_id, %s FROM rule_facts
                    UNION
                    SELECT f.item_id, a.ancestor_item_id, a.ancestor_level
                    FROM rule_facts f JOIN knowledge_item_ancestors a ON a.item_id = f.fact_id
                    ON CONFLICT DO NOTHING
                    """,
                    (FACTS_LEVEL,),
                )
                cursor.execute(
                    """
                    UPDATE knowledge_items i SET
                        source_count = (SELECT count(*) FROM knowledge_item_sources s
                                        WHERE s.item_id = i.item_id),
                        ancestor_count = (SELECT count(*) FROM knowledge_item_ancestors a
                                          WHERE a.item_id = i.item_id)
                    WHERE i.item_id = ANY(%s)
                    """,
                    (ids,),
                )
            self.progress(run_id, units_done, counters)
        return written

    # One item of the links in one transaction: its sources are those of the facts it rests on
    # and the fragments that confirmed it; the dossiers, themes and rules it read are ancestors
    # (`context`, by level), not sources.
    def write_derived(
        self,
        run_id: int,
        language: str,
        item: NewItem,
        fact_ids: Sequence[int],
        context: Mapping[int, Sequence[int]],
        fragments: Sequence[Fragment],
        units_done: int,
        counters: dict[str, Any],
        origin: str = "corpus",
        verification: str | None = None,
    ) -> int:
        with self._connection.transaction(), self._connection.cursor() as cursor:
            item_id = self._insert_item(
                cursor,
                run_id,
                language,
                item,
                fact_ids,
                FACTS_LEVEL,
                fragments,
                context=context,
                origin=origin,
                verification=verification,
            )
            self.progress(run_id, units_done, counters)
        return item_id

    # The dreams' archive taken over into a new epoch (plan 2026-12-15, X6), on the server in one
    # transaction: the given items, each with its patch merged into its attributes and
    # `carried_from` set, the questions that name them (`hypothesis_item_id`, remapped), and their
    # sources, links, ancestors and evidence. Returns the new item id of each copied one.
    def copy_items(self, run_id: int, patches: Mapping[int, Mapping[str, Any]]) -> dict[int, int]:
        if not patches:
            return {}
        ids = list(patches)
        columns = (
            "kind, subject_key, body, input_sha256, origin, verification_status, source_count, "
            "ancestor_count, embedding, vector_item_id"
        )
        copied = ", ".join(f"i.{name.strip()}" for name in columns.split(","))
        with self._connection.transaction(), self._connection.cursor() as cursor:
            rows = cursor.execute(
                f"""
                INSERT INTO knowledge_items (run_id, attributes, {columns})
                SELECT %s, i.attributes || p.patch || jsonb_build_object('carried_from', i.item_id),
                       {copied}
                FROM unnest(%s::bigint[], %s::jsonb[]) AS p(item_id, patch)
                JOIN knowledge_items i USING (item_id)
                ORDER BY i.item_id
                RETURNING item_id, (attributes->>'carried_from')::bigint
                """,
                (run_id, ids, [Jsonb(dict(patches[i])) for i in ids]),
            ).fetchall()
            mapping = {int(old): int(new) for new, old in rows}
            olds, news = list(mapping), list(mapping.values())
            rows = cursor.execute(
                f"""
                INSERT INTO knowledge_items (run_id, attributes, {columns})
                SELECT %s, i.attributes || jsonb_build_object(
                           'hypothesis_item_id', m.new_id, 'carried_from', i.item_id),
                       {copied}
                FROM knowledge_items i
                JOIN unnest(%s::bigint[], %s::bigint[]) AS m(old_id, new_id)
                  ON (i.attributes->>'hypothesis_item_id')::bigint = m.old_id
                WHERE i.kind = 'question'
                  AND i.run_id IN (SELECT run_id FROM knowledge_items WHERE item_id = ANY(%s))
                ORDER BY i.item_id
                RETURNING item_id, (attributes->>'carried_from')::bigint
                """,
                (run_id, olds, news, olds),
            ).fetchall()
            mapping.update({int(old): int(new) for new, old in rows})
            olds, news = list(mapping), list(mapping.values())
            pairs = "unnest(%(olds)s::bigint[], %(news)s::bigint[]) AS m(old_id, new_id)"
            for statement in (
                f"""
                INSERT INTO knowledge_item_sources (item_id, language, text_sha256,
                    source_relative_path, line_start, line_end)
                SELECT m.new_id, s.language, s.text_sha256, s.source_relative_path, s.line_start,
                       s.line_end
                FROM knowledge_item_sources s JOIN {pairs} ON s.item_id = m.old_id
                """,
                f"""
                INSERT INTO knowledge_links (child_item_id, parent_item_id, parent_text_sha256)
                SELECT m.new_id, COALESCE(p.new_id, l.parent_item_id), l.parent_text_sha256
                FROM knowledge_links l JOIN {pairs} ON l.child_item_id = m.old_id
                LEFT JOIN unnest(%(olds)s::bigint[], %(news)s::bigint[]) AS p(old_id, new_id)
                  ON p.old_id = l.parent_item_id
                """,
                f"""
                INSERT INTO knowledge_item_ancestors (item_id, ancestor_item_id, ancestor_level)
                SELECT m.new_id, COALESCE(p.new_id, a.ancestor_item_id), a.ancestor_level
                FROM knowledge_item_ancestors a JOIN {pairs} ON a.item_id = m.old_id
                LEFT JOIN unnest(%(olds)s::bigint[], %(news)s::bigint[]) AS p(old_id, new_id)
                  ON p.old_id = a.ancestor_item_id
                """,
                f"""
                INSERT INTO knowledge_item_evidence (item_id, evidence_id, position)
                SELECT m.new_id, e.evidence_id, e.position
                FROM knowledge_item_evidence e JOIN {pairs} ON e.item_id = m.old_id
                """,
            ):
                cursor.execute(statement, {"olds": olds, "news": news})
        return mapping

    # Closes an open-ended run (a dreams epoch): its unit total becomes what it wrote, then ready.
    def finish_open_run(self, run_id: int, units_done: int, counters: dict[str, Any]) -> None:
        with self._connection.transaction():
            self._connection.execute(
                "UPDATE knowledge_runs SET units_total = %s, units_done = %s WHERE run_id = %s",
                (units_done, units_done, run_id),
            )
            self.set_status(run_id, "ready", counters)

    # Merges the given keys into the attributes of each item, in one transaction: the dreams keep
    # their population's Elo and `seen` there (plan 2026-12-08, 9.1).
    def update_item_attributes(self, updates: Mapping[int, Mapping[str, Any]]) -> None:
        if not updates:
            return
        with self._connection.transaction(), self._connection.cursor() as cursor:
            for item_id, patch in updates.items():
                cursor.execute(
                    "UPDATE knowledge_items SET attributes = attributes || %s WHERE item_id = %s",
                    (Jsonb(dict(patch)), item_id),
                )

    # The units a links run wrote (a resumed run skips them).
    def run_units(self, run_id: int) -> set[str]:
        rows = self._connection.execute(
            "SELECT attributes->>'unit' FROM knowledge_items WHERE run_id = %s", (run_id,)
        ).fetchall()
        return {str(unit) for (unit,) in rows if unit}

    # The items of the given kinds of a run, as a new links run carries them: id, kind, text,
    # attributes and verification status.
    def run_items(
        self, run_id: int, kinds: Sequence[str]
    ) -> list[tuple[int, str, str, dict[str, Any], str | None]]:
        rows = self._connection.execute(
            """
            SELECT item_id, kind, body, attributes, verification_status FROM knowledge_items
            WHERE run_id = %s AND kind = ANY(%s) ORDER BY item_id
            """,
            (run_id, list(kinds)),
        ).fetchall()
        return [
            (int(item_id), str(kind), str(body), dict(attributes), status)
            for item_id, kind, body, attributes, status in rows
        ]

    # The rules of a themes run by their key (knowledge_rules.Rule.key).
    def rule_items(self, run_id: int) -> dict[str, int]:
        rows = self._connection.execute(
            """
            SELECT item_id, attributes->>'conclusion', attributes->>'body_relation',
                   attributes->>'body_key', attributes->>'target_key'
            FROM knowledge_items WHERE run_id = %s AND kind = 'rule'
            """,
            (run_id,),
        ).fetchall()
        return {
            f"{conclusion}|{relation}|{body}|{target}": int(item_id)
            for item_id, conclusion, relation, body, target in rows
        }

    # The themes of a themes run: item id, name and member keys.
    def theme_items(self, run_id: int) -> list[tuple[int, str, frozenset[str]]]:
        rows = self._connection.execute(
            """
            SELECT item_id, attributes->>'title', attributes->'keys' FROM knowledge_items
            WHERE run_id = %s AND kind = 'theme' ORDER BY item_id
            """,
            (run_id,),
        ).fetchall()
        return [
            (int(item_id), str(title), frozenset(str(key) for key in keys or ()))
            for item_id, title, keys in rows
        ]

    # The condition and product dossiers of a dossiers run by subject key: item id and body.
    def dossier_items(self, run_id: int, keys: Sequence[str]) -> dict[str, tuple[int, str]]:
        rows = self._connection.execute(
            """
            SELECT subject_key, item_id, body FROM knowledge_items
            WHERE run_id = %s AND kind = 'dossier' AND subject_key = ANY(%s)
            """,
            (run_id, list(keys)),
        ).fetchall()
        return {str(key): (int(item_id), str(body)) for key, item_id, body in rows}

    # The later of two items of the given kinds of a run whose vectors are this close (cosine).
    def near_duplicates(self, run_id: int, kinds: Sequence[str], cosine: float) -> list[int]:
        rows = self._connection.execute(
            """
            SELECT DISTINCT b.item_id
            FROM knowledge_items a
            JOIN knowledge_items b ON b.run_id = a.run_id AND b.kind = a.kind
                                   AND b.item_id > a.item_id
            WHERE a.run_id = %s AND a.kind = ANY(%s)
              AND a.embedding IS NOT NULL AND b.embedding IS NOT NULL
              AND (a.embedding <=> b.embedding) <= %s
            """,
            (run_id, list(kinds), 1.0 - cosine),
        ).fetchall()
        return [int(item_id) for (item_id,) in rows]

    def delete_items(self, item_ids: Sequence[int]) -> int:
        cursor = self._connection.execute(
            "DELETE FROM knowledge_items WHERE item_id = ANY(%s)", (list(item_ids),)
        )
        return cursor.rowcount

    def item_counts(self, run_id: int) -> dict[str, int]:
        rows = self._connection.execute(
            "SELECT kind, count(*) FROM knowledge_items WHERE run_id = %s GROUP BY kind",
            (run_id,),
        ).fetchall()
        return {kind: int(count) for kind, count in rows}

    # Switch the active run of the language and level in one transaction. The run must be complete:
    # every unit done and every item embedded, or every item of `vector_kinds` for a level whose
    # other items' vectors nothing reads.
    def publish(
        self, run_id: int, language: str, level: int, vector_kinds: Sequence[str] | None = None
    ) -> None:
        with self._connection.transaction():
            row = self._connection.execute(
                """
                SELECT r.units_done = r.units_total,
                       NOT EXISTS (SELECT 1 FROM knowledge_items i
                                   WHERE i.run_id = r.run_id AND i.embedding IS NULL
                                     AND i.vector_item_id IS NULL
                                     AND (%(kinds)s::text[] IS NULL OR i.kind = ANY(%(kinds)s)))
                FROM knowledge_runs r
                WHERE r.run_id = %(run)s AND r.status = 'ready' AND NOT r.counters ? 'sample'
                FOR UPDATE
                """,
                {"run": run_id, "kinds": None if vector_kinds is None else list(vector_kinds)},
            ).fetchone()
            if row is None or not (row[0] and row[1]):
                raise RuntimeError("KNOWLEDGE_RUN_INCOMPLETE: the run is not ready to publish")
            self._connection.execute(
                """
                UPDATE knowledge_runs SET is_active = false
                WHERE language = %s AND level = %s AND is_active
                """,
                (language, level),
            )
            self._connection.execute(
                """
                UPDATE knowledge_runs SET is_active = true, published_utc = now()
                WHERE run_id = %s
                """,
                (run_id,),
            )
            self._delete_superseded(language)

    # Only the active run of a language and level is read; the inactive runs it superseded (ready,
    # or paused or failed and older than it) only take space. Their items, sources, links and graph
    # edges go with them (ON DELETE CASCADE). A run whose items a run of another level still builds
    # on stays, so published dossiers keep their facts as sources; the later levels go first, so a
    # lower run held only by them goes in the same pass. A level without an active run is left alone.
    def _delete_superseded(self, language: str) -> None:
        levels = self._connection.execute(
            "SELECT DISTINCT level FROM knowledge_runs WHERE language = %s ORDER BY level DESC",
            (language,),
        ).fetchall()
        for (level,) in levels:
            self._connection.execute(
                """
                DELETE FROM knowledge_runs r
                USING knowledge_runs a
                WHERE a.language = %s AND a.level = %s AND a.is_active
                  AND r.language = a.language AND r.level = a.level AND NOT r.is_active
                  AND (r.status = 'ready'
                       OR (r.status IN ('paused', 'failed') AND r.created_utc < a.created_utc))
                  AND NOT EXISTS (
                      SELECT 1
                      FROM knowledge_items i
                      JOIN knowledge_item_ancestors x ON x.ancestor_item_id = i.item_id
                      JOIN knowledge_items d ON d.item_id = x.item_id
                      WHERE i.run_id = r.run_id AND d.run_id <> r.run_id
                  )
                """,
                (language, level),
            )
        self._delete_orphan_evidence()
