"""The candidates for the reviewed catalog names of level 3's unlinked terms (plan 2026-12-15, D18).

Reads the `term:` and `symptom:` nodes of a level-3 run (the published one by default) with the
number of facts that use each, embeds them and every catalog name on vllm-embed (index model and
passage template, as the consolidation does) and lists each node whose closest catalog name is at
least --min-cosine, most used first. Each candidate is written as a line of the reviewed list,
"<name> => <catalog key>", under a comment with its cosine, its uses and the catalog name it matched.
The admin keeps the true ones in backend/resources/knowledge_term_catalog.<language>.txt, which the
consolidation reads (term_catalog); a change of that file outdates the published level 3 by itself.
Starts vllm-embed: run it when no level uses the GPU.

    python -m scripts.knowledge_term_catalog [--language ro] [--run N] [--min-cosine 0.85]
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from backend.ai import knowledge_node_kinds
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import term_catalog
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.ai.knowledge_text import root_key
from backend.config import Settings, configure_settings
from backend.core.learning import FACTS_LEVEL
from scripts.build_knowledge import embed_terms

NODE_KINDS = ("term", "symptom")
MIN_COSINE = 0.85
BLOCK = 1_024
OUTPUT_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-term-catalog"


# (node index, catalog index, cosine) of every node whose closest catalog name reaches `minimum`.
def closest(nodes: np.ndarray, catalog: np.ndarray, minimum: float) -> list[tuple[int, int, float]]:
    found = []
    for start in range(0, len(nodes), BLOCK):
        block = nodes[start : start + BLOCK] @ catalog.T
        best = block.argmax(axis=1)
        for row, column in enumerate(best.tolist()):
            cosine = float(block[row, column])
            if cosine >= minimum:
                found.append((start + row, column, cosine))
    return found


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="List the term catalog candidates.")
    parser.add_argument("--language", default="ro")
    parser.add_argument("--run", type=int, help="a level-3 run id; the published one by default")
    parser.add_argument("--min-cosine", type=float, default=MIN_COSINE, dest="minimum")
    arguments = parser.parse_args(argv)
    language = arguments.language
    settings = Settings.from_env(dotenv=True)
    configure_settings(settings)
    repository = KnowledgeRepository(settings.database_url)
    try:
        run_id = arguments.run
        if run_id is None:
            active = repository.active_run(language, FACTS_LEVEL)
            if active is None:
                print("KNOWLEDGE_NO_PUBLISHED_FACTS: no published level 3", file=sys.stderr)
                return 2
            run_id = active.run_id
        uses = repository.node_uses(run_id, NODE_KINDS)
        snapshot = repository.index_snapshot(language)
        linker = CatalogLinker.build(*repository.catalog_entries())
    finally:
        repository.close()
    listed = knowledge_node_kinds.kind_list(language, root_key)
    excluded = listed.not_catalog if listed is not None else frozenset()
    reviewed = term_catalog(language)
    names: dict[str, int] = {}
    for key, count in uses.items():
        name = key.partition(":")[2]
        root = root_key(name) or name
        if name and root not in excluded and root not in reviewed:
            names[name] = names.get(name, 0) + count
    node_names = sorted(names)
    catalog_names = sorted(linker.terms)
    vectors = embed_terms([*node_names, *catalog_names], snapshot)
    found = closest(vectors[: len(node_names)], vectors[len(node_names) :], arguments.minimum)
    found.sort(key=lambda item: (-names[node_names[item[0]]], -item[2], node_names[item[0]]))
    lines = [
        f"# Candidates of run {run_id} ({language}), cosine >= {arguments.minimum}: keep the true"
        f" lines in backend/resources/knowledge_term_catalog.{language}.txt."
    ]
    for node, entry, cosine in found:
        name, term = node_names[node], catalog_names[entry]
        key = linker.terms[term]
        lines += [
            "",
            f"# {cosine:.3f}, {names[name]} facts, matched {term!r}"
            f" ({linker.display_name(key, language)})",
            f"{name} => {key}",
        ]
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"{language}-run{run_id}.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(found)} of {len(node_names)} nodes at cosine >= {arguments.minimum}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
