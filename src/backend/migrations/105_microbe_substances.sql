-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 9, second pass (plan 2026-12-18-formula-antimicrobiana.md): for every catalog bacterium, fungus
-- and virus, the natural substances a cloud model says act against it, each with a score from 0 to 10,
-- kept only where the substance is one of the published level 8. Only the names of the catalog
-- microorganisms leave the machine; nothing here comes from the corpus. The tables of the first pass
-- (substance_microbe_subjects, substance_microbe_effects) stay as they are.

ALTER TABLE herb_substance_answers DROP CONSTRAINT herb_substance_answers_kind_check;
ALTER TABLE herb_substance_answers
    ADD CONSTRAINT herb_substance_answers_kind_check
    CHECK (kind IN ('product', 'substance', 'microbes', 'microbe_substances'));
COMMENT ON COLUMN herb_substance_answers.kind IS
    'product: the substances of a catalog product; substance: the Romanian name and activities of a substance; microbes (level 9, first pass): the microorganisms a substance acts against, as the model named them; microbe_substances (level 9, second pass): the substances that act against a catalog microorganism, as the model named them.';
COMMENT ON COLUMN herb_substance_answers.response IS
    'The answer as validated: for a product its essential-oil yield and substances, for a substance its Romanian name and activities, for microbes the bacteria, fungi and viruses with their scores, for microbe_substances the substances with their scores (names as the model wrote them, those outside the microorganism catalog or the level 8 substances included).';

-- One row per microorganism a level 9 run asked about, whether the model answered or not.
CREATE TABLE microbe_substance_subjects (
    run_id BIGINT NOT NULL REFERENCES knowledge_runs ON DELETE CASCADE,
    microorganism_id BIGINT NOT NULL REFERENCES microorganisms ON DELETE CASCADE,
    answered BOOLEAN NOT NULL,
    named SMALLINT NOT NULL DEFAULT 0 CHECK (named >= 0),
    PRIMARY KEY (run_id, microorganism_id),
    CHECK (answered OR named = 0)
);

COMMENT ON TABLE microbe_substance_subjects IS
    'Level 9, second pass, per run: every catalog microorganism the run asked the model about, with how many substances it named for it.';
COMMENT ON COLUMN microbe_substance_subjects.run_id IS 'The level 9 run.';
COMMENT ON COLUMN microbe_substance_subjects.microorganism_id IS 'The catalog microorganism that was asked.';
COMMENT ON COLUMN microbe_substance_subjects.answered IS
    'false when no valid answer came for the microorganism (it stays without data).';
COMMENT ON COLUMN microbe_substance_subjects.named IS
    'How many substances the model named for the microorganism, those that are not level 8 substances included; 0 means the model knows none.';

-- The links: a catalog microorganism and a substance of level 8, with a score. The substance names are
-- copied, as in substance_microbe_subjects: a new level 8 run deletes the superseded one.
CREATE TABLE microbe_substance_effects (
    run_id BIGINT NOT NULL,
    microorganism_id BIGINT NOT NULL,
    substance_key TEXT NOT NULL CHECK (btrim(substance_key) <> ''),
    name_en TEXT NOT NULL CHECK (btrim(name_en) <> ''),
    name_ro TEXT NOT NULL CHECK (btrim(name_ro) <> ''),
    score SMALLINT NOT NULL CHECK (score BETWEEN 0 AND 10),
    PRIMARY KEY (run_id, microorganism_id, substance_key),
    FOREIGN KEY (run_id, microorganism_id) REFERENCES microbe_substance_subjects ON DELETE CASCADE
);

CREATE INDEX microbe_substance_effects_substance_idx
    ON microbe_substance_effects (run_id, substance_key);

COMMENT ON TABLE microbe_substance_effects IS
    'Level 9, second pass, per run: a substance of level 8 that the model says acts against a catalog microorganism, with its score; a model''s knowledge, never evidence.';
COMMENT ON COLUMN microbe_substance_effects.run_id IS 'The level 9 run.';
COMMENT ON COLUMN microbe_substance_effects.microorganism_id IS
    'The catalog microorganism, as in microbe_substance_subjects.';
COMMENT ON COLUMN microbe_substance_effects.substance_key IS
    'The normalized English name of the substance, as in herb_substances of the level 8 run it comes from.';
COMMENT ON COLUMN microbe_substance_effects.name_en IS
    'The English name of the substance as level 8 wrote it, copied when the run was written.';
COMMENT ON COLUMN microbe_substance_effects.name_ro IS
    'The Romanian name of the substance as level 8 wrote it (the English name when it had none), copied when the run was written.';
COMMENT ON COLUMN microbe_substance_effects.score IS
    'The model''s rating from 0 to 10, where 10 is the maximum potency of the isolated substance against that microorganism in laboratory results; the higher one when the model named the substance twice.';
