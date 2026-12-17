-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 8 of the learning (plan 2026-12-15-nivel-l8-substante-bioactive.md): per catalog product,
-- the bioactive substances a cloud model names from its own knowledge, with their content, and per
-- substance its activities. Only catalog names leave the machine; nothing here comes from the corpus.

ALTER TABLE knowledge_runs DROP CONSTRAINT knowledge_runs_level_check;
ALTER TABLE knowledge_runs
    ADD CONSTRAINT knowledge_runs_level_check CHECK (level BETWEEN 0 AND 8);
COMMENT ON COLUMN knowledge_runs.level IS
    'Level: 0 index, 1 positive rankings, 2 safety lists, 3 facts (claims, questions, facts), 4 dossiers, 5 themes and rules, 6 links (hypotheses, connections, precautions, gaps), 7 free hypotheses, 8 bioactive substances of the products (a model''s knowledge; built after level 2).';

-- The model's raw answers, one row per product or substance and per sample (each is asked twice).
-- The key is what the model saw, so a catalog change asks only the changed products again.
CREATE TABLE herb_substance_answers (
    cache_key TEXT PRIMARY KEY CHECK (cache_key ~ '^[0-9a-f]{64}$'),
    kind TEXT NOT NULL CHECK (kind IN ('product', 'substance')),
    subject TEXT NOT NULL CHECK (btrim(subject) <> ''),
    sample SMALLINT NOT NULL CHECK (sample IN (1, 2)),
    model TEXT NOT NULL CHECK (btrim(model) <> ''),
    response JSONB NOT NULL CHECK (jsonb_typeof(response) = 'object'),
    created_utc TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE herb_substance_answers IS
    'Level 8 cache: the validated raw answer of the model for one product or one substance; never a judged label.';
COMMENT ON COLUMN herb_substance_answers.cache_key IS
    'Hash of the kind, the line the model was given, the prompt, the model and the sample number.';
COMMENT ON COLUMN herb_substance_answers.kind IS
    'product: the substances of a catalog product; substance: the Romanian name and activities of a substance.';
COMMENT ON COLUMN herb_substance_answers.subject IS
    'The catalog product id, or the normalized English name of the substance; for inspection only.';
COMMENT ON COLUMN herb_substance_answers.sample IS
    'Which of the two independent requests gave the answer.';
COMMENT ON COLUMN herb_substance_answers.model IS
    'Application model name (KNOWLEDGE_L8_MODEL).';
COMMENT ON COLUMN herb_substance_answers.response IS
    'The answer as validated: for a product its essential-oil yield and substances, for a substance its Romanian name and activities.';

CREATE TABLE herb_substances (
    run_id BIGINT NOT NULL REFERENCES knowledge_runs ON DELETE CASCADE,
    substance_key TEXT NOT NULL CHECK (btrim(substance_key) <> ''),
    name_en TEXT NOT NULL CHECK (btrim(name_en) <> ''),
    name_ro TEXT NOT NULL CHECK (btrim(name_ro) <> ''),
    answers SMALLINT NOT NULL CHECK (answers BETWEEN 0 AND 2),
    activities JSONB NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(activities) = 'array'),
    PRIMARY KEY (run_id, substance_key)
);

COMMENT ON TABLE herb_substances IS
    'Level 8, per run: the distinct substances of the products, with their names and activities.';
COMMENT ON COLUMN herb_substances.substance_key IS
    'The normalized English name; the identity of the substance within a run.';
COMMENT ON COLUMN herb_substances.name_en IS 'The English name as the model wrote it first.';
COMMENT ON COLUMN herb_substances.name_ro IS
    'The Romanian name from the activities request; the English name when the model gave none.';
COMMENT ON COLUMN herb_substances.answers IS
    'How many of the two activities requests answered for the substance.';
COMMENT ON COLUMN herb_substances.activities IS
    'Per activity of the closed list: {activity, answers (1 or 2), effects: [{measure, min, max, unit, test}]}; an activity counts only with answers = 2, and an effect is a laboratory concentration, never a dose.';

CREATE TABLE herb_substance_products (
    run_id BIGINT NOT NULL REFERENCES knowledge_runs ON DELETE CASCADE,
    herb_id INTEGER NOT NULL REFERENCES herbs ON DELETE CASCADE,
    answers SMALLINT NOT NULL CHECK (answers BETWEEN 0 AND 2),
    essential_oil_percent_min DOUBLE PRECISION
        CHECK (essential_oil_percent_min IS NULL OR essential_oil_percent_min BETWEEN 0 AND 100),
    essential_oil_percent_max DOUBLE PRECISION
        CHECK (essential_oil_percent_max IS NULL OR essential_oil_percent_max BETWEEN 0 AND 100),
    PRIMARY KEY (run_id, herb_id),
    CHECK ((essential_oil_percent_min IS NULL) = (essential_oil_percent_max IS NULL)),
    CHECK (essential_oil_percent_min IS NULL
           OR essential_oil_percent_min <= essential_oil_percent_max)
);

COMMENT ON TABLE herb_substance_products IS
    'Level 8, per run: every product the run asked about, with data or without.';
COMMENT ON COLUMN herb_substance_products.answers IS
    'How many of the two requests gave a valid answer for the product; 0 leaves it without data.';
COMMENT ON COLUMN herb_substance_products.essential_oil_percent_min IS
    'The essential oil the dried plant part holds, percent by weight (envelope of the answers); NULL for a plant without one and for an essential-oil product.';
COMMENT ON COLUMN herb_substance_products.essential_oil_percent_max IS
    'Upper end of the essential-oil yield.';

CREATE TABLE herb_substance_contents (
    run_id BIGINT NOT NULL,
    herb_id INTEGER NOT NULL,
    substance_key TEXT NOT NULL,
    part TEXT NOT NULL CHECK (btrim(part) <> ''),
    basis TEXT NOT NULL CHECK (basis IN ('plant', 'essential oil')),
    percent_min DOUBLE PRECISION NOT NULL CHECK (percent_min BETWEEN 0 AND 100),
    percent_max DOUBLE PRECISION NOT NULL CHECK (percent_max BETWEEN 0 AND 100),
    product_percent_min DOUBLE PRECISION NOT NULL CHECK (product_percent_min BETWEEN 0 AND 100),
    product_percent_max DOUBLE PRECISION NOT NULL CHECK (product_percent_max BETWEEN 0 AND 100),
    answers SMALLINT NOT NULL CHECK (answers IN (1, 2)),
    PRIMARY KEY (run_id, herb_id, substance_key),
    FOREIGN KEY (run_id, herb_id) REFERENCES herb_substance_products ON DELETE CASCADE,
    FOREIGN KEY (run_id, substance_key) REFERENCES herb_substances ON DELETE CASCADE,
    CHECK (percent_min <= percent_max),
    CHECK (product_percent_min <= product_percent_max)
);

CREATE INDEX herb_substance_contents_substance_idx
    ON herb_substance_contents (run_id, substance_key);

COMMENT ON TABLE herb_substance_contents IS
    'Level 8, per run and product: a substance the model named for the product and how much of it.';
COMMENT ON COLUMN herb_substance_contents.part IS 'The plant part the amount is about, as the model named it.';
COMMENT ON COLUMN herb_substance_contents.basis IS
    'What percent_min and percent_max are a share of: the dried plant part, or its essential oil.';
COMMENT ON COLUMN herb_substance_contents.percent_min IS 'The range the model gave, on its basis.';
COMMENT ON COLUMN herb_substance_contents.percent_max IS 'Upper end of the given range.';
COMMENT ON COLUMN herb_substance_contents.product_percent_min IS
    'The range as percent of the product the catalog names (an oil-basis amount of a plant times the plant''s essential-oil yield); the envelope of the two answers when both name the substance.';
COMMENT ON COLUMN herb_substance_contents.product_percent_max IS 'Upper end of the converted range.';
COMMENT ON COLUMN herb_substance_contents.answers IS
    'How many of the two answers named the substance for the product; only 2 counts in a score.';

-- The edges level 8 writes come from a model, not from the corpus: they live under the level 8 run,
-- so no reader of a level 3 graph sees them, and they carry no fact.
ALTER TABLE kg_edges
    ADD COLUMN origin TEXT NOT NULL DEFAULT 'corpus' CHECK (origin IN ('corpus', 'model'));

ALTER TABLE kg_edges DROP CONSTRAINT IF EXISTS kg_edges_check;
ALTER TABLE kg_edges ADD CONSTRAINT kg_edges_check CHECK (
    support_count + against_count > 0
    OR (relation = 'form_of' AND fact_item_id IS NULL AND other_fact_ids = '{}')
    OR origin = 'model'
);
ALTER TABLE kg_edges ADD CONSTRAINT kg_edges_model_check CHECK (
    origin <> 'model' OR (fact_item_id IS NULL AND other_fact_ids = '{}')
);

COMMENT ON COLUMN kg_edges.origin IS
    'corpus: said by the facts of a level 3 run; model: a level 8 edge (product contains constituent, constituent has property) from a model''s knowledge, with no fact, never evidence.';
