"""What PubChem's laboratory measurements say about a pair of a published substance and a catalog
microorganism or cancer (plan 2026-12-19-l9-din-pubchem.md). Pure logic, no I/O.

A pair has three states: measured with an effect (a concentration, and the score 1-10 that follows from
it), tested without effect (the tests found none up to their highest concentration) and untested (no
row at all: the pair is the model's, as before). The measurements are curated from articles: the isolated
substance was tested, and every one has its article. A score is how little substance the laboratory needed:
one step per doubling of the concentration.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from backend.ai.substance_microbes import CatalogMicrobe, normalize_name
from backend.integrations.pubchem import ListedTest

EFFECT, NONE = "effect", "none"
# The measures of a concentration with an effect, by the kind of the microorganism (A2): without a
# value there is no score.
MEASURES: Mapping[str, frozenset[str]] = {
    "bacterium": frozenset({"MIC", "MIC50", "MIC80", "MIC90", "MBC", "MFC"}),
    "fungus": frozenset({"MIC", "MIC50", "MIC80", "MIC90", "MBC", "MFC"}),
    "virus": frozenset({"EC50", "IC50"}),
}
# What a cancer cell line's value must be: the concentration that halves growth or viability.
CELL_MEASURES = frozenset({"IC50", "GI50", "EC50"})
# A value in these units is micrograms per millilitre as it stands (times the factor); a molar one goes
# through the molecular mass (A5).
MASS_UNITS: Mapping[str, float] = {
    "ug.mL-1": 1.0,
    "ug ml-1": 1.0,
    "ug/ml": 1.0,
    "mg.mL-1": 1000.0,
    "mg l-1": 1.0,
    "ng.mL-1": 0.001,
}
MOLAR_UNITS: Mapping[str, float] = {"nM": 1e-6, "uM": 1e-3, "mM": 1.0}
# A relation that says the value was reached; any other says nothing was seen up to it.
REACHED = frozenset({"=", "<", "<=", ""})
MAX_PMIDS = 3
# The tests of the cell lines: the title says "cytotoxic activity against human MCF7 cells".
CELL_TITLE = re.compile(
    r"(cytotoxic|antiproliferative|anticancer|antitumor|growth inhibit)\w* (activity )?"
    r"(against|in|of) (human )?([A-Za-z0-9/\-\. ]+?) cells?\b",
    re.IGNORECASE,
)
_SPECIES = ("MOUSE", "HUMAN", "MURINE", "RAT")


def score_from(value: float) -> int:
    """The score of a concentration (A3): one step per doubling, 10 up to 1, 2 up to 256, 1 up to 1,024,
    0 above."""
    if value > 1024:
        return 0
    if value > 256:
        return 1
    steps = 0
    while value > 1 and steps < 8:
        value /= 2
        steps += 1
    return 10 - steps


def is_concentration(measure: str, unit: str, value: float) -> bool:
    """Whether a row of a test is a concentration the pairs can use: one of the measures of a microorganism,
    in a unit of concentration, and not negative. Percent of inhibition (it can be -1), millimetres of an
    inhibition zone and the like are left out when the record is read."""
    return (
        value >= 0
        and (unit in MASS_UNITS or unit in MOLAR_UNITS)
        and any(measure in measures for measures in MEASURES.values())
    )


def to_ug_per_ml(value: float, unit: str, weight: float | None) -> float | None:
    """The value in micrograms per millilitre, or None for a unit that is no concentration (percent,
    millimetres of an inhibition zone) or a molar one without a molecular mass."""
    if unit in MASS_UNITS:
        return value * MASS_UNITS[unit]
    if unit in MOLAR_UNITS and weight:
        return value * MOLAR_UNITS[unit] * weight
    return None


def cell_line_key(text: str) -> str:
    """A cell line as the reviewed list writes it: capitals, no space or hyphen, no species in front."""
    key = text.strip().upper().replace("-", "").replace(" ", "")
    for species in _SPECIES:
        if key.startswith(species) and len(key) - len(species) >= 3:
            return key[len(species) :]
    return key


@dataclass(frozen=True)
class Measurement:
    """One measurement of a compound as PubChem gives it: on an organism (`target_name` is its target) or on
    a cell line (`target_name` is the line, the value is in uM)."""

    cid: int
    aid: int
    kind: str
    target_name: str
    assay_name: str
    measure: str
    relation: str
    value: float
    unit: str
    pmid: int | None


class NameFinder:
    """The catalog microorganisms a text names, by whole-word match of a catalog name or alias (A6). A name
    two microorganisms share names none."""

    def __init__(self, catalog: Iterable[CatalogMicrobe]) -> None:
        self.kinds: dict[int, str] = {}
        owners: dict[str, set[int]] = defaultdict(set)
        for microbe in catalog:
            self.kinds[microbe.id] = microbe.kind
            for name in (microbe.name, *microbe.aliases):
                key = normalize_name(name)
                if len(key) >= 3:
                    owners[key].add(microbe.id)
        self._ids = {name: next(iter(found)) for name, found in owners.items() if len(found) == 1}
        names = sorted(self._ids, key=lambda name: (-len(name), name))
        self._pattern = (
            re.compile(
                r"(?<![a-z0-9])(" + "|".join(re.escape(name) for name in names) + r")(?![a-z0-9])"
            )
            if names
            else None
        )

    def find(self, text: str) -> set[int]:
        if self._pattern is None:
            return set()
        return {self._ids[name] for name in self._pattern.findall(normalize_name(text))}


@dataclass(frozen=True)
class Candidate:
    """A test of a compound worth reading: its title and the substance records of the compound in it."""

    title: str
    sids: tuple[int, ...]
    pmid: int | None


def candidate_tests(finder: NameFinder, tests: Iterable[ListedTest]) -> dict[int, Candidate]:
    """The tests of a compound that may measure a catalog microorganism: the title names one, the target
    is no protein and the test is no screening of hundreds of thousands of substances (they do not
    answer, and their row says only active or inactive). Test -> its candidate."""
    titles: dict[int, str] = {}
    articles: dict[int, int | None] = {}
    sids: dict[int, set[int]] = defaultdict(set)
    for test in tests:
        if test.protein_target or test.screening or not finder.find(test.title):
            continue
        titles[test.aid] = test.title
        articles[test.aid] = articles.get(test.aid) or test.pmid
        sids[test.aid].add(test.sid)
    return {
        aid: Candidate(titles[aid], tuple(sorted(found)), articles[aid])
        for aid, found in sids.items()
    }


def cell_measurements(tests: Iterable[ListedTest]) -> list[Measurement]:
    """The cell-line values the list itself holds (in uM): a test whose title says a cytotoxic or
    antiproliferative activity against a cell line, measured as IC50, GI50 or EC50."""
    found = []
    for test in tests:
        if (
            test.value_um is None
            or test.value_um < 0
            or test.activity not in CELL_MEASURES
            or test.protein_target
        ):
            continue
        title = CELL_TITLE.search(test.title)
        if title is None:
            continue
        found.append(
            Measurement(
                test.cid,
                test.aid,
                "cell",
                title.group(5).strip(),
                test.title,
                test.activity,
                "=",
                test.value_um,
                "uM",
                test.pmid,
            )
        )
    return found


@dataclass(frozen=True)
class Effect:
    """What the measurements say about one pair: `effect` with the median concentration, or `none`."""

    state: str
    score: int
    concentration: float | None
    unit: str
    measurements: int
    pmids: tuple[int, ...]
    # The identifier of the other form of the structure the measurements were made on; None for the
    # substance's own.
    form_cid: int | None = None


@dataclass
class _Stats:
    values: list[float] = field(default_factory=list)
    above: int = 0
    pmids: list[int] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.values) + self.above

    def add(self, value: float, reached: bool, pmid: int | None) -> None:
        if reached:
            self.values.append(value)
        else:
            self.above += 1
        if pmid is not None and pmid not in self.pmids:
            self.pmids.append(pmid)

    def effect(self, unit: str, form_cid: int | None) -> Effect:
        if self.values:
            median = statistics.median(self.values)
            score = score_from(median)
            if score > 0:
                return Effect(
                    EFFECT, score, median, unit, self.count, tuple(self.pmids[:MAX_PMIDS]), form_cid
                )
        # Measured only above a limit, or at a concentration too high to count: tested, no effect.
        return Effect(
            NONE,
            0,
            None,
            "",
            self.count,
            tuple(self.pmids[:MAX_PMIDS]),
            form_cid,
        )


Targets = dict[int, _Stats]


def organism_targets(
    measurements: Iterable[Measurement],
    finder: NameFinder,
    weights: Mapping[int, float],
) -> dict[int, Targets]:
    """Per compound, per catalog microorganism: the concentrations in ug/mL. Only tests whose target is an
    organism were stored (an enzyme of a virus is no effect on the virus). The microorganism is the one
    the target names, else the one the title names when it names exactly one (A6)."""
    found: dict[int, Targets] = defaultdict(lambda: defaultdict(_Stats))
    for measurement in measurements:
        if measurement.kind != "organism":
            continue
        microbes = finder.find(measurement.target_name)
        if not microbes:
            titled = finder.find(measurement.assay_name)
            microbes = titled if len(titled) == 1 else set()
        value = to_ug_per_ml(measurement.value, measurement.unit, weights.get(measurement.cid))
        if value is None:
            continue
        for microbe in microbes:
            if measurement.measure in MEASURES[finder.kinds[microbe]]:
                found[measurement.cid][microbe].add(
                    value, measurement.relation in REACHED, measurement.pmid
                )
    return {cid: dict(targets) for cid, targets in found.items()}


def cell_targets(
    measurements: Iterable[Measurement], lines: Mapping[str, Collection[int]]
) -> dict[int, Targets]:
    """Per compound, per catalog cancer: the values in uM of the cancer cell lines that stand for it. A
    line outside the reviewed list (a cell that is no cancer) counts for nothing."""
    found: dict[int, Targets] = defaultdict(lambda: defaultdict(_Stats))
    for measurement in measurements:
        if measurement.kind != "cell":
            continue
        for condition in lines.get(cell_line_key(measurement.target_name), ()):
            found[measurement.cid][condition].add(
                measurement.value, measurement.relation in REACHED, measurement.pmid
            )
    return {cid: dict(targets) for cid, targets in found.items()}


def pair_effects(
    substances: Mapping[str, tuple[int, Sequence[int]]],
    targets: Mapping[int, Targets],
    unit: str,
) -> dict[tuple[str, int], Effect]:
    """The effect of each (substance, target): from the measurements of the substance's own compound; for
    a target it has none for, from the other form of the structure with the most measurements of that
    target, said in `form_cid`. `substances` maps a key to its compound and the compounds of its other forms."""
    found: dict[tuple[str, int], Effect] = {}
    for key, (cid, forms) in substances.items():
        own = targets.get(cid, {})
        for target, stats in own.items():
            found[key, target] = stats.effect(unit, None)
        left: dict[int, tuple[int, _Stats]] = {}
        for form in forms:
            for target, stats in targets.get(form, {}).items():
                if target in own:
                    continue
                best = left.get(target)
                if best is None or (stats.count, -form) > (best[1].count, -best[0]):
                    left[target] = (form, stats)
        for target, (form, stats) in left.items():
            found[key, target] = stats.effect(unit, form)
    return found
