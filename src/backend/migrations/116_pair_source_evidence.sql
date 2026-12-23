-- PostgreSQL. Applied transactionally by scripts.migrate_database.
-- The microbes level's evidence phase (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md): what each
-- source (PubMed, Europe PMC, ClinicalTrials.gov) answered for a pair of a published substance and a catalog
-- microorganism or target condition, one row per pair and source. A result is a gate, never a confirmation
-- that the substance acts. The rows belong to no run: a new run asks a source only about the pairs it has
-- not answered. The answers PubMed already gave (pubmed_pair_evidence, pubmed_condition_evidence) move
-- here, so nothing is asked of PubMed again.

CREATE TABLE pair_source_evidence (
    substance_key TEXT NOT NULL CHECK (btrim(substance_key) <> ''),
    microorganism_id BIGINT NOT NULL REFERENCES microorganisms ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('pubmed', 'europe_pmc', 'clinicaltrials')),
    results INTEGER NOT NULL CHECK (results >= 0),
    ids TEXT[] NOT NULL DEFAULT '{}',
    query TEXT NOT NULL CHECK (btrim(query) <> ''),
    checked_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (substance_key, microorganism_id, source),
    CHECK (cardinality(ids) <= 3),
    CHECK (results > 0 OR cardinality(ids) = 0)
);

CREATE TABLE condition_source_evidence (
    substance_key TEXT NOT NULL CHECK (btrim(substance_key) <> ''),
    condition_id BIGINT NOT NULL REFERENCES medical_conditions ON DELETE CASCADE,
    source TEXT NOT NULL CHECK (source IN ('pubmed', 'europe_pmc', 'clinicaltrials')),
    results INTEGER NOT NULL CHECK (results >= 0),
    ids TEXT[] NOT NULL DEFAULT '{}',
    query TEXT NOT NULL CHECK (btrim(query) <> ''),
    checked_utc TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (substance_key, condition_id, source),
    CHECK (cardinality(ids) <= 3),
    CHECK (results > 0 OR cardinality(ids) = 0)
);

INSERT INTO pair_source_evidence (substance_key, microorganism_id, source, results, ids, query, checked_utc)
SELECT substance_key, microorganism_id, 'pubmed', articles, pmids::TEXT[], query, checked_utc
FROM pubmed_pair_evidence;

INSERT INTO condition_source_evidence (substance_key, condition_id, source, results, ids, query, checked_utc)
SELECT substance_key, condition_id, 'pubmed', articles, pmids::TEXT[], query, checked_utc
FROM pubmed_condition_evidence;

DROP TABLE pubmed_pair_evidence;
DROP TABLE pubmed_condition_evidence;

COMMENT ON TABLE pair_source_evidence IS
    'What a source answered for a pair of a published substance and a catalog microorganism: the results that name both. Kept across microbes runs; never evidence that the substance acts, only that the pair is written about.';
COMMENT ON COLUMN pair_source_evidence.substance_key IS
    'The normalized English name of the substance, as in herb_substances and in the microbes level tables.';
COMMENT ON COLUMN pair_source_evidence.microorganism_id IS 'The catalog microorganism.';
COMMENT ON COLUMN pair_source_evidence.source IS
    'pubmed (title or abstract), europe_pmc (title or abstract) or clinicaltrials (only trials with posted results or a result article).';
COMMENT ON COLUMN pair_source_evidence.results IS
    'How many results the source found; 0 means none names both.';
COMMENT ON COLUMN pair_source_evidence.ids IS
    'The identifiers of the first results, the most relevant first, at most three: a PubMed ID, a Europe PMC "SOURCE/ID" or an NCT number.';
COMMENT ON COLUMN pair_source_evidence.query IS
    'The search as it was sent. A pair whose search changes (a new alias) is asked again.';
COMMENT ON COLUMN pair_source_evidence.checked_utc IS
    'When the source was asked; an answer older than 180 days is asked again by the next run.';

COMMENT ON TABLE condition_source_evidence IS
    'What a source answered for a pair of a published substance and a target condition (as pair_source_evidence for the microorganisms).';
COMMENT ON COLUMN condition_source_evidence.condition_id IS 'The catalog condition.';
COMMENT ON COLUMN condition_source_evidence.source IS
    'pubmed, europe_pmc or clinicaltrials, as in pair_source_evidence.';
