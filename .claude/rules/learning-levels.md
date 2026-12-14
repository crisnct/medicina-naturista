---
paths:
  - "src/backend/ai/knowledge_*.py"
  - "src/backend/ai/herb_association_*.py"
  - "src/backend/ai/herb_positive_repository.py"
  - "src/scripts/knowledge_*.py"
  - "src/scripts/kge_worker.py"
  - "src/scripts/build_knowledge.py"
---

# Learning levels

- File names keep their old numbers: `knowledge_level_three.py` and `knowledge_l3.py` are level 5,
  `knowledge_level_four.py` and `knowledge_l4.py` level 6, `knowledge_level_five.py` and `knowledge_l5.py` level 7.
  Stored names (counters such as `l1_run_id`) also stay; renaming them needs a data migration.
- The whole content of these files is hashed, so even a comment edit marks published data outdated:
  `kge_worker.py` (level 6); `herb_positive_repository.py`, `herb_association_classification.py`,
  `herb_association_rules.py`, `herb_association_scope.py` (level 1 rankings, which must then be republished).
  Put new logic in another module when possible.
- Full runs start from the learning popup or its host-agent API, never with `build_knowledge` by hand.
  `--sample N` probes are allowed.
- scikit-learn and scipy are build-only: import them lazily, the web process does not have them.
