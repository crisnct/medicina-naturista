"""The candidates for the reviewed property vocabulary of level 3 (plan 2026-12-10, D5); read-only.

Reads the `property` claims of a level-3 run (the published one by default), groups their unlinked
objects by word root and lists the groups with at least --min claims, most used first, each with
its most used spelling and its other forms. The admin keeps the true properties of the list in
backend/resources/knowledge_property_vocabulary.<language>.txt, one name per line, which the
consolidation reads; a change of that file outdates the published level 3 by itself.

    python -m scripts.knowledge_property_vocabulary [--language ro] [--run N] [--min 3]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path

from backend.ai.knowledge_consolidation import is_node_term, property_vocabulary, term_name
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.ai.knowledge_text import root_key
from backend.config import Settings
from backend.core.learning import FACTS_LEVEL

MIN_CLAIMS = 3
OUTPUT_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-property-vocabulary"


# (claims, most used spelling, other spellings) of every root with at least `minimum` claims.
def candidates(objects: Iterable[str], minimum: int) -> list[tuple[int, str, list[str]]]:
    roots: dict[str, Counter[str]] = {}
    for value in objects:
        name = term_name(value)
        if is_node_term(name):
            roots.setdefault(root_key(name), Counter())[name] += 1
    found = []
    for spellings in roots.values():
        total = sum(spellings.values())
        if total >= minimum:
            ranked = [name for name, _ in spellings.most_common()]
            found.append((total, ranked[0], ranked[1:]))
    return sorted(found, key=lambda item: (-item[0], item[1]))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List the property vocabulary candidates.")
    parser.add_argument("--language", default="ro")
    parser.add_argument("--run", type=int, help="a level-3 run id; the published one by default")
    parser.add_argument("--min", type=int, default=MIN_CLAIMS, dest="minimum")
    arguments = parser.parse_args(argv)
    settings = Settings.from_env(dotenv=True)
    repository = KnowledgeRepository(settings.database_url)
    try:
        run_id = arguments.run
        if run_id is None:
            active = repository.active_run(arguments.language, FACTS_LEVEL)
            if active is None:
                print("KNOWLEDGE_NO_PUBLISHED_FACTS: no published level 3", file=sys.stderr)
                return 2
            run_id = active.run_id
        objects = repository.property_objects(run_id)
    finally:
        repository.close()
    found = candidates(objects, arguments.minimum)
    listed = property_vocabulary(arguments.language) or frozenset()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"{arguments.language}-run{run_id}.tsv"
    path.write_text(
        "\n".join(
            f"{total}\t{'listed' if root_key(name) in listed else 'new'}\t{name}\t{', '.join(other)}"
            for total, name, other in found
        ),
        encoding="utf-8",
    )
    print(f"{len(found)} candidates with at least {arguments.minimum} claims: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
