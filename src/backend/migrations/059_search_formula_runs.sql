-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The evaluations of the search score formula (plan 2026-11-27, 8.5 and 8.6, stage E13): one row per
-- run of `scripts.build_knowledge --level 5`, with its progress while it works and its figures
-- (numbers and the formula text, never a report's text) once it is ready. The learning window reads
-- the newest ready row for "evaluated <date> - N reports with feedback".
CREATE TABLE search_formula_runs (
    run_id BIGSERIAL PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('running', 'ready', 'stopped', 'failed')),
    phase TEXT CHECK (phase IN ('comments', 'collecting', 'evaluating')),
    units_done INTEGER NOT NULL DEFAULT 0 CHECK (units_done >= 0),
    units_total INTEGER CHECK (units_total IS NULL OR units_total >= 0),
    counters JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(counters) = 'object'),
    started_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_utc TIMESTAMPTZ,
    CHECK ((status = 'running') = (finished_utc IS NULL))
);

CREATE INDEX search_formula_runs_status_idx ON search_formula_runs (status, run_id DESC);

COMMENT ON TABLE search_formula_runs IS
    'Runs of the search formula evaluation; the application proposes a formula, the admin applies it.';
COMMENT ON COLUMN search_formula_runs.phase IS
    'The step of a running evaluation: comments (classification of new feedback comments), collecting (the signals of the labelled queries), evaluating (the candidate formulas).';
COMMENT ON COLUMN search_formula_runs.counters IS
    'Progress speed while running; once ready the outcome (proposed or not_better), the formulas and K, the nDCG@10 figures, the feedback measure and the number of reports that counted.';

ALTER TABLE admin_notices DROP CONSTRAINT admin_notices_kind_check;
ALTER TABLE admin_notices ADD CONSTRAINT admin_notices_kind_check CHECK (kind IN (
    'learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published',
    'removal_confirmation', 'safety_conflicts_new', 'rejection_rate_high',
    'prompt_variant_applied', 'search_formula_better'
));
