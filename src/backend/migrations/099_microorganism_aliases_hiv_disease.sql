-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Two more aliases of the microorganism catalog (migrations 096-098), decided when the measurement of level 3
-- was read (plan 2026-12-18-catalog-microorganisme-si-legare-l3.md): the corpus writes "HIV/SIDA" and
-- "HIV/AIDS" for the infection, and its facts belong to the virus node. Same rules as migration 097: the
-- target is found exactly once and no alias is the name of a row, or nothing is written.

CREATE TEMP TABLE microorganism_alias_data (
    alias TEXT NOT NULL,
    target TEXT NOT NULL
) ON COMMIT DROP;
INSERT INTO microorganism_alias_data (alias, target) VALUES
    ('hiv sida', 'Human immunodeficiency virus 1'),
    ('hiv aids', 'Human immunodeficiency virus 1');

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
    IF total - before <> 2 THEN
        RAISE EXCEPTION 'microorganism_aliases: expected 2 new rows, wrote %', total - before;
    END IF;
END $$;
