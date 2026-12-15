-- The vectors of the windows of a long fragment (review 2026-12-15, D21). A fragment longer than one
-- window (1,400 characters for Qwen3-Embedding-4B) is embedded as overlapping windows; its vector in
-- chunks is their mean, so a paragraph inside a long chapter was not found by meaning. The search
-- now takes the best of the fragment's vector and those of its windows (signal V). A fragment of
-- one window has no row here: its window is the fragment's vector. Half precision, as the
-- knowledge vectors (migration 051); no dimension, so a new model needs no change here.
CREATE TABLE chunk_windows (
    chunk_id  BIGINT NOT NULL REFERENCES chunks(chunk_id) ON DELETE CASCADE,
    position  INTEGER NOT NULL CHECK (position >= 0),
    embedding halfvec NOT NULL,
    PRIMARY KEY (chunk_id, position)
);

COMMENT ON TABLE chunk_windows IS
    'Normalized vector of each embedding window of a fragment with more than one window; written by level 0 with the fragment.';

-- The documents that hold a fragment longer than one window are written again by the next level 0
-- run, which embeds them and keeps their windows; they show as modified sources until then. 1,400
-- is the window of the only embedding profile; a new profile rewrites every document anyway.
UPDATE documents d SET sha256 = ''
WHERE EXISTS (
    SELECT 1 FROM chunks c WHERE c.source_relative_path = d.relative_path AND c.char_count > 1400
);
