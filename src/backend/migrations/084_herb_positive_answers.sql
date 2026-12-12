-- Level 1's cache keeps the model's raw answer (plan 2026-12-11, P1): the verification and the rules
-- run again on every build, so correcting them sends no request. The key holds only what the model
-- sees. herb_positive_cache and herb_caution_cache are left for the generations published before
-- this migration; a later migration drops them once those are replaced.
CREATE TABLE herb_positive_answers (
    cache_key TEXT PRIMARY KEY CHECK (length(cache_key) = 64),
    local_condition TEXT NOT NULL CHECK (length(local_condition) <= 120),
    recommendation BOOLEAN NOT NULL,
    prohibition BOOLEAN NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- New evidence rows name an answer. NOT VALID leaves the rows of the older generations, whose keys
-- are those of herb_positive_cache, unchecked.
ALTER TABLE herb_positive_evidence DROP CONSTRAINT herb_positive_evidence_cache_key_fkey;
ALTER TABLE herb_positive_evidence ADD CONSTRAINT herb_positive_evidence_answer_fkey
    FOREIGN KEY (cache_key) REFERENCES herb_positive_answers NOT VALID;
ALTER TABLE herb_caution_evidence DROP CONSTRAINT herb_caution_evidence_cache_key_fkey;
ALTER TABLE herb_caution_evidence ADD CONSTRAINT herb_caution_evidence_answer_fkey
    FOREIGN KEY (cache_key) REFERENCES herb_positive_answers NOT VALID;

COMMENT ON TABLE herb_positive_answers IS 'Raw level-1 answers of the model, one per relation content; no source text.';
COMMENT ON COLUMN herb_positive_answers.cache_key IS 'Identity of what the model saw: text, context, product, condition, mentions, prompt and model.';
COMMENT ON COLUMN herb_positive_answers.local_condition IS 'The condition as the model read it in the source.';
COMMENT ON COLUMN herb_positive_answers.recommendation IS 'The model says the source recommends the product.';
COMMENT ON COLUMN herb_positive_answers.prohibition IS 'The model says the source asks to avoid the product.';
COMMENT ON COLUMN herb_positive_answers.created_at IS 'Database timestamp of creation.';
