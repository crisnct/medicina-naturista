-- ClinicalTrials.gov as the study check's third source (plan 2026-12-22). A search keeps the trials
-- with evidence found for a key; NULL means the registry was not asked for it yet, so the pairs
-- already stored are asked at the next report. Like the other two sources it never expires. No
-- patient text.

-- One trial with evidence. `body` is the text of its posted results, NULL without them; the
-- articles with its results are PubMed articles (pubmed_articles).
CREATE TABLE clinical_trials (
    nct_id text PRIMARY KEY,
    title text NOT NULL,
    sponsor text NOT NULL DEFAULT '',
    year text NOT NULL DEFAULT '',
    body text,
    result_pmids text[] NOT NULL DEFAULT '{}',
    last_update date,
    fetched_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE study_pairs ADD COLUMN nct_ids text[];
