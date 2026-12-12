-- Level 1 is built from the Romanian index only and English reads it (plan 2026-12-11, P2): the
-- English fragments that show each Romanian piece of evidence, filled when a run is published.
CREATE TABLE herb_positive_alignment (
    run_id UUID NOT NULL REFERENCES herb_positive_runs ON DELETE CASCADE,
    chunk_id BIGINT NOT NULL REFERENCES chunks ON DELETE CASCADE,
    english_chunk_id BIGINT NOT NULL REFERENCES chunks ON DELETE CASCADE,
    PRIMARY KEY (run_id, chunk_id, english_chunk_id)
);
CREATE INDEX herb_positive_alignment_chunk ON herb_positive_alignment (chunk_id);
CREATE INDEX herb_positive_alignment_english ON herb_positive_alignment (english_chunk_id);

COMMENT ON TABLE herb_positive_alignment IS 'Line-aligned English fragments of the Romanian evidence of a positive run.';
COMMENT ON COLUMN herb_positive_alignment.run_id IS 'Positive run whose evidence is aligned.';
COMMENT ON COLUMN herb_positive_alignment.chunk_id IS 'Romanian fragment of an evidence row.';
COMMENT ON COLUMN herb_positive_alignment.english_chunk_id IS 'English fragment of the translated document covering the same lines.';
