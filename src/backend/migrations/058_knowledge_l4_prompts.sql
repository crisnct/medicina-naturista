-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The strategy section of the level-4 system prompt and its automatic adjustment (plan 6.4, D17,
-- stage E12b). The prompt has an immutable section (fixed in code, never stored here) and a
-- strategy section; every variant of the latter is kept with its text, hash and scores, so going
-- back is a matter of activating an older row. At most one variant per language is active.
CREATE TABLE knowledge_l4_prompts (
    variant_id BIGSERIAL PRIMARY KEY,
    language TEXT NOT NULL CHECK (language IN ('ro', 'en')),
    strategy TEXT NOT NULL CHECK (btrim(strategy) <> '' AND length(strategy) <= 4000),
    strategy_sha256 TEXT NOT NULL CHECK (strategy_sha256 ~ '^[0-9a-f]{64}$'),
    immutable_sha256 TEXT NOT NULL CHECK (immutable_sha256 ~ '^[0-9a-f]{64}$'),
    parent_id BIGINT REFERENCES knowledge_l4_prompts (variant_id),
    origin TEXT NOT NULL CHECK (origin IN ('default', 'evolved')),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired', 'rejected')),
    scores JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(scores) = 'object'),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    applied_utc TIMESTAMPTZ,
    UNIQUE (language, strategy_sha256)
);

CREATE UNIQUE INDEX knowledge_l4_prompts_active_idx
    ON knowledge_l4_prompts (language) WHERE status = 'active';

COMMENT ON TABLE knowledge_l4_prompts IS
    'Variants of the strategy section of the level-4 system prompt; the immutable section is fixed in code.';
COMMENT ON COLUMN knowledge_l4_prompts.immutable_sha256 IS
    'Hash of the immutable section the variant was scored with; a variant whose hash differs from the code''s is not used.';
COMMENT ON COLUMN knowledge_l4_prompts.scores IS
    'dev and test scores (AUC, pass rate, duplicates, set sizes) of the variant, and of its parent when it was tried.';

ALTER TABLE admin_notices DROP CONSTRAINT admin_notices_kind_check;
ALTER TABLE admin_notices ADD CONSTRAINT admin_notices_kind_check CHECK (kind IN (
    'learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published',
    'removal_confirmation', 'safety_conflicts_new', 'rejection_rate_high',
    'prompt_variant_applied'
));
