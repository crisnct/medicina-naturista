-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The admin's messages of level 5 (plan 2026-12-08-nivelul-l5-visare-si-tribunal.md, 6-7, stage F5):
-- an epoch published or not published, the first publication waiting for the admin's review, the
-- loop's saturation and the new safety concerns of an epoch.
ALTER TABLE admin_notices DROP CONSTRAINT admin_notices_kind_check;
ALTER TABLE admin_notices ADD CONSTRAINT admin_notices_kind_check CHECK (kind IN (
    'learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published',
    'removal_confirmation', 'safety_conflicts_new', 'rejection_rate_high',
    'prompt_variant_applied', 'search_formula_better',
    'l5_epoch_published', 'l5_epoch_rejected', 'l5_review_needed', 'l5_saturated',
    'l5_safety_concern'
));
