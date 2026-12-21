"""Read only: the reference species the rankings attribute each shared Romanian product name to.

    python -m scripts.list_reference_species

Columns: name, chosen species, Romanian fragments writing its Latin name, its catalog names, species
sharing the name (plan 2026-12-11, C1; the rule is herb_positive_repository.reference_species).
"""

from __future__ import annotations

import sys

from backend.ai.herb_positive_repository import PositiveRepository, reference_species
from backend.config import Settings, configure_settings
from backend.core.language import RANKING_LANGUAGE, language_scope


def main() -> int:
    configure_settings(Settings.from_env(dotenv=True))
    with language_scope(RANKING_LANGUAGE), PositiveRepository().transaction() as connection:
        chosen = reference_species(connection)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    print("name\tchosen\tlatin_fragments\taliases\tspecies")
    for name, (_, latin, fragments, aliases, species) in sorted(chosen.items()):
        print(f"{name}\t{latin}\t{fragments}\t{aliases}\t{species}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
