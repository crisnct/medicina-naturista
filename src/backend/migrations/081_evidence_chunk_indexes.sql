-- Deleting a chunk cascades to the evidence of the rankings. The indexes these tables already
-- have start with run_id, so every deleted chunk read both tables whole, and a rewrite of the
-- index (L0) waited on it while the embedding server had nothing to do.
CREATE INDEX ON herb_positive_evidence (chunk_id);
CREATE INDEX ON herb_caution_evidence (chunk_id);
