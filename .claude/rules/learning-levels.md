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

- **Never write a level's number in code, texts or documentation: name it** (the index, the rankings, the safety
  lists, the substances, the microbes, the facts, the dossiers, the themes, the links, the dreams). The name
  (`core.learning.Level`) is the level's identity in the code, the database (text columns since migration `112`), the
  API and `build_knowledge --level`, and it never changes. The number shown is its place in `LEVEL_ORDER`, computed by
  `level_number` and sent beside the name: never store it, compare it or write it (plan 2026-12-20, renumbering).
- Adding a level between two others: its name in `Level` and its place in `LEVEL_ORDER`, and in the copy of
  `scripts/llm_host_agent.py`; what it reads in `DEPENDENCIES`, and it in those of the levels that will read it; its build,
  tables and model setting; its texts (`learning_level_<name>`, `learning_now_level_<name>`,
  `learning_dataset_units_<name>`), icon, units and phases, and its name in `src/frontend/lib/levels.ts`. The levels after
  it show another number by themselves; nothing is migrated, renamed or outdated but the levels that start to read it.
- The closed list of exceptions, which keep an old number on purpose:
  - the comments of the four consolidation lists (`resources/knowledge_node_kinds`, `knowledge_property_vocabulary`,
    `knowledge_term_catalog`, `knowledge_term_synonyms`, `.ro.txt`): their whole text is part of the facts' hash;
  - what the links' model is told: "Theme of the condition (level 3)" and "level-3 rule: ..." in
    `knowledge_links.user_message`, `"R": "level-3 rule"` in `knowledge_link_chains` and the "level-3 rule" link of
    the prompts `knowledge_links_system*.md`: they are part of the cache key of the links' answers and of their
    prompt hash;
  - `BANDIT_REWARD = "plausible_not_in_l4_new_pair"` in `knowledge_dreams`: part of the dreams' prompt hash;
  - the applied migrations, the git history and the old plans (read them with the mapping of
    `aiPlans/2026-12-20-renumerotare-niveluri.md`);
  - the 5 published dreams whose data say "L3" or "L4" (text written by the model);
  - "L6" as a vertebra in the chat's recognition of a knowledge request;
  - L1, L2, L3, P1, P2 and the other letters with digits of the ordering and search formulas: they are formula
    variables, not levels.
- Modules and files by level: the facts in `scripts/build_knowledge.py` and `ai/knowledge_facts.py`,
  `ai/knowledge_consolidation.py`; the dossiers in `scripts/knowledge_dossiers_build.py` and `ai/knowledge_dossiers.py`,
  `ai/knowledge_dossier_*.py`; the themes in `scripts/knowledge_themes_build.py` and `ai/knowledge_themes.py`,
  `ai/knowledge_theme_names.py` (the titles' prompt `knowledge_theme_names_system*.md`), `ai/knowledge_theme_patterns.py`,
  `ai/knowledge_rules.py`; the links in `scripts/knowledge_links_build.py`, `scripts/knowledge_links_carry.py` and
  `ai/knowledge_links.py`, `ai/knowledge_link_chains.py`, `ai/knowledge_link_derived.py`, `ai/knowledge_link_research.py`,
  `ai/knowledge_link_validation.py`, `ai/knowledge_lbd*.py`, `ai/knowledge_kge.py` (prompts `knowledge_links_system*.md`,
  `knowledge_links_verify_system*.md`); the dreams in `scripts/knowledge_dreams_build.py`, `scripts/knowledge_dreams_flow.py`
  and `ai/knowledge_dreams.py`, `ai/knowledge_dream_population.py`, `ai/knowledge_dream_tribunal.py` (prompts
  `knowledge_dreams_*_system.md`); the substances in `scripts/knowledge_substances_build.py` and `ai/herb_substances.py`;
  the microbes in `scripts/knowledge_microbes_build.py` and `ai/substance_microbes.py`. A run names the runs it was built
  on by the counters `facts_run_id`, `dossiers_run_id`, `themes_run_id`, `links_run_id` and `substances_run_id`.
- Published results carry explicit code versions, not file hashes (plan 2026-12-15, C1). A change that alters
  the results bumps `RULES_VERSION` in `herb_association_rules.py` (the rankings: that file,
  `herb_association_classification.py`, `herb_association_scope.py`, `herb_positive_repository.py`; the rankings
  must then be republished) or `KGE_VERSION` in `knowledge_kge.py` (the links: `kge_worker.py`, the triples).
  Comments and refactors need no bump.
- Full runs start from the administration page's learning pool or its host-agent API, never with `build_knowledge` by hand.
  `--sample N` probes are allowed.
- The levels run in `core.learning.LEVEL_ORDER` (the substances after the safety lists, then the microbes, then the
  facts and the levels built on them), repeated in `scripts/llm_host_agent.py`: change both together. A start asks for
  the levels a level reads (`DEPENDENCIES`) and for a complete index, not for its neighbour in the order. The search
  formula's job is `FORMULA_LEVEL`, after every level.
- The substances and the microbes are the only levels that ask a cloud model; they may be told catalog names only (the
  microbes: the English names of the published substances and the names and kinds of the catalog's bacteria, fungi
  and viruses, nothing else), never text of the corpus. The microbes' second pass (per microorganism, migration `105`)
  feeds the administrator's "Cerceteaza formula antibacteriana / antifungica / antivirala" (`ai/microbe_formula.py`).
  They share `scripts/knowledge_cloud.py` (client, parallel sending, retries, stop).
- The microbes' PubChem phase (plan 2026-12-19-l9-din-pubchem, migration `109`) sends PubChem (`integrations/pubchem.py`)
  only the English names of the published substances, in a POST body, and its own numeric identifiers. Its answers
  (`pubchem_*` tables) belong to no run; `pubchem_effects` belongs to the run. A pair measured beats the model's score;
  one tested without effect leaves the formulas; the model's others stay, marked untested. `cancer_cell_lines` is a
  reviewed list, never asked of a model: a change is a migration plus a bump of `OUTPUT_VERSION`.
- One substance under two names (migration `108`, `substance_synonyms`): a reviewed list, never asked of a model.
  The substances level asks every name on its own and folds the other names into the kept substance at the end
  (`herb_substances.fold_synonyms`); the microbes' passes per microorganism and per condition match a name through it
  (`resolve_microbe`), and their first pass asks only the kept substances. The migration folded the published runs by
  the same rule, so no level was outdated: a new pair needs a migration that folds the runs again, and a change
  of the rule changes both.
- The substances' amounts from Dr. Duke (plan 2026-12-24, migration `117`): `scripts/load_duke.py` loads the archive by
  hand into tables that belong to no run; `ai/source_contents.merge_duke` puts them over the model's after
  `fold_synonyms`, with `origin = 'duke'`, and the archive's hash (`source_files`) is part of `catalog_hash`. Never load
  it while a level runs (it outdates the substances), never commit the archive, never ask a model for these amounts;
  `essential_oil_sources` is a reviewed list (a migration plus a bump of `OUTPUT_VERSION`).
- The microbes' evidence phase (plans 2026-12-19 and 2026-12-23, migrations `106` and `116`) asks PubMed, Europe PMC
  and ClinicalTrials.gov (`ai/pair_evidence_search.py`) how many results name each scored pair; it sends only the
  substances' English names and the microorganisms' names and aliases. `pair_source_evidence` and
  `condition_source_evidence` belong to no run. `read_links` gates a run only when its counters hold
  `pairs_checked`, and a pair passes when any source found a result; never present co-mention as confirmation of an
  effect. The page of all the articles is live and stores nothing.
- The microbes' pass per condition (migration `107`) feeds "Cerceteaza formula antiinflamatoare / anticancerigena": it
  sends the model and PubMed only the English catalog names of the target conditions. The targets
  (`condition_formula_targets`) are a reviewed list, never asked of a model; changing it needs a migration and a bump
  of the microbes' `OUTPUT_VERSION`. Its phase is `condition_substances` (the text key `learning_now_step_conditions`
  is the dossiers'). The answer must say that the scores are laboratory results and no treatment.
- Every paid request of the substances and the microbes is priced in `ai/cloud_cost.py` (constant price table, peak
  hours in UTC) and stored in `knowledge_cloud_costs` (migration `104`); the sum per level is the admin's `costEur`. A
  price change edits the constants, never the stored rows; a model without a price stops the level at its start.
- The microbes' panel and its "Top N substante active impotriva <microorganism>" are the administrator's alone: the
  request is recognized only in the full source scope, and `/api/substance-microbes` refuses everyone else.
  The links and the dreams read the substances' model edges at read time (plan 2026-12-18): never as evidence, never
  validated, never known pairs, labelled when a chain uses one; the facts, dossiers and themes never read them.
- The phage targets (migration `103`, `microorganism_targets`) are not a level: a reviewed list, never asked of a
  model, never aged. Never add `microorganisms` rows for them (it changes `catalog_hash` and outdates the facts and
  every level built on them); new columns and tables do not.
- "Detalii despre <microorganism>" (plan 2026-12-18-detalii-despre-microorganism.md) is the administrator's alone
  and only reads: `explicit_details` (full source scope only) names the microorganism, `microbe_details`
  (`ai/microbe_details.py`) reads the catalog, the phage targets, the published facts' edges (by name and aliases),
  the catalog conditions whose name holds it and the count of the links' items through its node; the substances come
  from `list_microbe_top` asked for all, so the answer and "Top N ..." never differ. No migration, no level aged.
- "Detalii despre <substanta>" (plan 2026-12-21-detalii-despre-substanta.md) is the administrator's alone and only
  reads, like the one above (it is tried after the microorganism): `substance_details` (`ai/substance_details.py`) reads
  the substances, microbes, facts and links runs; the pairs are `read_links` and `read_condition_links` without the
  formulas' thresholds, and the products come from `list_substance_content_top` asked for all, so the answer and the top
  never differ. Never store what it computes, never ask a model, keep it out of the visitors' scope.
- The grade (1-10) beside a substance's activities (plan 2026-12-21-note-pe-activitati-substante,
  `ai/substance_activity_grades.py`) is computed at read from `read_links` and `read_condition_links` of the published
  microbes run: never store it, never ask a model for it, and keep it in the full source scope only. A change of its
  rule (the 5 best scores, the interpolation) needs no version bump, only code. It is laboratory potency, not usefulness.
- scikit-learn and scipy are build-only: import them lazily, the web process does not have them.
