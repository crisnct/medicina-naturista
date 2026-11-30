-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The knowledge vectors took ~93% of the level-1 storage (2,560 float32 per item, ~10 KB):
-- 1. a consolidated fact's vector is the one of its representative claim (same text, same run), so
--    the fact now points to that claim instead of holding a copy; a carried fact (no claim in the
--    run) keeps its own vector.
-- 2. the vectors are stored in half precision (halfvec, 2 bytes per dimension). The message vector
--    is cast to halfvec when compared (implicit cast), and the index fragments (chunks) keep vector.
ALTER TABLE knowledge_items ADD COLUMN vector_item_id BIGINT;

COMMENT ON COLUMN knowledge_items.vector_item_id IS
    'For a fact consolidated from claims: the representative claim of the same run whose embedding is the fact''s vector (the fact''s own embedding stays NULL). No foreign key: the claim and the fact belong to one run and are deleted together.';

UPDATE knowledge_items f
SET vector_item_id = m.claim_id, embedding = NULL
FROM (
    SELECT DISTINCT ON (f.item_id) f.item_id, c.item_id AS claim_id
    FROM knowledge_items f
    JOIN knowledge_links l ON l.child_item_id = f.item_id
    JOIN knowledge_items c ON c.item_id = l.parent_item_id
    WHERE f.kind = 'fact' AND f.embedding IS NOT NULL
      AND c.kind = 'claim' AND c.run_id = f.run_id AND c.embedding = f.embedding
    ORDER BY f.item_id, c.item_id
) m
WHERE f.item_id = m.item_id;

ALTER TABLE knowledge_items ALTER COLUMN embedding TYPE halfvec USING embedding::halfvec;

ALTER TABLE knowledge_items ADD CONSTRAINT knowledge_items_vector_item_check
    CHECK (vector_item_id IS NULL OR (kind = 'fact' AND embedding IS NULL));
