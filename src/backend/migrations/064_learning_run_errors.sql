-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The error of a learning run that failed, for the admin's error window (plan 2026-11-30, 5.2): the
-- code, the exception's type and message, the whole stack trace with its chained exceptions, and
-- where it fell (level, language, step, progress, model, time, host). Only the admin reads it, and
-- the secrets of the environment are removed before it is written. A run that is continued and ends
-- well clears it; the search formula's evaluation keeps its own table.
ALTER TABLE knowledge_runs ADD COLUMN error JSONB
    CHECK (error IS NULL OR jsonb_typeof(error) = 'object');
ALTER TABLE search_formula_runs ADD COLUMN error JSONB
    CHECK (error IS NULL OR jsonb_typeof(error) = 'object');

COMMENT ON COLUMN knowledge_runs.error IS
    'The failure of a run in status failed: code, type, message, stack trace, step, progress, host (core/error_report.py); NULL otherwise.';
COMMENT ON COLUMN search_formula_runs.error IS
    'The failure of an evaluation in status failed, like knowledge_runs.error; NULL otherwise.';
