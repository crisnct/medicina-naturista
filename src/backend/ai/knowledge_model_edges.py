"""The edges of level 8 as levels 6 and 7 read them (plan 2026-12-18, E1-E2).

Level 8 keeps a product's composition in the model's words: `herb contains constituent` and
`constituent property property`, with the number of answers (1 or 2 of 2) that named each. Level 6
joins them to the graph it validated, as `model` edges (knowledge_lbd.LbdEdge): they carry no fact
and no passage, never go through the validation, never make a pair known and are no evidence; a
chain that uses one says so. Level 7 builds the same graph, so its KGE scores are looked up by the
same triples. Pure but for the one read.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from backend.ai.herb_substances import language_model_edges
from backend.ai.knowledge_consolidation import term_synonyms
from backend.ai.knowledge_lbd import LbdEdge, model_edges
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.core.language import RANKING_LANGUAGE


@dataclass(frozen=True)
class ModelEdges:
    """The model edges a level reads, and the level 8 run they come from (None: no level 8 was
    published, so there are none)."""

    run_id: int | None
    published: str | None
    edges: tuple[LbdEdge, ...]

    def counters(self) -> dict[str, Any]:
        by_relation = Counter(edge.relation for edge in self.edges)
        by_answers = Counter(edge.answers for edge in self.edges)
        return {
            # Not named `..._run_id`: level 7 compares those to carry an epoch's population.
            "substances_run": self.run_id,
            "substances_published": self.published,
            "model_edges": {
                "total": len(self.edges),
                "contains": by_relation["contains"],
                "property": by_relation["property"],
                "one_of_two": by_answers[1],
                "two_of_two": by_answers[2],
            },
        }


# The published level 8 run's edges for the graph of a language, without those the validated edges
# (`corpus`) already state. The Romanian graph reads what level 8 stored; the English one has other
# names for substances and activities, so its edges are made from the run's rows with the English
# names (the product key is the catalog's Romanian name in both).
def read_model_edges(
    repository: KnowledgeRepository, language: str, corpus: Iterable[LbdEdge]
) -> ModelEdges:
    run = repository.substances_run()
    if run is None:
        return ModelEdges(None, None, ())
    run_id, published = run
    if language == RANKING_LANGUAGE:
        rows = repository.model_edges(run_id)
    else:
        contents, substances = repository.substance_rows(run_id)
        rows = language_model_edges(contents, substances, term_synonyms(language), language)
    return ModelEdges(
        run_id,
        published.isoformat() if published is not None else None,
        tuple(model_edges(rows, corpus)),
    )
