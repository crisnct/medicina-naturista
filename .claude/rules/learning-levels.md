---
paths:
  - "src/backend/ai/knowledge_*.py"
  - "src/backend/ai/herb_association_*.py"
  - "src/backend/ai/herb_positive_repository.py"
  - "src/scripts/knowledge_*.py"
  - "src/scripts/kge_worker.py"
  - "src/scripts/build_knowledge.py"
  - "src/backend/ai/herb_substance*.py"
---

# Learning levels

- File names keep their old numbers: `knowledge_level_three.py` and `knowledge_l3.py` are level 5,
  `knowledge_level_four.py` and `knowledge_l4.py` level 6, `knowledge_level_five.py` and `knowledge_l5.py` level 7.
  Stored names (counters such as `l1_run_id`) also stay; renaming them needs a data migration.
- Published results carry explicit code versions, not file hashes (plan 2026-12-15, C1). A change that alters
  the results bumps `RULES_VERSION` in `herb_association_rules.py` (level 1: that file,
  `herb_association_classification.py`, `herb_association_scope.py`, `herb_positive_repository.py`; the rankings
  must then be republished) or `KGE_VERSION` in `knowledge_kge.py` (level 6: `kge_worker.py`, the triples). Comments
  and refactors need no bump.
- Full runs start from the administration page's learning card or its host-agent API, never with `build_knowledge` by hand.
  `--sample N` probes are allowed.
- The levels run in `core.learning.LEVEL_ORDER` (level 8, the products' substances, after level 2), repeated in
  `scripts/llm_host_agent.py`: change both together, and never order levels by their number.
- Level 8 is the only level that asks a cloud model; it may be told catalog names only, never text of the corpus.
  Levels 6 and 7 read its model edges at read time (plan 2026-12-18): never as evidence, never validated, never
  known pairs, labelled when a chain uses one; levels 3-5 never read them.
- scikit-learn and scipy are build-only: import them lazily, the web process does not have them.
