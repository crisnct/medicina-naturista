"""Short snapshot/cache transactions and atomic publication of source-polarity generations."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from backend.ai import db
from backend.ai.condition_repository import CatalogUnavailable
from backend.ai.herb_alignment import align_english
from backend.ai.herb_association_classification import (
    Answer,
    Work,
    relation_id,
    semantic_config,
)
from backend.ai.herb_association_rules import (
    POSITIVE_RANKING_VERSION,
    Decision,
    IndexedPassage,
    NameMatcher,
    content_hash,
    extract_units,
    source_context,
)
from backend.ai.herb_index_catalog import (
    fingerprint_rows,
    normalize_herb_name,
    product_form_names,
    read_condition_catalog,
    read_index_catalogs,
    read_primary_names,
)
from backend.ai.index_state import INDEX_LOCK, IndexUnavailable, read_metadata
from backend.config import Settings
from backend.core.errors import ApplicationError
from backend.core.language import current_language
from backend.core.operation_context import checkpoint, remaining_timeout
from backend.core.texts import tr

ACTIVE_KEY = "herb_positive_active_run"
WRITE_LOCK_ATTEMPTS = 12
WRITE_LOCK_WAIT_SECONDS = 5


def active_key() -> str:
    return ACTIVE_KEY if current_language() == "ro" else ACTIVE_KEY + "_en"


def unavailable(stale: bool = False) -> ApplicationError:
    return ApplicationError(
        "POSITIVE_RANKING_STALE" if stale else "POSITIVE_RANKING_NOT_READY",
        tr("errors.positive_ranking_stale" if stale else "errors.positive_ranking_not_ready"),
        503,
    )


@dataclass(frozen=True)
class Snapshot:
    manifest: dict[str, Any]
    active: str | None
    herb_ids: tuple[int, ...]
    names: dict[int, str]
    conditions: dict[int, str]
    works: tuple[Work, ...]
    categories: tuple[tuple[int, str], ...] = ()
    condition_synonyms: dict[int, tuple[str, ...]] = field(default_factory=dict)
    preferred_names: dict[str, int] = field(default_factory=dict)
    # The common names resolved to a reference species (reference_species).
    reference_count: int = 0


# Only regional aliases yield to a unique primary Romanian name; other collisions stay ambiguous.
def _preferred_names(catalog: list, aliases: list) -> dict[str, int]:
    roles: dict[str, dict[int, set[str]]] = {}
    for identifier, _, _, latin, romanian, english in catalog:
        for name, role in ((romanian, "ro"), (latin, "latin"), (english, "en")):
            if name:
                roles.setdefault(normalize_herb_name(name), {}).setdefault(identifier, set()).add(
                    role
                )
    for identifier, name, role in aliases:
        roles.setdefault(normalize_herb_name(name), {}).setdefault(identifier, set()).add(role)
    result = {}
    for name, owners in roles.items():
        primary = [identifier for identifier, kinds in owners.items() if "ro" in kinds]
        if len(owners) > 1 and len(primary) == 1:
            preferred = primary[0]
            if all(
                identifier == preferred or kinds == {"ro_regional"}
                for identifier, kinds in owners.items()
            ):
                result[name] = preferred
    return result


# One species for each Romanian product name several species share (plan 2026-12-11, C1): the one
# whose Latin name the most Romanian fragments write, then the one with most catalog names, then
# the lowest id. The common name's mentions are attributed to it; the others keep their explicit
# mentions only. Computed from the corpus and the catalog, never written into the catalog.
def reference_species(connection: Connection) -> dict[str, tuple[int, str, int, int, int]]:
    shared: dict[str, list[tuple[int, str]]] = {}
    for identifier, romanian, latin in connection.execute(
        "SELECT id,ro,latin FROM herbs ORDER BY id"
    ).fetchall():
        name = normalize_herb_name(romanian or "")
        if name:
            shared.setdefault(name, []).append((identifier, latin or ""))
    shared = {name: species for name, species in shared.items() if len(species) > 1}
    if not shared:
        return {}
    # Read once and matched here: the same substring count in SQL outlasts the statement timeout.
    # Only the Latin names whose first word the fragment writes are looked for.
    by_first: dict[str, list[tuple[int, str]]] = {}
    for items in shared.values():
        for identifier, latin in items:
            words = re.findall(r"\w+", latin.lower())
            if words:
                by_first.setdefault(words[0], []).append((identifier, latin.lower()))
    written: dict[int, int] = {}
    for (text,) in connection.execute("SELECT text FROM chunks WHERE language='ro'"):
        checkpoint()
        lowered = text.lower()
        for word in set(re.findall(r"\w+", lowered)) & by_first.keys():
            for identifier, latin in by_first[word]:
                if latin in lowered:
                    written[identifier] = written.get(identifier, 0) + 1
    aliases = dict(
        connection.execute(
            "SELECT herb_id,count(*)::int FROM herb_aliases GROUP BY herb_id"
        ).fetchall()
    )
    result = {}
    for name, items in shared.items():
        chosen, latin = min(
            items, key=lambda item: (-written.get(item[0], 0), -aliases.get(item[0], 0), item[0])
        )
        result[name] = (chosen, latin, written.get(chosen, 0), aliases.get(chosen, 0), len(items))
    return result


@dataclass(frozen=True)
class _Catalogs:
    # Every manifest field but the corpus ones (chunks, documents).
    manifest: dict[str, Any]
    active: str | None
    herb_ids: tuple[int, ...]
    catalog: list
    aliases: list


# The stored index metadata the manifest hashes as "base", and the published run.
def _sync_metadata(connection: Connection) -> tuple[dict[str, str], str | None]:
    values: dict[str, str] = dict(
        connection.execute("SELECT key,value FROM sync_metadata").fetchall()
    )
    # The time of the last sync says nothing about the content (review 2026-12-15, P1).
    base = {
        key: value
        for key, value in values.items()
        if not key.startswith(ACTIVE_KEY) and key != "last_synced_utc"
    }
    return base, values.get(active_key())


def _product_rows(connection: Connection) -> tuple[list, list]:
    catalog = connection.execute(
        "SELECT id,category,family,latin,ro,en FROM herbs ORDER BY id"
    ).fetchall()
    aliases = connection.execute(
        "SELECT herb_id,name,kind FROM herb_aliases ORDER BY herb_id,kind,name"
    ).fetchall()
    return catalog, aliases


# The manifest's part that reads no corpus: the index metadata and the condition and product
# catalogs, a few thousand rows. snapshot() adds the chunks and the documents to it.
def _catalogs(connection: Connection) -> _Catalogs:
    metadata = read_metadata(connection)
    _, herb_ids, _, _, condition_fp, herb_fp = read_index_catalogs(connection)
    base, active = _sync_metadata(connection)
    catalog, aliases = _product_rows(connection)
    manifest = {
        "version": POSITIVE_RANKING_VERSION,
        "language": current_language(),
        "generation": metadata.index_generation,
        "base": content_hash(base),
        "conditions": condition_fp,
        "herbs": herb_fp,
        "catalog": content_hash([catalog, aliases]),
    }
    return _Catalogs(manifest, active, herb_ids, catalog, aliases)


# One digest, in SQL, of every column the condition fingerprint and the catalog hash read.
_CATALOG_SIGNATURE_SQL = (
    "SELECT (SELECT md5(string_agg(ROW(id,category,family,latin,ro,en)::text, chr(30) "
    "ORDER BY id)) FROM herbs),"
    "(SELECT md5(string_agg(ROW(herb_id,name,kind)::text, chr(30) ORDER BY herb_id,kind,name)) "
    "FROM herb_aliases),"
    "(SELECT md5(string_agg(ROW(id,name,en)::text, chr(30) ORDER BY id)) FROM medical_conditions),"
    "(SELECT md5(string_agg(ROW(medical_condition_id,synonym)::text, chr(30) "
    "ORDER BY medical_condition_id,synonym)) FROM medical_condition_synonyms)"
)
# (signature, condition fingerprint, catalog hash) of the last catalogs the card read: the
# fingerprint validates every condition term (a third of a second), so it is redone only when
# the signature changes.
_light_catalogs: tuple[tuple[Any, ...], str, str] | None = None


# The manifest's fields the learning card can afford, about 30 ms. The herb fingerprint is left
# out: a second of name validation, computed from the herbs and aliases rows that "catalog"
# hashes whole, so it never changes alone. The generation is taken as stored, without the index
# validation of read_metadata.
def _light_manifest(connection: Connection) -> tuple[dict[str, Any], str | None]:
    global _light_catalogs
    row = connection.execute(_CATALOG_SIGNATURE_SQL).fetchone()
    signature = tuple(row) if row is not None else ()
    cached = _light_catalogs
    if cached is None or cached[0] != signature:
        catalog, aliases = _product_rows(connection)
        cached = (
            signature,
            fingerprint_rows(read_condition_catalog(connection)[1]),
            content_hash([catalog, aliases]),
        )
        _light_catalogs = cached
    base, active = _sync_metadata(connection)
    manifest = {
        "version": POSITIVE_RANKING_VERSION,
        "language": current_language(),
        "generation": base.get("index_generation"),
        "base": content_hash(base),
        "conditions": cached[1],
        "catalog": cached[2],
    }
    return manifest, active


# The fields of the published run's manifest (current language) that no longer match, among those
# that read no corpus: the learning card's view of what active_run would refuse, without hashing
# every chunk. The chunks and documents change only with a new index generation, which the card
# sees on its own. None without a published run or with a condition catalog that cannot be read.
def published_drift(connection: Connection) -> frozenset[str] | None:
    schema = connection.execute("SELECT to_regclass('herb_positive_runs')").fetchone()
    if schema is None or not schema[0]:
        return None
    try:
        manifest, active = _light_manifest(connection)
    except CatalogUnavailable:
        return None
    if not active:
        return None
    try:
        UUID(active)
    except ValueError:
        return None
    row = connection.execute(
        "SELECT manifest FROM herb_positive_runs WHERE run_id=%s AND status='ready'",
        (active,),
    ).fetchone()
    if row is None or not isinstance(row[0], dict):
        return None
    return frozenset(key for key, value in manifest.items() if row[0].get(key) != value)


def snapshot(connection: Connection) -> Snapshot:
    head = _catalogs(connection)
    active, herb_ids, catalog, aliases = head.active, head.herb_ids, head.catalog, head.aliases
    # Content hashes of the stored text protect against edits that bypass normal generation
    # publication. Unlike xmin they survive pg_dump/pg_restore, which rewrites every row. The
    # vectors are left out: the rankings never read them (review 2026-12-15, P1).
    chunks = connection.execute(
        "SELECT chunk_id,source_relative_path,source_sha256,text_sha256,heading,"
        "primary_medical_conditions,md5(text) "
        "FROM chunks WHERE language=%s ORDER BY chunk_id",
        (current_language(),),
    ).fetchall()
    documents = connection.execute(
        "SELECT relative_path,sha256,md5(d::text) FROM documents d WHERE (CASE WHEN starts_with(relative_path, 'en/') THEN 'en' ELSE 'ro' END)=%s ORDER BY relative_path",
        (current_language(),),
    ).fetchall()
    manifest = {
        **head.manifest,
        "chunks": content_hash(chunks),
        "documents": content_hash(documents),
    }
    conditions: dict[int, str] = dict(
        connection.execute("SELECT id,name FROM medical_conditions ORDER BY id").fetchall()
    )
    synonyms: dict[int, list[str]] = {identifier: [] for identifier in conditions}
    for identifier, synonym in connection.execute(
        "SELECT medical_condition_id,synonym FROM medical_condition_synonyms "
        "ORDER BY medical_condition_id,id"
    ).fetchall():
        synonyms[identifier].append(synonym)
    for identifier, english in connection.execute(
        "SELECT id,en FROM medical_conditions ORDER BY id"
    ).fetchall():
        if normalize_herb_name(english) not in {
            normalize_herb_name(term) for term in (conditions[identifier], *synonyms[identifier])
        }:
            synonyms[identifier].append(english)
    return Snapshot(
        manifest,
        active,
        herb_ids,
        {
            r[0]: ((r[5] or r[3]) if current_language() == "en" else r[4])
            + (f" ({r[3]})" if r[3] else "")
            for r in catalog
        },
        conditions,
        (),
        tuple((r[0], r[1]) for r in catalog),
        {identifier: tuple(terms) for identifier, terms in synonyms.items()},
        _preferred_names(catalog, aliases),
    )


def read_answers(connection: Connection, keys: list[str]) -> dict[str, Answer]:
    rows = connection.execute(
        "SELECT cache_key,local_condition,recommendation,prohibition FROM herb_positive_answers "
        "WHERE cache_key=ANY(%s)",
        (keys,),
    ).fetchall()
    return {key: Answer(condition, yes, no) for key, condition, yes, no in rows}


def evidence_rows(connection: Connection, run_id: str) -> list:
    return connection.execute(
        "SELECT identity,chunk_id,herb_id,medical_condition_id,unit_start,unit_end,"
        "mention_start,mention_end,label,origin,rule_code,cache_key,provenance "
        "FROM herb_positive_evidence WHERE run_id=%s ORDER BY identity",
        (run_id,),
    ).fetchall()


def assert_integrity(connection: Connection, run_id: str, expected: int, digest: str) -> None:
    crossed = connection.execute(
        "SELECT EXISTS(SELECT 1 FROM herb_positive_evidence e JOIN chunks c USING(chunk_id) JOIN herb_positive_runs r USING(run_id) WHERE e.run_id=%s AND c.language<>r.language)",
        (run_id,),
    ).fetchone()
    if crossed and crossed[0]:
        raise ValueError("POSITIVE_LANGUAGE_MISMATCH")
    rows = evidence_rows(connection, run_id)
    if len(rows) != expected or content_hash(rows) != digest:
        raise ValueError("POSITIVE_INCOMPLETE_EVIDENCE")
    invalid = connection.execute(
        "WITH expected_pairs AS (SELECT herb_id,medical_condition_id,"
        "count(*) FILTER(WHERE label='positive')::int p,"
        "count(*) FILTER(WHERE label='caution')::int c,"
        "count(*) FILTER(WHERE label='mixed')::int m,"
        "count(*) FILTER(WHERE label='unclear')::int u "
        "FROM herb_positive_evidence WHERE run_id=%s GROUP BY herb_id,medical_condition_id),"
        "actual AS (SELECT herb_id,medical_condition_id,positive_count p,caution_count c,"
        "mixed_count m,unclear_count u FROM herb_positive_pairs WHERE run_id=%s) "
        "SELECT EXISTS((SELECT * FROM expected_pairs EXCEPT SELECT * FROM actual) UNION ALL "
        "(SELECT * FROM actual EXCEPT SELECT * FROM expected_pairs))",
        (run_id, run_id),
    ).fetchone()
    mismatch = connection.execute(
        "WITH expected AS (SELECT h.id herb_id,count(p.medical_condition_id)::int ranking "
        "FROM herbs h LEFT JOIN herb_positive_pairs p ON p.herb_id=h.id AND p.run_id=%s "
        "AND p.state='positive' GROUP BY h.id), actual AS (SELECT herb_id,ranking "
        "FROM herb_positive_rankings WHERE run_id=%s) "
        "SELECT EXISTS((SELECT * FROM expected EXCEPT SELECT * FROM actual) UNION ALL "
        "(SELECT * FROM actual EXCEPT SELECT * FROM expected))",
        (run_id, run_id),
    ).fetchone()
    if invalid is None or mismatch is None or invalid[0] or mismatch[0]:
        raise ValueError("POSITIVE_AGGREGATION_MISMATCH")


@dataclass(frozen=True)
class PositiveRepository:
    pool: Callable[[], ConnectionPool] = db.get_pool

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[Connection]:
        with (
            self.pool().connection(timeout=remaining_timeout(5.0)) as connection,
            connection.transaction(),
        ):
            if not write:
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            connection.execute(
                "SELECT set_config('statement_timeout',%s,true)",
                (str(max(1, int(remaining_timeout(30) * 1000))),),
            )
            connection.execute(
                "SELECT set_config('lock_timeout',%s,true)",
                (str(max(1, int(remaining_timeout(2) * 1000))),),
            )
            lock = (
                "SELECT pg_try_advisory_xact_lock(%s)"
                if write
                else "SELECT pg_try_advisory_xact_lock_shared(%s)"
            )
            locked = connection.execute(lock, (INDEX_LOCK,)).fetchone()
            if locked is None or not locked[0]:
                raise IndexUnavailable()
            schema = connection.execute("SELECT to_regclass('herb_positive_runs')").fetchone()
            if schema is None or not schema[0]:
                raise unavailable()
            connection.execute("SELECT set_config('app.language', %s, true)", (current_language(),))
            yield connection
            checkpoint()

    # A write needs the exclusive index lock, which any reader (the web app, the learning popup)
    # holds for a moment; a build must not fail on such a moment, so its writes wait for it.
    @contextmanager
    def waiting_write(self) -> Iterator[Connection]:
        with ExitStack() as stack:
            for attempt in range(1, WRITE_LOCK_ATTEMPTS + 1):
                try:
                    connection = stack.enter_context(self.transaction(write=True))
                    break
                except IndexUnavailable:
                    if attempt == WRITE_LOCK_ATTEMPTS:
                        raise
                    time.sleep(WRITE_LOCK_WAIT_SECONDS)
                    checkpoint()
            yield connection

    def read_snapshot(self) -> Snapshot:
        with self.transaction() as connection:
            data = snapshot(connection)
            reference = reference_species(connection)
            data = replace(
                data,
                preferred_names={
                    **data.preferred_names,
                    **{name: chosen[0] for name, chosen in reference.items()},
                },
                reference_count=len(reference),
            )
            condition_ids, herb_ids, terms, names, _, _ = read_index_catalogs(connection)
            herb_names = product_names(connection, herb_ids, terms, names)
            rows = connection.execute(
                "SELECT chunk_id,source_relative_path,source_sha256,text_sha256,heading,text,"
                "primary_medical_conditions FROM chunks "
                "WHERE cardinality(primary_medical_conditions)>0 AND language=%s ORDER BY chunk_id",
                (current_language(),),
            ).fetchall()
        # Segmentation and matching own no database connection or advisory lock.
        condition_names = tuple(
            (normalize_herb_name(name), tuple(condition_ids[p] for p in positions))
            for name, positions in terms.items()
        )
        herb_matcher = NameMatcher(
            herb_names, product_forms=True, preferred_names=data.preferred_names
        )
        condition_matcher = NameMatcher(condition_names)
        canonical_conditions = {
            normalize_herb_name(name): identifier for identifier, name in data.conditions.items()
        }
        works: list[Work] = []
        categories = dict(data.categories)
        for row in rows:
            checkpoint()
            passage = IndexedPassage(row[0], row[1], row[2], row[3], row[4], row[5], tuple(row[6]))
            for unit in extract_units(
                passage,
                herb_matcher,
                condition_matcher,
                canonical_conditions=canonical_conditions,
                herb_categories=categories,
            ):
                works.extend((unit, candidate) for candidate in unit.candidates)
        return replace(data, works=tuple(works))

    # The model's raw answers: each build judges them again (plan 2026-12-11, P1).
    def cached(self, keys: list[str]) -> dict[str, Answer]:
        if not keys:
            return {}
        with self.transaction() as connection:
            return read_answers(connection, keys)

    def save_cache(self, entries: dict[str, Answer]) -> None:
        with self.transaction(write=True) as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO herb_positive_answers(cache_key,local_condition,recommendation,"
                    "prohibition) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    [
                        (key, a.local_condition, a.recommendation, a.prohibition)
                        for key, a in entries.items()
                    ],
                )

    # The digest the latest run of this model was answered with: what an analysis, or a run with
    # nothing to ask, keys the answers by without reaching the model.
    def analysis_digest(self, semantic: dict[str, Any]) -> str | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT model_digest FROM herb_positive_runs WHERE semantic->>'model'=%s "
                "ORDER BY created_at DESC LIMIT 1",
                (semantic["model"],),
            ).fetchone()
            return row[0] if row else None

    def admit_request(self, run_id: str, maximum: int) -> None:
        with self.transaction(write=True) as connection:
            row = connection.execute(
                "UPDATE herb_positive_runs SET counters=jsonb_set(counters,'{attempts}',"
                "to_jsonb(COALESCE((counters->>'attempts')::int,0)+1)) "
                "WHERE run_id=%s AND status='preparing' "
                "AND COALESCE((counters->>'attempts')::int,0)<%s RETURNING run_id",
                (run_id, maximum),
            ).fetchone()
            if row is None:
                raise ValueError("POSITIVE_REQUEST_LIMIT")

    def create_run(
        self, run_id: str, data: Snapshot, semantic: dict[str, Any], digest: str, resume: bool
    ) -> dict:
        UUID(run_id)
        with self.waiting_write() as connection:
            if snapshot(connection).manifest != data.manifest:
                raise unavailable(True)
            row = connection.execute(
                "SELECT manifest,semantic,model_digest,status,expected_count,evidence_hash FROM herb_positive_runs WHERE run_id=%s FOR UPDATE",
                (run_id,),
            ).fetchone()
            if resume:
                if row is None or row[:3] != (data.manifest, semantic, digest):
                    raise ValueError("POSITIVE_RESUME_INPUT_CHANGED")
                if row[3] == "ready":
                    assert_integrity(connection, run_id, row[4], row[5])
                return {"status": row[3]}
            if row:
                raise ValueError("POSITIVE_RUN_EXISTS")
            connection.execute(
                "INSERT INTO herb_positive_runs(run_id,status,manifest,semantic,model_digest,expected_active,expected_count) VALUES(%s,'preparing',%s,%s,%s,%s,%s)",
                (
                    run_id,
                    Jsonb(data.manifest),
                    Jsonb(semantic),
                    digest,
                    data.active,
                    len(data.works),
                ),
            )
            return {"status": "preparing"}

    def finish(
        self,
        run_id: str,
        data: Snapshot,
        decisions: dict[str, Decision],
        keys: dict[str, str],
        counters: dict,
    ) -> None:
        if decisions.keys() != {relation_id(w) for w in data.works}:
            raise ValueError("POSITIVE_INCOMPLETE_COVERAGE")
        with self.waiting_write() as connection:
            connection.execute(
                "LOCK TABLE documents,chunks,herbs,herb_aliases,medical_conditions,medical_condition_synonyms IN SHARE MODE"
            )
            if snapshot(connection).manifest != data.manifest:
                raise unavailable(True)
            status = connection.execute(
                "SELECT status FROM herb_positive_runs WHERE run_id=%s FOR UPDATE", (run_id,)
            ).fetchone()
            if status != ("preparing",):
                raise ValueError("POSITIVE_RUN_IMMUTABLE")
            connection.execute("DELETE FROM herb_positive_evidence WHERE run_id=%s", (run_id,))
            rows = []
            for work in data.works:
                unit, candidate = work
                identifier = relation_id(work)
                decision = decisions[identifier]
                provenance = {
                    "document": unit.passage.document,
                    "source_hash": unit.passage.source_hash,
                    "chunk_hash": unit.passage.text_hash,
                    "heading_hash": content_hash(unit.headings),
                    "context_hash": content_hash(source_context(unit)),
                    "context_spans": unit.scope,
                    "table_header_span": unit.table_header,
                    "quotes": decision.quotes,
                }
                rows.append(
                    (
                        run_id,
                        identifier,
                        unit.passage.chunk_id,
                        candidate.herb_id,
                        candidate.condition_id,
                        unit.start,
                        unit.end,
                        *candidate.mention,
                        decision.label,
                        decision.origin,
                        decision.rule,
                        keys.get(identifier),
                        Jsonb(provenance),
                    )
                )
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO herb_positive_evidence(run_id,identity,chunk_id,herb_id,medical_condition_id,unit_start,unit_end,mention_start,mention_end,label,origin,rule_code,cache_key,provenance) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    rows,
                )
            connection.execute(
                "INSERT INTO herb_positive_pairs SELECT run_id,herb_id,medical_condition_id,"
                "count(*) FILTER(WHERE label='positive'),count(*) FILTER(WHERE label='caution'),"
                "count(*) FILTER(WHERE label='mixed'),count(*) FILTER(WHERE label='unclear'),"
                "CASE WHEN bool_or(label IN ('positive','mixed')) THEN 'positive' WHEN bool_or(label='caution') THEN 'caution' ELSE 'unclear' END "
                "FROM herb_positive_evidence WHERE run_id=%s GROUP BY run_id,herb_id,medical_condition_id",
                (run_id,),
            )
            connection.execute(
                "INSERT INTO herb_positive_rankings SELECT %s,h.id,count(p.medical_condition_id) FROM herbs h LEFT JOIN herb_positive_pairs p ON p.herb_id=h.id AND p.run_id=%s AND p.state='positive' GROUP BY h.id",
                (run_id, run_id),
            )
            digest = content_hash(evidence_rows(connection, run_id))
            assert_integrity(connection, run_id, len(data.works), digest)
            connection.execute(
                "UPDATE herb_positive_runs SET status='ready',evidence_hash=%s,counters=counters || %s WHERE run_id=%s",
                (digest, Jsonb(counters), run_id),
            )

    def publish(self, run_id: str, settings: Settings, *, digest: str) -> None:
        UUID(run_id)
        with self.waiting_write() as connection:
            connection.execute(
                "LOCK TABLE documents,chunks,herbs,herb_aliases,medical_conditions,medical_condition_synonyms,sync_metadata IN SHARE MODE"
            )
            row = connection.execute(
                "SELECT status,manifest,semantic,expected_active,expected_count,evidence_hash,model_digest FROM herb_positive_runs WHERE run_id=%s FOR UPDATE",
                (run_id,),
            ).fetchone()
            if row is None or row[0] != "ready":
                raise unavailable()
            if row[6] != digest:
                raise ValueError("POSITIVE_MODEL_CHANGED")
            data = snapshot(connection)
            if row[1] != data.manifest or row[2] != semantic_config(settings):
                raise unavailable(True)
            assert_integrity(connection, run_id, row[4], row[5])
            align_english(connection, run_id)
            if data.active == run_id:
                return
            if data.active != row[3]:
                raise ValueError("POSITIVE_PUBLICATION_CONFLICT")
            connection.execute(
                "INSERT INTO sync_metadata(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value",
                (active_key(), run_id),
            )

    # Only the active run of a language is read (plan 2026-12-15, P3, as for the safety lists):
    # once `run_id` is published, the ready runs it superseded and the unfinished ones older than it go, with their
    # pairs, rankings, alignment, condition scores and caution runs (ON DELETE CASCADE). A newer
    # unfinished run stays resumable.
    def delete_superseded(self, run_id: str) -> int:
        UUID(run_id)
        with self.waiting_write() as connection:
            active = connection.execute(
                "SELECT value FROM sync_metadata WHERE key=%s", (active_key(),)
            ).fetchone()
            if active != (run_id,):
                return 0
            return connection.execute(
                "DELETE FROM herb_positive_runs WHERE language=%s AND run_id<>%s "
                "AND (status='ready' OR created_at < (SELECT created_at "
                "FROM herb_positive_runs WHERE run_id=%s))",
                (current_language(), run_id, run_id),
            ).rowcount


# The products' names with their herb ids; on Romanian text also the inflected forms of the
# one-word names (plan 2026-12-15, D20), so "musetelului" or "urzici" is a mention.
def product_names(
    connection: Connection, herb_ids: Any, terms: Any, names: Any
) -> tuple[tuple[str, tuple[int, ...]], ...]:
    found = tuple(names)
    if current_language() == "ro":
        blocked = frozenset(normalize_herb_name(term) for term in terms)
        found += product_form_names(names, read_primary_names(connection), blocked)
    return tuple((name, tuple(herb_ids[p] for p in positions)) for name, positions in found)


def active_run(connection: Connection, settings: Settings) -> str:
    schema = connection.execute("SELECT to_regclass('herb_positive_runs')").fetchone()
    if schema is None or not schema[0]:
        raise unavailable()
    data = snapshot(connection)
    if not data.active:
        raise unavailable()
    try:
        UUID(data.active)
    except ValueError:
        raise unavailable() from None
    row = connection.execute(
        "SELECT status,manifest,semantic,expected_count,evidence_hash FROM herb_positive_runs WHERE run_id=%s",
        (data.active,),
    ).fetchone()
    if row is None or row[0] != "ready":
        raise unavailable()
    if row[1] != data.manifest or row[2] != semantic_config(settings):
        raise unavailable(True)
    try:
        assert_integrity(connection, data.active, row[3], row[4])
    except ValueError:
        raise unavailable(True) from None
    return data.active
