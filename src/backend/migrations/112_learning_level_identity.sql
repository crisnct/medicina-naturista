-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- A learning level is its name, no longer a number (plan
-- aiPlans/2026-12-20-renumerotare-niveluri.md, stage B): the three level columns become text, and
-- so do the levels inside the administrator's messages and the stored failures. The number shown is
-- the level's place in core.learning.LEVEL_ORDER and is never stored. The columns check only that
-- the value looks like a name, so a new level needs no migration here. Nothing a run was made with
-- changes, so no published run becomes outdated.
--
-- The ancestors (about 7 million rows) are rewritten once, with as much temporary disk space.

CREATE TEMP TABLE level_names (number SMALLINT PRIMARY KEY, name TEXT NOT NULL UNIQUE);
INSERT INTO level_names (number, name) VALUES
    (0, 'index'), (1, 'rankings'), (2, 'safety'), (3, 'facts'), (4, 'dossiers'), (5, 'themes'),
    (6, 'links'), (7, 'dreams'), (8, 'substances'), (9, 'microbes'),
    -- The search formula's job, in a stored failure or message only.
    (10, 'formula');

CREATE TEMP TABLE level_counts AS
SELECT 'runs' AS source, n.name, count(*) AS total
FROM knowledge_runs r LEFT JOIN level_names n ON n.number = r.level GROUP BY n.name
UNION ALL
SELECT 'active', n.name, count(*)
FROM knowledge_runs r LEFT JOIN level_names n ON n.number = r.level
WHERE r.is_active GROUP BY n.name
UNION ALL
SELECT 'ancestors', n.name, a.total
FROM (SELECT ancestor_level, count(*) AS total FROM knowledge_item_ancestors GROUP BY 1) a
LEFT JOIN level_names n ON n.number = a.ancestor_level
UNION ALL
SELECT 'costs', n.name, count(*)
FROM knowledge_cloud_costs c LEFT JOIN level_names n ON n.number = c.level GROUP BY n.name;

-- An unknown number becomes NULL, which the columns refuse.
ALTER TABLE knowledge_runs
    DROP CONSTRAINT knowledge_runs_level_check,
    ALTER COLUMN level TYPE TEXT USING CASE level
        WHEN 0 THEN 'index' WHEN 1 THEN 'rankings' WHEN 2 THEN 'safety' WHEN 3 THEN 'facts'
        WHEN 4 THEN 'dossiers' WHEN 5 THEN 'themes' WHEN 6 THEN 'links' WHEN 7 THEN 'dreams'
        WHEN 8 THEN 'substances' WHEN 9 THEN 'microbes'
    END,
    ADD CONSTRAINT knowledge_runs_level_check CHECK (level ~ '^[a-z][a-z_]*$');

ALTER TABLE knowledge_item_ancestors
    DROP CONSTRAINT knowledge_item_ancestors_ancestor_level_check,
    ALTER COLUMN ancestor_level TYPE TEXT USING CASE ancestor_level
        WHEN 3 THEN 'facts' WHEN 4 THEN 'dossiers' WHEN 5 THEN 'themes' WHEN 6 THEN 'links'
    END,
    ADD CONSTRAINT knowledge_item_ancestors_ancestor_level_check
        CHECK (ancestor_level ~ '^[a-z][a-z_]*$');

ALTER TABLE knowledge_cloud_costs
    DROP CONSTRAINT knowledge_cloud_costs_level_check,
    ALTER COLUMN level TYPE TEXT USING CASE level
        WHEN 8 THEN 'substances' WHEN 9 THEN 'microbes'
    END,
    ADD CONSTRAINT knowledge_cloud_costs_level_check CHECK (level ~ '^[a-z][a-z_]*$');

-- The administrator's messages that name a level, and the stored failures.
UPDATE admin_notices a
SET params = jsonb_set(a.params, '{level}', to_jsonb(n.name))
FROM level_names n
WHERE a.kind IN ('learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published')
  AND a.params->>'level' = n.number::text;
UPDATE knowledge_runs r
SET error = jsonb_set(r.error, '{level}', to_jsonb(n.name))
FROM level_names n
WHERE r.error->>'level' = n.number::text;
UPDATE search_formula_runs r
SET error = jsonb_set(r.error, '{level}', to_jsonb(n.name))
FROM level_names n
WHERE r.error->>'level' = n.number::text;

COMMENT ON COLUMN knowledge_runs.level IS
    'The level''s name (core.learning.Level): index, rankings, safety, substances, microbes, facts, dossiers, themes, links or dreams. The number the interface shows is its place in LEVEL_ORDER.';
COMMENT ON COLUMN knowledge_item_ancestors.ancestor_level IS
    'Name of the level of the ancestor''s run, kept here so the UI can page ancestors by level.';
COMMENT ON COLUMN knowledge_cloud_costs.level IS
    'Name of the learning level that sent the request: substances or microbes.';

-- Every count must be the one from before, under the level's name.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM level_counts b
        FULL JOIN (
            SELECT 'runs' AS source, level AS name, count(*) AS total
            FROM knowledge_runs GROUP BY level
            UNION ALL
            SELECT 'active', level, count(*) FROM knowledge_runs WHERE is_active GROUP BY level
            UNION ALL
            SELECT 'ancestors', ancestor_level, count(*)
            FROM knowledge_item_ancestors GROUP BY ancestor_level
            UNION ALL
            SELECT 'costs', level, count(*) FROM knowledge_cloud_costs GROUP BY level
        ) a USING (source, name)
        WHERE a.total IS DISTINCT FROM b.total
    ) OR EXISTS (
        SELECT 1 FROM admin_notices
        WHERE kind IN (
                'learning_finished', 'learning_stopped', 'learning_failed', 'level_not_published'
            )
          AND params->>'level' NOT IN (SELECT name FROM level_names)
    ) THEN
        RAISE EXCEPTION 'learning level names: the counts differ from those before the conversion';
    END IF;
END $$;

DROP TABLE level_counts;
DROP TABLE level_names;
