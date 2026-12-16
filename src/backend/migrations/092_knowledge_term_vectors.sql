-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 3 (review 2026-12-15, X9): the vectors of the unlinked names a consolidation merges, so a run
-- embeds only the names no earlier run embedded. Keyed by the embedding model and the exact text it
-- was given (the passage template included); full precision, so the merge threshold sees the same
-- cosine as with fresh vectors. No dimension, so a new model needs no change here.
CREATE TABLE knowledge_term_vectors (
    model     TEXT NOT NULL,
    text      TEXT NOT NULL,
    embedding vector NOT NULL,
    PRIMARY KEY (model, text)
);

COMMENT ON TABLE knowledge_term_vectors IS
    'Vector of each name level 3 embedded to merge synonyms (build_knowledge.embed_terms), by model and passage text.';
