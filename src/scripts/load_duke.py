#!/usr/bin/env python3
"""Loads Dr. Duke's Phytochemical and Ethnobotanical Databases (USDA, CC0, Ag Data Commons) into the tables
of migration 117 and tells what they cover of the catalog (plan 2026-12-24-cantitati-din-surse-publice-pentru-substante).

    python -m scripts.load_duke <path to Duke-Source-CSV.zip>

The whole archive is replaced in one transaction. The substances level reads the tables while it runs and keeps
the archive's hash, so a new archive outdates the level and the next run of the level uses it; nothing is asked
of a model or sent outside the machine, and the archive is never part of the repository.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from backend.ai import db  # noqa: E402
from backend.ai.duke_contents import (  # noqa: E402
    OIL_BASIS,
    PLANT_BASIS,
    SOURCE,
    ArchiveRows,
    archive_rows,
    binomial,
)
from backend.ai.herb_repository import read_herbs  # noqa: E402
from backend.ai.herb_substance_repository import read_oil_sources  # noqa: E402
from backend.ai.herb_substances import CATEGORIES, covered  # noqa: E402
from backend.config import Settings, configure_settings  # noqa: E402


def _reader(archive: zipfile.ZipFile):
    def read(name: str) -> Iterator[dict[str, str]]:
        with archive.open(f"{name}.csv") as handle:
            yield from csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8-sig", newline=""))

    return read


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def _write(connection, loaded: ArchiveRows, digest: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM source_files WHERE source = %s", (SOURCE,))
        cursor.execute("DELETE FROM duke_plants")
        cursor.executemany(
            "INSERT INTO duke_plants (fnf_num, taxon, binomial) VALUES (%s, %s, %s)", loaded.plants
        )
        cursor.executemany(
            "INSERT INTO duke_contents (fnf_num, chem_key, name, part, basis, ppm_min, ppm_max) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (fnf, row.key, row.name, row.part, row.basis, row.ppm_min, row.ppm_max)
                for fnf, row in loaded.contents
            ],
        )
        cursor.execute(
            "INSERT INTO source_files (source, file_sha256, rows) VALUES (%s, %s, %s)",
            (SOURCE, digest, len(loaded.contents)),
        )


# What the archive covers of the catalog: per category the products with a Latin name, those whose plant
# Dr. Duke has, those with amounts and those with at least 5 and 10 chemicals; the essential-oil products
# are counted by the reviewed list of plants.
def _coverage(loaded: ArchiveRows, herbs, oil_sources: dict[str, str]) -> list[str]:
    plant_of = {fnf: key for fnf, _taxon, key in loaded.plants}
    chemicals: dict[tuple[str, str], set[str]] = defaultdict(set)
    for fnf, row in loaded.contents:
        chemicals[(plant_of[fnf], row.basis)].add(row.key)
    known = set(plant_of.values())
    lines = ["category | products | with a plant name | plant in Duke | with amounts | >=5 | >=10"]
    for category in CATEGORIES:
        products = [herb for herb in herbs if herb.category == category]
        oil = category == "uleiuri esentiale"
        names = [oil_sources.get(herb.ro) if oil else binomial(herb.latin) for herb in products]
        names = [name for name in names if name]
        basis = OIL_BASIS if oil else PLANT_BASIS
        counts = [len(chemicals.get((name, basis), ())) for name in names]
        lines.append(
            f"{category} | {len(products)} | {len(names)} | {sum(name in known for name in names)} | "
            f"{sum(count > 0 for count in counts)} | {sum(count >= 5 for count in counts)} | "
            f"{sum(count >= 10 for count in counts)}"
        )
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Duke-Source-CSV.zip")
    path = parser.parse_args().archive
    configure_settings(Settings.from_env(dotenv=True))
    from backend.config import settings

    db.settings = settings
    with zipfile.ZipFile(path) as archive:
        loaded = archive_rows(_reader(archive))
    digest = _digest(path)
    with db.get_pool().connection() as connection, connection.transaction():
        _write(connection, loaded, digest)
        herbs = [herb for herb in read_herbs(connection) if covered(herb)]
        oil_sources = read_oil_sources(connection)
    spans = Counter(
        part for _fnf, row in loaded.contents if row.basis == PLANT_BASIS for part in (row.part,)
    )
    per_plant = Counter(fnf for fnf, row in loaded.contents if row.basis == PLANT_BASIS)
    print(f"archive sha256 {digest}")
    print(
        f"plants {len(loaded.plants)}, rows {len(loaded.contents)} "
        f"({sum(row.basis == OIL_BASIS for _f, row in loaded.contents)} on the essential oil)"
    )
    print(
        f"plants with plant rows {len(per_plant)}, median {statistics.median(per_plant.values()):.0f} chemicals"
    )
    print(
        "commonest parts: " + ", ".join(f"{part} {count}" for part, count in spans.most_common(6))
    )
    print("\n".join(_coverage(loaded, herbs, oil_sources)))
    unmatched = [name for name in oil_sources if not any(herb.ro == name for herb in herbs)]
    if unmatched:
        print("essential_oil_sources names not in the catalog: " + ", ".join(sorted(unmatched)))


if __name__ == "__main__":
    main()
