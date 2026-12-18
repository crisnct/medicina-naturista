-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- More aliases of the microorganism catalog (migrations 096-097), found when the consolidation of level 3
-- was measured on the published run (plan 2026-12-18-catalog-microorganisme-si-legare-l3.md, section 6):
-- misspellings, old names and sister names of an entry that the corpus writes and that the catalog's names
-- alone do not collect, now that no name joins the catalog by vector. Same rules as migration 097: every
-- target is found exactly once, no alias is the name of a row, or nothing is written.

CREATE TEMP TABLE microorganism_alias_data (
    alias TEXT NOT NULL,
    target TEXT NOT NULL
) ON COMMIT DROP;
INSERT INTO microorganism_alias_data (alias, target) VALUES
    ('aspergillus fumigatius', 'Aspergillus fumigatus'),
    ('bacterii e coli', 'Escherichia coli'),
    ('esherichia coli', 'Escherichia coli'),
    ('clostridium difficile', 'Clostridioides difficile'),
    ('epidermophyton rubrum', 'Trichophyton rubrum'),
    ('citomegalovirusul uman', 'Human cytomegalovirus'),
    ('citomegalovirusurile', 'Human cytomegalovirus'),
    ('virusul citomegalie', 'Human cytomegalovirus'),
    ('virusul citomegalovirus', 'Human cytomegalovirus'),
    ('microbacterium tuberculosis', 'Mycobacterium tuberculosis'),
    ('myobacterium tuberculosis', 'Mycobacterium tuberculosis'),
    ('mycobacterium tuberculosis var hominis', 'Mycobacterium tuberculosis'),
    ('shigella flexneri 2alfa', 'Shigella flexneri'),
    ('virusul coxsackie b3', 'Coxsackievirus B3'),
    ('virusul encefalitei cabaline vestice', 'Western equine encephalitis virus'),
    ('virusul respirator sincitial', 'Human respiratory syncytial virus'),
    ('virusul varicella zoster', 'Varicella-zoster virus'),
    ('virusul varicelo zosterian', 'Varicella-zoster virus'),
    ('virusuri vaccinia', 'Vaccinia virus'),
    ('bacil lui eberth', 'Salmonella enterica'),
    ('salmonella paratyphi b', 'Salmonella enterica'),
    ('staphylococcus aureus nerezistent', 'Staphylococcus aureus'),
    ('virusul gripal a h1n1', 'Influenza A virus');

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
    IF total - before <> 23 THEN
        RAISE EXCEPTION 'microorganism_aliases: expected 23 new rows, wrote %', total - before;
    END IF;
END $$;
