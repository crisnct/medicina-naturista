-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- Level 9, third phase (plan 2026-12-19-dovada-pubmed-pentru-l9.md): for every pair of a substance
-- and a catalog microorganism that a level 9 run links, how many PubMed articles name both in their
-- title or abstract. A pair counts only from one article up; an article naming both is a gate, never
-- a confirmation. Only the names of level 8 substances and of catalog microorganisms leave the
-- machine. The rows belong to no run: a new run asks PubMed only about the pairs that are not here.

CREATE TABLE pubmed_pair_evidence (
    substance_key TEXT NOT NULL CHECK (btrim(substance_key) <> ''),
    microorganism_id BIGINT NOT NULL REFERENCES microorganisms ON DELETE CASCADE,
    articles INTEGER NOT NULL CHECK (articles >= 0),
    pmids BIGINT[] NOT NULL DEFAULT '{}',
    query TEXT NOT NULL CHECK (btrim(query) <> ''),
    checked_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (substance_key, microorganism_id),
    CHECK (cardinality(pmids) <= 3),
    CHECK (articles > 0 OR cardinality(pmids) = 0)
);

COMMENT ON TABLE pubmed_pair_evidence IS
    'What PubMed answered for a pair of a level 8 substance and a catalog microorganism: the articles that name both in the title or abstract. Kept across level 9 runs; never evidence that the substance acts, only that the pair is written about.';
COMMENT ON COLUMN pubmed_pair_evidence.substance_key IS
    'The normalized English name of the substance, as in herb_substances and in the level 9 tables.';
COMMENT ON COLUMN pubmed_pair_evidence.microorganism_id IS 'The catalog microorganism.';
COMMENT ON COLUMN pubmed_pair_evidence.articles IS
    'How many PubMed articles the search found; 0 means none names both.';
COMMENT ON COLUMN pubmed_pair_evidence.pmids IS
    'The PubMed identifiers of the first articles, the most relevant first, at most three.';
COMMENT ON COLUMN pubmed_pair_evidence.query IS
    'The search as it was sent: the substance''s English name and the microorganism''s name and aliases. A pair whose search changes (a new alias) is asked again.';
COMMENT ON COLUMN pubmed_pair_evidence.checked_utc IS
    'When PubMed was asked; an answer older than 180 days is asked again by the next level 9 run.';
