-- Cache of the report's study check against Europe PMC (plan 2026-12-09). No row holds patient
-- text: searches and verdicts are keyed by hashes, and a summary describes an article.

-- One published article. `body` is filled when its full text is first read: the Discussion and
-- Conclusions sections (source_kind 'sections') or, without them, the abstract ('abstract').
CREATE TABLE europe_pmc_articles (
    pmcid text PRIMARY KEY,
    title text NOT NULL,
    authors text NOT NULL DEFAULT '',
    journal text NOT NULL DEFAULT '',
    year text NOT NULL DEFAULT '',
    abstract text NOT NULL DEFAULT '',
    body text,
    source_kind text CHECK (source_kind IN ('sections', 'abstract')),
    fetched_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((body IS NULL) = (source_kind IS NULL))
);

-- The articles one query found, in Europe PMC's relevance order; expires so that newer studies
-- are picked up (EUROPE_PMC_SEARCH_CACHE_DAYS).
CREATE TABLE europe_pmc_searches (
    query_sha256 text PRIMARY KEY,
    pmcids text[] NOT NULL,
    searched_at timestamptz NOT NULL DEFAULT now()
);

-- The model's verdict on one article for one recommendation. The key hashes the article, the
-- product, the condition, the recommendation, the prompt and the model, so a change of any of
-- them asks again.
CREATE TABLE study_validation_verdicts (
    verdict_sha256 text PRIMARY KEY,
    support_percent smallint NOT NULL CHECK (support_percent BETWEEN 0 AND 100),
    relevant boolean NOT NULL,
    summary text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
