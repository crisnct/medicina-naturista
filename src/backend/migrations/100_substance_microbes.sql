-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 9 of the learning (plan 2026-12-18-nivel-l9-substante-si-microorganisme.md): for every bioactive
-- substance of the published level 8, the bacteria, fungi and viruses a cloud model says it acts
-- against, each with a score from 0 to 10, kept only where the microorganism is in the catalog. Only
-- substance names leave the machine; nothing here comes from the corpus.

ALTER TABLE knowledge_runs DROP CONSTRAINT knowledge_runs_level_check;
ALTER TABLE knowledge_runs
    ADD CONSTRAINT knowledge_runs_level_check CHECK (level BETWEEN 0 AND 9);
COMMENT ON COLUMN knowledge_runs.level IS
    'Level: 0 index, 1 positive rankings, 2 safety lists, 3 facts (claims, questions, facts), 4 dossiers, 5 themes and rules, 6 links (hypotheses, connections, precautions, gaps), 7 free hypotheses, 8 bioactive substances of the products (a model''s knowledge; built after level 2), 9 the microorganisms each of those substances acts against (a model''s knowledge; built after level 8).';

-- Level 9 shares the cache of level 8: one answer per substance, so only sample 1 is used.
ALTER TABLE herb_substance_answers DROP CONSTRAINT herb_substance_answers_kind_check;
ALTER TABLE herb_substance_answers
    ADD CONSTRAINT herb_substance_answers_kind_check CHECK (kind IN ('product', 'substance', 'microbes'));
COMMENT ON COLUMN herb_substance_answers.kind IS
    'product: the substances of a catalog product; substance: the Romanian name and activities of a substance; microbes (level 9): the microorganisms a substance acts against, as the model named them.';
COMMENT ON COLUMN herb_substance_answers.response IS
    'The answer as validated: for a product its essential-oil yield and substances, for a substance its Romanian name and activities, for microbes the bacteria, fungi and viruses with their scores (names as the model wrote them, those outside the microorganism catalog included).';

-- One row per substance a level 9 run asked about, whether the model answered or not.
CREATE TABLE substance_microbe_subjects (
    run_id BIGINT NOT NULL REFERENCES knowledge_runs ON DELETE CASCADE,
    substances_run_id BIGINT NOT NULL,
    substance_key TEXT NOT NULL,
    answered BOOLEAN NOT NULL,
    antibacterial BOOLEAN NOT NULL DEFAULT false,
    antifungal BOOLEAN NOT NULL DEFAULT false,
    antiviral BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (run_id, substance_key),
    FOREIGN KEY (substances_run_id, substance_key) REFERENCES herb_substances ON DELETE CASCADE,
    CHECK (answered OR NOT (antibacterial OR antifungal OR antiviral))
);

CREATE INDEX substance_microbe_subjects_substance_idx
    ON substance_microbe_subjects (substances_run_id, substance_key);

COMMENT ON TABLE substance_microbe_subjects IS
    'Level 9, per run: every substance of the published level 8 the run asked about, with what the model answered for each kind of microorganism.';
COMMENT ON COLUMN substance_microbe_subjects.run_id IS 'The level 9 run.';
COMMENT ON COLUMN substance_microbe_subjects.substances_run_id IS
    'The level 8 run the substance comes from.';
COMMENT ON COLUMN substance_microbe_subjects.substance_key IS
    'The normalized English name of the substance, as in herb_substances.';
COMMENT ON COLUMN substance_microbe_subjects.answered IS
    'false when no valid answer came for the substance (it stays without data).';
COMMENT ON COLUMN substance_microbe_subjects.antibacterial IS
    'true when the model listed bacteria for the substance, false when it wrote 0 (not antibacterial) or did not answer.';
COMMENT ON COLUMN substance_microbe_subjects.antifungal IS
    'true when the model listed fungi for the substance, false when it wrote 0 (not antifungal) or did not answer.';
COMMENT ON COLUMN substance_microbe_subjects.antiviral IS
    'true when the model listed viruses for the substance, false when it wrote 0 (not antiviral) or did not answer.';

-- The links the plan asks for: a substance of level 8 and a microorganism of the catalog, with a score.
CREATE TABLE substance_microbe_effects (
    run_id BIGINT NOT NULL,
    substance_key TEXT NOT NULL,
    microorganism_id BIGINT NOT NULL REFERENCES microorganisms ON DELETE CASCADE,
    score SMALLINT NOT NULL CHECK (score BETWEEN 0 AND 10),
    PRIMARY KEY (run_id, substance_key, microorganism_id),
    FOREIGN KEY (run_id, substance_key) REFERENCES substance_microbe_subjects ON DELETE CASCADE
);

CREATE INDEX substance_microbe_effects_top_idx
    ON substance_microbe_effects (run_id, microorganism_id, score DESC);

COMMENT ON TABLE substance_microbe_effects IS
    'Level 9, per run: a microorganism of the catalog that the model says a substance acts against, with its score; a model''s knowledge, never evidence.';
COMMENT ON COLUMN substance_microbe_effects.run_id IS 'The level 9 run.';
COMMENT ON COLUMN substance_microbe_effects.substance_key IS
    'The substance, as in substance_microbe_subjects.';
COMMENT ON COLUMN substance_microbe_effects.microorganism_id IS
    'The catalog microorganism the model''s name was matched to, exactly by name or alias.';
COMMENT ON COLUMN substance_microbe_effects.score IS
    'The model''s rating from 0 to 10, where 10 is the maximum potency of the substance against that microorganism in laboratory results; the higher one when two names of the microorganism were given.';
