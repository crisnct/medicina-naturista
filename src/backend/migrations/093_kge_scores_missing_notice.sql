-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The admin's message when level 7 finds no KGE scores of the published level 6 run (plan
-- 2026-12-15-revizuire-l0-l7-constatari.md, P24).
ALTER TABLE admin_notices DROP CONSTRAINT admin_notices_kind_check;
ALTER TABLE admin_notices ADD CONSTRAINT admin_notices_kind_check CHECK (kind IN (
    'learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published',
    'removal_confirmation', 'safety_conflicts_new', 'rejection_rate_high',
    'prompt_variant_applied', 'search_formula_better',
    'l5_epoch_published', 'l5_epoch_rejected', 'l5_review_needed', 'l5_saturated',
    'l5_safety_concern', 'kge_scores_missing'
));
