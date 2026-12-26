-- Removes what migration 118 added for Consensus, reverted the same day: its articles, its searches,
-- and the verdicts and full texts that only those searches reached. A database that never ran 118 is
-- left as it is.
DO $$
BEGIN
    IF to_regclass('consensus_articles') IS NULL THEN
        RETURN;
    END IF;

    -- The verdicts about a Consensus article that no other source lists for the same search.
    DELETE FROM study_findings f
    USING study_pairs p, consensus_articles c
    WHERE f.model = p.model AND f.condition_id = p.condition_id AND f.herb_id = p.herb_id
        AND c.doi = ANY(p.consensus_dois)
        AND f.article_id IN (c.pmcid, 'PMID' || c.pmid, 'DOI:' || c.doi)
        AND NOT coalesce(f.article_id = ANY(p.pmcids), false)
        AND NOT coalesce(f.article_id = ANY(p.nct_ids), false)
        AND NOT EXISTS (
            SELECT 1 FROM pubmed_articles a
            WHERE coalesce(a.pmcid, 'PMID' || a.pmid) = f.article_id
                AND (a.pmid = ANY(p.pmids) OR EXISTS (
                    SELECT 1 FROM clinical_trials t
                    WHERE t.nct_id = ANY(p.nct_ids) AND a.pmid = ANY(t.result_pmids)
                ))
        );
    DELETE FROM study_findings WHERE starts_with(article_id, 'DOI:');

    -- The full texts downloaded for Consensus's articles alone.
    DELETE FROM europe_pmc_articles e
    WHERE e.pmcid IN (SELECT pmcid FROM consensus_articles WHERE pmcid IS NOT NULL)
        AND NOT EXISTS (SELECT 1 FROM study_pairs p WHERE e.pmcid = ANY(p.pmcids))
        AND NOT EXISTS (SELECT 1 FROM pubmed_articles a WHERE a.pmcid = e.pmcid);

    -- A pair only Consensus was asked about holds nothing else.
    DELETE FROM study_pairs
    WHERE consensus_dois IS NOT NULL
        AND pmcids IS NULL AND pmids IS NULL AND nct_ids IS NULL AND ema_ids IS NULL;

    ALTER TABLE study_pairs DROP COLUMN consensus_dois;
    DROP TABLE consensus_articles;
END $$;
