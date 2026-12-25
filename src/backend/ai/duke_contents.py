"""Dr. Duke's Phytochemical and Ethnobotanical Databases (USDA, CC0) as a source of the amounts of the
substances (plan 2026-12-24-cantitati-din-surse-publice-pentru-substante). Pure logic, no I/O: the loader
(`scripts.load_duke`) reads the archive with `archive_rows`, the substances level reads the stored rows
with `choose_amount`.

A published amount is a compilation from the literature, not a measurement of the product on the shelf.
The maximum of a chemical is often from an extract or an atypical part, so an amount is always taken from
one plant part and a range that spans more than MAX_SPREAD times is narrowed to it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from backend.ai.herb_substances import substance_key

SOURCE = "duke"
PLANT_BASIS = "plant"
OIL_BASIS = "essential oil"
# The part of Dr. Duke that is the whole essential oil; the other oil parts (a leaf oil, a seed oil) are
# not loaded: an oil product is matched to a plant, not to a part.
OIL_PART = "Essential Oil"
PPM_PER_PERCENT = 10_000
# A range wider than this many times its lower end gets its lower end raised to upper / this (decision I2,
# changed 2026-12-25: cutting the upper end made curcumin 0.0009-0.09%; 10 is the natural spread of a
# chemical between samples of one plant: chemotype, harvest, extraction).
MAX_SPREAD = 10
# Parts that are not the plant itself: a resin, a sap, a culture, a juice. They are used only when no
# other part holds the chemical (decision I1).
_UNLIKELY_PART = re.compile(
    r"resin|exudate|sap\b|gum|latex|culture|diffusate|juice|pollen|callus", re.IGNORECASE
)
_OIL_PART = re.compile(r"essent|^oil$|seed oil", re.IGNORECASE)
# The nutrients, which dominate a product by amount and are not substances of the level.
_NUTRIENTS = (
    "water",
    "carbohydrate",
    "carbohydrates",
    "fiber",
    "fibercrude",
    "fiberdietary",
    "fat",
    "fats",
    "protein",
    "ash",
    "sugar",
    "sugars",
    "starch",
    "pectin",
    "pectins",
    "cellulose",
    "mucilage",
    "mucilages",
    "kilocalories",
    "kilocaloriess",
    "lignin",
)
# What a part the model names is in Dr. Duke's names (lower case).
_PART_ALIASES: Mapping[str, frozenset[str]] = {
    "leaf": frozenset({"leaf"}),
    "leaves": frozenset({"leaf"}),
    "root": frozenset({"root", "rhizome"}),
    "roots": frozenset({"root", "rhizome"}),
    "flower": frozenset({"flower", "inflorescence"}),
    "flowers": frozenset({"flower", "inflorescence"}),
    "seed": frozenset({"seed"}),
    "seeds": frozenset({"seed"}),
    "fruit": frozenset({"fruit"}),
    "fruits": frozenset({"fruit"}),
    "bark": frozenset({"bark", "stem bark", "root bark"}),
    "whole herb": frozenset({"plant", "shoot", "herb"}),
    "aerial parts": frozenset({"plant", "shoot", "herb"}),
    "herb": frozenset({"plant", "shoot", "herb"}),
    "rhizome": frozenset({"rhizome", "root"}),
    "bulb": frozenset({"bulb"}),
    "tuber": frozenset({"tuber"}),
}


def binomial(text: str | None) -> str | None:
    """Genus and species in lower case, without author, rank or hybrid sign; None for one word."""
    words = re.sub(r"[^a-z ]", " ", (text or "").lower().replace(" x ", " ")).split()
    return " ".join(words[:2]) if len(words) >= 2 else None


def chemical_key(name: str) -> str:
    """A chemical's name as a key: the substances' normalization and then only letters and digits, so
    "alpha-pinene" and "ALPHA-PINENE" and "α-pinene" are one."""
    return re.sub(r"[^a-z0-9]", "", substance_key(name))


NUTRIENT_KEYS = frozenset(chemical_key(name) for name in _NUTRIENTS)


@dataclass(frozen=True)
class DukeRow:
    """One chemical of one part of a plant: the envelope of its published amounts, ppm."""

    key: str
    name: str
    part: str
    basis: str
    ppm_min: float
    ppm_max: float


def _number(value: str | None) -> float | None:
    try:
        return float((value or "").replace(",", "").strip())
    except ValueError:
        return None


def _first(row: Mapping[str, str], *columns: str) -> float | None:
    for column in columns:
        number = _number(row.get(column))
        if number is not None:
            return number
    return None


def quantity(row: Mapping[str, str]) -> tuple[float, float] | None:
    """The published amount of one row of FARMACY_NEW in ppm, or None: no amount, another unit than
    ppm (an empty unit is ppm), a negative one or nothing above zero. One value alone is both ends."""
    if (row.get("QUANT_UNIT") or "").strip():
        return None
    low = _first(row, "AMT_LO", "AMT_OR_LO")
    high = _first(row, "AMT_HI", "AMT_OR_HI")
    if low is None and high is None:
        return None
    low = high if low is None else low
    high = low if high is None else high
    assert low is not None and high is not None
    low, high = min(low, high), max(low, high)
    return (low, high) if low >= 0 and high > 0 else None


@dataclass(frozen=True)
class ArchiveRows:
    """What the loader writes: the plants (fnf_num, taxon, binomial) and their rows (fnf_num, row)."""

    plants: list[tuple[str, str, str]]
    contents: list[tuple[str, DukeRow]]


def archive_rows(read: Callable[[str], Iterable[Mapping[str, str]]]) -> ArchiveRows:
    """The plants and quantified chemicals of the archive; `read(name)` gives the rows of a table
    (PARTS, FNFTAX, FARMACY_NEW). A chemical of one part keeps the envelope of its rows; the nutrients,
    the oil parts but the whole essential oil and the parts Dr. Duke does not name are left out."""
    parts = {row["PPCO"]: row["PPNA"].strip() for row in read("PARTS")}
    plants: dict[str, tuple[str, str]] = {}
    for row in read("FNFTAX"):
        key = binomial(row["TAXON"]) or binomial(f"{row['GENUS']} {row['SPECIES']}")
        if key:
            plants[row["FNFNUM"]] = (row["TAXON"].strip(), key)
    merged: dict[tuple[str, str, str, str], DukeRow] = {}
    for row in read("FARMACY_NEW"):
        fnf = row["FNFNUM"]
        part = parts.get(row["PPCO"])
        amount = quantity(row)
        if fnf not in plants or part is None or amount is None:
            continue
        if part == OIL_PART:
            basis = OIL_BASIS
        elif _OIL_PART.search(part):
            continue
        else:
            basis = PLANT_BASIS
        key = chemical_key(row["CHEM"])
        if not key or key in NUTRIENT_KEYS:
            continue
        found = merged.get((fnf, key, part, basis))
        low, high = amount
        if found is not None:
            low, high = min(low, found.ppm_min), max(high, found.ppm_max)
        name = found.name if found is not None else row["CHEM"].strip()
        merged[(fnf, key, part, basis)] = DukeRow(key, name, part, basis, low, high)
    return ArchiveRows(
        [(fnf, taxon, key) for fnf, (taxon, key) in plants.items()],
        [(fnf, row) for (fnf, *_), row in merged.items()],
    )


@dataclass(frozen=True)
class DukeAmount:
    """The amount chosen for a chemical of a product, percent of the product (of the oil for an oil)."""

    name: str
    part: str
    low: float
    high: float
    narrowed: bool


def part_counts(rows: Iterable[DukeRow]) -> Counter[str]:
    """How many chemicals each part of a plant has, to take the best known part when the model's is not."""
    return Counter(part for part, _ in {(row.part, row.key) for row in rows})


def _matches(model_part: str, part: str) -> bool:
    wanted = " ".join(model_part.casefold().split())
    return part.casefold() in _PART_ALIASES.get(wanted, frozenset({wanted}))


def choose_amount(
    rows: Sequence[DukeRow], model_part: str | None, counts: Mapping[str, int]
) -> DukeAmount | None:
    """The amount of one chemical of a product from its rows (decisions I1, I2): the part the model named
    when Dr. Duke has it, else the part with most chemicals, never a resin, sap or culture when another
    part holds the chemical. The range is the envelope of the part's rows, with the lower end raised to the
    upper end divided by MAX_SPREAD (the lowest published value is often a trace or a poor sample), in
    percent and at most 100. None when nothing positive is left."""
    parts = {row.part for row in rows}
    if not parts:
        return None
    named = {part for part in parts if model_part and _matches(model_part, part)}
    pool = named or parts

    def rank(part: str) -> tuple[bool, int, str]:
        return bool(_UNLIKELY_PART.search(part)), -counts.get(part, 0), part

    part = min(pool, key=rank)
    held = [row for row in rows if row.part == part]
    low = min(row.ppm_min for row in held)
    high = max(row.ppm_max for row in held)
    narrowed = low < high / MAX_SPREAD
    if narrowed:
        low = high / MAX_SPREAD
    low_percent = min(low / PPM_PER_PERCENT, 100.0)
    high_percent = min(high / PPM_PER_PERCENT, 100.0)
    if high_percent <= 0:
        return None
    return DukeAmount(held[0].name, part, low_percent, high_percent, narrowed)
