-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 5 ("visare si tribunal", plan 2026-12-08-nivelul-l5-visare-si-tribunal.md): a knowledge
-- level of its own. A knowledge_runs row may now be level 5, and a level-5 item may cite ancestors
-- on levels 1-4. Its new item kinds (combination, transfer, population, safety_concern) join the
-- kind constraint now, so stage F2 can write them without another migration; hypothesis and
-- research_gap already exist. The search formula evaluation job moved off level 5 to the internal
-- job number 9 (core.learning.FORMULA_LEVEL); it keeps its own table (059) and never wrote a
-- knowledge_runs row, so no data migrates.
ALTER TABLE knowledge_runs DROP CONSTRAINT knowledge_runs_level_check;
ALTER TABLE knowledge_runs ADD CONSTRAINT knowledge_runs_level_check CHECK (level BETWEEN 1 AND 5);

ALTER TABLE knowledge_item_ancestors DROP CONSTRAINT knowledge_item_ancestors_ancestor_level_check;
ALTER TABLE knowledge_item_ancestors
    ADD CONSTRAINT knowledge_item_ancestors_ancestor_level_check CHECK (ancestor_level BETWEEN 1 AND 4);

ALTER TABLE knowledge_items DROP CONSTRAINT knowledge_items_kind_check;
ALTER TABLE knowledge_items ADD CONSTRAINT knowledge_items_kind_check CHECK (kind IN (
    'claim', 'question', 'fact', 'dossier', 'theme', 'pattern', 'gap', 'rule',
    'connection', 'hypothesis', 'research_gap', 'safety_conflict', 'precaution',
    'combination', 'transfer', 'population', 'safety_concern'
));

COMMENT ON COLUMN knowledge_items.kind IS
    'L1 claim, question, fact; L2 dossier; L3 theme, pattern, gap, rule; L4 connection, hypothesis, research_gap, safety_conflict, precaution; L5 hypothesis, combination, transfer, population, safety_concern, research_gap.';
