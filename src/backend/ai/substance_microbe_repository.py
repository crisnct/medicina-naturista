"""The microbes level's storage (migration 100): the tables of a run and the readers of the
published run.

A run's rows belong to its knowledge_runs row, so they are published with it and leave with it. The
cache of the model's answers is the substances' (`herb_substance_answers`, kind `microbes`); see
`SubstanceRepository.cached` and `save_answers`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace

from psycopg import Connection, sql
from psycopg_pool import ConnectionPool

from backend.ai import db
from backend.ai.herb_substance_repository import active_run as substances_active_run
from backend.ai.knowledge_microbes import GERM_KINDS
from backend.ai.pair_evidence import SOURCES, SourceEvidence, any_supported, total_results
from backend.ai.pubchem_effects import EFFECT, Effect
from backend.ai.pubchem_repository import CONDITION, MICROORGANISM, read_effects
from backend.ai.substance_microbes import (
    CatalogMicrobe,
    ConditionTarget,
    MicrobeSubstances,
    SubstanceMicrobes,
)
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import MICROBES_LEVEL


# The published microbes run; its one control row is Romanian and English reads it.
def active_run(connection: Connection) -> int | None:
    row = connection.execute(
        "SELECT run_id FROM knowledge_runs WHERE is_active AND level = %s AND language = %s",
        (MICROBES_LEVEL, RANKING_LANGUAGE),
    ).fetchone()
    return int(row[0]) if row else None


@dataclass(frozen=True)
class MicrobeSubstanceLink:
    """A published substance and a catalog microorganism that a run links, from either pass."""

    substance_key: str
    name_en: str
    name_ro: str
    microorganism_id: int
    kind: str
    microorganism: str
    score: int
    # What each source answered for the pair (migration 116: PubMed, Europe PMC, ClinicalTrials.gov), in
    # the chat's order; () for a pair no source was asked about.
    evidence: tuple[SourceEvidence, ...] = ()
    # The articles of the first PubChem measurements, for a measured pair only.
    pmids: tuple[int, ...] = ()
    # What the laboratory says (migration 109, plan 2026-12-19-l9-din-pubchem.md): measured (a
    # concentration, and `score` is the one it gives), none (tested, no effect seen: score 0), untested
    # (the model's pair, nothing in PubChem), or "" for a run without the PubChem phase.
    tested: str = ""
    concentration: float | None = None
    unit: str = ""
    measurements: int = 0
    # The other form of the structure the measurements were made on; None for the substance's own.
    form_cid: int | None = None

    # The sum of the sources' results, duplicates inside; None for a pair no source was asked about.
    @property
    def articles(self) -> int | None:
        return total_results(self.evidence)


MEASURED, TESTED_NONE, UNTESTED = "measured", "none", "untested"


# Whether a run went through the evidence phase (plan 2026-12-19): only then are its pairs held to
# the PubMed gate. A run from before the phase is read as it always was.
def evidence_checked(connection: Connection, run_id: int) -> bool:
    return _counter_present(connection, run_id, "pairs_checked")


# Whether a run went through the PubChem phase: only then are its other pairs marked untested.
def pubchem_checked(connection: Connection, run_id: int) -> bool:
    return _counter_present(connection, run_id, "pubchem_checked")


def _counter_present(connection: Connection, run_id: int, counter: str) -> bool:
    row = connection.execute(
        "SELECT counters ? %s FROM knowledge_runs WHERE run_id = %s", (counter, run_id)
    ).fetchone()
    return bool(row and row[0])


# The link a PubChem measurement makes of a pair: its score from the concentration (0 for a pair tested
# without effect), its articles and the other form it was measured on. It needs no PubMed article: every
# measurement has its own.
def _measured(link: MicrobeSubstanceLink, effect: Effect) -> MicrobeSubstanceLink:
    return replace(
        link,
        score=effect.score,
        evidence=(),
        pmids=effect.pmids,
        tested=MEASURED if effect.state == EFFECT else TESTED_NONE,
        concentration=effect.concentration,
        unit=effect.unit,
        measurements=effect.measurements,
        form_cid=effect.form_cid,
    )


# The links of a published microbes run from both passes (A19): one per substance and
# microorganism, with the higher score when both passes found the pair. The one reader of the
# panel, the top, the details and the formula, so they never differ. `microorganism_id` narrows it
# to one microorganism. In a run with the evidence phase a pair with a score stays only when any
# source (PubMed, Europe PMC, ClinicalTrials.gov) found a result that names both
# (`pair_evidence.any_supported`); a score of 0 claims nothing and stays.
def read_links(
    connection: Connection, run_id: int, microorganism_id: int | None = None
) -> list[MicrobeSubstanceLink]:
    rows = connection.execute(
        """
        SELECT p.substance_key, p.name_en, p.name_ro, p.id, p.kind, p.name, p.score
        FROM (
            SELECT l.substance_key, max(l.name_en) AS name_en, max(l.name_ro) AS name_ro,
                   m.id, m.kind, m.name, max(l.score) AS score
            FROM (
                SELECT e.substance_key, s.name_en, s.name_ro, e.microorganism_id, e.score
                FROM substance_microbe_effects e
                JOIN substance_microbe_subjects s USING (run_id, substance_key)
                WHERE e.run_id = %(run)s
                UNION ALL
                SELECT substance_key, name_en, name_ro, microorganism_id, score
                FROM microbe_substance_effects
                WHERE run_id = %(run)s
            ) l
            JOIN microorganisms m ON m.id = l.microorganism_id
            WHERE %(microbe)s::bigint IS NULL OR m.id = %(microbe)s::bigint
            GROUP BY l.substance_key, m.id
        ) p
        """,
        {"run": run_id, "microbe": microorganism_id},
    ).fetchall()
    gated = evidence_checked(connection, run_id)
    measured = pubchem_checked(connection, run_id)
    effects = read_effects(connection, run_id, MICROORGANISM) if measured else {}
    answers = read_source_evidence(connection, False, microorganism_id) if gated else {}
    links: list[MicrobeSubstanceLink] = []
    seen: set[tuple[str, int]] = set()
    for key, en, ro, mid, kind, name, score in rows:
        link = MicrobeSubstanceLink(
            str(key),
            str(en),
            str(ro),
            int(mid),
            str(kind),
            str(name),
            int(score),
            answers.get((str(key), int(mid)), ()),
            (),
            UNTESTED if measured else "",
        )
        seen.add((link.substance_key, link.microorganism_id))
        effect = effects.get((link.substance_key, link.microorganism_id))
        if effect is not None:
            links.append(_measured(link, effect))
        elif not gated or link.score == 0 or any_supported(link.evidence):
            links.append(link)
    # The pairs only PubChem measured: the model did not name them (or the PubMed gate is not theirs).
    only = connection.execute(
        """
        SELECT f.substance_key, s.name_en, s.name_ro, m.id, m.kind, m.name
        FROM pubchem_effects f
        JOIN substance_microbe_subjects s ON s.run_id = f.run_id AND s.substance_key = f.substance_key
        JOIN microorganisms m ON m.id = f.target_id
        WHERE f.run_id = %(run)s AND f.target_kind = %(kind)s
          AND (%(microbe)s::bigint IS NULL OR m.id = %(microbe)s::bigint)
        """,
        {"run": run_id, "kind": MICROORGANISM, "microbe": microorganism_id},
    ).fetchall()
    for key, en, ro, mid, kind, name in only:
        if (str(key), int(mid)) not in seen:
            base = MicrobeSubstanceLink(
                str(key), str(en), str(ro), int(mid), str(kind), str(name), 0
            )
            links.append(_measured(base, effects[str(key), int(mid)]))
    return links


# The links of a published microbes run from the pass per condition (migration 107), of one kind
# (cancer or inflammation), in the shape of the microorganisms' links: the condition stands where
# the microorganism does, under its English or its Romanian catalog name. The same gate.
def read_condition_links(
    connection: Connection, run_id: int, kind: str, *, english: bool
) -> list[MicrobeSubstanceLink]:
    rows = connection.execute(
        """
        SELECT l.substance_key, l.name_en, l.name_ro, c.id, s.kind, c.name, c.en, l.score
        FROM condition_substance_effects l
        JOIN condition_substance_subjects s USING (run_id, condition_id)
        JOIN medical_conditions c ON c.id = l.condition_id
        WHERE l.run_id = %s AND s.kind = %s
        """,
        (run_id, kind),
    ).fetchall()
    gated = evidence_checked(connection, run_id)
    measured = pubchem_checked(connection, run_id) and kind == "cancer"
    effects = read_effects(connection, run_id, CONDITION) if measured else {}
    answers = read_source_evidence(connection, True, None) if gated else {}
    links: list[MicrobeSubstanceLink] = []
    seen: set[tuple[str, int]] = set()
    for key, name_en, name_ro, condition_id, found_kind, name, en, score in rows:
        link = MicrobeSubstanceLink(
            str(key),
            str(name_en),
            str(name_ro),
            int(condition_id),
            str(found_kind),
            str(en if english else name),
            int(score),
            answers.get((str(key), int(condition_id)), ()),
            (),
            UNTESTED if measured else "",
        )
        seen.add((link.substance_key, link.microorganism_id))
        effect = effects.get((link.substance_key, link.microorganism_id))
        if effect is not None:
            links.append(_measured(link, effect))
        elif not gated or link.score == 0 or any_supported(link.evidence):
            links.append(link)
    only = connection.execute(
        """
        SELECT f.substance_key, s.name_en, s.name_ro, c.id, k.kind, c.name, c.en
        FROM pubchem_effects f
        JOIN substance_microbe_subjects s ON s.run_id = f.run_id AND s.substance_key = f.substance_key
        JOIN condition_substance_subjects k ON k.run_id = f.run_id AND k.condition_id = f.target_id
        JOIN medical_conditions c ON c.id = f.target_id
        WHERE f.run_id = %s AND f.target_kind = %s AND k.kind = %s
        """,
        (run_id, CONDITION, kind),
    ).fetchall()
    for key, name_en, name_ro, condition_id, found_kind, name, en in only if measured else ():
        if (str(key), int(condition_id)) not in seen:
            base = MicrobeSubstanceLink(
                str(key),
                str(name_en),
                str(name_ro),
                int(condition_id),
                str(found_kind),
                str(en if english else name),
                0,
            )
            links.append(_measured(base, effects[str(key), int(condition_id)]))
    return links


# The evidence table and its target column, for the microorganisms and for the conditions.
_EVIDENCE = {
    False: (sql.Identifier("pair_source_evidence"), sql.Identifier("microorganism_id")),
    True: (sql.Identifier("condition_source_evidence"), sql.Identifier("condition_id")),
}


# Every source's answers for the pairs of a target (all of them when `target_id` is None), by
# (substance key, target id), in the chat's order of sources.
def read_source_evidence(
    connection: Connection, conditions: bool, target_id: int | None
) -> dict[tuple[str, int], tuple[SourceEvidence, ...]]:
    table, target = _EVIDENCE[conditions]
    rows = connection.execute(
        sql.SQL(
            "SELECT substance_key, {target}, source, results, ids, query, checked_utc "
            "FROM {table} WHERE %(target)s::bigint IS NULL OR {target} = %(target)s::bigint"
        ).format(table=table, target=target),
        {"target": target_id},
    ).fetchall()
    found: dict[tuple[str, int], dict[str, SourceEvidence]] = {}
    for key, subject, source, results, ids, query, checked in rows:
        found.setdefault((str(key), int(subject)), {})[str(source)] = SourceEvidence(
            str(source), int(results), tuple(str(item) for item in ids), str(query), checked
        )
    return {
        pair: tuple(by_source[source] for source in SOURCES if source in by_source)
        for pair, by_source in found.items()
    }


@dataclass(frozen=True)
class AskedSubstance:
    """A published substance that the microbes level asks about: its key and its names, which the
    level's rows copy (a new substances run deletes the run they come from)."""

    key: str
    name_en: str
    name_ro: str


@dataclass(frozen=True)
class MicrobeRepository:
    pool: Callable[[], ConnectionPool] = db.get_pool

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        with self.pool().connection(timeout=5.0) as connection, connection.transaction():
            connection.execute("SELECT set_config('statement_timeout', '60000', true)")
            connection.execute("SELECT set_config('lock_timeout', '5000', true)")
            yield connection

    # The published substances run and its substances, by key; (None, []) without a published one.
    def read_substances(self) -> tuple[int | None, list[AskedSubstance]]:
        with self._transaction() as connection:
            run_id = substances_active_run(connection)
            if run_id is None:
                return None, []
            rows = connection.execute(
                "SELECT substance_key, name_en, name_ro FROM herb_substances WHERE run_id = %s "
                "ORDER BY substance_key",
                (run_id,),
            ).fetchall()
        return run_id, [AskedSubstance(str(key), str(en), str(ro)) for key, en, ro in rows]

    # The bacteria, fungi and viruses of the catalog with their aliases; the phages are no germ.
    def read_catalog(self) -> list[CatalogMicrobe]:
        with self._transaction() as connection:
            rows = connection.execute(
                """
                SELECT m.id, m.kind, m.name,
                       COALESCE(array_agg(a.name ORDER BY a.name) FILTER (WHERE a.name IS NOT NULL),
                                ARRAY[]::text[])
                FROM microorganisms m LEFT JOIN microorganism_aliases a ON a.microorganism_id = m.id
                WHERE m.kind = ANY(%s)
                GROUP BY m.id
                ORDER BY m.id
                """,
                (list(GERM_KINDS),),
            ).fetchall()
        return [CatalogMicrobe(int(i), str(kind), str(name), tuple(a)) for i, kind, name, a in rows]

    # The target conditions of the anticancer and anti-inflammatory formulas (migration 107), a
    # reviewed list, with the English names the model and PubMed are asked by.
    def read_condition_targets(self) -> list[ConditionTarget]:
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT c.id, t.kind, c.en FROM condition_formula_targets t "
                "JOIN medical_conditions c ON c.id = t.condition_id ORDER BY c.id"
            ).fetchall()
        return [ConditionTarget(int(i), str(kind), str(en)) for i, kind, en in rows]

    # What the sources already answered for the given (substance key, microorganism id) pairs, or
    # with `conditions` for (substance key, condition id) pairs, as {pair: {source: answer}}. The
    # rows belong to no run, so a new run asks only about what is not here.
    def read_evidence(
        self, pairs: Sequence[tuple[str, int]], conditions: bool = False
    ) -> dict[tuple[str, int], dict[str, SourceEvidence]]:
        wanted = set(pairs)
        table, target = _EVIDENCE[conditions]
        with self._transaction() as connection:
            rows = connection.execute(
                sql.SQL(
                    "SELECT substance_key, {target}, source, results, ids, query, checked_utc "
                    "FROM {table} WHERE substance_key = ANY(%s)"
                ).format(table=table, target=target),
                (sorted({key for key, _ in wanted}),),
            ).fetchall()
        found: dict[tuple[str, int], dict[str, SourceEvidence]] = {}
        for key, subject, source, results, ids, query, checked in rows:
            if (str(key), int(subject)) in wanted:
                found.setdefault((str(key), int(subject)), {})[str(source)] = SourceEvidence(
                    str(source), int(results), tuple(str(item) for item in ids), str(query), checked
                )
        return found

    # The sources' answers as (substance key, microorganism or condition id, source, results, first
    # identifiers, search); a pair asked again of a source replaces its row.
    def save_evidence(
        self,
        rows: Sequence[tuple[str, int, str, int, Sequence[str], str]],
        conditions: bool = False,
    ) -> None:
        if not rows:
            return
        table, target = _EVIDENCE[conditions]
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.executemany(
                sql.SQL(
                    """
                    INSERT INTO {table}
                        (substance_key, {target}, source, results, ids, query, checked_utc)
                    VALUES (%s, %s, %s, %s, %s, %s, now())
                    ON CONFLICT (substance_key, {target}, source) DO UPDATE
                    SET results = EXCLUDED.results, ids = EXCLUDED.ids,
                        query = EXCLUDED.query, checked_utc = EXCLUDED.checked_utc
                    """
                ).format(table=table, target=target),
                [
                    (key, subject, source, results, list(ids), query)
                    for key, subject, source, results, ids, query in rows
                ],
            )

    # The pass per condition of a run, replaced as a whole like the other passes: one subject per
    # asked condition, `answered` or not, and its links to the published substances (`names`
    # copies their names, `results` holds the conditions that have a valid answer).
    def write_conditions(
        self,
        run_id: int,
        asked: Sequence[ConditionTarget],
        results: Mapping[int, MicrobeSubstances],
        names: Mapping[str, AskedSubstance],
    ) -> None:
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM condition_substance_subjects WHERE run_id = %s", (run_id,))
            cursor.executemany(
                "INSERT INTO condition_substance_subjects (run_id, condition_id, kind, answered, "
                "named) VALUES (%s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        target.id,
                        target.kind,
                        target.id in results,
                        results[target.id].named if target.id in results else 0,
                    )
                    for target in asked
                ],
            )
            cursor.executemany(
                "INSERT INTO condition_substance_effects (run_id, condition_id, substance_key, "
                "name_en, name_ro, score) VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (run_id, condition_id, key, names[key].name_en, names[key].name_ro, score)
                    for condition_id, result in results.items()
                    for key, score in sorted(result.effects.items())
                ],
            )

    # Everything a run publishes, replaced as a whole (a resumed run writes it again): one subject
    # per asked substance, `answered` or not, and its links (`results` holds the substances that
    # have a valid answer); then, from the second pass, one subject per asked microorganism and its
    # links to the published substances (`names` copies their names, `microbe_results` holds the
    # microorganisms that have a valid answer).
    def write_run(
        self,
        run_id: int,
        substances_run_id: int,
        asked: Sequence[AskedSubstance],
        results: Mapping[str, SubstanceMicrobes],
        asked_microbes: Sequence[CatalogMicrobe],
        microbe_results: Mapping[int, MicrobeSubstances],
        names: Mapping[str, AskedSubstance],
    ) -> None:
        with self._transaction() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM microbe_substance_subjects WHERE run_id = %s", (run_id,))
            cursor.executemany(
                "INSERT INTO microbe_substance_subjects (run_id, microorganism_id, answered, named) "
                "VALUES (%s, %s, %s, %s)",
                [
                    (
                        run_id,
                        microbe.id,
                        microbe.id in microbe_results,
                        microbe_results[microbe.id].named if microbe.id in microbe_results else 0,
                    )
                    for microbe in asked_microbes
                ],
            )
            cursor.executemany(
                "INSERT INTO microbe_substance_effects (run_id, microorganism_id, substance_key, "
                "name_en, name_ro, score) VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        microbe_id,
                        key,
                        names[key].name_en,
                        names[key].name_ro,
                        score,
                    )
                    for microbe_id, result in microbe_results.items()
                    for key, score in sorted(result.effects.items())
                ],
            )
            cursor.execute("DELETE FROM substance_microbe_subjects WHERE run_id = %s", (run_id,))
            cursor.executemany(
                "INSERT INTO substance_microbe_subjects (run_id, substances_run_id, substance_key, "
                "name_en, name_ro, answered, antibacterial, antifungal, antiviral) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        run_id,
                        substances_run_id,
                        substance.key,
                        substance.name_en,
                        substance.name_ro,
                        substance.key in results,
                        "bacteria" in results[substance.key].listed
                        if substance.key in results
                        else False,
                        "fungi" in results[substance.key].listed
                        if substance.key in results
                        else False,
                        "viruses" in results[substance.key].listed
                        if substance.key in results
                        else False,
                    )
                    for substance in asked
                ],
            )
            cursor.executemany(
                "INSERT INTO substance_microbe_effects (run_id, substance_key, microorganism_id, "
                "score) VALUES (%s, %s, %s, %s)",
                [
                    (run_id, key, microbe_id, score)
                    for key, result in results.items()
                    for microbe_id, score in sorted(result.effects.items())
                ],
            )
