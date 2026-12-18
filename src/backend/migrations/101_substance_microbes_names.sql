-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 9 keeps its own copy of the substances' names: a new level 8 run deletes the superseded one,
-- and the level 9 rows that pointed to it (ON DELETE CASCADE, migration 100) went with it, leaving the
-- published level 9 empty until it was run again. The link to the level 8 run stays as a value.

ALTER TABLE substance_microbe_subjects
    DROP CONSTRAINT substance_microbe_subjects_substances_run_id_substance_key_fkey;
DROP INDEX substance_microbe_subjects_substance_idx;

ALTER TABLE substance_microbe_subjects
    ADD COLUMN name_en TEXT NOT NULL CHECK (btrim(name_en) <> ''),
    ADD COLUMN name_ro TEXT NOT NULL CHECK (btrim(name_ro) <> '');

COMMENT ON COLUMN substance_microbe_subjects.substances_run_id IS
    'The level 8 run the substance comes from, kept as a value: no foreign key, so publishing another level 8 run, which deletes this one, leaves the level 9 rows as they are (level 9 then shows as outdated).';
COMMENT ON COLUMN substance_microbe_subjects.substance_key IS
    'The normalized English name of the substance, as in herb_substances of the level 8 run it comes from.';
COMMENT ON COLUMN substance_microbe_subjects.name_en IS
    'The English name of the substance as level 8 wrote it, copied when the run was written.';
COMMENT ON COLUMN substance_microbe_subjects.name_ro IS
    'The Romanian name of the substance as level 8 wrote it (the English name when it had none), copied when the run was written.';
