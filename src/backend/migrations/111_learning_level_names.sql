-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The learning levels are named, not numbered, everywhere but in their constants (plan
-- aiPlans/2026-12-20-renumerotare-niveluri.md, stage A). This migration renames what the database
-- stores under a level's number: the counters that name the run a run was built on, the dreams'
-- notices, the links' unused prompt variants table, the dreams' `in_l4` attribute and votes, the "fapte L3"
-- the dossiers wrote into their text, and the comments. The levels' numbers themselves
-- (knowledge_runs.level and the other level columns) do not change here. No prompt, model or
-- input changes, so no published run becomes outdated.

-- The counters a run names its lower runs by, in every run (a stopped run resumes only on the same
-- runs, so the unfinished ones are renamed too).
UPDATE knowledge_runs
SET counters = (counters - 'l1_run_id') || jsonb_build_object('facts_run_id', counters->'l1_run_id')
WHERE counters ? 'l1_run_id';
UPDATE knowledge_runs
SET counters = (counters - 'l2_run_id')
    || jsonb_build_object('dossiers_run_id', counters->'l2_run_id')
WHERE counters ? 'l2_run_id';
UPDATE knowledge_runs
SET counters = (counters - 'l3_run_id') || jsonb_build_object('themes_run_id', counters->'l3_run_id')
WHERE counters ? 'l3_run_id';
UPDATE knowledge_runs
SET counters = (counters - 'l4_run_id') || jsonb_build_object('links_run_id', counters->'l4_run_id')
WHERE counters ? 'l4_run_id';
UPDATE knowledge_runs
SET counters = (counters - 'l8_run_id')
    || jsonb_build_object('substances_run_id', counters->'l8_run_id')
WHERE counters ? 'l8_run_id';

-- The dreams' notices: their kinds and the dedup keys that start with them.
ALTER TABLE admin_notices DROP CONSTRAINT admin_notices_kind_check;
UPDATE admin_notices
SET kind = 'dreams_' || substr(kind, 4),
    dedup_key = CASE
        WHEN dedup_key LIKE 'l5\_%' THEN 'dreams_' || substr(dedup_key, 4)
        ELSE dedup_key
    END
WHERE kind IN (
    'l5_epoch_published', 'l5_epoch_rejected', 'l5_review_needed', 'l5_saturated',
    'l5_safety_concern'
);
ALTER TABLE admin_notices
    ADD CONSTRAINT admin_notices_kind_check CHECK (kind IN (
        'learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published',
        'removal_confirmation', 'safety_conflicts_new', 'rejection_rate_high',
        'prompt_variant_applied', 'search_formula_better', 'dreams_epoch_published',
        'dreams_epoch_rejected', 'dreams_review_needed', 'dreams_saturated',
        'dreams_safety_concern', 'kge_scores_missing'
    ));

-- The links' prompt variants (migration 058; unused since 2026-12-13, kept as data).
ALTER TABLE knowledge_l4_prompts RENAME TO knowledge_link_prompts;
ALTER SEQUENCE knowledge_l4_prompts_variant_id_seq RENAME TO knowledge_link_prompts_variant_id_seq;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_pkey
    TO knowledge_link_prompts_pkey;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_language_strategy_sha256_key
    TO knowledge_link_prompts_language_strategy_sha256_key;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_parent_id_fkey
    TO knowledge_link_prompts_parent_id_fkey;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_immutable_sha256_check
    TO knowledge_link_prompts_immutable_sha256_check;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_language_check
    TO knowledge_link_prompts_language_check;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_origin_check
    TO knowledge_link_prompts_origin_check;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_scores_check
    TO knowledge_link_prompts_scores_check;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_status_check
    TO knowledge_link_prompts_status_check;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_strategy_check
    TO knowledge_link_prompts_strategy_check;
ALTER TABLE knowledge_link_prompts RENAME CONSTRAINT knowledge_l4_prompts_strategy_sha256_check
    TO knowledge_link_prompts_strategy_sha256_check;
ALTER INDEX knowledge_l4_prompts_active_idx RENAME TO knowledge_link_prompts_active_idx;

-- The dreams' mark of an idea the links already hold, and their tribunal's votes T4-T6 (a
-- dossier, a rule of the themes, the links), written until now under the numbering before
-- 2026-11-30 (l2, l3, l4).
UPDATE knowledge_items
SET attributes = (attributes - 'in_l4') || jsonb_build_object('in_links', attributes->'in_l4')
WHERE attributes ? 'in_l4';
UPDATE knowledge_items
SET attributes = jsonb_set(
    attributes,
    '{votes}',
    ((attributes->'votes') - 'l2' - 'l3' - 'l4') || jsonb_build_object(
        'dossier', attributes->'votes'->'l2',
        'rule', attributes->'votes'->'l3',
        'links', attributes->'votes'->'l4'
    )
)
WHERE jsonb_typeof(attributes->'votes') = 'object' AND (attributes->'votes') ? 'l2';

-- The dossiers' own words for the facts (texts knowledge_dossier_*, rewritten the same way): the
-- body is JSON text, and no other "L3" stands in it (checked on 2026-12-20).
UPDATE knowledge_items i
SET body = replace(replace(replace(replace(body,
        'din faptele L3', 'din fapte'),
        'Faptele L3', 'Faptele'),
        'fapte L3', 'fapte'),
        'Fapte L3', 'Fapte')
FROM knowledge_runs r
WHERE r.run_id = i.run_id AND r.level = 4 AND i.kind = 'dossier' AND i.body LIKE '%L3%';

DO $verify$
BEGIN
    IF EXISTS (
        SELECT 1 FROM knowledge_runs
        WHERE counters ?| ARRAY['l1_run_id', 'l2_run_id', 'l3_run_id', 'l4_run_id', 'l8_run_id']
    ) OR EXISTS (SELECT 1 FROM admin_notices WHERE kind LIKE 'l5\_%' OR dedup_key LIKE 'l5\_%')
    OR EXISTS (SELECT 1 FROM knowledge_items WHERE attributes ? 'in_l4')
    OR EXISTS (SELECT 1 FROM knowledge_items WHERE (attributes->'votes') ?| ARRAY['l2', 'l3', 'l4'])
    OR EXISTS (
        SELECT 1 FROM knowledge_items i JOIN knowledge_runs r USING (run_id)
        WHERE r.level = 4 AND i.body ~ '\mL3\M'
    ) THEN
        RAISE EXCEPTION 'LEVEL_NAMES_LEFT';
    END IF;
END
$verify$;

-- The comments, by name. The numbers are the levels' constants in core.learning.
COMMENT ON COLUMN knowledge_runs.level IS
    'The level''s number, core.learning''s constant: index, positive rankings, safety lists, facts (claims, questions, facts), dossiers, themes and rules, links (hypotheses, connections, precautions, gaps), dreams (free hypotheses), substances (bioactive substances of the products, a model''s knowledge) and microbes (the microorganisms each substance acts against, a model''s knowledge).';
COMMENT ON COLUMN knowledge_runs.units_total IS
    'Work units counted at the start (fragments of the facts, dossiers, themes, candidates of the links); NULL before counting.';
COMMENT ON TABLE knowledge_item_ancestors IS
    'Every intermediate item (facts, dossiers, themes, links) an item comes from: its parents and their ancestors; never truncated.';
COMMENT ON TABLE knowledge_items IS
    'One piece of derived knowledge of a run. Derived knowledge is never evidence: it always leads back to its index fragments.';
COMMENT ON COLUMN knowledge_items.attributes IS
    'Structured fields of the kind (a claim of the facts: subject, relation, object, dose, duration, population, quote offsets).';
COMMENT ON COLUMN knowledge_items.kind IS
    'facts: claim, question, fact; dossiers: dossier; themes: theme, pattern, gap, rule; links: connection, hypothesis, research_gap, safety_conflict, precaution; dreams: hypothesis, combination, transfer, population, safety_concern, research_gap.';
COMMENT ON COLUMN knowledge_items.origin IS
    'corpus, or warning for a safety_conflict of the links that cites an existing safety warning.';
COMMENT ON COLUMN knowledge_items.source_count IS
    'Number of index fragments in knowledge_item_sources; 0 means no sources left in the index (accepted).';
COMMENT ON COLUMN knowledge_items.verification_status IS
    'The links only: result of searching the claim in the index; NULL on the other levels.';
COMMENT ON TABLE knowledge_item_evidence IS
    'The passages an item cites, in citation order (position): a claim or question of the facts its sentences, a fact the union of its claims'' passages.';
COMMENT ON TABLE knowledge_item_sources IS
    'Every index fragment an item comes from, through all intermediate levels; never truncated.';
COMMENT ON TABLE knowledge_evidence IS
    'Every passage a knowledge item cites, once: the span [span_start, span_end) of the index fragment text_sha256 and its text, kept so the evidence survives the fragment leaving the index. The id is <text_sha256>:<start>-<end>. A passage no item cites any more is deleted with the runs that cited it.';
COMMENT ON TABLE knowledge_links IS
    'The direct derivation step of an item: each immediate parent, an item or an index fragment.';
COMMENT ON COLUMN knowledge_links.parent_item_id IS
    'Immediate parent item; NULL when the parent is an index fragment.';
COMMENT ON COLUMN knowledge_links.parent_text_sha256 IS
    'Immediate index parent (chunks.text_sha256); NULL when the parent is an item.';
COMMENT ON TABLE knowledge_run_fragments IS
    'Every distinct index fragment (chunks.text_sha256) a run of the facts processed, also those that gave nothing: compared with chunks, it gives the new and the removed fragments.';
COMMENT ON TABLE knowledge_link_prompts IS
    'Variants of the strategy section of the links'' system prompt; the immutable section is fixed in code. Unused since 2026-12-13.';
COMMENT ON TABLE knowledge_term_vectors IS
    'Vector of each name the facts embedded to merge synonyms (build_knowledge.embed_terms), by model and passage text.';
COMMENT ON TABLE kg_edges IS
    'The typed graph of a run of the facts between catalog entities; neighbourhoods are read with WITH RECURSIVE.';
COMMENT ON COLUMN kg_edges.origin IS
    'corpus: said by the facts of a run of the facts; model: an edge of the substances (product contains constituent, constituent has property) from a model''s knowledge, with no fact, never evidence.';
COMMENT ON TABLE chunk_windows IS
    'Normalized vector of each embedding window of a fragment with more than one window; written by the index with the fragment.';
COMMENT ON TABLE herb_positive_answers IS
    'Raw answers of the rankings'' model, one per relation content; no source text.';
COMMENT ON TABLE herb_substance_answers IS
    'The substances'' cache: the validated raw answer of the model for one product or one substance; never a judged label.';
COMMENT ON COLUMN herb_substance_answers.kind IS
    'product: the substances of a catalog product; substance: the Romanian name and activities of a substance; microbes (the microbes level, first pass): the microorganisms a substance acts against, as the model named them; microbe_substances (the microbes level, second pass): the substances that act against a catalog microorganism, as the model named them; condition_substances (the microbes level, pass per condition): the substances that act against a target condition, as the model named them.';
COMMENT ON COLUMN herb_substance_answers.response IS
    'The answer as validated: for a product its essential-oil yield and substances, for a substance its Romanian name and activities, for microbes the bacteria, fungi and viruses with their scores, for microbe_substances the substances with their scores (names as the model wrote them, those outside the microorganism catalog or the published substances included).';
COMMENT ON TABLE herb_substance_contents IS
    'The substances level, per run and product: a substance the model named for the product and how much of it.';
COMMENT ON TABLE herb_substance_products IS
    'The substances level, per run: every product the run asked about, with data or without.';
COMMENT ON TABLE herb_substances IS
    'The substances level, per run: the distinct substances of the products, with their names and activities.';
COMMENT ON TABLE substance_synonyms IS
    'Another name of a substance: a reviewed list (never asked of a model) that the substances and microbes levels fold into the kept substance. Changing it needs a migration that folds the published runs the same way.';
COMMENT ON TABLE knowledge_cloud_costs IS
    'One row per paid request of the substances or microbes level to the cloud model, with its cost at the prices of that moment. Not tied to knowledge_runs: it outlives the runs. Rows with estimated = true were rebuilt from the counters of runs that existed before this table.';
COMMENT ON COLUMN knowledge_cloud_costs.cost_eur IS
    'cost_usd divided by usd_per_eur; NULL while the rate is missing, filled in at the next start of the substances or microbes level.';
COMMENT ON TABLE substance_microbe_subjects IS
    'The microbes level, per run: every published substance the run asked about, with what the model answered for each kind of microorganism.';
COMMENT ON COLUMN substance_microbe_subjects.run_id IS 'The run of the microbes level.';
COMMENT ON COLUMN substance_microbe_subjects.substance_key IS
    'The normalized English name of the substance, as in herb_substances of the substances run it comes from.';
COMMENT ON COLUMN substance_microbe_subjects.name_en IS
    'The English name of the substance as the substances level wrote it, copied when the run was written.';
COMMENT ON COLUMN substance_microbe_subjects.name_ro IS
    'The Romanian name of the substance as the substances level wrote it (the English name when it had none), copied when the run was written.';
COMMENT ON COLUMN substance_microbe_subjects.substances_run_id IS
    'The substances run the substance comes from, kept as a value: no foreign key, so publishing another substances run, which deletes this one, leaves these rows as they are (the microbes then show as outdated).';
COMMENT ON TABLE substance_microbe_effects IS
    'The microbes level, per run: a microorganism of the catalog that the model says a substance acts against, with its score; a model''s knowledge, never evidence.';
COMMENT ON COLUMN substance_microbe_effects.run_id IS 'The run of the microbes level.';
COMMENT ON TABLE microbe_substance_subjects IS
    'The microbes level, second pass, per run: every catalog microorganism the run asked the model about, with how many substances it named for it.';
COMMENT ON COLUMN microbe_substance_subjects.named IS
    'How many substances the model named for the microorganism, those that are not published substances included; 0 means the model knows none.';
COMMENT ON COLUMN microbe_substance_subjects.run_id IS 'The run of the microbes level.';
COMMENT ON TABLE microbe_substance_effects IS
    'The microbes level, second pass, per run: a published substance that the model says acts against a catalog microorganism, with its score; a model''s knowledge, never evidence.';
COMMENT ON COLUMN microbe_substance_effects.run_id IS 'The run of the microbes level.';
COMMENT ON COLUMN microbe_substance_effects.substance_key IS
    'The normalized English name of the substance, as in herb_substances of the substances run it comes from.';
COMMENT ON COLUMN microbe_substance_effects.name_en IS
    'The English name of the substance as the substances level wrote it, copied when the run was written.';
COMMENT ON COLUMN microbe_substance_effects.name_ro IS
    'The Romanian name of the substance as the substances level wrote it (the English name when it had none), copied when the run was written.';
COMMENT ON TABLE condition_substance_subjects IS
    'The microbes level, pass per condition, per run: every target condition the run asked the model about, with how many substances it named for it.';
COMMENT ON COLUMN condition_substance_subjects.named IS
    'How many substances the model named for the condition, those that are not published substances included; 0 means the model knows none.';
COMMENT ON COLUMN condition_substance_subjects.run_id IS 'The run of the microbes level.';
COMMENT ON TABLE condition_substance_effects IS
    'The microbes level, pass per condition, per run: a published substance that the model says acts against a target condition, with its score; a model''s knowledge of laboratory results, never evidence and never a treatment.';
COMMENT ON COLUMN condition_substance_effects.run_id IS 'The run of the microbes level.';
COMMENT ON COLUMN condition_substance_effects.substance_key IS
    'The normalized English name of the substance, as in herb_substances of the substances run it comes from.';
COMMENT ON COLUMN condition_substance_effects.name_en IS
    'The English name of the substance as the substances level wrote it, copied when the run was written.';
COMMENT ON COLUMN condition_substance_effects.name_ro IS
    'The Romanian name of the substance as the substances level wrote it (the English name when it had none), copied when the run was written.';
COMMENT ON TABLE pubmed_pair_evidence IS
    'What PubMed answered for a pair of a published substance and a catalog microorganism: the articles that name both in the title or abstract. Kept across runs of the microbes level; never evidence that the substance acts, only that the pair is written about.';
COMMENT ON COLUMN pubmed_pair_evidence.checked_utc IS
    'When PubMed was asked; an answer older than 180 days is asked again by the next run of the microbes level.';
COMMENT ON COLUMN pubmed_pair_evidence.substance_key IS
    'The normalized English name of the substance, as in herb_substances and in the tables of the microbes level.';
COMMENT ON TABLE pubmed_condition_evidence IS
    'What PubMed answered for a pair of a published substance and a target condition: the articles that name both in the title or abstract. Kept across runs of the microbes level; never evidence that the substance acts, only that the pair is written about.';
COMMENT ON COLUMN pubmed_condition_evidence.checked_utc IS
    'When PubMed was asked; an answer older than 180 days is asked again by the next run of the microbes level.';
COMMENT ON COLUMN pubmed_condition_evidence.substance_key IS
    'The normalized English name of the substance, as in herb_substances and in the tables of the microbes level.';
COMMENT ON TABLE pubchem_compounds IS
    'PubChem''s compound identifier of each published substance, found by its English name, and the identifiers of the other forms of the same structure. Kept across runs of the microbes level; asked again after 180 days.';
COMMENT ON TABLE pubchem_effects IS
    'The pairs the microbes level measured in PubChem: a concentration and a score from it, or a test without effect. Belongs to the run and is published with it.';
COMMENT ON TABLE cancer_cell_lines IS
    'The cancer cell lines and the catalog cancers (targets of the anticancer formula) they stand for, reviewed 2026-12-20. A change is a new migration plus a bump of the microbes level''s OUTPUT_VERSION.';
