-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Deleting a knowledge run cascades through kg_edges.fact_item_id and knowledge_links.child_item_id.
-- The first had no index and the second only partial ones (WHERE parent_... IS NOT NULL) that the
-- cascade's "child_item_id = $1" cannot use, so every deleted item scanned both tables (a superseded
-- level-1 run of ~180,000 items ran for more than 10 minutes). The superseded runs are now deleted
-- after every publication.
CREATE INDEX IF NOT EXISTS kg_edges_fact_item_idx ON kg_edges (fact_item_id);
CREATE INDEX IF NOT EXISTS knowledge_links_child_idx ON knowledge_links (child_item_id);
