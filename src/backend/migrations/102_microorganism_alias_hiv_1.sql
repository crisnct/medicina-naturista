-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- One more alias of the microorganism catalog (migrations 096-099), decided when the first full run of level 9
-- was read (plan 2026-12-18-nivel-l9-substante-si-microorganisme.md): the model writes "HIV-1" for the virus,
-- and level 9 matches a name exactly, hyphen included. Level 3 reads the name as "hiv 1" either way. Same
-- rules as migration 097: the target is found exactly once and no alias is the name of a row, or nothing is
-- written.

CREATE TEMP TABLE microorganism_alias_data (
    alias TEXT NOT NULL,
    target TEXT NOT NULL
) ON COMMIT DROP;
INSERT INTO microorganism_alias_data (alias, target) VALUES
    ('hiv-1', 'Human immunodeficiency virus 1');

DO $$
DECLARE
    problem TEXT;
    before INTEGER;
    total INTEGER;
BEGIN
    SELECT string_agg(d.target, ', ') INTO problem
    FROM microorganism_alias_data d
    WHERE (SELECT count(*) FROM microorganisms m WHERE lower(m.name) = lower(d.target)) <> 1;
    IF problem IS NOT NULL THEN
        RAISE EXCEPTION 'microorganism_aliases: target not found exactly once (%)', problem;
    END IF;
    SELECT string_agg(d.alias, ', ') INTO problem
    FROM microorganism_alias_data d
    JOIN microorganisms m ON lower(m.name) = d.alias;
    IF problem IS NOT NULL THEN
        RAISE EXCEPTION 'microorganism_aliases: alias is the name of a row (%)', problem;
    END IF;

    SELECT count(*) INTO before FROM microorganism_aliases;
    INSERT INTO microorganism_aliases (microorganism_id, name)
    SELECT m.id, d.alias
    FROM microorganism_alias_data d
    JOIN microorganisms m ON lower(m.name) = lower(d.target)
    ORDER BY d.ctid;

    SELECT count(*) INTO total FROM microorganism_aliases;
    IF total - before <> 1 THEN
        RAISE EXCEPTION 'microorganism_aliases: expected 1 new row, wrote %', total - before;
    END IF;
END $$;

DROP TABLE microorganism_alias_data;
