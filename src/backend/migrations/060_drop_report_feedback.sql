-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The admin no longer rates reports: the ratings and the examples they kept go away. The citation
-- log of 046 (report_evidence_log) stays: the search formula evaluation learns its weights from it.
DROP TABLE report_examples;
DROP TABLE report_feedback;

-- The formula evaluation no longer classifies feedback comments: its steps are collecting and
-- evaluating. A finished run left on the old step keeps no step.
UPDATE search_formula_runs SET phase = NULL WHERE phase = 'comments';
ALTER TABLE search_formula_runs DROP CONSTRAINT search_formula_runs_phase_check;
ALTER TABLE search_formula_runs ADD CONSTRAINT search_formula_runs_phase_check
    CHECK (phase IN ('collecting', 'evaluating'));

COMMENT ON COLUMN search_formula_runs.phase IS
    'The step of a running evaluation: collecting (the signals of the labelled queries), evaluating (the candidate formulas).';
COMMENT ON COLUMN search_formula_runs.counters IS
    'Progress speed while running; once ready the outcome (proposed or not_better), the formulas and K, the nDCG@10 figures and the pairs the learned weights were fitted on.';
