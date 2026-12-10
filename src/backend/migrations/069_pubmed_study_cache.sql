-- PubMed as the study check's second source (plan 2026-12-10). A search is still keyed by the
-- judging model, the condition and the product, and keeps what each source found: NULL means that
-- source was not asked for the key yet, so the pairs already stored are asked from PubMed at the
-- next report. No patient text.

-- One article's record from PubMed; its full text, when it has a PMCID, stays in
-- europe_pmc_articles.
CREATE TABLE pubmed_articles (
    pmid text PRIMARY KEY,
    pmcid text,
    title text NOT NULL,
    authors text NOT NULL DEFAULT '',
    journal text NOT NULL DEFAULT '',
    year text NOT NULL DEFAULT '',
    abstract text NOT NULL DEFAULT '',
    fetched_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE study_pairs ADD COLUMN pmids text[];
ALTER TABLE study_pairs ALTER COLUMN pmcids DROP NOT NULL;

-- A finding is about an article of either source: its PMCID ("PMC123") when it has one, else
-- "PMID123". Deleting its search still takes it.
ALTER TABLE study_findings DROP CONSTRAINT study_findings_pmcid_fkey;
ALTER TABLE study_findings RENAME COLUMN pmcid TO article_id;
