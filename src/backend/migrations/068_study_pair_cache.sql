-- The study check's cache (user's decision 2026-12-10). Its key is the AI model that judged, the
-- medical condition and the natural product: what the report shows about them is stored once and
-- reused, so a known key asks neither Europe PMC nor the model. Delete a row of study_pairs to
-- search again; its findings go with it. A condition outside the catalog has no ID and is not
-- cached. No patient text.

-- The articles one search found, in Europe PMC's relevance order.
CREATE TABLE study_pairs (
    model text NOT NULL,
    condition_id bigint NOT NULL REFERENCES medical_conditions (id) ON DELETE CASCADE,
    herb_id bigint NOT NULL REFERENCES herbs (id) ON DELETE CASCADE,
    pmcids text[] NOT NULL,
    searched_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (model, condition_id, herb_id)
);

-- What the report says about one article. The language is part of the key because the summary is
-- written in the report's language.
CREATE TABLE study_findings (
    model text NOT NULL,
    condition_id bigint NOT NULL,
    herb_id bigint NOT NULL,
    language text NOT NULL CHECK (language IN ('ro', 'en')),
    pmcid text NOT NULL REFERENCES europe_pmc_articles (pmcid) ON DELETE CASCADE,
    support_percent smallint NOT NULL CHECK (support_percent BETWEEN 0 AND 100),
    relevant boolean NOT NULL,
    summary text NOT NULL,
    from_abstract boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (model, condition_id, herb_id, language, pmcid),
    FOREIGN KEY (model, condition_id, herb_id)
        REFERENCES study_pairs (model, condition_id, herb_id) ON DELETE CASCADE
);

-- Replaced: both were keyed by hashes, the verdicts also by the recommendation's wording.
DROP TABLE europe_pmc_searches;
DROP TABLE study_validation_verdicts;
