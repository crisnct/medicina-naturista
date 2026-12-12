-- The Romanian rankings are republished from herb_positive_answers (plan 2026-12-11, F8), so what
-- served the generations before it goes. English reads the Romanian rankings: its own generations,
-- with their caution runs and condition scores, are no longer read.
DELETE FROM sync_metadata WHERE key = 'herb_positive_active_run_en';
DELETE FROM herb_positive_runs WHERE language = 'en';
DELETE FROM herb_caution_runs WHERE language = 'en';

DROP TABLE herb_caution_cache;
DROP TABLE herb_positive_cache;
