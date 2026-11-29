-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 1 consolidation and the index changes since the published level 1 (plan 2026-11-27, E7):
-- every fragment a level-1 run processed, with or without items, and the weight of the graph edges.
CREATE TABLE knowledge_run_fragments (
    run_id BIGINT NOT NULL REFERENCES knowledge_runs ON DELETE CASCADE,
    text_sha256 TEXT NOT NULL CHECK (text_sha256 ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (run_id, text_sha256)
);

COMMENT ON TABLE knowledge_run_fragments IS
    'Every distinct L0 fragment (chunks.text_sha256) a level-1 run processed, also those that gave nothing: compared with chunks, it gives the new and the removed fragments.';

-- Runs before this migration recorded only the fragments that gave items. A complete run built from
-- the current index generation processed every distinct fragment of its language, so it gets them
-- all; any other run keeps the fragments of its items.
INSERT INTO knowledge_run_fragments (run_id, text_sha256)
SELECT DISTINCT i.run_id, l.parent_text_sha256
FROM knowledge_links l
JOIN knowledge_items i ON i.item_id = l.child_item_id
JOIN knowledge_runs r ON r.run_id = i.run_id
WHERE r.level = 1 AND l.parent_text_sha256 IS NOT NULL;

INSERT INTO knowledge_run_fragments (run_id, text_sha256)
SELECT r.run_id, c.text_sha256
FROM knowledge_runs r
JOIN sync_metadata m ON m.key = 'index_generation' AND m.value = r.counters->>'index_generation'
JOIN (SELECT DISTINCT language, text_sha256 FROM chunks) c ON c.language = r.language
WHERE r.level = 1 AND r.status = 'ready' AND NOT r.counters ? 'sample'
  AND r.units_total IS NOT NULL AND r.units_done = r.units_total
ON CONFLICT DO NOTHING;

ALTER TABLE kg_edges
    ADD COLUMN document_count INTEGER NOT NULL DEFAULT 0 CHECK (document_count >= 0),
    ADD COLUMN weight DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (weight >= 0);

COMMENT ON COLUMN kg_edges.src_key IS
    'Source node: a catalog entity (herb:<name>, condition:<name>) or an unlinked term (term:<name>, synonyms merged).';
COMMENT ON COLUMN kg_edges.dst_key IS
    'Target node, like src_key.';
COMMENT ON COLUMN kg_edges.support_count IS
    'Normal-relevance claims of the fact the edge stands for.';
COMMENT ON COLUMN kg_edges.against_count IS
    'Claims of the opposite polarity on the same nodes (helps/treats/prevents against contraindicated/side_effect/caution); with support_count > 0 the edge is a conflict.';
COMMENT ON COLUMN kg_edges.document_count IS
    'Distinct documents (books, not fragments) of the supporting claims.';
COMMENT ON COLUMN kg_edges.weight IS
    'Supporting documents weighted by the trust of their folder, minus the opposing documents so weighted; never below 0.';
