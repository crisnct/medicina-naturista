-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Aliases of the microorganism catalog (migration 096) taken from the names the corpus uses (plan
-- 2026-12-18-catalog-microorganisme-si-legare-l3.md, E2; names read from the published level 3 run and
-- reviewed by name): Romanian names, abbreviations, old names, misspellings, serovars and subtypes of one
-- listed species. A group, a genus or a name that two entries could carry is not here. Every target must be
-- found exactly once in the catalog and no alias may be the name of a row, or nothing is written.

CREATE TEMP TABLE microorganism_alias_data (
    alias TEXT NOT NULL,
    target TEXT NOT NULL
) ON COMMIT DROP;
INSERT INTO microorganism_alias_data (alias, target) VALUES
    ('e coli', 'Escherichia coli'),
    ('escherechia coli', 'Escherichia coli'),
    ('c difficile', 'Clostridioides difficile'),
    ('m africanum', 'Mycobacterium africanum'),
    ('m bovis', 'Mycobacterium bovis'),
    ('s sounei', 'Shigella sonnei'),
    ('klebsella pneumoniae', 'Klebsiella pneumoniae'),
    ('helicobacter phylori', 'Helicobacter pylori'),
    ('bacteria h pylori', 'Helicobacter pylori'),
    ('pseudomonas acruginose', 'Pseudomonas aeruginosa'),
    ('acinetobacter baumanii', 'Acinetobacter baumannii'),
    ('sporotrix schenkii', 'Sporothrix schenckii'),
    ('micobacterum phlei', 'Mycobacterium phlei'),
    ('propionibacterium acnes', 'Cutibacterium acnes'),
    ('diplococcus pneumoniae', 'Streptococcus pneumoniae'),
    ('streptococul pneumoniae', 'Streptococcus pneumoniae'),
    ('streptococul mutans', 'Streptococcus mutans'),
    ('stafilococ auriu', 'Staphylococcus aureus'),
    ('stafilococul aureus tisular', 'Staphylococcus aureus'),
    ('micrococcus pyogenes', 'Staphylococcus aureus'),
    ('mrsa', 'Staphylococcus aureus'),
    ('staphylococcus aureus mrsa', 'Staphylococcus aureus'),
    ('staphylococcus aureus rezistent', 'Staphylococcus aureus'),
    ('branhamella catarrhalis', 'Moraxella catarrhalis'),
    ('bacil koch', 'Mycobacterium tuberculosis'),
    ('bacilul tuberculozei', 'Mycobacterium tuberculosis'),
    ('bacilului anthracis', 'Bacillus anthracis'),
    ('bacilul shiga', 'Shigella dysenteriae'),
    ('shigella flexneri 2a', 'Shigella flexneri'),
    ('haemophilus influenza tip b', 'Haemophilus influenzae'),
    ('vibrionul holerei', 'Vibrio cholerae'),
    ('burgdorferi', 'Borrelia burgdorferi'),
    ('arbiter aerogenes', 'Klebsiella aerogenes'),
    ('salmonella typhi', 'Salmonella enterica'),
    ('salmonella typhimurium', 'Salmonella enterica'),
    ('salmonella enteritidis', 'Salmonella enterica'),
    ('salmonella paratyphi a', 'Salmonella enterica'),
    ('salmonella agona', 'Salmonella enterica'),
    ('salmonella poona', 'Salmonella enterica'),
    ('s paratyphi b', 'Salmonella enterica'),
    ('s paratyphic', 'Salmonella enterica'),
    ('bacilul eberth', 'Salmonella enterica'),
    ('bacil lui gaertner', 'Salmonella enterica'),
    ('drojdie candida albicans', 'Candida albicans'),
    ('pityrosporum ovale', 'Malassezia furfur'),
    ('virusul epstein barr', 'Epstein-Barr virus'),
    ('citomegalovirusului', 'Human cytomegalovirus'),
    ('virusul sincitial respirator', 'Human respiratory syncytial virus'),
    ('virusul zonei zoster', 'Varicella-zoster virus'),
    ('herpes simplex tip 1', 'Herpes simplex virus 1'),
    ('hsv 1', 'Herpes simplex virus 1'),
    ('virusul hsv 1', 'Herpes simplex virus 1'),
    ('hiv', 'Human immunodeficiency virus 1'),
    ('virusul hiv', 'Human immunodeficiency virus 1'),
    ('hiv ul', 'Human immunodeficiency virus 1'),
    ('virusului hepatitei c', 'Hepatitis C virus'),
    ('virusul gripal a', 'Influenza A virus'),
    ('h1n1 din 1918', 'Influenza A virus'),
    ('h5n1', 'Influenza A virus'),
    ('virusuri gripale h1n1', 'Influenza A virus'),
    ('influenza a h1n1 fm1', 'Influenza A virus'),
    ('virusul encefalitei japoneze', 'Japanese encephalitis virus'),
    ('virusul west nile', 'West Nile virus'),
    ('virusul encefalitei cabaline estice', 'Eastern equine encephalitis virus'),
    ('virusul getah', 'Getah virus'),
    ('virusul punta toro', 'Punta Toro virus'),
    ('virusul sindbis', 'Sindbis virus'),
    ('virusul rubella', 'Rubella virus'),
    ('virusul pojarului', 'Measles virus'),
    ('virus vaccinia', 'Vaccinia virus'),
    ('coxsackie b3', 'Coxsackievirus B3'),
    ('virus coxsackie b2', 'Coxsackievirus B2'),
    ('enterovirus 71', 'Enterovirus A71'),
    ('paragripa virus 3', 'Human parainfluenza virus 3'),
    ('virusului dengue serotipul 2', 'Dengue virus 2'),
    ('adenovirus tip 3', 'Human adenovirus B'),
    ('adenovirus uman tip 3', 'Human adenovirus B'),
    ('coronavirus sars', 'SARS-CoV'),
    ('marburg', 'Marburg virus');

DO $$
DECLARE
    problem TEXT;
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

    INSERT INTO microorganism_aliases (microorganism_id, name)
    SELECT m.id, d.alias
    FROM microorganism_alias_data d
    JOIN microorganisms m ON lower(m.name) = lower(d.target)
    ORDER BY d.ctid;

    SELECT count(*) INTO total FROM microorganism_aliases;
    IF total <> 79 THEN
        RAISE EXCEPTION 'microorganism_aliases: expected 79 rows, wrote %', total;
    END IF;
END $$;
