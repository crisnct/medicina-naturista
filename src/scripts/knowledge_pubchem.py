"""The microbes level's PubChem phase (plan 2026-12-19-l9-din-pubchem.md), run by `knowledge_microbes_build` after the
model's passes and the PubMed evidence.

For every published substance asked: its PubChem identifier and the other forms of its structure, the molecular
masses, the list of each compound's tests, the record of every test that may measure a catalog microorganism,
and from them the pairs measured in the laboratory: a concentration on a microorganism (MIC and similar) or on
a cell line of a catalog cancer (IC50 and similar), with the article. Only English names of substances and
PubChem's own identifiers leave the machine. Every answer is stored outside the run, so a stopped run goes on
from where it was and a new run asks only what is new; a request that fails is counted and asked again by the
next run, and a long string of failures stops the phase.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, TypeVar

from backend.ai.pubchem_effects import (
    Candidate,
    Effect,
    Measurement,
    NameFinder,
    candidate_tests,
    cell_measurements,
    cell_targets,
    is_concentration,
    organism_targets,
    pair_effects,
)
from backend.ai.pubchem_repository import RECHECK, PendingAssay, PubChemRepository
from backend.ai.substance_microbe_repository import AskedSubstance
from backend.ai.substance_microbes import CatalogMicrobe
from backend.core.errors import ApplicationError
from backend.integrations.pubchem import (
    BLACKLISTED,
    LIST_BATCH,
    WEIGHTS_BATCH,
    AssayRecord,
    PubChemClient,
    PubChemError,
)
from scripts.knowledge_cloud import CloudBuild
from scripts.knowledge_signals import BuildStopped

logger = logging.getLogger("naturist.knowledge")

# Requests in flight at once; the client's limiter keeps them to four a second.
WORKERS = 4
# This many failed requests in a row (the network or PubChem is down) stop the phase; a run started
# later goes on from what is stored.
MAX_FAILURES_IN_A_ROW = 30
# The organism names the catalog does not know that the figures keep, the most frequent first: the
# candidates for an alias (A6).
UNMATCHED_KEPT = 100
MICROORGANISM_UNIT, CONDITION_UNIT = "ug/mL", "uM"

_Item = TypeVar("_Item")
_Result = TypeVar("_Result")


@dataclass
class PubChemResult:
    """What the phase found: the measured pairs and the figures for the run's counters."""

    microorganisms: dict[tuple[str, int], Effect] = field(default_factory=dict)
    conditions: dict[tuple[str, int], Effect] = field(default_factory=dict)
    figures: dict[str, Any] = field(default_factory=dict)


def _no_checkpoint() -> None:
    return None


# `work` over the items on a few threads and `save` of each result on this one, which alone uses the
# database. A failed request is counted under `failed` and its item is left for the next run. The card goes on
# counting from `build.units_total`. A stop keeps every result received and raises BuildStopped.
def _parallel(
    build: CloudBuild,
    items: Sequence[_Item],
    work: Callable[[_Item], _Result],
    save: Callable[[_Item, _Result], None],
    failed: Counter[str],
) -> None:
    if not items:
        return
    build.units_total += len(items)
    first = build.units_total - len(items)
    build.units_done = first
    build.write(force=True)
    began, done, in_a_row = time.monotonic(), 0, 0
    stopping = broken = False
    with ThreadPoolExecutor(WORKERS) as pool:
        waiting: dict[Future[_Result], _Item] = {pool.submit(work, item): item for item in items}
        try:
            while waiting:
                finished, _ = wait(waiting, timeout=1.0, return_when=FIRST_COMPLETED)
                for future in finished:
                    item = waiting.pop(future)
                    try:
                        result = future.result()
                    except PubChemError as exc:
                        failed[str(exc)] += 1
                        # PubChem refuses this address: more requests only prolong it.
                        in_a_row += MAX_FAILURES_IN_A_ROW if str(exc) == BLACKLISTED else 1
                    else:
                        save(item, result)
                        in_a_row = 0
                    done += 1
                if finished:
                    build.units_done = first + done
                    build.counters["seconds_per_unit"] = round((time.monotonic() - began) / done, 3)
                    build.write()
                if in_a_row >= MAX_FAILURES_IN_A_ROW:
                    broken = True
                if not stopping and build.stop is not None and build.stop.requested():
                    stopping = True
                if stopping or broken:
                    for future in [future for future in waiting if future.cancel()]:
                        del waiting[future]
        finally:
            for future in waiting:
                future.cancel()
    if broken:
        raise ApplicationError(
            "KNOWLEDGE_PUBCHEM_UNAVAILABLE",
            f"PubChem did not answer {MAX_FAILURES_IN_A_ROW} requests in a row: {dict(failed)}",
        )
    if stopping:
        raise BuildStopped()


def _forms(client: PubChemClient, name: str) -> tuple[int | None, list[int]]:
    cid = client.cid(name, _no_checkpoint)
    return cid, client.forms(cid, _no_checkpoint) if cid is not None else []


def read_pubchem(
    build: CloudBuild,
    repository: PubChemRepository,
    substances: Sequence[AskedSubstance],
    catalog: Sequence[CatalogMicrobe],
    catalog_hash: str,
    condition_ids: frozenset[int],
) -> PubChemResult:
    """The phase: asks PubChem what is not stored, then computes the pairs of the substances given with the
    catalog microorganisms given (all of `catalog` is matched; only the microorganisms in it get a pair) and
    the cancers in `condition_ids`."""
    failed: Counter[str] = Counter()
    counters = build.counters
    counters["phase"] = "pubchem"
    build.write(force=True)
    now = datetime.now(UTC)
    finder = NameFinder(catalog)
    client = PubChemClient()
    try:
        stored = repository.read_compounds([substance.key for substance in substances])
        names = {substance.key: substance.name_en for substance in substances}
        due = [
            substance
            for substance in substances
            if substance.key not in stored
            or stored[substance.key].name_en != substance.name_en
            or now - stored[substance.key].checked > RECHECK
        ]
        _parallel(
            build,
            due,
            lambda substance: _forms(client, substance.name_en),
            lambda substance, found: repository.save_compound(
                substance.key, substance.name_en, found[0], found[1]
            ),
            failed,
        )
        stored = repository.read_compounds(list(names))
        compounds = {key: item for key, item in stored.items() if item.cid is not None}
        cids = sorted(
            {
                cid
                for item in compounds.values()
                for cid in (item.cid, *item.form_cids)
                if cid is not None
            }
        )

        have = repository.read_weights(cids)
        batches = [
            tuple(missing[start : start + WEIGHTS_BATCH])
            for missing in [[cid for cid in cids if cid not in have]]
            for start in range(0, len(missing), WEIGHTS_BATCH)
        ]
        _parallel(
            build,
            batches,
            lambda batch: client.weights(batch, _no_checkpoint),
            lambda _batch, found: repository.save_weights(found),
            failed,
        )

        listed = repository.read_lists(cids, catalog_hash, now)
        unread = [cid for cid in cids if cid not in listed]
        _parallel(
            build,
            [
                tuple(unread[start : start + LIST_BATCH])
                for start in range(0, len(unread), LIST_BATCH)
            ],
            lambda batch: _read_lists(client, finder, batch),
            lambda _batch, found: _save_lists(repository, catalog_hash, found),
            failed,
        )

        waiting: dict[int, list[PendingAssay]] = {}
        for pending in repository.pending_assays(cids, now):
            waiting.setdefault(pending.aid, []).append(pending)
        _parallel(
            build,
            sorted(waiting),
            lambda aid: client.record(
                aid, [pending.cid for pending in waiting[aid]], _no_checkpoint
            ),
            lambda aid, record: _save_record(repository, aid, waiting[aid], record),
            failed,
        )
    finally:
        client.close()

    measurements = repository.read_measurements(cids)
    weights = repository.read_weights(cids)
    substances_cids = {
        key: (int(item.cid), item.form_cids)
        for key, item in compounds.items()
        if item.cid is not None
    }
    microbe_ids = {microbe.id for microbe in catalog}
    organisms = organism_targets(measurements, finder, weights)
    cancers = cell_targets(measurements, repository.read_cell_lines())
    result = PubChemResult(
        microorganisms={
            pair: effect
            for pair, effect in pair_effects(substances_cids, organisms, MICROORGANISM_UNIT).items()
            if pair[1] in microbe_ids
        },
        conditions={
            pair: effect
            for pair, effect in pair_effects(substances_cids, cancers, CONDITION_UNIT).items()
            if pair[1] in condition_ids
        },
    )
    unmatched = Counter(
        measurement.target_name
        for measurement in measurements
        if measurement.kind == "organism"
        and not finder.find(measurement.target_name)
        and len(finder.find(measurement.assay_name)) != 1
    )
    result.figures = {
        "pubchem_substances": len(substances),
        "pubchem_found": len(compounds),
        "pubchem_compounds": len(cids),
        "pubchem_measurements": len(measurements),
        "pubchem_microorganism_pairs": sum(
            e.state == "effect" for e in result.microorganisms.values()
        ),
        "pubchem_microorganism_pairs_without_effect": sum(
            e.state == "none" for e in result.microorganisms.values()
        ),
        "pubchem_condition_pairs": sum(e.state == "effect" for e in result.conditions.values()),
        "pubchem_condition_pairs_without_effect": sum(
            e.state == "none" for e in result.conditions.values()
        ),
        "pubchem_failed_requests": sum(failed.values()),
        "pubchem_unmatched_organisms": dict(unmatched.most_common(UNMATCHED_KEPT)),
    }
    return result


def _save_lists(
    repository: PubChemRepository,
    catalog_hash: str,
    found: Mapping[int, tuple[Mapping[int, Candidate], list[Measurement]]],
) -> None:
    for cid, (candidates, cells) in found.items():
        repository.save_list(cid, catalog_hash, candidates, cells)


# The lists of tests of a few compounds in one request, read for each: the tests that may measure a catalog
# microorganism and its cell-line values (empty for a compound with no test).
def _read_lists(
    client: PubChemClient, finder: NameFinder, batch: Sequence[int]
) -> dict[int, tuple[Mapping[int, Candidate], list[Measurement]]]:
    tests = client.tests(batch, _no_checkpoint)
    return {
        cid: (
            candidate_tests(finder, [test for test in tests if test.cid == cid]),
            cell_measurements([test for test in tests if test.cid == cid]),
        )
        for cid in batch
    }


# One test's record read: the organism measurements of each compound in it; a test without an organism as
# its target (an enzyme, a cell) or without a record counts as read.
def _save_record(
    repository: PubChemRepository,
    aid: int,
    pending: Sequence[PendingAssay],
    record: AssayRecord | None,
) -> None:
    owner = {sid: item for item in pending for sid in item.sids}
    found: list[Measurement] = []
    if record is not None and record.organism:
        for row in record.rows:
            test = owner.get(row.sid)
            if (
                test is None
                or row.value is None
                or not is_concentration(row.measure, row.unit, row.value)
            ):
                continue
            found.append(
                Measurement(
                    test.cid,
                    aid,
                    "organism",
                    record.target_name,
                    test.title,
                    row.measure,
                    row.relation or "=",
                    row.value,
                    row.unit,
                    test.pmid,
                )
            )
    repository.save_record(aid, [item.cid for item in pending], found)
