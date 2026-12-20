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
- Full runs start from the administration page's execution pool or its host-agent API, never with `build_knowledge` by hand.
  `--sample N` probes are allowed.
- The levels run in `core.learning.LEVEL_ORDER` (level 8, the products' substances, after level 2, then level 9,
  their microorganisms), repeated in `scripts/llm_host_agent.py`: change both together, and never order levels by
  their number. The search formula's job is number 10 (`FORMULA_LEVEL`; it was 9 until level 9 took it).
- Levels 8 and 9 are the only levels that ask a cloud model; they may be told catalog names only (level 9: the
  English names of the level 8 substances and the names and kinds of the catalog's bacteria, fungi and viruses,
  nothing else), never text of the corpus. Level 9's second pass (per microorganism, migration `105`) feeds the
  administrator's "Cerceteaza formula antibacteriana / antifungica / antivirala" (`ai/microbe_formula.py`). They share
  `scripts/knowledge_cloud.py` (client, parallel sending, retries, stop).
- Level 9's PubChem phase (plan 2026-12-19-l9-din-pubchem, migration `109`) sends PubChem (`integrations/pubchem.py`) only
  the English names of level 8 substances, in a POST body, and its own numeric identifiers. Its answers
  (`pubchem_*` tables) belong to no run; `pubchem_effects` belongs to the run. A pair measured beats the model's score;
  one tested without effect leaves the formulas; the model's others stay, marked untested. `cancer_cell_lines` is a
  reviewed list, never asked of a model: a change is a migration plus a bump of `OUTPUT_VERSION`.
- One substance under two names (migration `108`, `substance_synonyms`): a reviewed list, never asked of a model.
  Level 8 asks every name on its own and folds the other names into the kept substance at the end
  (`herb_substances.fold_synonyms`); level 9's passes per microorganism and per condition match a name through it
  (`resolve_microbe`), and its first pass asks only the kept substances. The migration folded the published runs by
  the same rule, so no level was outdated: a new pair needs a migration that folds the runs again, and a change
  of the rule changes both.
- Level 9's evidence phase (plan 2026-12-19, migration `106`) asks PubMed, through `integrations/ncbi.py`, how many
  articles name each scored pair; it sends only the substances' English names and the microorganisms' names and
  aliases. `pubmed_pair_evidence` belongs to no run. `read_links` gates a run only when its counters hold
  `pairs_checked`; never present co-mention as confirmation of an effect.
- Level 9's pass per condition (migration `107`) feeds "Cerceteaza formula antiinflamatoare / anticancerigena": it
  sends the model and PubMed only the English catalog names of the target conditions. The targets
  (`condition_formula_targets`) are a reviewed list, never asked of a model; changing it needs a migration and a bump
  of level 9's `OUTPUT_VERSION`. Its phase is `condition_substances` (the text key `learning_now_step_conditions` is
  level 4's). The answer must say that the scores are laboratory results and no treatment.
- Every paid request of levels 8 and 9 is priced in `ai/cloud_cost.py` (constant price table, peak hours in UTC)
  and stored in `knowledge_cloud_costs` (migration `104`); the sum per level is the admin's `costEur`. A price
  change edits the constants, never the stored rows; a model without a price stops the level at its start.
- Level 9's panel and its "Top N substante active impotriva <microorganism>" are the administrator's alone: the
  request is recognized only in the full source scope, and `/api/substance-microbes` refuses everyone else.
  Levels 6 and 7 read its model edges at read time (plan 2026-12-18): never as evidence, never validated, never
  known pairs, labelled when a chain uses one; levels 3-5 never read them.
- The phage targets (migration `103`, `microorganism_targets`) are not a level: a reviewed list, never asked of a
  model, never aged. Never add `microorganisms` rows for them (it changes `catalog_hash` and outdates level 3 and
  levels 4-7 after it); new columns and tables do not.
- "Detalii despre <microorganism>" (plan 2026-12-18-detalii-despre-microorganism.md) is the administrator's alone
  and only reads: `explicit_microbe_details` (full source scope only) names the microorganism, `microbe_details`
  (`ai/microbe_details.py`) reads the catalog, the phage targets, the published level 3 edges (by name and aliases),
  the catalog conditions whose name holds it and the count of level 6 items through its node; the substances come
  from `list_microbe_top` asked for all, so the answer and "Top N ..." never differ. No migration, no level aged.
- scikit-learn and scipy are build-only: import them lazily, the web process does not have them.
