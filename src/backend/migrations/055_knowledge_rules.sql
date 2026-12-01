-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 3 rules (plan 5.2, stage E10b): "the products with property B help with C", mined from the
-- level-1 graph and counted in products, distinct documents and lift. A rule is a knowledge item of
-- its own kind; its ancestors are the level-1 facts of its instances. 053 and 054 are reserved by
-- the plan of the levels L0-L2 (aiPlans/2026-11-30-niveluri-l0-l2-din-build-hybrid-index.md).
ALTER TABLE knowledge_items DROP CONSTRAINT knowledge_items_kind_check;
ALTER TABLE knowledge_items ADD CONSTRAINT knowledge_items_kind_check CHECK (kind IN (
    'claim', 'question', 'fact', 'dossier', 'theme', 'pattern', 'gap', 'rule',
    'connection', 'hypothesis', 'research_gap', 'safety_conflict'
));

COMMENT ON COLUMN knowledge_items.kind IS
    'L1 claim, question, fact; L2 dossier; L3 theme, pattern, gap, rule; L4 connection, hypothesis, research_gap, safety_conflict.';
