-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The levels of the learning are renumbered (aiPlans/2026-11-30-niveluri-l0-l2-din-build-hybrid-index.md,
-- section 6): the index stages become levels 0-2 (index, positive rankings, safety lists) and the
-- knowledge levels move up by two: 1 facts -> 3, 2 dossiers -> 4, 3 themes and rules -> 5,
-- 4 links -> 6, 5 free hypotheses -> 7. No other data changes: the cache key has no level and the
-- prompts are the same, so every published run stays published and every cached answer is reused.
-- The job of the search formula's evaluation (number 9) has no row here.
ALTER TABLE knowledge_runs DROP CONSTRAINT knowledge_runs_level_check;
ALTER TABLE knowledge_item_ancestors DROP CONSTRAINT knowledge_item_ancestors_ancestor_level_check;

-- From the top down, one statement per level: the unique index of the active run per language and
-- level is checked row by row and cannot be deferred, so a level moves only after the one above it.
UPDATE knowledge_runs SET level = 7 WHERE level = 5;
UPDATE knowledge_runs SET level = 6 WHERE level = 4;
UPDATE knowledge_runs SET level = 5 WHERE level = 3;
UPDATE knowledge_runs SET level = 4 WHERE level = 2;
UPDATE knowledge_runs SET level = 3 WHERE level = 1;

UPDATE knowledge_item_ancestors SET ancestor_level = ancestor_level + 2;

-- The admin's messages carry the level of their run: the old ones keep naming the same level.
UPDATE admin_notices
SET params = jsonb_set(params, '{level}', to_jsonb((params->>'level')::int + 2))
WHERE kind IN ('learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published')
  AND jsonb_typeof(params->'level') = 'number';

ALTER TABLE knowledge_runs
    ADD CONSTRAINT knowledge_runs_level_check CHECK (level BETWEEN 0 AND 7);
ALTER TABLE knowledge_item_ancestors
    ADD CONSTRAINT knowledge_item_ancestors_ancestor_level_check CHECK (ancestor_level BETWEEN 3 AND 6);

COMMENT ON COLUMN knowledge_runs.level IS
    'Level: 0 index, 1 positive rankings, 2 safety lists, 3 facts (claims, questions, facts), 4 dossiers, 5 themes and rules, 6 links (hypotheses, connections, precautions, gaps), 7 free hypotheses.';
COMMENT ON TABLE knowledge_item_ancestors IS
    'Every intermediate item (levels 3-6) an item comes from: its parents and their ancestors; never truncated.';
COMMENT ON COLUMN knowledge_items.kind IS
    'L3 claim, question, fact; L4 dossier; L5 theme, pattern, gap, rule; L6 connection, hypothesis, research_gap, safety_conflict, precaution; L7 hypothesis, combination, transfer, population, safety_concern, research_gap.';
